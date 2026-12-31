import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import asyncio
import socket
import threading

import pytest

asyncssh = pytest.importorskip("asyncssh")
pytest.importorskip("segno")

from PySide6.QtWidgets import QMessageBox

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_ledger
from tests.test_at_qr import LIDL
from tests.test_receipt_inbox import make_jalr
from tests.test_receipt_inbox_dialog import inbox, owner, _dialog
from tests.test_receipt_queue import _wait_for
import jal.data_import.receipt_receive_dlg as receive_dlg
import jal.data_import.receipt_sftp as receipt_sftp
from jal.data_import.receipt_codes import decode_qr
from jal.data_import.receipt_receive_dlg import ReceiveFromPhoneDialog, code_picture, link_text, local_addresses
from jal.data_import.receipt_sftp import ReceiptServer

NAME = "20260814-184200-8f2a1c44.jalr"
UPLOAD = NAME + ".part"


def _key():
    return asyncssh.generate_private_key("ecdsa-sha2-nistp256")


# A phone that knows what the code tells
class Phone:
    def __init__(self, port, user, fingerprint, key=None):
        self.port, self.user, self.fingerprint = port, user, fingerprint
        self.key = key or _key()

    # Does 'action' with an SFTP client and returns what comes of it
    def do(self, action):
        fingerprint = self.fingerprint

        class Client(asyncssh.SSHClient):
            def validate_host_public_key(self, _host, _address, _port, key):
                return key.get_fingerprint() == "SHA256:" + fingerprint

        async def run():
            connection = await asyncssh.connect("127.0.0.1", self.port, username=self.user, client_keys=[self.key],
                                                client_factory=Client, known_hosts=([], [], []), config=None,
                                                agent_path=None)
            async with connection, connection.start_sftp_client() as sftp:
                return await action(sftp)

        return asyncio.run(asyncio.wait_for(run(), 20))

    # As the app does it: what an interrupted upload has left goes first, and an older copy before the new one is named
    def send(self, path, name=NAME):
        async def action(sftp):
            for old in (name + ".part", name):
                try:
                    await sftp.remove(old)
                except asyncssh.SFTPNoSuchFile:
                    pass
                if old != name:
                    await sftp.put(path, old)
                    assert (await sftp.stat(old)).size == os.path.getsize(path)
            await sftp.posix_rename(name + ".part", name)
        self.do(action)


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "received"
    path.mkdir()
    return str(path)


@pytest.fixture
def server(folder):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    server = ReceiptServer(folder, sock, lambda: server.logins.append(1), lambda x: server.receipts.append(x))
    server.port, server.logins, server.receipts = sock.getsockname()[1], [], []
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    yield server
    if thread.is_alive():
        server.stop()
        thread.join(10)
    assert not thread.is_alive()


def _phone(server, **kwargs) -> Phone:
    return Phone(**{'port': server.port, 'user': server.user, 'fingerprint': server.fingerprint, **kwargs})


# ----------------------------------------------------------------------------------------------------------------------
def test_receipt_arrives_as_it_was_sent(server, folder, tmp_path):
    source = make_jalr(tmp_path, "sent.jalr", codes=[LIDL], image=os.urandom(300_000))
    phone = _phone(server)
    phone.send(source)
    path = os.path.join(folder, NAME)
    assert os.listdir(folder) == [NAME] and server.receipts == [path] and server.logins == [1]
    assert open(path, 'rb').read() == open(source, 'rb').read()
    phone.send(source)                                       # again, by a phone that didn't hear that it had arrived
    assert os.listdir(folder) == [NAME] and server.receipts == [path] * 2


def test_code_is_for_one_phone(server, folder, tmp_path):
    source = make_jalr(tmp_path, "sent.jalr")
    with pytest.raises(asyncssh.PermissionDenied):
        _phone(server, user="guess").send(source)
    first = _phone(server)
    first.send(source)
    with pytest.raises(asyncssh.PermissionDenied):
        _phone(server).send(source, "20260815-184200-8f2a1c44.jalr")
    first.send(source, "20260816-184200-8f2a1c44.jalr")
    assert sorted(os.listdir(folder)) == [NAME, "20260816-184200-8f2a1c44.jalr"]


