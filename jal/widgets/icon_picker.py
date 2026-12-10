import logging
from PySide6.QtCore import Qt, QBuffer, QByteArray, QIODevice, QObject, QSize, Signal, Slot
from PySide6.QtGui import QImage, QImageReader, QPixmap
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFileDialog, QListWidgetItem, QMessageBox,
                               QToolButton)
from jal.constants import IconOwner, IconSource, Setup
from jal.db.account import JalAccount
from jal.db.icon import JalIcons
from jal.db.settings import FolderFor, JalSettings
from jal.db.symbol import JalSymbol
from jal.db.tag import JalTag
from jal.ui.ui_icon_picker_dlg import Ui_IconPickerDialog
from jal.widgets.helpers import refresh_grids, restore_dialog_layout, save_dialog_layout
from jal.widgets.icons import JalIcon


# A picture the user offers is a logo, and a logo is small. Anything above this is a photograph handed over by
# mistake - it would be scaled down to 64 px all the same, after the whole file was read into memory.
MAX_SOURCE_SIZE = 4 * 1024 * 1024


# ----------------------------------------------------------------------------------------------------------------------
# Raised by the import below when what the user picked can't become an icon. Carries the text to show them.
class IconImportError(Exception):
    pass


# ----------------------------------------------------------------------------------------------------------------------
# The one way an image gets into the database, whatever it came from: decode, scale down, re-encode as PNG.
# Every source (a file, the clipboard, a drop) funnels through it, so what is stored is always one format at one
# size no matter what the user had.
#
# Scaling is one-way on purpose: an image larger than the stored size is shrunk, a smaller one is kept as it is.
# Blowing a 16x16 favicon up to 64x64 stores four times the bytes of the same blur.
def image_to_icon(image: QImage) -> bytes:
    if image.isNull():
        raise IconImportError(QApplication.translate("IconPicker", "The image can't be read"))
    size = Setup.ICON_STORED_SIZE
    if image.width() > size or image.height() > size:
        image = image.scaled(QSize(size, size), Qt.KeepAspectRatio, Qt.SmoothTransformation)
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise IconImportError(QApplication.translate("IconPicker", "The image can't be stored as PNG"))
    return bytes(data)


# Reads what a QImageReader was opened on - a file or a buffer of bytes - and returns the icon to store.
# An animated GIF is read as its first frame, which is what read() gives without being asked for more.
def _read_icon(reader: QImageReader) -> bytes:
    if not reader.canRead():
        raise IconImportError(QApplication.translate("IconPicker", "This is not an image: ") + reader.errorString())
    image = reader.read()
    if image.isNull():
        raise IconImportError(QApplication.translate("IconPicker", "The image can't be read: ") + reader.errorString())
    return image_to_icon(image)


# The icon to store from a file of any format Qt can read here (23 of them, SVG and WebP among them)
def icon_from_file(path: str) -> bytes:
    reader = QImageReader(path)
    if reader.device() is not None and reader.device().size() > MAX_SOURCE_SIZE:
        raise IconImportError(QApplication.translate("IconPicker", "The file is too large for an icon, ")
                              + f"{reader.device().size() // 1024} KB")
    return _read_icon(reader)


# The icon to store from raw bytes - what the clipboard and a drop hand over when they carry a file rather than
# a decoded image
def icon_from_data(data: bytes) -> bytes:
    if len(data) > MAX_SOURCE_SIZE:
        raise IconImportError(QApplication.translate("IconPicker", "The image is too large for an icon, ")
                              + f"{len(data) // 1024} KB")
    buffer = QBuffer(QByteArray(bytes(data)))
    buffer.open(QIODevice.ReadOnly)
    return _read_icon(QImageReader(buffer))


# Name of the element an icon belongs to, for the gallery that offers icons of other elements to copy
def element_name(entity: int, item_id: int) -> str:
    if entity == IconOwner.Account:
        return JalAccount(item_id).name()
    if entity == IconOwner.Symbol:
        return JalSymbol(item_id).symbol()
    if entity == IconOwner.Tag:
        return JalTag(item_id).name()
    return ''


