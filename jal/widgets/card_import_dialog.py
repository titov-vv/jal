import base64

from PySide6.QtCore import Qt, QAbstractTableModel, QModelIndex, Slot
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QTableView, QDialogButtonBox, QHeaderView

from jal.constants import Setup
from jal.models.common_models import PeerTreeModel, CategoryTreeModel
from jal.db.helpers import localize_decimal
from jal.db.merchant_memory import JalMerchantMemory, merchant_key
from jal.db.settings import JalSettings
from jal.widgets.delegates import LookupSelectorDelegate, set_grids_metrics
from jal.db.display_format import ts2dt
from jal.widgets.helpers import center_window, restore_columns, save_columns
from jal.widgets.reference_dialogs import PeerListDialog, CategoryListDialog
from jal.widgets.theme import Meaning, Theme


# ----------------------------------------------------------------------------------------------------------------------
# One row per card purchase the statement reports, with what the matcher proposed for it and what the user decides.
# 'peer' and 'category' are never made of the statement's own data: a merchant string as the acquirer sent it is not
# a peer of this ledger, and a merchant code isn't a spending category. They start with what the user gave the same
# merchant before, marked as a guess, and stay empty for a new merchant.
# A statement that has no merchant code at all (Revolut) leaves that column empty.
# A row marked 'transfer' is a transfer leg that resembles a stored operation: ticked, it is stored as a leg and
# takes no peer and no category.
class CardOperationsModel(QAbstractTableModel):
    DATE, MERCHANT, MCC, AMOUNT, STORED, IMPORT, PEER, CATEGORY, DESCRIPTION = range(9)
    GUESSED = {PEER: 'peer', CATEGORY: 'category'}    # columns that may hold a guess -> field of the row
    REVIEW = "review"          # source of a guess taken from another row of the review

    def __init__(self, rows: list, proposal: list, parent=None):
        super().__init__(parent)
        # 'Date' rather than 'Time (UTC)': every moment in JAL is shown on the local clock, and a purchase can
        # only be compared with the one the user typed in if both are read on the same one.
        self._headers = [self.tr("Date"), self.tr("Merchant"), self.tr("Merchant category"), self.tr("Amount"),
                         self.tr("In database"), self.tr("Import"), self.tr("Peer"), self.tr("Category"),
                         self.tr("Note")]
        self._rows = []
        for row, match in zip(rows, proposal):
            self._rows.append({
                'row': row, 'match': match,
                # A purchase that is in the database already is proposed as 'don't import'; everything else as 'do'.
                'import': match is None, 'peer': 0, 'category': 0, 'description': row['merchant'],
                'guess': {}    # column -> where its value was guessed from; no entry for a value given by the user
            })
        self._recall()

    # Fills in what is known about the merchants. A paired row isn't judged by the operation it was paired with:
    # the row needs a peer only if the user rejects that pairing.
    def _recall(self):
        paired = sorted((x for x in self._rows if x['match'] is not None and 'transfer' not in x['row']),
                        key=lambda x: x['match']['timestamp'])
        memory = JalMerchantMemory([(x['row']['merchant'], x['match']['oid']) for x in paired])
        for record in self._rows:
            if 'transfer' in record['row']:
                continue
            peer, category, source = memory.find(record['row']['merchant'],
                                                 except_oid=record['match']['oid'] if record['match'] else 0)
            for column, value in ((self.PEER, peer), (self.CATEGORY, category)):
                if value:
                    record[self.GUESSED[column]] = value
                    record['guess'][column] = source

    # Gives the value to other rows of the same merchant that have none or only a guess
    def _spread(self, row: int, column: int, value: int):
        key = merchant_key(self._rows[row]['row']['merchant'])
        if not key or not value:
            return
        field = self.GUESSED[column]
        for i, record in enumerate(self._rows):
            if i == row or 'transfer' in record['row'] or merchant_key(record['row']['merchant']) != key:
                continue
            if record[field] and column not in record['guess']:
                continue
            record[field] = value
            record['guess'][column] = self.REVIEW
            self.dataChanged.emit(self.index(i, column), self.index(i, column))

    def _guess_text(self, source: str):
        texts = {
            JalMerchantMemory.LEDGER: self.tr("A guess by an earlier operation with this merchant, check it"),
            JalMerchantMemory.STATEMENT: self.tr("A guess by a purchase from this merchant that is in the database "
                                                 "already, check it"),
            self.REVIEW: self.tr("A guess by what you gave to this merchant in another row, check it")
        }
        return texts.get(source)

    def rowCount(self, parent=QModelIndex()) -> int:
        return len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self._headers)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self._headers[section]
        return None

    def flags(self, index):
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if index.column() == self.IMPORT:
            return flags | Qt.ItemIsUserCheckable
        if index.column() in (self.PEER, self.CATEGORY, self.DESCRIPTION):
            # A row that isn't imported needs nothing filled in, so its editors stay shut - as do a transfer's
            record = self._rows[index.row()]
            return (flags | Qt.ItemIsEditable) if record['import'] and 'transfer' not in record['row'] else flags
        return flags

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        record = self._rows[index.row()]
        column = index.column()
        if role == Qt.CheckStateRole and column == self.IMPORT:
            return Qt.Checked if record['import'] else Qt.Unchecked
        if role == Qt.ForegroundRole and column in record['guess']:
            return Theme.text(Meaning.INFO)
        if role == Qt.ToolTipRole:
            return self._guess_text(record['guess'].get(column, ''))
        if role in (Qt.DisplayRole, Qt.EditRole):
            if column == self.DATE:
                return ts2dt(record['row']['timestamp'])
            if column == self.MERCHANT:
                return record['row']['merchant']
            if column == self.MCC:
                return record['row']['merchant_category']
            if column == self.AMOUNT:
                return localize_decimal(record['row']['amount'], precision=2)
            if column == self.STORED:
                return self._stored_text(record['match'])
            if column == self.PEER:
                return record['peer']
            if column == self.CATEGORY:
                return record['category']
            if column == self.DESCRIPTION:
                return record['description']
        return None

    def setData(self, index, value, role=Qt.EditRole):
        if not index.isValid():
            return False
        record = self._rows[index.row()]
        if role == Qt.CheckStateRole and index.column() == self.IMPORT:
            record['import'] = Qt.CheckState(value) == Qt.Checked
            # The row's editors open or close with the checkbox, so the whole row is repainted
            self.dataChanged.emit(index.sibling(index.row(), 0),
                                  index.sibling(index.row(), self.columnCount() - 1))
            return True
        if role == Qt.EditRole:
            if index.column() in self.GUESSED:
                record[self.GUESSED[index.column()]] = value if value else 0
                record['guess'].pop(index.column(), None)
                self._spread(index.row(), index.column(), value)
            elif index.column() == self.DESCRIPTION:
                record['description'] = str(value)
            else:
                return False
            self.dataChanged.emit(index, index)
            return True
        return False

    def _stored_text(self, match) -> str:
        if match is None:
            return ''
        return f"{ts2dt(match['timestamp'])} {match['peer'] or ''} {localize_decimal(match['amount'], precision=2)}"

    # True when every row that is going to be imported knows its peer and its category
    def is_complete(self) -> bool:
        return all(x['peer'] and x['category'] for x in self._rows if x['import'] and 'transfer' not in x['row'])

    def decisions(self) -> list:
        return [{'import': x['import'], 'peer': x['peer'], 'category': x['category'],
                 'description': x['description']} for x in self._rows]


