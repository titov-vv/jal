from PySide6.QtCore import Qt, Slot, QAbstractTableModel, QModelIndex, QSortFilterProxyModel
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QHeaderView
from jal.constants import Setup
from jal.db.accruals import Accruals, FoldedAccruals
from jal.db.ledger import Ledger
from jal.db.helpers import localize_decimal, localize_compact_amount
from jal.db.operations import LedgerTransaction
from jal.db.operation_search import OperationSearch
from jal.db.tax_override import JalTaxOverride
from jal.db.portfolio import JalPortfolio
from jal.db.tag import JalTag
from jal.db.clock import today_finish
from jal.db.display_format import ts2dt
from jal.widgets.helpers import date_column_width, restore_columns, grid_row_height
from jal.widgets.delegates import ColoredAmountsDelegate, TickerIconsDelegate, TransactionTieDelegate, \
    long_fraction, ROW_LINES_ROLE, TRANSACTION_ROLE, TAX_OVERRIDE_ROLE, PORTFOLIO_ROLE, FEE_VALUE_ROLE
from jal.widgets.operation_icons import operation_icon
from jal.widgets.theme import Theme, Meaning
from jal.db.cache import UniversalCache

#-----------------------------------------------------------------------------------------------------------------------
# Moves each part right under the first part of its operation within the same second, for display only: the
# sequence orders parts before operations, so fees of simultaneous operations would follow all of them.
def group_operation_parts(sequence: list) -> list:
    grouped = []
    run = {}   # (otype, oid) -> its parts, in the order of the operations' first parts in this second
    for row in sequence:
        if run and row['timestamp'] != next(iter(run.values()))[0]['timestamp']:
            grouped += [x for parts in run.values() for x in parts]
            run = {}
        run.setdefault((row['otype'], row['oid']), []).append(row)
    grouped += [x for parts in run.values() for x in parts]
    return grouped

#-----------------------------------------------------------------------------------------------------------------------

