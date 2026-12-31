import numpy as np
from PySide6.QtCore import Qt, QT_TRANSLATE_NOOP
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
# The last page comes first, as a receipt ends with its code, and the search ends at a page that has one.
def image_codes(pages: list) -> list:
    for page, data in reversed(pages):
        image = QImage.fromData(data).convertToFormat(QImage.Format_Grayscale8)
        if image.isNull():
            continue
        for scale in SCAN_SCALES:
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
