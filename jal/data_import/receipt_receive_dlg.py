import os
import socket
import threading
from PySide6.QtCore import Qt, QT_TRANSLATE_NOOP, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtNetwork import QAbstractSocket, QNetworkInterface
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout
from jal.optional_packages import OptionalPackage, OptionalPackages

RECEIVE_PORT = 48022        # any free port is taken if this one isn't
MAX_ADDRESSES = 4
CODE_SIZE = 320             # about, in pixels
_PURPOSE = QT_TRANSLATE_NOOP("Preferences", "Receipts that the phone app sends straight to JAL")
_PACKAGES = [OptionalPackage("asyncssh", _PURPOSE, "asyncssh"), OptionalPackage("segno", _PURPOSE, "segno")]
for _package in _PACKAGES:
    OptionalPackages.register(_package)


# The command that installs what receiving needs, '' if everything is there
def packages_to_install() -> str:
    return OptionalPackages.install_command(_PACKAGES)


# IPv4 addresses that this computer has in local networks, those of real network cards first
def local_addresses() -> list:
    found = []
    for interface in QNetworkInterface.allInterfaces():
        flags = interface.flags()
        if not flags & QNetworkInterface.IsRunning or flags & (QNetworkInterface.IsLoopBack
                                                               | QNetworkInterface.IsPointToPoint):
            continue
        is_card = interface.type() in (QNetworkInterface.Ethernet, QNetworkInterface.Wifi)
        for entry in interface.addressEntries():
            address = entry.ip()
            if address.protocol() == QAbstractSocket.IPv4Protocol and address.isPrivateUse():
                found.append((not is_card, address.toString()))
    return [x for _order, x in sorted(found, key=lambda x: x[0])][:MAX_ADDRESSES]


# What the phone reads from the code: version of the text, addresses, port, SHA-256 of the server's key, user name
def link_text(addresses: list, port: int, fingerprint: str, user: str) -> str:
    return f"receiptscan:1:{','.join(addresses)}:{port}:{fingerprint}:{user}"


# The text as a QR code, always black on white
def code_picture(text: str) -> QPixmap:
    import segno
    rows = list(segno.make(text, micro=False, error='m').matrix_iter(border=4))
    image = QImage(len(rows), len(rows), QImage.Format_RGB32)
    for y, row in enumerate(rows):
        for x, is_dark in enumerate(row):
            image.setPixelColor(x, y, QColor(Qt.black if is_dark else Qt.white))
    size = len(rows) * max(1, round(CODE_SIZE / len(rows)))
    return QPixmap.fromImage(image.scaled(size, size, Qt.KeepAspectRatio, Qt.FastTransformation))


# A socket that listens at RECEIVE_PORT or, if that is taken, at a free port
def _listening_socket() -> socket.socket:
    for port in (RECEIVE_PORT, 0):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name != 'nt':      # Windows would let two programs share the port
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(('', port))
            sock.listen()
            return sock
        except OSError:
            sock.close()
            if port == 0:
                raise


# ----------------------------------------------------------------------------------------------------------------------
# Shows the code that the phone app connects by, and receives its files for as long as the window is open
class ReceiveFromPhoneDialog(QDialog):
    received = Signal(str)      # path of the new file in the inbox
    _logged_in = Signal()       # come from the thread of the server
    _stored = Signal(str)

    # Raises ImportError if a package can't be used and OSError if there is no port to listen at
    def __init__(self, folder: str, parent=None):
        super().__init__(parent)
        self._server = None
        self._thread = None
        self._count = 0
        self.setWindowTitle(self.tr("Receive from phone"))
        self.code = QLabel(self)
        self.code.setAlignment(Qt.AlignCenter)
        self.status = QLabel(self)
        self.status.setAlignment(Qt.AlignCenter)
        self.hint = QLabel(self)
        self.hint.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.Close, self)
        buttons.rejected.connect(self.reject)
        text = QLabel(self.tr("Press \"Send to JAL\" in the phone app and point the camera at this code. JAL receives "
                              "receipts while this window is open."), self)
        text.setWordWrap(True)
        layout = QVBoxLayout(self)
        for widget in (text, self.code, self.status, self.hint, buttons):
            layout.addWidget(widget)
        addresses = local_addresses()
        if not addresses:
            self.status.setText(self.tr("This computer isn't connected to a local network"))
            return
        self._logged_in.connect(self._on_login)
        self._stored.connect(self._on_receipt)
        self._start(folder, addresses)

    def _start(self, folder: str, addresses: list):
        from jal.data_import.receipt_sftp import ReceiptServer      # its package is optional and slow to import
        sock = _listening_socket()
        port = sock.getsockname()[1]
        self._server = ReceiptServer(folder, sock, self._logged_in.emit, self._stored.emit)
        self.link = link_text(addresses, port, self._server.fingerprint, self._server.user)
        self.code.setPixmap(code_picture(self.link))
        self.status.setText(self.tr("Waiting for the phone"))
        self.hint.setText(self.tr("The phone has to be in the same network as this computer. If it can't connect, "
                                  "allow JAL (Python) in the firewall of this computer, port") + f" {port}.")
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()

    @Slot()
    def _on_login(self):
        if not self._count:
            self.status.setText(self.tr("The phone is connected"))

    @Slot(str)
    def _on_receipt(self, path: str):
        self._count += 1
        self.status.setText(self.tr("Receipts received:") + f" {self._count}")
        self.received.emit(path)

    # Every exit (Close, window X, Esc) ends here
    def done(self, result):
        self.stop()
        super().done(result)

    # An upload that isn't finished is dropped, and the phone keeps the receipt
    def stop(self):
        if self._thread is not None:
            self._server.stop()
            self._thread.join()
            self._thread = None