# ----------------------------------------------------------------------------------------------------------------------
# Confirms what a statement adds to the card purchases the ledger already holds. Used by Trading 212 and Revolut,
# which name themselves through 'title'.
#
# Most of those purchases are typed by hand on the day they happen, so the statement mostly repeats what is there -
# but nothing identifies a purchase on both sides (see CardMatcher), so the pairing is a resemblance and stays the
# user's to confirm. Accepting a wrong pairing loses a purchase; rejecting a right one stores it twice.
class CardImportDialog(QDialog):
    GEOMETRY_KEY = "DlgGeometry_CardImport"
    # Peer and category may hold nothing until the user fills them in, so their content may give them no
    # width at all - and they are the columns the typing happens in, with a full selector (a field with a
    # completer and two buttons) opening inside the cell. They are sized by the text they are meant to hold.
    TYPED_COLUMN_CHARS = 22

    def __init__(self, rows: list, proposal: list, parent=None, title: str = ''):
        super().__init__(parent)
        self.setWindowTitle(title if title else self.tr("Card purchases"))
        self.resize(1100, 500)
        self._model = CardOperationsModel(rows, proposal, self)

        layout = QVBoxLayout(self)
        prompt = self.tr("Purchases that are in the database already are unticked. Tick a purchase "
                         "to import it and give it a peer and a category. Coloured ones are guesses, check them:")
        if any('transfer' in x for x in rows):
            prompt += "\n" + self.tr("A transfer that is ticked is stored as an unsettled transfer and needs neither.")
        layout.addWidget(QLabel(prompt, self))
        self._view = QTableView(self)
        self._view.setObjectName("CardOperationsView")   # the name its stored column layout is keyed by
        self._view.setModel(self._model)
        self._view.setAlternatingRowColors(True)
        self._view.verticalHeader().setVisible(False)
        self._view.setItemDelegateForColumn(
            CardOperationsModel.PEER, LookupSelectorDelegate(self._view, PeerTreeModel, PeerListDialog, self))
        self._view.setItemDelegateForColumn(
            CardOperationsModel.CATEGORY, LookupSelectorDelegate(self._view, CategoryTreeModel, CategoryListDialog, self))
        layout.addWidget(self._view)

        self._buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        self._buttons.accepted.connect(self.onDialogAccept)
        self._buttons.rejected.connect(self.onDialogReject)
        layout.addWidget(self._buttons)

        set_grids_metrics(self)
        self._configure_columns()
        self._restore_geometry()
        self._model.dataChanged.connect(self.updateButtons)
        self.updateButtons()

    # Default widths that suit the data, then whatever the user dragged them to in an earlier session.
    def _configure_columns(self):
        header = self._view.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        self._view.resizeColumnsToContents()
        typed_width = self._view.fontMetrics().horizontalAdvance('0') * self.TYPED_COLUMN_CHARS
        for column in (CardOperationsModel.PEER, CardOperationsModel.CATEGORY, CardOperationsModel.DESCRIPTION):
            header.resizeSection(column, max(header.sectionSize(column), typed_width))
        restore_columns(self._view, Setup.COLUMNS_STATE_PREFIX)

    # The size the user left the dialog at, or - the first time - one that shows the whole table without a
    # horizontal scroll bar, capped at the screen it opens on so that a wide table can't push it off the desktop.
    def _restore_geometry(self):
        stored = JalSettings().getStr(self.GEOMETRY_KEY)
        if stored:
            self.restoreGeometry(base64.decodebytes(stored.encode('utf-8')))
            return
        self.layout().activate()   # the viewport has no width of its own until the layout has been applied
        around_the_table = self.width() - self._view.viewport().width()
        available = self.screen().availableGeometry()
        self.resize(min(self._view.horizontalHeader().length() + around_the_table,
                        int(available.width() * 0.9)), self.height())
        center_window(self)

    @Slot()
    def updateButtons(self):
        self._buttons.button(QDialogButtonBox.Ok).setEnabled(self._model.is_complete())

    # Both exits go through close() rather than accept()/reject(): closeEvent() is what stores the window geometry
    # and the column layout, and QDialog.accept() would hide the dialog without ever sending a close event.
    @Slot()
    def onDialogAccept(self):
        self.setResult(QDialog.Accepted)
        self.close()

    @Slot()
    def onDialogReject(self):
        self.setResult(QDialog.Rejected)
        self.close()

    @Slot()
    def closeEvent(self, event):
        JalSettings().setValue(self.GEOMETRY_KEY, base64.encodebytes(self.saveGeometry().data()).decode('utf-8'))
        save_columns(self, Setup.COLUMNS_STATE_PREFIX)
        event.accept()   # deliberately not QDialog.closeEvent(), which would reject the dialog on the way out

    def decisions(self) -> list:
        return self._model.decisions()
