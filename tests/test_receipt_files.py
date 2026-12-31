import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import zipfile
from decimal import Decimal

import pytest
from PySide6.QtCore import QBuffer, QMimeData, QPoint, Qt, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QImage
from PySide6.QtWidgets import QFileDialog, QMessageBox

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_ledger
from tests.test_at_qr import LIDL
from tests.test_receipt_inbox import make_jalr, reading_of
from tests.test_receipt_inbox_dialog import inbox, owner, second_reading, _dialog, _listed, _load, _read_inbox, \
    PHARMACY, PROVEN
from tests.test_receipt_pdf import make_pdf, lidl_receipt
from jal.db.settings import JalSettings
from jal.data_import.receipt_files import add_file
from jal.data_import.receipt_inbox import JalrFile, scan_inbox
from jal.data_import.receipt_ocr import ReceiptOcr
from jal.data_import.shop_receipt import RECEIPT_INBOX_SETTING

MODIFIED = 1786000000      # 6 Aug 2026


# An image of 40x20 pixels with a red left half
def _image(extension: str) -> bytes:
    image = QImage(40, 20, QImage.Format_RGB32)
    image.fill(Qt.white)
    for x in range(20):
        for y in range(20):
            image.setPixelColor(x, y, QColor(Qt.red))
    buffer = QBuffer()
    buffer.open(QBuffer.WriteOnly)
    image.save(buffer, extension)
    return bytes(buffer.data().data())


# The photo with a note that it is to be turned by 90 degrees clockwise (EXIF orientation 6)
def _lying_photo() -> bytes:
    note = b"Exif\0\0MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01\0\x06\0\0\0\0\0\0"
    data = _image("jpg")
    return data[:2] + b"\xff\xe1" + (len(note) + 2).to_bytes(2, 'big') + note + data[2:]


def _file(folder, name: str, data: bytes) -> str:
    path = os.path.join(folder, name)
    with open(path, 'wb') as file:
        file.write(data)
    os.utime(path, (MODIFIED, MODIFIED))
    return path


@pytest.mark.parametrize("name, extension", [("a.jpg", "jpg"), ("a.PNG", "png"), ("misnamed.pdf", "png")])
def test_image_joins_the_inbox_untouched(tmp_path, name, extension):
    data = _image(extension)
    source = _file(tmp_path, name, data)
    folder = tmp_path / "inbox"
    folder.mkdir()
    path = add_file(str(folder), source)
    receipt, = scan_inbox(str(folder))
    assert receipt.path == path and receipt.source == JalrFile.IMAGE and receipt.codes == []
    assert receipt.captured_at.timestamp() == MODIFIED and os.path.exists(source)
    assert receipt.images == [(1, f"scan-1.{extension}")] and receipt.page_images() == [(1, data)]
    assert receipt.codes_to_search and receipt.text_to_read and not receipt.has_text
    with zipfile.ZipFile(path) as container:
        assert b'"width": 40, "height": 20' in container.read("receipt.json")


def test_lying_photo_is_turned(tmp_path):
    add_file(str(tmp_path), _file(tmp_path, "a.jpg", _lying_photo()))
    (_page, data), = scan_inbox(str(tmp_path))[0].page_images()
    image = QImage.fromData(data)                             # knows nothing of the note
    assert (image.width(), image.height()) == (20, 40)
    assert image.pixelColor(10, 5).green() < 60 and image.pixelColor(10, 35).green() > 200     # red is on top


@pytest.mark.parametrize("data", [b"not a receipt", b'', b"\xff\xd8\xff\xe0 broken"])
def test_other_files_are_refused(tmp_path, data):
    source = _file(tmp_path, "a.jpg", data)
    with pytest.raises(ValueError, match="PDF, JPG or PNG"):
        add_file(str(tmp_path), source)
    assert os.listdir(tmp_path) == ["a.jpg"]


# ----------------------------------------------------------------------------------------------------------------------
# An image is read by the engine of the computer alone and proven the way a scan is
def test_image_of_the_computer_is_read_and_proven(owner, inbox, tmp_path, second_reading):
    dialog = _dialog(owner)
    dialog.addFiles([_file(tmp_path, "a.png", _image("png"))])
    assert dialog.ui.InboxList.rowCount() == 1 and dialog.ui.InboxList.item(0, dialog.SOURCE).text() == "Image"
    path = dialog._queue.entries[0].receipt.path
    assert _listed(dialog)[2] == "The text of the image is being read"
    dialog._codes_found(path, [(1, LIDL)])
    _read_inbox(dialog)
    assert _listed(dialog)[1:] == ("11.94", "Check the lines. The text of the image is being read")
    second_reading(dialog, path, PROVEN)
    _read_inbox(dialog)
    assert _listed(dialog)[2].startswith("Proven, to be set")
    _load(dialog)
    assert dialog.slip_lines['amount'].tolist() == [Decimal('-7.34'), Decimal('-4.60')]


# Without the packages the image is kept, and the list tells what is missing
@pytest.mark.parametrize("installed, text", [(False, "'rapidocr' and 'onnxruntime'"), (True, "turned off")])
def test_what_an_unread_image_lacks(owner, inbox, monkeypatch, installed, text):
    monkeypatch.setattr(ReceiptOcr, "is_installed", staticmethod(lambda: installed))     # the setting is off
    make_jalr(inbox, "20260814-184200-00000001.jalr", source="image")
    make_jalr(inbox, "20260814-184200-00000002.jalr", source="image", codes=[LIDL])
    make_jalr(inbox, "20260814-184200-00000003.jalr", source="image", codes=[PHARMACY], text=PROVEN)
    dialog = _dialog(owner)
    assert _listed(dialog, 0)[2].startswith("Unsupported: no QR code found") and text in _listed(dialog, 0)[2]
    assert _listed(dialog, 1)[2].startswith("Check the lines") and text in _listed(dialog, 1)[2]
    assert text not in _listed(dialog, 2)[2]
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: shown.append(args[3]))
    _load(dialog)
    assert text in shown[0]


# ----------------------------------------------------------------------------------------------------------------------
def _drop(dialog, paths) -> bool:
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(x) for x in paths])
    entered = QDragEnterEvent(QPoint(5, 5), Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier)
    entered.ignore()
    dialog.dragEnterEvent(entered)
    if entered.isAccepted():
        dialog.dropEvent(QDropEvent(QPoint(5, 5), Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier))
    return entered.isAccepted()


def test_files_are_dropped_onto_the_window(owner, inbox, tmp_path):
    dialog = _dialog(owner)
    files = [_file(tmp_path, "a.JPG", _image("jpg")), _file(tmp_path, "b.pdf", make_pdf(lidl_receipt(), form=True)),
             _file(tmp_path, "c.txt", b"text")]
    assert dialog.acceptDrops() and _drop(dialog, files)
    assert sorted(x.receipt.source for x in dialog._queue.entries) == [JalrFile.IMAGE, JalrFile.PDF]
    assert not _drop(dialog, files[2:])
    JalSettings().setValue(RECEIPT_INBOX_SETTING, str(inbox / "absent"))
    dialog.refreshInbox()
    assert not _drop(dialog, files)


def test_nothing_is_added_without_a_choice(owner, inbox, monkeypatch):
    dialog = _dialog(owner)
    filters = []
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *args: filters.append(args[3]) or ([], ''))
    dialog.selectFiles()
    assert filters == ["Receipts (*.pdf *.jpg *.jpeg *.png)"] and dialog.ui.InboxList.rowCount() == 0