class OperationsModel(QAbstractTableModel):
    def __init__(self, parent_view):
        super().__init__(parent_view)
        self._columns = [self.tr("Timestamp"), self.tr("Account"), self.tr("Notes"),
                         self.tr("Amount"), self.tr("Balance"), self.tr("Currency")]
        self._view = parent_view
        self._amount_delegate = None
        self._total_delegate = None
        self._currency_delegate = None
        self._tie_delegate = None
        self._data = []
        self._sequence = []        # rows of all operations, _data is made of them
        self._folding = False      # accruals are folded by month
        self._opened = set()       # groups of accruals the user has opened, see Accruals.fold()
        self._overridden = set()   # ids of the operations with a tax treatment override
        self._portfolios = {}      # {operation id: portfolio tag id}
        self._operation_texts = None   # {operation id: lower-case text}, read on the first search
        self._day_only = set()         # ids of the operations dated by a day, read together with the texts
        self._search_texts = {}        # {row: lower-case text a search looks in}
        self._cache = UniversalCache()
        self._begin = 0
        self._end = 0
        self._account = 0
        self.prepareData()

    def rowCount(self, parent=None):
        return len(self._data)

    def columnCount(self, parent=None):
        return len(self._columns)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self._columns[section]
        return None

    def get_operation(self, row):
        if (row >= 0) and (row < self.rowCount()):
            return self._data[row]['otype'], self._data[row]['oid']
        else:
            return [0, 0]

    def data(self, index, role=Qt.DisplayRole, field=''):
        row = index.row()
        odata = self._data[row]
        if not index.isValid():
            return None
        operation = self._cache.get_data(self._fetch_single_row_safe_for_deleted, (row,)) # Tuple is required for key
        if role == Qt.DisplayRole:
            return self._cache.get_data(self._fetch_column_text, (row, index.column())) # operation is too heavy to be an argument for caching -> use row id
        if role == Qt.DecorationRole and index.column() == 0:
            return operation_icon(operation)
        if role == TRANSACTION_ROLE:
            number = operation.transaction() if operation is not None else ''
            return [number, odata['timestamp']] if number else None
        if role == TAX_OVERRIDE_ROLE:
            return odata['oid'] in self._overridden
        if role == PORTFOLIO_ROLE:
            return self._portfolios.get(odata['oid'], 0)
        if role == FEE_VALUE_ROLE:
            return self._cache.get_data(self._fetch_fee_value, (row,))
        if role == ROW_LINES_ROLE:
            # How tall this row was made, in lines - so that a column holding fewer values than that puts them on
            # the first lines instead of in the middle of the height the other columns asked for.
            return operation.view_rows()
        if role == Qt.DecorationRole and index.column() == 5:
            # Not a picture but the listings its lines name - the column is painted by TickerIconsDelegate, which
            # needs one icon per line and can only get them from the operation that wrote the lines.
            return operation.value_currency_icons()
        if role == Qt.FontRole:
            # below line isn't related with font, it is put here to be called for each row minimal times (ideally 1)
            if index.column() == 0:
                self._view.setRowHeight(row, grid_row_height(self._view, operation.view_rows()))
            if index.column() == 2 and operation.is_failed():
                font = QFont(self._view.font())
                font.setStrikeOut(True)   # what it tried to do never happened; what it cost still did
                return font
            return self._view.font()
        if role == Qt.ForegroundRole and self._view.isEnabled():
            if index.column() == 4 and operation.reconciled():
                return Theme.text(Meaning.INFO)
            if index.column() <= 2 and 'inside' in odata:   # an accrual under its opened row
                return Theme.text(Meaning.MUTED)
        if role == Qt.ToolTipRole:
            if index.column() <= 2:
                lines = [operation.name()] if index.column() == 0 else []
                if odata['oid'] in self._overridden:
                    lines += [self.tr("Tax treatment:"), JalTaxOverride.describe(odata['oid'])]
                if odata['oid'] in self._portfolios:
                    lines += [self.tr("Portfolio: ") + JalTag(self._portfolios[odata['oid']]).name()]
                return "\n".join(lines) if lines else None
            elif index.column() == 3 or index.column() == 4:
                # The cell rounds an amount to two decimals and writes a smaller one in compact form, so the exact
                # number is only here. It is named with the listing of its own line, as the Currency column is.
                data = self.data_text(operation, index.column())
                if any([long_fraction(x) for x in data]):
                    symbols = operation.value_currency().split('\n')
                    lines = [' '.join([localize_decimal(value), symbols[i] if i < len(symbols) else ''])
                             for i, value in enumerate(data)]
                    return '\n'.join([line.strip() for line in lines])
        if role == Qt.TextAlignmentRole:
            if index.column() == 3 or index.column() == 4:
                return int(Qt.AlignRight | Qt.AlignVCenter)
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        if role == Qt.UserRole:  # return underlying data for given field extra parameter
            return odata[field]

    def _fetch_column_text(self, row_id: int, column_id: int):
        operation = self._cache.get_data(self._fetch_single_row_safe_for_deleted, (row_id,)) # Tuple is required
        return self.data_text(operation, column_id)

    def _fetch_fee_value(self, row_id: int) -> str:
        operation = self._cache.get_data(self._fetch_single_row_safe_for_deleted, (row_id,))
        value = operation.fee_value() if operation is not None else None
        return f"≈ {localize_compact_amount(value[0])} {value[1]}" if value is not None else ''

    def data_text(self, operation: LedgerTransaction, column):
        if column == 0:
            if isinstance(operation, FoldedAccruals):
                return operation.date_text()
            date_time = ts2dt(operation.timestamp(), operation.timestamp_is_day())
            if operation.number() and operation.type() != LedgerTransaction.Transfer:  # Transfer is 1-liner
                date_time += f"\n# {operation.number()}"
            return date_time
        elif column == 1:
            if operation.asset_name() and operation.type() != LedgerTransaction.Transfer \
                    and not operation.is_fee_row():
                return operation.account_name() + "\n" + operation.asset_name()
            else:
                return operation.account_name()
        elif column == 2:
            return operation.description()
        elif column == 3:
            return operation.value_change()
        elif column == 4:
            return operation.value_total()
        elif column == 5:
            return operation.value_currency()
        else:
            raise RuntimeError("Unexpected column number")

    def configureView(self):
        self._view.setColumnWidth(0, date_column_width(self._view, icon=True))
        self._view.setColumnWidth(1, 300)
        self._view.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self._amount_delegate = ColoredAmountsDelegate(self._view)
        self._total_delegate = ColoredAmountsDelegate(self._view, colors=False, signs=False)
        self._currency_delegate = TickerIconsDelegate(self._view)
        self._tie_delegate = TransactionTieDelegate(self._view)
        for column in (0, 1, 2):                                          # Timestamp, Account, Notes
            self._view.setItemDelegateForColumn(column, self._tie_delegate)
        self._view.setItemDelegateForColumn(3, self._amount_delegate)     # Amount
        self._view.setItemDelegateForColumn(4, self._total_delegate)      # Balance
        self._view.setItemDelegateForColumn(5, self._currency_delegate)   # Currency
        self._view.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)  # row size is adjusted in data() method
        restore_columns(self._view, Setup.COLUMNS_STATE_PREFIX, dates=[0])

    @Slot()
    def setAccount(self, account_id):
        if self._account != account_id:
            self._account = account_id
            self.prepareData()

    def getAccount(self):
        return self._account

    @Slot()
    def setDateRange(self, start, end=0):
        self._begin = start
        if end:
            self._end = end
        else:
            self._end = today_finish()
        self.prepareData()

    def update(self):
        self.prepareData()

    # Re-reads the list, keeping the selected operation selected wherever it has moved
    @Slot()
    def refresh(self):
        self._keep_selection(self.prepareData)

    def _keep_selection(self, update):
        idx = self._view.selectionModel().selection().indexes()
        idx = idx[0] if idx else QModelIndex()  # Take first selected or empty index
        if self._view.model() != self:          # View uses some proxy model
            idx = self._view.model().mapToSource(idx)
        selected = self._data[idx.row()] if idx.isValid() else None
        update()
        row = self._row_of(selected) if selected else -1
        idx = self.index(row, idx.column()) if row >= 0 else QModelIndex()
        if self._view.model() != self:
            idx = self._view.model().mapFromSource(idx)
        self._view.setCurrentIndex(idx)

    # Row that shows what the given one did: the operation's part, or its first part if that part is gone, or the row
    # it is folded into; -1 if there is none
    def _row_of(self, row: dict) -> int:
        if 'group' in row:
            return next((i for i, x in enumerate(self._data) if x.get('group') == row['group']), -1)
        rows = [i for i, x in enumerate(self._data) if x['otype'] == row['otype'] and x['oid'] == row['oid']]
        if not rows:
            rows = [i for i, x in enumerate(self._data) if any(y['oid'] == row['oid'] for y in x.get('accruals', []))]
        return next((i for i in rows if self._data[i]['opart'] == row['opart']), rows[0] if rows else -1)

    # True if the row stands for several accruals and isn't an operation
    def is_folded(self, row: int) -> bool:
        return 0 <= row < len(self._data) and 'group' in self._data[row]

    def setFolding(self, folding: bool):
        if folding != self._folding:
            self._folding = folding
            self._keep_selection(self._show_sequence)

    # Opens or closes the row of accruals and returns its new position
    def toggle_folded(self, row: int) -> int:
        folded = self._data[row]
        self._opened ^= {folded['group']}
        self._show_sequence()
        return self._row_of(folded)

    def prepareData(self):
        self._sequence = group_operation_parts(Ledger.get_operations_sequence(self._begin, self._end, self._account))
        self._overridden = JalTaxOverride.operation_ids()
        self._portfolios = JalPortfolio.assignments()
        self._operation_texts = None
        self._show_sequence()

    def _show_sequence(self):
        self.beginResetModel()
        self._data = Accruals.fold(self._sequence, self._begin, self._end, self._opened) if self._folding \
            else self._sequence
        self._search_texts = {}
        self._cache.clear_cache()
        self.endResetModel()

    # Lower-case text of the row a search looks in: its date and portfolio and the texts of its operation
    def search_text(self, row) -> str:
        if row not in self._search_texts:
            if self._operation_texts is None:
                self._operation_texts = OperationSearch.texts(self._begin, self._end)
                self._day_only = OperationSearch.day_only()
            odata = self._data[row]
            oid = odata['oid']
            texts = [ts2dt(odata['timestamp'], oid in self._day_only), self._operation_texts.get(oid, '')]
            if oid in self._portfolios:
                texts.append(JalTag(self._portfolios[oid]).name().casefold())
            self._search_texts[row] = "\n".join(texts)
        return self._search_texts[row]

    # Re-reads which operations have a tax treatment override and repaints the columns that show it
    def refresh_tax_overrides(self):
        self._overridden = JalTaxOverride.operation_ids()
        if self._data:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._data) - 1, 2))

    def delete_rows(self, rows):
        for row in rows:
            if (row >= 0) and (row < len(self._data)) and not self.is_folded(row):
                try:
                    LedgerTransaction.get_operation(self._data[row]['otype'], self._data[row]['oid'], self._data[row]['opart']).delete()
                except IndexError as e:   # If row is already deleted (for example by another reference from 'opart')
                    if str(e) == LedgerTransaction.NoOpException:
                        pass
        self.prepareData()

    def assign_tag_to_rows(self, rows, tag_id):
        for row in rows:
            if (row >= 0) and (row < len(self._data)) and not self.is_folded(row):
                LedgerTransaction.get_operation(self._data[row]['otype'], self._data[row]['oid'],self._data[row]['opart']).assign_tag(tag_id)
        self.prepareData()

    def _fetch_single_row_safe_for_deleted(self, row):
        odata = self._data[row]
        if self.is_folded(row):
            return FoldedAccruals(odata['accruals'], odata['group'] in self._opened)
        try:
            return LedgerTransaction.get_operation(odata['otype'], odata['oid'], odata['opart'])
        except IndexError as e:   # If row is already deleted (for example by another reference to the same 'oid' from different 'opart')
            if str(e) == LedgerTransaction.NoOpException:
                return None
            raise e


# ----------------------------------------------------------------------------------------------------------------------
# Keeps the rows whose shown text or referred names contain the search text, ignoring case
class OperationsFilterModel(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = ''

    def setSearch(self, text: str):
        text = text.strip().casefold()
        if text != self._text:
            self._text = text
            self.invalidateRowsFilter()

    def hasSearch(self) -> bool:
        return bool(self._text)

    def filterAcceptsRow(self, source_row, source_parent):
        return not self._text or self._text in self.sourceModel().search_text(source_row)