# ----------------------------------------------------------------------------------------------------------------------
# The actions that give one element its icon, and the one place that writes what the user picked. It is built for one
# element and thrown away with the dialog it serves, so nothing here has to follow a selection changing underneath it.
#
# Every write goes through JalIcons with IconSource.User, which is what makes it survive the next download.
class IconPicker(QObject):
    changed = Signal()

    def __init__(self, entity: int, item_id: int, parent=None):
        super().__init__(parent=parent)
        self._entity = entity
        self._item_id = item_id

    # True where a source can be asked for this element - only a listing has one
    def downloadable(self) -> bool:
        return self._entity == IconOwner.Symbol

    # The icons already in the database that this element may copy, as (item_id, image) - icons of the same kind
    # only: an account is given the logo of another account, and offering it 200 asset logos would bury the two it
    # might actually want.
    def gallery(self) -> list:
        # the icon this element already has is not something to copy onto it
        return [x for x in JalIcons.distinct_images(self._entity) if x[0] != self._item_id]

    # Stores what was picked and lets everything that shows an icon know it has to paint again
    def store(self, image: bytes) -> None:
        if JalIcons.store(self._entity, self._item_id, image, IconSource.User):
            refresh_grids()
            self.changed.emit()

    @Slot()
    def from_file(self) -> None:
        formats = ' '.join(f"*.{bytes(x).decode()}" for x in QImageReader.supportedImageFormats())
        path, _filter = QFileDialog.getOpenFileName(None, self.tr("Choose an image"),
                                                    JalSettings().getRecentFolder(FolderFor.Icon, '.'),
                                                    self.tr("Images") + f" ({formats})")
        if not path:
            return
        JalSettings().setRecentFolder(FolderFor.Icon, path)
        self.import_from(lambda: icon_from_file(path))

    @Slot()
    def from_clipboard(self) -> None:
        image = QApplication.clipboard().image()
        self.import_from(lambda: image_to_icon(image))

    # Puts the element back into the 'never asked' state, so the downloader may try again for a listing and an
    # account or a tag simply loses its picture
    @Slot()
    def remove(self) -> None:
        JalIcons.forget(self._entity, self._item_id)
        refresh_grids()
        self.changed.emit()

    # A deliberate absence, stored as the user's own answer - no download ever writes over it
    @Slot()
    def set_no_icon(self) -> None:
        self.store(b'')

    # Asks the source about this listing once more. It has to be forgotten first, because a listing that was
    # already asked about is not asked again (see QuoteDownloader.download_icons).
    @Slot()
    def download(self) -> None:
        from jal.net.downloader import QuoteDownloader   # deferred: the net layer pulls in a lot for one action
        JalIcons.forget(self._entity, self._item_id)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            QuoteDownloader().download_icons([JalSymbol(self._item_id)])
        finally:
            QApplication.restoreOverrideCursor()
        refresh_grids()
        self.changed.emit()

    # Runs one of the imports above and shows what went wrong instead of leaving it in the log
    def import_from(self, source) -> None:
        try:
            self.store(source())
        except IconImportError as error:
            logging.warning(str(error))
            QMessageBox().warning(None, self.tr("Can't use this image"), str(error), QMessageBox.Ok)


