import threading
import numpy as np
from PySide6.QtCore import QObject, Qt, QThreadPool, QT_TRANSLATE_NOOP, Signal
from PySide6.QtGui import QImage
from jal.optional_packages import OptionalPackage, OptionalPackages
try:
    from pyzbar import pyzbar
except (ImportError, OSError):   # the package may be there without the zbar library it needs
    pyzbar = None  # no QR code can be read without dependency

OptionalPackages.register(OptionalPackage(
    "pyzbar", QT_TRANSLATE_NOOP("Preferences", "QR codes of PDF receipts, and codes that the phone has missed"),
    "pyzbar.pyzbar", library="zbar"))

SCAN_SCALES = (0.5, 0.35, 1.0)     # sizes a page image is searched at: a smaller one closes up streaked print
NEIGHBOURHOOD = 20                 # pixels around a point that tell whether it is ink or paper
INK = 8                            # how much darker than its neighbourhood ink is, of 255


# Texts of the QR codes in a picture of 8-bit grey pixels, whose rows may be longer than the picture is wide
def decode_qr(pixels: bytes, row_length: int, height: int) -> list:
    if pyzbar is None:
        return []
    return [x.data.decode('utf-8', errors='replace')
            for x in pyzbar.decode((pixels, row_length, height), symbols=[pyzbar.ZBarSymbol.QRCODE])]


# (page, text) of the QR codes in page images given as (page, bytes): a second look at what the phone read no code in.
# The last page comes first, as a receipt ends with its code, and the search ends at a page that has one or once
# 'is_stopped' returns True.
def image_codes(pages: list, is_stopped=lambda: False) -> list:
    for page, data in reversed(pages):
        image = QImage.fromData(data).convertToFormat(QImage.Format_Grayscale8)
        if image.isNull():
            continue
        for scale in SCAN_SCALES:
            if is_stopped():
                return []
            scaled = image.scaled(image.size() * scale, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            grey = np.frombuffer(bytes(scaled.constBits()), np.uint8).reshape(scaled.height(), scaled.bytesPerLine())
            for picture in (grey, _ink(grey)):
                found = decode_qr(picture.tobytes(), picture.shape[1], picture.shape[0])
                if found:
                    return [(page, x) for x in dict.fromkeys(found)]
    return []


# Black where a point is darker than the mean of its neighbourhood, white elsewhere: evens out shadows and faded print
def _ink(grey: np.ndarray) -> np.ndarray:
    sums = np.pad(grey.astype(np.int64).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    (top, bottom), (left, right) = [(np.clip(np.arange(n) - NEIGHBOURHOOD, 0, n),
                                     np.clip(np.arange(n) + NEIGHBOURHOOD + 1, 0, n)) for n in grey.shape]
    around = sums[bottom][:, right] - sums[top][:, right] - sums[bottom][:, left] + sums[top][:, left]
    count = (bottom - top)[:, None] * (right - left)[None, :]
    return np.where((grey.astype(np.int64) + INK) * count < around, 0, 255).astype(np.uint8)


# ----------------------------------------------------------------------------------------------------------------------
# Searches the page images of receipts for codes that the phone has missed, one receipt after another in a thread
class CodeSearch(QObject):
    done = Signal(str, list)      # path of the receipt, what image_codes() has found

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._paths = set()
        self._stopped = threading.Event()

    @staticmethod
    def enabled() -> bool:
        return pyzbar is not None

    # 'receipt' is a JalrFile; a receipt is searched once
    def add(self, receipt):
        if receipt.path not in self._paths:
            self._paths.add(receipt.path)
            self._pool.start(lambda: self._search(receipt))

    def _search(self, receipt):
        if self._stopped.is_set():
            return
        codes = image_codes(receipt.page_images(), self._stopped.is_set)
        if not self._stopped.is_set():
            self.done.emit(receipt.path, codes)

    def stop(self):
        self._stopped.set()
        self._pool.clear()
        self._pool.waitForDone()
