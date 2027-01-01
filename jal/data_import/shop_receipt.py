import os
import base64
import logging
import pandas as pd
from decimal import Decimal, InvalidOperation
from typing import Optional
from PySide6.QtCore import Qt, Slot, QAbstractTableModel, QCoreApplication, QEvent, QModelIndex, QRect, \
    QT_TRANSLATE_NOOP
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QFileDialog, \
    QHeaderView, QInputDialog, QLineEdit, QMessageBox, QStyle, QTableWidgetItem
from jal.constants import PredefinedCategory, Setup
from jal.widgets.reference_selector import ReferenceSelectorWidget
from jal.widgets.delegates import draw_item_panel, KbSafeItemDelegate, set_grids_metrics
from jal.db.display_format import ts2dt
from jal.widgets.helpers import set_date_formats, columns_stored, restore_columns, save_columns
from jal.widgets.theme import Theme, Meaning
from jal.db.helpers import localize_decimal
from jal.db.operations import IncomeSpending
from jal.db.peer import JalPeer
from jal.db.receipt_memory import JalLedgerHistory, JalReceiptMemory, recall_item
from jal.db.clock import local_zone
from jal.db.category import JalCategory
from jal.db.tag import JalTag
from jal.db.settings import JalSettings
from jal.db.settings_registry import SettingsRegistry, SettingDescriptor, SettingType
from jal.models.common_models import AccountListModel, PeerTreeModel, CategoryTreeModel, TagTreeModel
from jal.widgets.reference_dialogs import PeerListDialog, CategoryListDialog, TagsListDialog
from jal.widgets.account_dialog import AccountListDialog
from jal.ui.ui_receipt_import_dlg import Ui_ImportShopReceiptDlg
from jal.data_import.receipt_api.offline_receipt import line_of_row
from jal.data_import.receipt_api.ru_fns import ReceiptRuFNS
from jal.data_import.receipt import LineTrust, Verdict
from jal.data_import.receipt_ocr import ReceiptOcr
from jal.data_import.receipt_reader import read_receipt, receipt_card
from jal.data_import.receipt_files import FILE_TYPES, add_file
from jal.data_import.receipt_queue import InboxEntry, ReceiptQueue, account_by_card, is_imported, similar_operation, \
    store_receipt
from jal.data_import.receipt_ready_dlg import ReadyReceiptsDialog
from jal.data_import.receipt_receive_dlg import ReceiveFromPhoneDialog, packages_to_install
from jal.data_import import receipt_codes
from jal.data_import.receipt_inbox import JalrFile, ReceiptCode, Route, move_done


RECEIPT_INBOX_SETTING = "ReceiptInboxFolder"
TILL_ROUNDING = Decimal('0.05')      # the most that a till rounds a total by

SettingsRegistry.register(SettingDescriptor(
    key=RECEIPT_INBOX_SETTING,
    page=QT_TRANSLATE_NOOP("Preferences", "Import"),
    label=QT_TRANSLATE_NOOP("Preferences", "Phone receipt inbox folder"),
    type=SettingType.Folder,
    tooltip=QT_TRANSLATE_NOOP("Preferences",
                              "The folder the phone app's receipt files arrive in. An imported file is moved into "
                              "its 'done' subfolder.")))