def test_another_computer_is_not_trusted(server):
    with pytest.raises(asyncssh.HostKeyNotVerifiable):
        _phone(server, fingerprint="0" * 43).do(None)
    assert server.logins == []


# A file that jal can't read or that is too big stays on the phone
def test_what_is_no_receipt_is_refused(server, folder, tmp_path):
    source = tmp_path / "broken.jalr"
    source.write_bytes(open(make_jalr(tmp_path, "whole.jalr"), 'rb').read()[:-30])
    with pytest.raises(asyncssh.SFTPFailure, match="can't read"):
        _phone(server).send(str(source))
    assert server.receipts == [] and NAME not in os.listdir(folder)


def test_file_has_a_size_limit(server, folder, tmp_path, monkeypatch):
    monkeypatch.setattr(receipt_sftp, "MAX_FILE_SIZE", 50_000)
    with pytest.raises(asyncssh.SFTPError, match="too big"):
        _phone(server).send(make_jalr(tmp_path, "sent.jalr", image=os.urandom(300_000)))
    assert server.receipts == [] and NAME not in os.listdir(folder)


@pytest.mark.parametrize("action", [
    lambda x: x.listdir('.'), lambda x: x.stat('/'), lambda x: x.stat(NAME), lambda x: x.open(NAME, 'rb'),
    lambda x: x.open(UPLOAD, 'rb'), lambda x: x.open(UPLOAD, 'ab'), lambda x: x.open(NAME, 'wb'),
    lambda x: x.open("evil.sh", 'wb'), lambda x: x.open("../" + UPLOAD, 'wb'), lambda x: x.open("a/" + UPLOAD, 'wb'),
    lambda x: x.open("evil.jalr.part", 'wb'), lambda x: x.rename(NAME, "20260815-184200-8f2a1c44.jalr"),
    lambda x: x.rename(UPLOAD, "evil.sh"), lambda x: x.posix_rename(NAME, UPLOAD), lambda x: x.mkdir("a"),
    lambda x: x.rmdir("."), lambda x: x.symlink("/etc/passwd", UPLOAD), lambda x: x.link(NAME, UPLOAD),
    lambda x: x.readlink(NAME), lambda x: x.chmod(NAME, 0o777), lambda x: x.truncate(NAME, 0),
    lambda x: x.statvfs('.')])
def test_phone_can_only_leave_receipts(server, folder, action):
    make_jalr(folder, NAME)
    before = open(os.path.join(folder, NAME), 'rb').read()
    with pytest.raises(asyncssh.SFTPError):
        _phone(server).do(action)
    assert os.listdir(folder) == [NAME] and open(os.path.join(folder, NAME), 'rb').read() == before


# A newer package may offer more to the phone, which has to be refused or allowed on purpose
def test_everything_a_client_may_ask_for_is_decided():
    decided = set(vars(receipt_sftp._Inbox))
    harmless = {'convert_attrs', 'format_user', 'format_group', 'format_longname', 'map_path', 'reverse_map_path',
                'close', 'fstat', 'fsync', 'exit'}
    offered = {x for x, value in vars(asyncssh.SFTPServer).items() if callable(value) and not x.startswith('_')}
    assert offered <= decided | harmless


def test_commands_are_refused(server):
    phone = _phone(server)

    async def run():
        async with asyncssh.connect("127.0.0.1", phone.port, username=phone.user, client_keys=[phone.key],
                                    known_hosts=None, config=None, agent_path=None) as connection:
            for request in (connection.run("id"), connection.open_connection("127.0.0.1", 22),
                            connection.start_server(lambda *x: None, '', 0)):
                with pytest.raises((asyncssh.ChannelOpenError, asyncssh.ChannelListenError)):
                    await request

    asyncio.run(asyncio.wait_for(run(), 20))


def test_unfinished_upload_is_dropped_with_the_server(server, folder):
    async def action(sftp):
        async with sftp.open(UPLOAD, 'wb') as file:
            await file.write(b"half")
            assert os.listdir(folder) == [NAME + ".incoming"]
            server.stop()
            await asyncio.sleep(1)
            await file.write(b"more")

    with pytest.raises((asyncssh.Error, OSError)):
        _phone(server).do(action)
    assert _wait_for(lambda: os.listdir(folder) == [])