# ----------------------------------------------------------------------------------------------------------------------
# The window that gives one element its icon: a grid of the icons already in JAL, applied by OK, and buttons for the
# other sources, each of which acts at once and closes the window.
class IconPickerDialog(QDialog):
    def __init__(self, entity: int, item_id: int, parent=None):
        super().__init__(parent=parent)
        self.ui = Ui_IconPickerDialog()
        self.ui.setupUi(self)
        self.picker = IconPicker(entity, item_id, parent=self)
        self._fill_gallery(entity)
        self.ui.FromFileBtn.clicked.connect(lambda: self._act(self.picker.from_file))
        self.ui.FromClipboardBtn.clicked.connect(lambda: self._act(self.picker.from_clipboard))
        self.ui.DownloadBtn.clicked.connect(lambda: self._act(self.picker.download))
        self.ui.NoIconBtn.clicked.connect(lambda: self._act(self.picker.set_no_icon))
        self.ui.RemoveBtn.clicked.connect(lambda: self._act(self.picker.remove))
        self.ui.DialogButtonBox.accepted.connect(self.onAccepted)
        self.ui.IconsList.itemDoubleClicked.connect(self.onAccepted)
        self.ui.IconsList.itemSelectionChanged.connect(self.onSelectionChanged)
        # A clipboard that isn't there at all is not an error: an offscreen platform has none
        content = QApplication.clipboard().mimeData()
        self.ui.FromClipboardBtn.setEnabled(content is not None and content.hasImage())
        # Kept for an element nothing downloads rather than hidden, so that the window has one shape wherever it opens
        self.ui.DownloadBtn.setEnabled(self.picker.downloadable())
        # For a listing 'No icon' is remembered and the downloader honours it; elsewhere it would look like 'Remove'
        self.ui.NoIconBtn.setVisible(self.picker.downloadable())
        self.ui.RemoveBtn.setEnabled(JalIcons.stored(entity, item_id))
        self.onSelectionChanged()
        restore_dialog_layout(self, "IconPickerDialog")

    # Opens the window for one element and lets it go once it is closed
    @staticmethod
    def pick(entity: int, item_id: int, parent=None) -> None:
        dialog = IconPickerDialog(entity, item_id, parent)
        dialog.exec()
        dialog.deleteLater()

    # One entry per distinct image, named after an element that carries it
    def _fill_gallery(self, entity: int) -> None:
        size = 2 * JalIcons.grid_size()
        self.ui.IconsList.setIconSize(QSize(size, size))
        cell = QSize(size, size) * 1.25
        for item_id, image in self.picker.gallery():
            item = QListWidgetItem(JalIcons.icon(entity, item_id, size), '')
            item.setToolTip(element_name(entity, item_id))
            item.setData(Qt.UserRole, image)
            item.setSizeHint(cell)
            self.ui.IconsList.addItem(item)

    def _act(self, action) -> None:
        action()
        self.accept()

    @Slot()
    def onSelectionChanged(self) -> None:
        ok = self.ui.DialogButtonBox.button(QDialogButtonBox.Ok)
        ok.setEnabled(bool(self.ui.IconsList.selectedItems()))

    @Slot()
    def onAccepted(self) -> None:
        selected = self.ui.IconsList.selectedItems()
        if not selected:
            return
        self.picker.store(selected[0].data(Qt.UserRole))
        self.accept()

    def done(self, result) -> None:
        save_dialog_layout(self, "IconPickerDialog")
        super().done(result)


# ----------------------------------------------------------------------------------------------------------------------
# The picker as a field of a dialog: a button showing the icon of the element it is bound to, opening the window above
# when it is pressed. It also takes an image dropped onto it, which is how a logo dragged out of a browser arrives.
class IconButton(QToolButton):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self._entity = 0
        self._item_id = 0
        # Framed rather than flat: it sits beside the Add/Remove buttons of a grid in one dialog and beside a line
        # edit in another, and a button nobody can see until they hover it is not a way to be found.
        self.setAcceptDrops(True)
        self.setToolTip(self.tr("Set the icon of this element"))
        self.clicked.connect(self.onClicked)

    # The element this button decorates. Given after construction, because a dialog builds its widgets before it
    # knows which row it was opened on.
    def setElement(self, entity: int, item_id: int) -> None:
        self._entity = entity
        self._item_id = item_id
        self.updateIcon()

    def updateIcon(self) -> None:
        size = JalIcons.grid_size()
        self.setIconSize(QSize(size, size))
        icon = JalIcons.icon(self._entity, self._item_id, size)
        # An element with no icon of its own gets the same glyph every "opens a chooser" button in the application
        # wears, so that the button says what it does instead of looking like an empty square. A mark of its own is
        # glyph work and belongs with the rest of it (S5).
        self.setIcon(icon if not icon.isNull() else JalIcon[JalIcon.DETAILS])
        self.setEnabled(bool(self._item_id))

    @Slot()
    def onClicked(self) -> None:
        if not self._item_id:
            return
        dialog = IconPickerDialog(self._entity, self._item_id, parent=self)
        dialog.picker.changed.connect(self.onChanged)
        dialog.exec()
        dialog.deleteLater()

    @Slot()
    def onChanged(self) -> None:
        self.updateIcon()
        self.changed.emit()

    def dragEnterEvent(self, event) -> None:
        if self._item_id and (event.mimeData().hasImage() or event.mimeData().hasUrls()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        picker = IconPicker(self._entity, self._item_id, parent=self)
        picker.changed.connect(self.onChanged)
        if event.mimeData().hasImage():
            dropped = event.mimeData().imageData()   # a QImage as a rule, but a bare variant on some platforms
            image = dropped if isinstance(dropped, QImage) else QImage(dropped)
            picker.import_from(lambda: image_to_icon(image))
        elif event.mimeData().hasUrls():
            path = event.mimeData().urls()[0].toLocalFile()
            if path:
                picker.import_from(lambda: icon_from_file(path))
        event.acceptProposedAction()