#-----------------------------------------------------------------------------------------------------------------------
# Custom model to display and edit slip lines
class PandasLinesModel(QAbstractTableModel):
    COLUMNS = ['name', 'category', 'tag', 'amount']     # of the view; the data has HIDDEN_COLUMNS after them
    # LineTrust, the rows of the scan the line was read from, the name the line was loaded with and how the line
    # was recalled: from the shop's earlier receipts (JalReceiptMemory.EXACT or GUESS) or from the ledger (LEDGER)
    HIDDEN_COLUMNS = ['trust', 'source', 'printed', 'memory']
    NAME, CATEGORY, TAG, AMOUNT, TRUST, SOURCE, PRINTED, MEMORY = range(8)
    BY_LEDGER = (JalLedgerHistory.SAME_NOTE, JalLedgerHistory.GUESS)     # memory of a line that no receipt told of

    # 'expected_total' is what the lines should add up to, None if nothing tells it
    def __init__(self, data, parent=None, expected_total=None):
        super().__init__(parent)
        self._data = data
        self._expected_total = expected_total
        self.edited = False           # True once the user has changed a line, added or deleted one

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemIsEnabled
        return super().flags(index) | Qt.ItemIsEditable

    def rowCount(self, parent=None):
        return self._data.shape[0]

    def columnCount(self, parent=None):
        return len(self.COLUMNS)

    def data(self, index, role=Qt.DisplayRole):
        if index.isValid():
            if role == Qt.DisplayRole or role == Qt.EditRole:
                return self._data.iloc[index.row(), index.column()]
            if role == Qt.ToolTipRole:
                texts = [self._trust_text(self.trust(index.row())), self._memory_text(index.row())]
                return "\n".join(x for x in texts if x) or None
        return None

    def setData(self, index, value, role=Qt.EditRole):
        if index.isValid():
            if role == Qt.EditRole:
                self.edited = True
                self._data.iloc[index.row(), index.column()] = value
                if index.column() == self.AMOUNT:     # an amount the user has set is nobody's reading any more
                    self._data.iloc[index.row(), self.TRUST] = ''
                else:                                 # nor is a line the user has changed a recalled one
                    self._data.iloc[index.row(), self.MEMORY] = ''
                self.dataChanged.emit(self.index(index.row(), 0), self.index(index.row(), self.AMOUNT))
                return True
        return False

    # LineTrust of the line, '' for a line without a mark
    def trust(self, row: int) -> str:
        return self._data.iloc[row, self.TRUST]

    # How the line was recalled, as recall_item() tells it, or '' for a line that wasn't
    def memory(self, row: int) -> str:
        return self._data.iat[row, self.MEMORY]

    def _memory_text(self, row: int):
        texts = {
            JalReceiptMemory.EXACT: self.tr("Remembered from the shop's earlier receipts, printed as"),
            JalReceiptMemory.GUESS: self.tr("A guess by a similar item of the shop's earlier receipts, check it; "
                                            "printed as"),
            JalLedgerHistory.SAME_NOTE: self.tr("The ledger has the same note in this category, printed as"),
            JalLedgerHistory.GUESS: self.tr("The category is a guess by similar notes of the ledger, check it; "
                                            "printed as")
        }
        text = texts.get(self.memory(row))
        return f"{text} '{self._data.iat[row, self.PRINTED]}'" if text else None

    # Gives the lines without a category what the shop's earlier receipts made of the same printed items ('memory',
    # None without a shop), or else the category that similar notes of the whole ledger have
    def recall(self, memory: Optional[JalReceiptMemory], history: JalLedgerHistory):
        for row in range(self.rowCount()):
            guessed = self.memory(row) in self.BY_LEDGER
            printed = self._data.iat[row, self.PRINTED]
            if (self._data.iat[row, self.CATEGORY] and not guessed) or not printed:
                continue
            item, how = recall_item(printed, memory, history)
            if item is None:
                continue
            if item['name']:
                self._data.iat[row, self.NAME] = item['name']
            self._data.iat[row, self.CATEGORY] = int(item['category_id'])
            self._data.iat[row, self.TAG] = int(item['tag_id']) if item['tag_id'] else None
            self._data.iat[row, self.MEMORY] = how
            self.dataChanged.emit(self.index(row, 0), self.index(row, self.AMOUNT))

    # Rows of the scan the line was read from, () for a line that has none
    def source(self, row: int) -> tuple:
        return self._data.iat[row, self.SOURCE]

    # What a line whose amount wasn't read must be for the lines to add up; None for any other line or without a
    # total to add up to
    def offered_amount(self, row: int):
        if self.trust(row) != LineTrust.MISSING or self._expected_total is None:
            return None
        return self._expected_total - sum(self._data['amount'], Decimal('0')) + self._data.iat[row, self.AMOUNT]

    def _trust_text(self, trust: str):
        texts = {
            LineTrust.PROVEN: self.tr("Proven: the lines add up to the receipt's total"),
            LineTrust.READ: self.tr("Read well, but the lines don't add up to the receipt's total"),
            LineTrust.UNRELIABLE: self.tr("Check it: the readings of the scan disagree here, or it was read poorly"),
            LineTrust.MISSING: self.tr("The amount wasn't read: set it, or delete the line")
        }
        return texts.get(trust)

    # Appends a line, an empty one by default, and returns its row
    def add_line(self, name: str = '', amount: Decimal = Decimal('0'), trust: str = '', source: tuple = ()) -> int:
        self.edited = True
        row = self.rowCount()
        self.beginInsertRows(QModelIndex(), row, row)
        self._data.loc[row] = pd.Series([name, 0, None, amount, trust, tuple(source), name, ''],
                                        index=self._data.columns, dtype=object)
        self.endInsertRows()
        return row

    # Gives the value to the lines that have none in the column (CATEGORY or TAG) yet
    def fill_empty(self, column: int, value: int):
        self.edited = True
        for row in range(self.rowCount()):
            if not self._data.iat[row, column]:
                self._data.iat[row, column] = value
                self.dataChanged.emit(self.index(row, column), self.index(row, column))

    def removeRows(self, row, count, parent=QModelIndex()):
        if row < 0 or count < 1 or row + count > self.rowCount():
            return False
        self.edited = True
        self.beginRemoveRows(parent, row, row + count - 1)
        self._data.drop(index=self._data.index[row:row + count], inplace=True)
        self._data.reset_index(drop=True, inplace=True)
        self.endRemoveRows()
        return True

    def headerData(self, col, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            if col == 0:
                return self.tr("Product name")
            if col == 1:
                return self.tr("Category")
            if col == 2:
                return self.tr("Tag")
            if col == 3:
                return self.tr("Amount")
        return None


class SlipLinesDelegate(KbSafeItemDelegate):
    TRUST_MEANING = {LineTrust.PROVEN: Meaning.POSITIVE, LineTrust.UNRELIABLE: Meaning.WARNING,
                     LineTrust.MISSING: Meaning.NEGATIVE}
    MEMORY_MEANING = {JalReceiptMemory.EXACT: Meaning.INFO, JalReceiptMemory.GUESS: Meaning.WARNING,
                      JalLedgerHistory.SAME_NOTE: Meaning.INFO, JalLedgerHistory.GUESS: Meaning.WARNING}
    MARK_WIDTH = 4

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self._category_selector = None  # Need to prevent object deletion in a middle
        self._tag_selector = None

    def paint(self, painter, option, index):
        draw_item_panel(painter, option)
        selected = bool(option.state & QStyle.State_Selected)
        painter.save()
        pen = painter.pen()
        if selected:
            pen.setColor(option.palette.highlightedText().color())
            painter.setPen(pen)
        model = index.model()
        if index.column() == 0:
            rect = option.rect
            meaning = self.TRUST_MEANING.get(model.trust(index.row()))
            if meaning is not None:     # a bar in the colour of the line's trust, explained by the tooltip
                painter.fillRect(QRect(rect.left(), rect.top() + 2, self.MARK_WIDTH, rect.height() - 4),
                                 Theme.text(meaning))
            text = model.data(index, Qt.DisplayRole)
            painter.drawText(rect.adjusted(2 * self.MARK_WIDTH, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, text)
        if index.column() == 1:
            text = JalCategory(int(model.data(index, Qt.DisplayRole))).name()
            meaning = self.MEMORY_MEANING.get(model.memory(index.row()))
            if meaning is not None and not selected:     # a recalled category is told by its colour
                painter.setPen(Theme.text(meaning))
            painter.drawText(option.rect, Qt.AlignLeft | Qt.AlignVCenter, text)
        elif index.column() == 2:
            tag_id = model.data(index, Qt.DisplayRole)
            text = JalTag(int(tag_id)).name() if tag_id else ''
            painter.drawText(option.rect, Qt.AlignLeft | Qt.AlignVCenter, text)
        elif index.column() == 3:
            amount = model.data(index, Qt.DisplayRole)
            if amount == 2 and not selected:
                pen.setColor(Theme.text(Meaning.MUTED))
                painter.setPen(pen)
            text = "?" if model.trust(index.row()) == LineTrust.MISSING else f"{amount:,.2f}"
            painter.drawText(option.rect, Qt.AlignRight | Qt.AlignVCenter, text)
        painter.setPen(pen)
        painter.restore()

    def createEditor(self, aParent, option, index):
        if index.column() == 1:
            self._category_selector = ReferenceSelectorWidget(aParent, validate=False)
            self._category_selector.setup_selector(CategoryTreeModel, CategoryListDialog, aParent)
            return self._category_selector
        if index.column() == 2:
            self._tag_selector = ReferenceSelectorWidget(aParent, validate=False)
            self._tag_selector.setup_selector(TagTreeModel, TagsListDialog, aParent)
            return self._tag_selector
        return QLineEdit(aParent)

    def setEditorData(self, editor, index):
        if index.column() == PandasLinesModel.AMOUNT and index.model().offered_amount(index.row()) is not None:
            editor.setText(str(index.model().offered_amount(index.row())))     # taken with Enter, dropped with Esc
        elif index.column() in (PandasLinesModel.NAME, PandasLinesModel.AMOUNT):
            editor.setText(str(index.model().data(index, Qt.EditRole)))
        else:
            super().setEditorData(editor, index)

    def setModelData(self, editor, model, index):
        if index.column() == 0:
            model.setData(index, editor.text().strip())
        if index.column() == 1:
            model.setData(index, editor.selected_id)
        if index.column() == 2:
            model.setData(index, editor.selected_id)
        if index.column() == 3:     # text that isn't an amount leaves the line as it was
            try:
                amount = Decimal(editor.text().replace(' ', '').replace(',', '.'))
            except InvalidOperation:
                return
            if amount.is_finite():
                model.setData(index, amount)

#-----------------------------------------------------------------------------------------------------------------------
class ImportReceiptDialog(QDialog):
    GEOMETRY_KEY = "DlgGeometry_ImportReceipt"
    SCAN_WIDTH_KEY = "DlgScanWidth_ImportReceipt"
    SHOP, DATE, TOTAL, LINES, STATE, SOURCE, CAPTURED = range(7)      # columns of InboxList
    MAX_WIDTH = {SHOP: 180, STATE: 450}     # a long text doesn't push the columns after it out of the window
    STATE_MEANING = {InboxEntry.READY: Meaning.POSITIVE, InboxEntry.PROVEN: Meaning.POSITIVE,
                     InboxEntry.PRINTED: Meaning.POSITIVE, InboxEntry.CHECK: Meaning.WARNING,
                     InboxEntry.NO_CODE: Meaning.WARNING, InboxEntry.SLIP: Meaning.INFO,
                     InboxEntry.CASH: Meaning.MUTED, InboxEntry.FAILED: Meaning.NEGATIVE,
                     InboxEntry.WAITING: Meaning.MUTED, InboxEntry.IMPORTED: Meaning.MUTED,
                     InboxEntry.REPEAT: Meaning.MUTED, InboxEntry.UNSUPPORTED: Meaning.MUTED}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ui = Ui_ImportShopReceiptDlg()
        self.ui.setupUi(self)
        set_grids_metrics(self)
        set_date_formats(self)
        self.ui.SlipDateTime.setTimeZone(local_zone())   # what a receipt states is a reading of the buyer's own clock
        self.ui.AccountEdit.setup_selector(AccountListModel, AccountListDialog, self)
        self.ui.PeerEdit.setup_selector(PeerTreeModel, PeerListDialog, self)
        self.model = None
        self.delegate = []
        self.slip_lines = None
        self.receipt_api = None
        self._category_dialog = None  # built on the first click of AssignCategoryBtn
        self._tags_dialog = None      # built on the first click of AssignTagBtn
        self._queue = ReceiptQueue(self)     # an entry per row of InboxList
        self._queue.changed.connect(self._show_inbox)
        self._code_search = receipt_codes.CodeSearch(self)
        self._code_search.done.connect(self._codes_found)
        self._inbox_file = ''         # path of the inbox file the loaded receipt came from
        self._scan = None             # JalrFile of the loaded receipt if it has page images
        self._paper = None            # PaperRead of the scan its lines were read from
        self._scan_sign = Decimal('-1')     # of a line added from the scan: spent, or money back for a credit note
        self._scan_width = JalSettings().getInt(self.SCAN_WIDTH_KEY, self.ui.ScanView.sizeHint().width())
        self._scan_borrowed = 0       # of the scan pane's width, what was taken from the form as the screen had no room
        self._better_reading = False  # another reading of the scan gives better lines than those the user works on
        self._unreadable = set()      # paths of the receipts whose second reading has failed
        self._receiver = None         # ReceiveFromPhoneDialog while it is open
        self._ocr = ReceiptOcr(self)
        self._ocr.read.connect(self._second_reading)
        self._ocr.failed.connect(self._no_second_reading)

        # 'Clear' and 'Add' join the button box rather than sit next to it: neither ends the dialog - one throws the
        # loaded receipt away, the other writes an operation and leaves the window open for the next receipt - so
        # they are declared with the roles that say so and the style decides where they go relative to Close.
        self.add_operation_button = self.ui.DialogButtonBox.addButton(self.tr("Add"), QDialogButtonBox.ActionRole)
        self.clear_button = self.ui.DialogButtonBox.addButton(self.tr("Clear"), QDialogButtonBox.ResetRole)

        self.add_operation_button.clicked.connect(self.addOperation)
        self.clear_button.clicked.connect(self.clearSlipData)
        self.ui.DialogButtonBox.rejected.connect(self.close)
        self.ui.InboxLoadBtn.clicked.connect(self.loadInboxReceipt)
        self.ui.InboxRefreshBtn.clicked.connect(self.refreshInbox)
        self.ui.InboxSkipBtn.clicked.connect(self.skipInboxReceipt)
        self.ui.InboxAddFilesBtn.clicked.connect(self.selectFiles)
        self.ui.InboxReceiveBtn.clicked.connect(self.receiveFromPhone)
        self.setAcceptDrops(True)
        self.ui.InboxAddReadyBtn.clicked.connect(self.addReadyReceipts)
        self.ui.InboxList.itemDoubleClicked.connect(self.loadInboxReceipt)
        self.ui.AddLineBtn.clicked.connect(self.addLine)
        self.ui.DeleteLineBtn.clicked.connect(self.deleteLine)
        self.ui.AssignCategoryBtn.clicked.connect(self.assignCategory)
        self.ui.AssignTagBtn.clicked.connect(self.assignTag)
        self.ui.ScanView.row_activated.connect(self.addScanRow)
        self.ui.DifferenceLbl.linkActivated.connect(self.addRounding)
        self.ui.PeerEdit.changed.connect(self._recall_lines)
        self.ui.NoteEdit.textEdited.connect(self._own_note)
        self.ui.ScanView.hide()
        # Shop and State fit their texts until the user sets a width of them
        self._fits_inbox = not columns_stored(self.ui.InboxList, Setup.COLUMNS_STATE_PREFIX)
        if not self._fits_inbox:
            restore_columns(self.ui.InboxList, Setup.COLUMNS_STATE_PREFIX)
        self.ui.InboxList.horizontalHeader().sectionResized.connect(self._inbox_column_resized)
        for column in (self.DATE, self.TOTAL, self.LINES, self.SOURCE, self.CAPTURED):
            self.ui.InboxList.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeToContents)

        self.refreshInbox()
        self._show_verdict()
        stored = JalSettings().getStr(self.GEOMETRY_KEY)
        if stored:
            self.restoreGeometry(base64.decodebytes(stored.encode('utf-8')))

    # Every exit (Close, window X, Esc) ends here; closeEvent() alone misses Esc
    def done(self, result):
        if self._receiver is not None:
            self._receiver.close()
        self._queue.stop()
        self._code_search.stop()
        self._ocr.stop()
        self._set_scan_pane(False)      # the stored geometry is that of the form alone
        JalSettings().setValue(self.GEOMETRY_KEY, base64.encodebytes(self.saveGeometry().data()).decode('utf-8'))
        JalSettings().setValue(self.SCAN_WIDTH_KEY, self._scan_width)
        self._save_columns()
        super().done(result)

    # Widths that the list has chosen itself aren't stored, or the next window would take them for the user's
    def _save_columns(self):
        save_columns(self, Setup.COLUMNS_STATE_PREFIX, skip=[self.ui.InboxList] if self._fits_inbox else [])

    # -----------------------------------------------------------------------------------------------
    # Lists the receipt files that the phone app has delivered into the inbox folder
    @Slot()
    def refreshInbox(self):
        folder = JalSettings().getStr(RECEIPT_INBOX_SETTING)
        self._queue.refresh(folder)
        self.ui.InboxFolderLbl.setToolTip(folder)    # the label doesn't widen the window, so a long path is cut
        if folder:
            self.ui.InboxFolderLbl.setText(folder)
        else:
            self.ui.InboxFolderLbl.setText(self.tr("Set the phone receipt inbox folder in Preferences"))
        self.ui.InboxLoadBtn.setEnabled(bool(self._queue.entries))
        self.ui.InboxSkipBtn.setEnabled(bool(self._queue.entries))
        self.ui.InboxAddFilesBtn.setEnabled(os.path.isdir(folder))
        self.ui.InboxReceiveBtn.setEnabled(os.path.isdir(folder))
        self._read_scans()
        self._search_scans()
        self._show_inbox()

    # Shows what is known of the files by now
    @Slot()
    def _show_inbox(self):
        self.ui.InboxList.setRowCount(len(self._queue.entries))
        for row, entry in enumerate(self._queue.entries):
            peer = JalPeer(entry.peer_id).name() if entry.peer_id else ''
            nif = f"NIF {entry.route.at_qr.nif}" if entry.route.at_qr is not None else ''
            shop = peer or (entry.content.shop_name() if entry.content is not None else nif)
            texts = {
                self.SHOP: shop,
                self.DATE: ts2dt(entry.timestamp) if entry.timestamp else '',
                self.TOTAL: localize_decimal(entry.total, 2) if entry.total is not None else '',
                self.LINES: str(len(entry.lines)) if entry.lines else '',
                self.STATE: self._state_text(entry),
                self.SOURCE: self._source_name(entry.receipt.source),
                self.CAPTURED: ts2dt(int(entry.receipt.captured_at.timestamp()))
            }
            for column, text in texts.items():
                item = QTableWidgetItem(text)
                if column in (self.TOTAL, self.LINES):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if column in self.MAX_WIDTH:
                    item.setToolTip(text)
                if column == self.STATE and entry.state in self.STATE_MEANING:
                    item.setForeground(Theme.text(self._state_meaning(entry)))
                self.ui.InboxList.setItem(row, column, item)
        if self._fits_inbox:
            self._fit_inbox_columns()
        self._show_ready()

    def _fit_inbox_columns(self):
        for column, limit in self.MAX_WIDTH.items():
            hint = max(self.ui.InboxList.sizeHintForColumn(column),
                       self.ui.InboxList.horizontalHeader().sectionSizeHint(column))
            self.ui.InboxList.setColumnWidth(column, min(hint, limit))
        self._fits_inbox = True       # setColumnWidth() is reported as a resize too

    # The other columns always fit their texts, so their resizes aren't the user's
    @Slot(int, int, int)
    def _inbox_column_resized(self, column: int, _old_size: int, _new_size: int):
        if column in self.MAX_WIDTH:
            self._fits_inbox = False

    # The receipts that may be added together; the one in the form is added on its own
    def _ready_entries(self) -> list:
        return [x for x in self._queue.ready() if x.receipt.path != self._inbox_file]

    def _show_ready(self):
        ready = len(self._ready_entries())
        self.ui.InboxAddReadyBtn.setEnabled(ready > 0)
        self.ui.InboxAddReadyBtn.setText(self.tr("Add all r&eady...") + (f" ({ready})" if ready else ''))

    def _source_name(self, source: str) -> str:
        names = {
            JalrFile.CAMERA: self.tr("Paper scan"),
            JalrFile.IMAGE: self.tr("Image"),
            JalrFile.PDF: self.tr("PDF")
        }
        return names[source]

    # A payment that the ledger may have already is worth a look, and so is taken cash that it doesn't have
    def _state_meaning(self, entry: InboxEntry) -> Meaning:
        is_odd = not entry.similar if entry.state == InboxEntry.CASH else entry.similar and entry.state in (
            InboxEntry.SLIP, InboxEntry.PROVEN, InboxEntry.PRINTED, InboxEntry.DOWNLOAD)
        return Meaning.WARNING if is_odd else self.STATE_MEANING[entry.state]

    # What the ledger has of the same payment
    @staticmethod
    def _similar_text(oid: int) -> str:
        operation = IncomeSpending(oid)
        return f"{ts2dt(operation.timestamp())}, {JalPeer(operation.peer()).name()}, {operation.account_name()}"

    def _state_text(self, entry: InboxEntry) -> str:
        states = {
            InboxEntry.WAITING: self.tr("Is being read"),
            InboxEntry.READY: self.tr("Ready to be added"),
            InboxEntry.PROVEN: self.tr("Proven"),
            InboxEntry.PRINTED: self.tr("Proven by the printed total, there is no fiscal code"),
            InboxEntry.CHECK: self.tr("Check the lines"),
            InboxEntry.NO_CODE: self.tr("Check the lines, there is no fiscal code"),
            InboxEntry.DOWNLOAD: self.tr("Russian receipt, its lines are downloaded"),
            InboxEntry.SLIP: self.tr("Card slip"),
            InboxEntry.CASH: self.tr("Cash withdrawal, the ledger has its transfer") if entry.similar
            else self.tr("Cash withdrawal, the ledger has no transfer of this amount at that time"),
            InboxEntry.IMPORTED: self.tr("In the ledger already"),
            InboxEntry.FAILED: entry.problem
        }
        if entry.state == InboxEntry.REPEAT:
            text = self.tr("Repeats the receipt captured at") if entry.has_number_of(entry.original) \
                else self.tr("The same day and total as in the receipt captured at")
            return f"{text} {ts2dt(int(entry.original.receipt.captured_at.timestamp()))}"
        if entry.state == InboxEntry.UNSUPPORTED:
            return self._unsupported_text(entry)
        text = states[entry.state]
        if entry.state in (InboxEntry.CHECK, InboxEntry.NO_CODE):
            if unread := self._unread_text(entry):
                text += ". " + unread
            elif self._ocr.waits(entry.receipt.path):
                text += ". " + self.tr("The scan is being read once more")
        if entry.state == InboxEntry.PROVEN:
            missing = [] if entry.peer_id else [self.tr("shop")]
            missing += [] if entry.account_id else [self.tr("account")]
            missing += [self.tr("categories") + f" ({entry.unknown})"] if entry.unknown else []
            text += ", " + self.tr("to be set") + ": " + ", ".join(missing) if missing else ''
        if entry.similar and entry.state not in (InboxEntry.CASH, InboxEntry.IMPORTED):
            text += ". " + self.tr("The ledger has the same amount") + ": " + self._similar_text(entry.similar)
        return text

    # Why there is no text of an image that nobody has read, '' if there is some
    def _unread_text(self, entry: InboxEntry) -> str:
        if entry.receipt.has_text or not entry.receipt.images:
            return ''
        if self._ocr.waits(entry.receipt.path):
            return self.tr("The text of the image is being read")
        if not ReceiptOcr.is_installed():
            return self.tr("The text of the image can't be read without the packages 'rapidocr' and 'onnxruntime', "
                           "see Optional packages in Preferences")
        if not ReceiptOcr.enabled():
            return self.tr("The text of the image isn't read as this is turned off in Preferences")
        return self.tr("No text could be read on the image")

    def _unsupported_text(self, entry: InboxEntry) -> str:
        reasons = {
            Route.NO_CODE: self.tr("no QR code found"),
            Route.UNKNOWN_CODE: self.tr("QR code isn't recognized"),
            Route.DOCUMENT_TYPE: self.tr("document type isn't a sale or a return"),
            Route.DOCUMENT_STATUS: self.tr("document is annulled or not final"),
            Route.NO_VALUE: self.tr("no money moved (signed total 0.00)")
        }
        text = self.tr("Unsupported") + ": " + reasons[entry.route.reason]
        if entry.route.reason in (Route.NO_CODE, Route.UNKNOWN_CODE) and (unread := self._unread_text(entry)):
            return unread if self._ocr.waits(entry.receipt.path) else f"{text}. {unread}"
        return text

    @Slot()
    def loadInboxReceipt(self):
        row = self.ui.InboxList.currentRow()
        if row < 0 or row >= len(self._queue.entries):
            return
        entry = self._queue.entries[row]
        self._search_codes(entry)
        receipt, receipt_route = entry.receipt, entry.route
        if receipt_route.kind == Route.UNSUPPORTED:
            self._load_failed(receipt,
                              self.tr("Receipt can't be imported") + ": " + self._unsupported_text(entry))
            return
        try:
            if receipt_route.kind == Route.FNS:
                receipt_api = ReceiptRuFNS(qr_text=receipt_route.code)
            else:
                receipt_api = read_receipt(receipt, receipt_route)
            card = receipt_card(receipt, receipt_api)
        except OSError as e:
            self._load_failed(receipt, self.tr("Receipt file can't be read") + f": {e}")
            return
        except ValueError as e:
            self._load_failed(receipt, str(e))
            return
        if receipt_api.verdict() == Verdict.CASH:
            self._load_failed(receipt, self.tr("It is a slip of a cash machine, which isn't imported: add a transfer to "
                                               "your cash account if the ledger doesn't have it"))
            return
        if receipt_api.verdict() == Verdict.NO_CODE:
            if QMessageBox().question(self, self.tr("Receipt without a usable fiscal code"),
                                      self.tr("The scan has no fiscal code that could be relied on, and its lines "
                                              "don't add up to a printed total. A rescan is recommended. "
                                              "Load it anyway?"),
                                      QMessageBox.Yes, QMessageBox.No) != QMessageBox.Yes:
                return
        self._ocr.hurry(receipt.path)
        self._select_account_by_card(card, receipt_route.currency or receipt_api.currency())
        self.receipt_api = receipt_api
        self._inbox_file = receipt.path
        self._scan = receipt if receipt.images else None
        self._paper = receipt_api.paper()
        self._better_reading = False
        self._scan_sign = Decimal('1') if receipt_route.at_qr is not None and receipt_route.at_qr.is_return \
            else Decimal('-1')
        self.receipt_api.slip_load_ok.connect(self.slip_loaded)
        self.receipt_api.slip_load_failed.connect(self.slip_failed)
        self.downloadSlipJSON()

    # True if a scan came without a fiscal code and its page images weren't searched for one yet
    @staticmethod
    def _is_code_missed(entry: InboxEntry) -> bool:
        without_code = entry.route.kind == Route.UNVERIFIED or entry.route.reason in (Route.NO_CODE, Route.UNKNOWN_CODE)
        return without_code and entry.receipt.codes_to_search and receipt_codes.pyzbar is not None

    def _search_scans(self):
        if receipt_codes.CodeSearch.enabled():
            for entry in self._queue.entries:
                if self._is_code_missed(entry):
                    self._code_search.add(entry.receipt)

    def _search_codes(self, entry: InboxEntry):
        if not self._is_code_missed(entry):
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self._codes_found(entry.receipt.path, receipt_codes.image_codes(entry.receipt.page_images()))
        finally:
            QApplication.restoreOverrideCursor()

    # Keeps what was found in the page images, [(page, text)], in the file
    @Slot(str, list)
    def _codes_found(self, path: str, codes: list):
        row = self._queue.find(path)
        if row < 0 or not self._is_code_missed(self._queue.entries[row]):     # it was loaded or has left meanwhile
            return
        entry = self._queue.entries[row]
        try:
            entry.receipt.store_codes([ReceiptCode("QR_CODE", raw, page) for page, raw in codes])
        except OSError as e:
            logging.warning(self.tr("Receipt file can't be changed") + f": {e}")
        if codes:
            self._queue.reopen(entry)
        else:
            entry.stamp_again()
        self._show_inbox()

    # Asks for the second reading of the scans that have a single one
    def _read_scans(self):
        if not ReceiptOcr.enabled():
            return
        for entry in self._queue.entries:
            receipt = entry.receipt
            wanted = entry.route.kind in (Route.PT_QR, Route.UNVERIFIED) \
                or entry.route.reason in (Route.NO_CODE, Route.UNKNOWN_CODE)
            if wanted and receipt.text_to_read and receipt.path not in self._unreadable:
                self._ocr.add(receipt.path, receipt.images)

    # Keeps the second reading in the file and shows its lines if they are better than the loaded ones, unless the user
    # has worked on those already
    @Slot(str, dict)
    def _second_reading(self, path: str, reading: dict):
        row = self._queue.find(path)
        if row < 0:                   # it has left the inbox meanwhile
            return
        entry = self._queue.entries[row]
        try:
            entry.receipt.store_reading(reading)
        except OSError as e:
            self._no_second_reading(path, str(e))
            return
        self._queue.reopen(entry)
        self._show_inbox()
        if path == self._inbox_file and self.slip_lines is not None:
            self._take_reading(entry.receipt, entry.route)
            self._show_verdict()

    def _take_reading(self, receipt: JalrFile, receipt_route: Route):
        if self.receipt_api.verdict() in Verdict.PROVEN:
            return
        try:
            content = read_receipt(receipt, receipt_route)
        except (OSError, ValueError) as e:
            logging.warning(self.tr("Receipt file can't be read") + f": {e}")
            return
        if self.model.edited or self.ui.LinesTableView.state() == QAbstractItemView.EditingState:
            # The lines may be of the best reading already, and only its marks are new then
            self._better_reading = self._paper is None or content.paper().engine != self._paper.engine
            return
        self.receipt_api, self._paper = content, content.paper()
        self._load_lines()

    @Slot(str, str)
    def _no_second_reading(self, path: str, reason: str):
        self._unreadable.add(path)
        logging.warning(self.tr("The scan can't be read a second time") + f" ({os.path.basename(path)}): {reason}")
        self._show_inbox()
        if path == self._inbox_file:
            self._show_verdict()

    # A receipt loaded before stays on the form: nothing of the failed file replaced it
    def _load_failed(self, receipt: JalrFile, reason: str):
        QMessageBox().warning(self, self.tr("Receipt wasn't loaded"), f"{receipt.name}\n\n{reason}", QMessageBox.Ok)

    # The account whose card the receipt prints; none without a match, so the last receipt's account isn't reused.
    # 'currency' is a code, any currency if empty
    def _select_account_by_card(self, card: Optional[str], currency: str):
        self.ui.AccountEdit.selected_id = account_by_card(card, currency)

    @Slot()
    def selectFiles(self):
        names, _filter = QFileDialog.getOpenFileNames(self, self.tr("Select receipts"), '',
                                                      self.tr("Receipts") + f" (*{' *'.join(FILE_TYPES)})")
        if names:
            self.addFiles(names)

    # Files of receipts may be dropped anywhere on the window
    def dragEnterEvent(self, event):
        if self.ui.InboxAddFilesBtn.isEnabled() and self._files_of(event):
            event.acceptProposedAction()

    def dropEvent(self, event):
        event.acceptProposedAction()
        self.addFiles(self._files_of(event))

    @staticmethod
    def _files_of(event) -> list:
        names = [x.toLocalFile() for x in event.mimeData().urls()]
        return [x for x in names if x.lower().endswith(FILE_TYPES)]

    # Files of this computer join the inbox
    def addFiles(self, names: list):
        folder = JalSettings().getStr(RECEIPT_INBOX_SETTING)
        added, failed = '', []
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for name in names:
                try:
                    added = add_file(folder, name)
                except (OSError, ValueError) as e:
                    failed.append(f"{name}: {e}")
            self.refreshInbox()
        finally:
            QApplication.restoreOverrideCursor()
        if failed:
            QMessageBox().warning(self, self.tr("Files not added"),
                                  self.tr("These files weren't put into the inbox:") + "\n\n" + "\n".join(failed),
                                  QMessageBox.Ok)
        row = self._queue.find(added)
        if row >= 0:
            self.ui.InboxList.setCurrentCell(row, 0)

    # The phone app sends its receipts straight into the inbox while the window with the code is open
    @Slot()
    def receiveFromPhone(self):
        if self._receiver is not None:
            self._receiver.activateWindow()
            return
        command = packages_to_install()
        if command:
            QMessageBox().information(self, self.tr("Receive from phone"),
                                      self.tr("Install the optional packages that this needs, and start JAL again:")
                                      + "\n\n" + command, QMessageBox.Ok)
            return
        try:
            self._receiver = ReceiveFromPhoneDialog(JalSettings().getStr(RECEIPT_INBOX_SETTING), self)
        except (ImportError, OSError) as e:
            QMessageBox().warning(self, self.tr("Receive from phone"),
                                  self.tr("JAL can't receive receipts:") + f" {e}", QMessageBox.Ok)
            return
        self._receiver.received.connect(self.refreshInbox)
        self._receiver.finished.connect(self._receiver_closed)
        self._receiver.show()

    @Slot()
    def _receiver_closed(self):
        self._receiver.deleteLater()
        self._receiver = None

    # A file that isn't to be imported leaves the inbox without an operation
    @Slot()
    def skipInboxReceipt(self):
        row = self.ui.InboxList.currentRow()
        if row < 0 or row >= len(self._queue.entries):
            return
        receipt = self._queue.entries[row].receipt
        if receipt.path == self._inbox_file:
            self.clearSlipData()
        try:
            move_done(receipt.path)
        except OSError as e:
            logging.warning(self.tr("Receipt file can't be moved out of the inbox") + f": {e}")
        self.refreshInbox()

    def downloadSlipJSON(self):
        if self.receipt_api is None:
            return
        if not self.receipt_api.activate_session():
            return
        self.receipt_api.query_slip()

    def slip_loaded(self):
        self.parseJSON()

    # The receipt loaded before isn't left on the form, where it would be added under the failed one's number
    @Slot(str)
    def slip_failed(self, reason: str):
        self.clearSlipData()
        self.receipt_api = None
        QMessageBox().warning(self, self.tr("Receipt wasn't loaded"), reason, QMessageBox.Ok)

    def parseJSON(self):
        self.ui.SlipShopName.setText(self.receipt_api.shop_name())
        peer_id = JalPeer.get_id_by_mapped_name(self.ui.SlipShopName.text())
        self.ui.PeerEdit.selected_id = peer_id if peer_id is not None else 0   # the last receipt's peer isn't reused
        self.ui.SlipDateTime.setDateTime(self.receipt_api.datetime())
        self._suggest_note(IncomeSpending.last_note_of_seller(self.receipt_api.number()))
        self._load_lines()

    # Offers the note that the seller's last receipt has, coloured until the user changes it
    def _suggest_note(self, note: str):
        self.ui.NoteEdit.setText(note)
        palette = QPalette()
        if note:
            palette.setColor(QPalette.Text, Theme.text(Meaning.INFO))
        self.ui.NoteEdit.setPalette(palette)
        self.ui.NoteEdit.setToolTip(self.tr("The note of the last receipt of this shop") if note else '')

    @Slot()
    def _own_note(self):
        self.ui.NoteEdit.setPalette(QPalette())
        self.ui.NoteEdit.setToolTip('')

    def _load_lines(self):
        self.slip_lines = pd.DataFrame(self.receipt_api.slip_lines())
        # A line may come with its category, the others get an empty one
        if 'category' in self.slip_lines:
            self.slip_lines['category'] = self.slip_lines['category'].fillna(0).astype(int)
        else:
            self.slip_lines['category'] = 0
        # Assign empty tags
        self.slip_lines['tag'] = None
        # A line may come with its trust, the others have no mark
        self.slip_lines['trust'] = self.slip_lines['trust'].fillna('') if 'trust' in self.slip_lines else ''
        # A line may come with the rows of the scan it was read from, the others have none
        sources = self.slip_lines['source'] if 'source' in self.slip_lines else [()] * len(self.slip_lines)
        self.slip_lines['source'] = [x if isinstance(x, tuple) else () for x in sources]
        self.slip_lines['printed'] = self.slip_lines['name']
        self.slip_lines['memory'] = ''
        self.slip_lines = self.slip_lines[PandasLinesModel.COLUMNS + PandasLinesModel.HIDDEN_COLUMNS]

        self.model = PandasLinesModel(self.slip_lines, self, self.receipt_api.total())
        self.ui.LinesTableView.setModel(self.model)
        self.ui.LinesTableView.selectionModel().currentRowChanged.connect(self._show_line_on_scan)
        self._show_scan()
        self._recall_lines()
        self.model.dataChanged.connect(self._show_totals)
        self.model.rowsInserted.connect(self._show_totals)
        self.model.rowsRemoved.connect(self._show_totals)
        self._show_verdict()

        self.delegate = SlipLinesDelegate(self.ui.LinesTableView)
        for column in range(self.model.columnCount()):
            if column == 0:
                self.ui.LinesTableView.horizontalHeader().setSectionResizeMode(column, QHeaderView.Stretch)
            elif column == 1:
                self.ui.LinesTableView.setColumnWidth(column, 200)
            else:
                self.ui.LinesTableView.setColumnWidth(column, 100)
            self.ui.LinesTableView.setItemDelegateForColumn(column, self.delegate)
        restore_columns(self.ui.LinesTableView, Setup.COLUMNS_STATE_PREFIX)   # a width the user has set outlives the next receipt
        self.ui.LinesTableView.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)   # a restored state may carry none
        self.ui.LinesTableView.show()

    # The banner, the total footer and the line buttons of the loaded receipt, or of none
    def _show_verdict(self):
        verdicts = {
            Verdict.RECONCILED: (self.tr("Proven: the lines add up to the receipt's total"), Meaning.POSITIVE),
            Verdict.PRINTED: (self.tr("Proven by the printed total, there is no fiscal code: check the shop and "
                                      "the date"), Meaning.POSITIVE),
            Verdict.NOT_RECONCILED: (self.tr("Check the lines: they don't add up to the total"), Meaning.WARNING),
            Verdict.NO_CODE: (self.tr("Check the lines: there is no usable fiscal code, a rescan is recommended"),
                              Meaning.NEGATIVE),
            Verdict.SLIP: (self.tr("Card slip: one line of what was paid, the items aren't known"), Meaning.INFO)
        }
        loaded = self.slip_lines is not None
        text, meaning = verdicts.get(self.receipt_api.verdict() if loaded else '', ('', None))
        if loaded and self._is_imported(self.receipt_api.number()):
            text, meaning = self.tr("This receipt is in the ledger already"), Meaning.NEGATIVE
        elif loaded and (similar := self._similar()):
            warning = self.tr("The ledger has the same amount") + ": " + self._similar_text(similar)
            text, meaning = f"{text}. {warning}" if text else warning, Meaning.WARNING
        elif loaded and self._better_reading:
            text += ". " + self.tr("There is a better reading of the scan: load the receipt again to use it")
        elif loaded and self._inbox_file and self.receipt_api.verdict() not in Verdict.PROVEN \
                and self._ocr.waits(self._inbox_file):
            text += ". " + self.tr("The scan is being read once more")
        self.ui.VerdictLbl.setText(text)
        self._color_label(self.ui.VerdictLbl, meaning)
        self.ui.AddLineBtn.setEnabled(loaded)
        self.ui.DeleteLineBtn.setEnabled(loaded)
        self.ui.AssignCategoryBtn.setEnabled(loaded)
        self.ui.AssignTagBtn.setEnabled(loaded)
        self._show_totals()
        self._show_ready()

    # True if the ledger has the document of this number, which is read off the paper where there is no fiscal code
    def _is_imported(self, number: str) -> bool:
        return is_imported(number, self.ui.SlipDateTime.dateTime().toSecsSinceEpoch(),
                           self.receipt_api.verdict() in (Verdict.PRINTED, Verdict.NO_CODE))

    # The operation of the ledger that may be of the same payment as the receipt in the form, 0 if there is none
    def _similar(self) -> int:
        amount = self._lines_total() if self._expected_total() is None else self._expected_total()
        return similar_operation(self.receipt_api, amount, self.ui.SlipDateTime.dateTime().toSecsSinceEpoch())

    def _color_label(self, label, meaning):
        palette = QPalette(self.palette())
        if meaning is not None:
            palette.setColor(QPalette.WindowText, Theme.text(meaning, palette.window().color()))
        label.setPalette(palette)

    # Amount the receipt's source says its lines add up to; None without a receipt or without such an amount
    def _expected_total(self):
        return self.receipt_api.total() if self.slip_lines is not None and self.receipt_api is not None else None

    def _lines_total(self) -> Decimal:
        return sum(self.slip_lines['amount'], Decimal('0'))

    # The sum of the lines against the total of the receipt, with a difference highlighted
    @Slot()
    def _show_totals(self):
        if self.slip_lines is None:
            self.ui.TotalsLbl.setText('')
            self.ui.DifferenceLbl.setText('')
            return
        total, expected = self._lines_total(), self._expected_total()
        text = self.tr("Lines") + f": {localize_decimal(total, 2)}"
        if expected is None:
            self.ui.TotalsLbl.setText(text)
            self.ui.DifferenceLbl.setText('')
            return
        self.ui.TotalsLbl.setText(text + "    " + self.tr("Receipt total") + f": {localize_decimal(expected, 2)}")
        difference = self.tr("Difference") + f": {localize_decimal(total - expected, 2)}"
        if self._till_rounding():
            difference += ' <a href="#">' + self.tr("add as till rounding") + '</a>'
        self.ui.DifferenceLbl.setText(difference)
        self._color_label(self.ui.DifferenceLbl, Meaning.NEGATIVE if total != expected else None)

    # What the lines lack to the total if only the till's rounding can explain it: two engines read the same amounts and
    # it is a few cents. 0 otherwise
    def _till_rounding(self) -> Decimal:
        if self._paper is None or not self._paper.confirmed or self._expected_total() is None:
            return Decimal('0')
        rest = self._expected_total() - self._lines_total()
        return rest if abs(rest) <= TILL_ROUNDING else Decimal('0')

    @Slot()
    def addRounding(self):
        rest = self._till_rounding()
        if not rest:
            return
        row = self.model.add_line(self.tr("Till rounding"), rest)
        if (rest > 0) != (self._expected_total() > 0):     # in favour of the buyer
            self.model.setData(self.model.index(row, PandasLinesModel.CATEGORY), PredefinedCategory.Discounts)

    # Lines without a category get what the peer's earlier receipts made of the same items, or a guess by the ledger
    @Slot()
    def _recall_lines(self):
        if self.model is None or self.slip_lines is None:
            return
        peer_id = self.ui.PeerEdit.selected_id
        self.model.recall(JalReceiptMemory(peer_id) if peer_id else None, self._queue.history())

    # The page images of the loaded receipt beside its lines, with the body rows that are no line offered for adding
    def _show_scan(self):
        pages = self._scan.page_images() if self._scan is not None else []
        self.ui.ScanView.set_pages(pages)
        self._set_scan_pane(self.ui.ScanView.has_pages())
        if self._paper is not None and self.receipt_api.verdict() not in Verdict.PROVEN + (Verdict.SLIP,):
            self.ui.ScanView.offer_rows({i: self._row_box(i) for i in self._paper.unread_rows})

    # Where the row is on the scan, as ScanView takes it
    def _row_box(self, row: int) -> tuple:
        return self._paper.lines[row].page, list(self._paper.lines[row].bbox)

    # The scan pane widens the window by its own width instead of taking it from the form
    def _set_scan_pane(self, shown: bool):
        view = self.ui.ScanView
        if shown == (not view.isHidden()):
            return
        if self.isMaximized() or self.isFullScreen():
            view.setVisible(shown)
            return
        pane = self.ui.ScanSplitter.handleWidth() + self._scan_width
        if shown:
            room = self.screen().availableGeometry().width() - (self.frameGeometry().width() - self.width())
            self._scan_borrowed = max(0, min(pane, self.width() + pane - room))    # what the screen can't fit
            view.show()
            self.resize(self.width() + pane - self._scan_borrowed, self.height())
            QCoreApplication.sendPostedEvents(self.ui.ScanSplitter, QEvent.LayoutRequest)   # shows the handle
            self.layout().activate()    # sizes that don't add up to the present ones are scaled to them
            self.ui.ScanSplitter.setSizes([sum(self.ui.ScanSplitter.sizes()) - self._scan_width, self._scan_width])
        else:
            if self.isVisible():        # a widget never shown has no width of its own
                self._scan_width = view.width()
                pane = self.ui.ScanSplitter.handleWidth() + self._scan_width
            view.hide()
            self.resize(self.width() - max(0, pane - self._scan_borrowed), self.height())

    # The rows the line was read from are marked on the scan
    @Slot(QModelIndex, QModelIndex)
    def _show_line_on_scan(self, current: QModelIndex, _previous: QModelIndex):
        if self._paper is None or self.model is None or not current.isValid():
            self.ui.ScanView.show_rows([])
            return
        self.ui.ScanView.show_rows([self._row_box(i) for i in self.model.source(current.row())])

    # A row of the scan that was read as no item becomes a line
    @Slot(int)
    def addScanRow(self, scan_row: int):
        if self.model is None or self.slip_lines is None or self._paper is None:
            return
        texts = self._paper.texts
        if not 0 <= scan_row < len(texts):
            return
        line = line_of_row(texts[scan_row], self._scan_sign)
        row = self.model.add_line(line['name'], line['amount'], line['trust'], (scan_row,))
        self.ui.ScanView.withdraw_row(scan_row)
        self.ui.LinesTableView.setCurrentIndex(self.model.index(row, 0))

    @Slot()
    def addLine(self):
        if self.model is None or self.slip_lines is None:
            return
        index = self.model.index(self.model.add_line(), 0)
        self.ui.LinesTableView.setCurrentIndex(index)
        self.ui.LinesTableView.edit(index)

    @Slot()
    def deleteLine(self):
        index = self.ui.LinesTableView.currentIndex()
        if self.slip_lines is None or not index.isValid():
            return
        self.model.removeRows(index.row(), 1)

    # The category chosen in the categories dialog goes to the lines without a category
    @Slot()
    def assignCategory(self):
        if self.model is None or self.slip_lines is None:
            return
        if self._category_dialog is None:
            self._category_dialog = CategoryListDialog(self)
        if self._category_dialog.exec(enable_selection=True):
            self.model.fill_empty(PandasLinesModel.CATEGORY, self._category_dialog.selected_id)

    # The tag chosen in the tags dialog goes to the lines without a tag
    @Slot()
    def assignTag(self):
        if self.model is None or self.slip_lines is None:
            return
        if self._tags_dialog is None:
            self._tags_dialog = TagsListDialog(self)
        if self._tags_dialog.exec(enable_selection=True):
            self.model.fill_empty(PandasLinesModel.TAG, self._tags_dialog.selected_id)

    def addOperation(self):
        if self.slip_lines is None:
            return
        if self.slip_lines.empty:
            logging.warning(self.tr("Not possible to import receipt: it has no lines"))
            return
        if self.ui.AccountEdit.selected_id == 0:
            logging.warning(self.tr("Not possible to import receipt: no account set for import"))
            return
        if self.ui.PeerEdit.selected_id == 0:
            logging.warning(self.tr("Not possible to import receipt: can't import: no peer set for import"))
            return
        if self.slip_lines[self.slip_lines['category'] == 0].shape[0] != 0:
            logging.warning(self.tr("Not possible to import receipt: some categories are not set"))
            return
        if (self.slip_lines['trust'] == LineTrust.MISSING).any():
            logging.warning(self.tr("Not possible to import receipt: some lines have no amount, set it or delete "
                                    "the line"))
            return

        number = self.receipt_api.number()
        if self.receipt_api.verdict() in (Verdict.PRINTED, Verdict.NO_CODE):
            number, confirmed = self._confirm_document(number)
            if not confirmed:
                return
        if self._is_imported(number):
            logging.warning(self.tr("Not possible to import receipt: it is imported already") + f" ({number})")
            self._finish_inbox_file()
            return

        if similar := self._similar():
            if QMessageBox().question(self, self.tr("The payment may be in the ledger already"),
                                      self.tr("The ledger has the same amount") + f": {self._similar_text(similar)}. "
                                      + self.tr("Add the operation anyway?"),
                                      QMessageBox.Yes, QMessageBox.No) != QMessageBox.Yes:
                return

        expected = self._expected_total()
        if expected is not None and self._lines_total() != expected:
            difference = localize_decimal(self._lines_total() - expected, 2)
            if QMessageBox().question(self, self.tr("Lines don't add up"),
                                      self.tr("The lines differ from the receipt's total by") + f" {difference}. "
                                      + self.tr("Add the operation anyway?"),
                                      QMessageBox.Yes, QMessageBox.No) != QMessageBox.Yes:
                return

        store_receipt(self.slip_lines.to_dict('records'), self.ui.SlipDateTime.dateTime().toSecsSinceEpoch(),
                      self.ui.AccountEdit.selected_id, self.ui.PeerEdit.selected_id, self.ui.SlipShopName.text(),
                      number, self.ui.NoteEdit.text().strip())
        self._queue.forget()
        self._finish_inbox_file()
        self.clearSlipData()

    # Adds the receipts that need nothing from the user, once the user has seen which they are
    @Slot()
    def addReadyReceipts(self):
        dialog = ReadyReceiptsDialog(self._ready_entries(), self)
        if dialog.exec() != QDialog.Accepted:
            return
        added = 0
        for entry in dialog.chosen():
            if is_imported(entry.number, entry.timestamp, is_printed=False):
                continue
            try:
                entry.store()
            except OSError as e:
                logging.warning(self.tr("Receipt file can't be moved out of the inbox") + f": {e}")
            added += 1
        logging.info(self.tr("Receipts added") + f": {added}")
        self._queue.forget()
        self.refreshInbox()

    # What a fiscal code would tell of the document is for the user to confirm: returns (its number, True if confirmed)
    def _confirm_document(self, number: str) -> tuple:
        date = self.ui.SlipDateTime.dateTime().toString(self.ui.SlipDateTime.displayFormat())
        number, confirmed = QInputDialog.getText(
            self, self.tr("Receipt without a usable fiscal code"),
            self.tr("Check what was read off the receipt.") + "\n\n"
            + self.tr("Shop") + f": {self.ui.SlipShopName.text()}\n" + self.tr("Date") + f": {date}\n"
            + self.tr("Number of the document") + ":", QLineEdit.Normal, number)
        return number.strip(), confirmed

    # The inbox file of a receipt that is in the ledger now leaves the inbox
    def _finish_inbox_file(self):
        if not self._inbox_file:
            return
        try:
            move_done(self._inbox_file)
        except OSError as e:
            logging.warning(self.tr("Receipt file can't be moved out of the inbox") + f": {e}")
        self._inbox_file = ''
        self.refreshInbox()

    # The inbox file of a receipt that is cleared stays in the inbox
    def clearSlipData(self):
        self.slip_lines = None
        self._inbox_file = ''
        self._scan = None
        self._paper = None
        self._better_reading = False
        self.ui.ScanView.clear()
        self._set_scan_pane(False)
        self._suggest_note('')
        self._save_columns()
        self.ui.LinesTableView.setModel(None)
        self._show_verdict()
