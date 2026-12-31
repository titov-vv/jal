import asyncio
import hmac
import ipaddress
import logging
import os
import posixpath
import re
import secrets
import socket
import asyncssh      # optional: this module is imported only if the package is there
from jal.data_import.receipt_inbox import JalrFile

MAX_FILE_SIZE = 100 * 1024 * 1024
LOGIN_TIMEOUT = 20        # seconds
KEEPALIVE = 15            # seconds between the questions whether the phone is still there
_NAME = re.compile(rb"/?(\d{8}-\d{6}-[0-9A-Za-z]+\.jalr)(\.part)?")      # as the phone names a receipt and its upload
logging.getLogger("asyncssh").setLevel(logging.WARNING)      # it reports every login, with the name used, as INFO


# ----------------------------------------------------------------------------------------------------------------------
# An SFTP server that takes receipts of one phone into 'folder' and does nothing else. It serves the listening socket
# 'sock' from run() to stop(). 'user' and 'fingerprint' are what the phone has to know, both are new every time.
# 'on_login' is called with nothing and 'on_receipt' with the path of the new file, both in the thread of run().
class ReceiptServer:
    UNFINISHED = ".incoming"        # a file that is being received; '.part' is what jal itself rewrites a receipt with

    def __init__(self, folder: str, sock: socket.socket, on_login, on_receipt):
        self.folder = folder
        self.on_login = on_login
        self.on_receipt = on_receipt
        self.user = secrets.token_urlsafe(16)      # whoever knows it is let in, but only the first phone that does
        self._sock = sock
        self._host_key = asyncssh.generate_private_key("ecdsa-sha2-nistp256")
        self._phone_key = None
        self._connections = set()
        self._incoming = set()                     # local paths of the unfinished files
        self._loop = asyncio.new_event_loop()
        self._stopped = asyncio.Event()

    # Base64 of the SHA-256 of the server's key
    @property
    def fingerprint(self) -> str:
        return self._host_key.get_fingerprint().partition(':')[2]

    # Serves until stop()
    def run(self):
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve())
        finally:
            self._loop.close()

    # May be called from another thread
    def stop(self):
        self._loop.call_soon_threadsafe(self._stopped.set)

    async def _serve(self):
        acceptor = await asyncssh.listen(
            sock=self._sock, server_host_keys=[self._host_key], server_factory=lambda: _Door(self),
            sftp_factory=lambda channel: _Inbox(channel, self), allow_scp=False, agent_forwarding=False,
            x11_forwarding=False, login_timeout=LOGIN_TIMEOUT, keepalive_interval=KEEPALIVE)
        try:
            await self._stopped.wait()
        finally:
            acceptor.close()
            connections = list(self._connections)
            for connection in connections:
                connection.abort()
            await asyncio.gather(*[x.wait_closed() for x in connections], return_exceptions=True)
            for path in self._incoming:
                self._remove(path)

    def admits(self, user: str, key: bytes) -> bool:
        if not hmac.compare_digest(user.encode('utf-8'), self.user.encode('utf-8')):
            return False
        self._phone_key = self._phone_key or key
        return self._phone_key == key

    def connected(self, connection):
        self._connections.add(connection)

    def disconnected(self, connection):
        self._connections.discard(connection)

    # Local path of the file that the phone uploads under 'name'
    def incoming(self, name: str) -> str:
        path = os.path.join(self.folder, name + self.UNFINISHED)
        self._incoming.add(path)
        return path

    # The upload becomes a receipt of the inbox if jal can read it
    def accept(self, name: str):
        unfinished, path = self.incoming(name), os.path.join(self.folder, name)
        if JalrFile.open(unfinished) is None:
            raise asyncssh.SFTPFailure("JAL can't read this file")
        os.replace(unfinished, path)
        self.on_receipt(path)

    @staticmethod
    def _remove(path: str):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as e:
            logging.warning(f"Unfinished receipt file can't be removed, {path}: {e}")


# ----------------------------------------------------------------------------------------------------------------------
# Lets the phone in by the one-time name and by its key
class _Door(asyncssh.SSHServer):
    def __init__(self, server: ReceiptServer):
        self._server = server
        self._connection = None
        self._user = ''

    def connection_made(self, connection):
        self._connection = connection
        self._server.connected(connection)
        if not ipaddress.ip_address(connection.get_extra_info('peername')[0]).is_private:
            connection.abort()              # only the local network is served

    def connection_lost(self, _error):
        self._server.disconnected(self._connection)

    def begin_auth(self, username: str) -> bool:
        self._user = username
        return True

    def public_key_auth_supported(self) -> bool:
        return True

    def validate_public_key(self, _username: str, key) -> bool:
        return self._server.admits(self._user, key.public_data)

    def auth_completed(self):
        self._server.on_login()


# ----------------------------------------------------------------------------------------------------------------------
# What the phone may do with files: write '<receipt>.jalr.part', ask for its size, remove it, and rename it into
# '<receipt>.jalr'. The names stand for files of the inbox folder, no other path gets through.
class _Inbox(asyncssh.SFTPServer):
    def __init__(self, channel, server: ReceiptServer):
        super().__init__(channel)
        self._server = server

    @staticmethod
    def _refuse(*_args):
        raise asyncssh.SFTPPermissionDenied("JAL only takes receipts")

    # (name of the receipt, True if it is the name of the upload)
    def _name(self, path: bytes) -> tuple:
        match = _NAME.fullmatch(path)
        if match is None:
            self._refuse()
        return match.group(1).decode('ascii'), match.group(2) is not None

    def _upload(self, path: bytes) -> str:
        name, is_upload = self._name(path)
        if not is_upload:
            self._refuse()
        return self._server.incoming(name)

    def realpath(self, path: bytes, *_args) -> bytes:
        return posixpath.normpath(posixpath.join(b"/", path))

    def open(self, path: bytes, pflags: int, _attrs):
        if pflags & (asyncssh.FXF_READ | asyncssh.FXF_APPEND) or not pflags & asyncssh.FXF_WRITE:
            self._refuse()
        return open(self._upload(path), 'wb')

    def write(self, file_obj, offset: int, data: bytes) -> int:
        if offset + len(data) > MAX_FILE_SIZE:
            raise asyncssh.SFTPFailure("The file is too big for a receipt")
        return super().write(file_obj, offset, data)

    def stat(self, path: bytes):
        return os.stat(self._upload(path))

    lstat = stat

    # The phone removes an older copy before it renames the new one. That copy stays until it is replaced.
    def remove(self, path: bytes):
        name, is_upload = self._name(path)
        if not is_upload:
            raise asyncssh.SFTPNoSuchFile("No such file")
        os.remove(self._server.incoming(name))

    def rename(self, oldpath: bytes, newpath: bytes):
        (old, was_upload), (new, is_upload) = self._name(oldpath), self._name(newpath)
        if old != new or not was_upload or is_upload:
            self._refuse()
        self._server.accept(new)

    def posix_rename(self, oldpath: bytes, newpath: bytes):
        self.rename(oldpath, newpath)

    open56 = read = setstat = lsetstat = fsetstat = scandir = mkdir = rmdir = readlink = symlink = link = lock = _refuse
    unlock = statvfs = fstatvfs = _refuse