# ----------------------------------------------------------------------------------------------------------------------
# The other end of this text is read by the phone app
def test_text_of_the_code():
    assert link_text(["192.168.1.10", "10.0.0.5"], 48022, "a+b/c", "x-y_z") == \
        "receiptscan:1:192.168.1.10,10.0.0.5:48022:a+b/c:x-y_z"


def test_code_can_be_read(prepare_db):
    pytest.importorskip("pyzbar.pyzbar", exc_type=ImportError)
    text = link_text(["192.168.100.100"] * 4, 48022, "a+b/" * 11, "x-y_" * 6)
    image = code_picture(text).toImage()
    grey = bytes(image.convertToFormat(image.Format.Format_Grayscale8).constBits())
    assert decode_qr(grey, len(grey) // image.height(), image.height()) == [text]
    assert 280 <= image.width() == image.height() <= 360


def test_addresses_are_of_the_local_network():
    assert all(x.startswith(("10.", "172.", "192.168.")) for x in local_addresses()) and len(local_addresses()) <= 4


@pytest.fixture
def network(monkeypatch):
    monkeypatch.setattr(receive_dlg, "local_addresses", lambda: ["127.0.0.1"])
    monkeypatch.setattr(receive_dlg, "RECEIVE_PORT", 0)


def _phone_of(window) -> Phone:
    _name, version, _addresses, port, fingerprint, user = window.link.split(':')
    assert version == '1'
    return Phone(int(port), user, fingerprint)


# Sends from a thread, as the window has to go on meanwhile
def _send(phone, path, name, window, count):
    thread = threading.Thread(target=phone.send, args=(path, name))
    thread.start()
    assert _wait_for(lambda: window.status.text() == f"Receipts received: {count}")
    thread.join()


def test_receipts_come_into_the_list(owner, inbox, tmp_path, network):
    dialog = _dialog(owner)
    assert dialog.ui.InboxList.rowCount() == 0
    dialog.ui.InboxReceiveBtn.click()
    window = dialog._receiver
    assert window.isVisible() and window.status.text() == "Waiting for the phone"
    dialog.ui.InboxReceiveBtn.click()
    assert dialog._receiver is window                        # there is one window at a time
    phone = _phone_of(window)
    _send(phone, make_jalr(tmp_path, "sent.jalr", codes=[LIDL]), NAME, window, 1)
    assert dialog.ui.InboxList.rowCount() == 1
    _send(phone, make_jalr(tmp_path, "sent.jalr"), "20260815-184200-8f2a1c44.jalr", window, 2)
    assert dialog.ui.InboxList.rowCount() == 2
    window.reject()
    assert dialog._receiver is None
    with pytest.raises(OSError):
        phone.do(None)                                       # nobody listens any more
    dialog.close()


def test_receiving_ends_with_the_receipt_window(owner, inbox, network):
    dialog = _dialog(owner)
    dialog.ui.InboxReceiveBtn.click()
    phone = _phone_of(dialog._receiver)
    dialog.reject()
    assert dialog._receiver is None
    with pytest.raises(OSError):
        phone.do(None)


def test_computer_without_a_network(owner, inbox, monkeypatch):
    monkeypatch.setattr(receive_dlg, "local_addresses", lambda: [])
    window = ReceiveFromPhoneDialog(str(inbox))
    assert window.status.text() == "This computer isn't connected to a local network"
    window.reject()


def test_taken_port_is_replaced(monkeypatch):
    with socket.socket() as other:
        other.bind(('', 0))
        other.listen()
        monkeypatch.setattr(receive_dlg, "RECEIVE_PORT", other.getsockname()[1])
        with receive_dlg._listening_socket() as sock:
            assert sock.getsockname()[1] not in (0, other.getsockname()[1])


def test_missing_packages_are_told(owner, inbox, monkeypatch):
    shown = []
    monkeypatch.setattr("jal.data_import.shop_receipt.packages_to_install", lambda: "python -m pip install segno")
    monkeypatch.setattr(QMessageBox, "information", lambda box, parent, title, text, *args: shown.append(text))
    dialog = _dialog(owner)
    dialog.ui.InboxReceiveBtn.click()
    assert dialog._receiver is None and "pip install segno" in shown[0]
    dialog.close()
