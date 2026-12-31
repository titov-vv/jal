import os
from datetime import datetime
from typing import Optional
from PySide6.QtCore import QBuffer, QByteArray
from PySide6.QtGui import QImageIOHandler, QImageReader
from jal.data_import.receipt_api.receipt_api import ReceiptAPI
from jal.data_import.receipt_inbox import wrap_image, wrap_pdf
from jal.data_import.receipt_pdf import pdf_codes

FILE_TYPES = ('.pdf', '.jpg', '.jpeg', '.png')
_IMAGES = {b"jpeg": "jpg", b"png": "png"}
_JPEG_QUALITY = 95


# Puts a PDF, JPG or PNG of this computer into the inbox folder as the container the phone would have made of it, and
# returns its path there. The file itself stays where it is. Raises OSError, and ValueError if it is of no such type.
def add_file(folder: str, path: str) -> str:
    with open(path, 'rb') as file:
        data = file.read()
    captured_at = datetime.fromtimestamp(os.path.getmtime(path)).astimezone()
    image = _upright(data)
    if image is not None:
        return wrap_image(folder, *image, captured_at)
    codes, pages = pdf_codes(data)
    if not pages:
        raise ValueError(ReceiptAPI.tr("File isn't a readable PDF, JPG or PNG"))
    return wrap_pdf(folder, data, codes, pages, captured_at)


# (content, extension, width, height) of an image as it is to be looked at, None if it isn't one. A camera leaves its
# photo lying and only notes how to turn it, which not everything that reads the image cares of.
def _upright(data: bytes) -> Optional[tuple]:
    content = QByteArray(data)     # QBuffer doesn't own it
    buffer = QBuffer(content)
    buffer.open(QBuffer.ReadOnly)
    reader = QImageReader(buffer)
    extension = _IMAGES.get(bytes(reader.format().data()))
    if extension is None:
        return None
    turned = reader.transformation() != QImageIOHandler.TransformationNone
    reader.setAutoTransform(True)
    image = reader.read()
    if image.isNull():
        return None
    if turned:
        upright = QBuffer()
        upright.open(QBuffer.WriteOnly)
        image.save(upright, extension, _JPEG_QUALITY if extension == "jpg" else -1)
        data = bytes(upright.data().data())
    return data, extension, image.width(), image.height()
