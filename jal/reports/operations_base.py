# Base classes for Category, Tag and Peer reports
from decimal import Decimal
from functools import partial
from PySide6.QtCore import Qt, Slot, QAbstractTableModel
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QHeaderView
from jal.constants import Setup
from jal.db.asset import JalAsset
from jal.db.account import JalAccount
from jal.db.category import JalCategory
from jal.db.tag import JalTag
from jal.db.peer import JalPeer
from jal.db.helpers import localize_decimal
from jal.db.operations import LedgerTransaction
from jal.db.display_format import ts2dt
from jal.reports.reports import Reports
from jal.widgets.helpers import date_column_width, restore_columns, TableSelectionRestorer
from jal.widgets.delegates import ColoredAmountsDelegate, set_grids_metrics
from jal.widgets.mdi import MdiWidget
from jal.widgets.operation_icons import operation_icon


# ----------------------------------------------------------------------------------------------------------------------
# The operations of one item: a peer, a tag or a category. A descendant gives the operations and the title of their total
class ReportOperationsModel(QAbstractTableModel):
    # hidden_column is the one that would repeat the chosen item in every row
    def __init__(self, parent_view, hidden_column: int):
        super().__init__(parent_view)
        self._columns = [self.tr("Timestamp"), self.tr("Account"), self.tr("Peer"), self.tr("Category"), self.tr("Tag"),
                         self.tr("Notes"), self.tr("Amount"), self.tr("Currency")]
        self._view = parent_view
        self._hidden = hidden_column
        self._amount_delegate = None
        self._data = []
        self._item_id = 0
        self._begin = 0
        self._end = 0
        self._total = Decimal('0')
        self._total_currency = 0
        self._total_currency_name = ''
        self._bold_font = QFontDatabase.systemFont(QFontDatabase.GeneralFont)
        self._bold_font.setBold(True)
        self.prepareData()

    # Rows of the ledger that belong to the chosen item and period
    def _operations(self) -> list:
        raise NotImplementedError

    def _total_title(self) -> str:
        raise NotImplementedError

    def rowCount(self, parent=None):
        return len(self._data)

    def columnCount(self, parent=None):
        return len(self._columns)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self._columns[section]
        return None

    def headerWidth(self, section):
        return self._view.horizontalHeader().sectionSize(section)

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
        try:
            operation = LedgerTransaction().get_operation(odata['otype'], odata['oid'], odata['opart'])
        except IndexError as e:
            if str(e) == LedgerTransaction.NoOpException:
                return None
            raise e
        if role == Qt.DisplayRole:
            return self.data_text(operation, index.column(), odata)
        if role == Qt.DecorationRole and index.column() == 0:
            return operation_icon(operation)

    def data_text(self, operation, column, odata):
        if column == 0:
            return ts2dt(operation.timestamp(), operation.timestamp_is_day())
        elif column == 1:
            return operation.account_name()
        elif column == 2:
            return JalPeer(operation.peer()).name()
        elif column == 3:
            return JalCategory(odata['category_id']).name()
        elif column == 4:
            return JalTag(odata['tag_id']).name()
        elif column == 5:
            return operation.description(part_only=True)
        elif column == 6:
            return operation.value_change(part_only=True)
        elif column == 7:
            return operation.value_currency()
        else:
            raise RuntimeError("Unexpected column number")

    # Is used by view to display footer Title, Total amount and Total currency with right font and alignment in columns 5-7
    def footerData(self, section: int, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            if section == 5:
                return self._total_title()
            elif section == 6:
                return localize_decimal(self._total, precision=2)
            elif section == 7:
                return self._total_currency_name
        elif role == Qt.FontRole:
            return self._bold_font
        elif role == Qt.TextAlignmentRole:
            if section == 6:
                return Qt.AlignRight | Qt.AlignVCenter
            return Qt.AlignLeft | Qt.AlignVCenter
        return None

    def configureView(self):
        self._view.setColumnWidth(0, date_column_width(self._view, icon=True))
        self._view.setColumnWidth(1, 150)
        self._view.setColumnWidth(2, 150)
        self._view.setColumnWidth(3, 150)
        self._view.setColumnWidth(4, 150)
        self._view.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self._amount_delegate = ColoredAmountsDelegate(self._view)
        self._view.setItemDelegateForColumn(6, self._amount_delegate)
        self._view.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)  # row size is adjusted in data() method
        self._view.setColumnHidden(self._hidden, True)
        restore_columns(self._view, Setup.COLUMNS_STATE_PREFIX, dates=[0])

    # Triggers view update if display parameters were changed ('update' is for the ones that only a descendant has)
    def updateView(self, item_id: int, dates_range: tuple, total_currency_id: int, update: bool = False):
        if self._item_id != item_id:
            self._item_id = item_id
            update = True
        if self._begin != dates_range[0]:
            self._begin = dates_range[0]
            update = True
        if self._end != dates_range[1]:
            self._end = dates_range[1]
            update = True
        if self._total_currency != total_currency_id:
            self._total_currency = total_currency_id
            self._total_currency_name = JalAsset(total_currency_id).symbol()
            update = True
        if update:
            self.prepareData()
            self.configureView()

    # Re-reads the list after a rebuild; the selected operation stays selected while it is still listed
    def refresh(self):
        rows = self._view.selectionModel().selectedRows()
        selected = (self._data[rows[0].row()]['otype'], self._data[rows[0].row()]['oid']) if rows else None
        self.prepareData()
        for row, line in enumerate(self._data):
            if (line['otype'], line['oid']) == selected:
                self._view.selectRow(row)
                break

    def prepareData(self):
        self.beginResetModel()
        self._data = self._operations()
        self._total = Decimal('0')
        for line in self._data:
            account_currency = JalAccount(line['account_id']).currency()
            amount = -Decimal(line['amount'])
            if account_currency == self._total_currency:
                self._total += amount
            else:
                self._total += amount * JalAsset(account_currency).quote(line['timestamp'], self._total_currency)[1]
        self.endResetModel()


# ----------------------------------------------------------------------------------------------------------------------
# The window of a report: a selector of the item, the list of its operations and the details of the selected one.
# A descendant sets its 'name' and then calls show_operations().
class OperationsReportWindow(MdiWidget):
    def __init__(self, parent: Reports, ui, model_class):
        super().__init__(parent.mdi_area())
        self.ui = ui
        self.ui.setupUi(self)
        set_grids_metrics(self)
        self._parent = parent
        self._selector = None
        self._selection_restorer = None
        self.model = model_class(self.ui.ReportTableView)
        self.ui.ReportTableView.setModel(self.model)
        self.ui.TotalCurrencyCombo.setIndex(JalAsset.get_base_currency())
        self.model.configureView()

    # 'selector' chooses among the items of 'selector_model' with the given dialog. 'item_key' names the item
    # in 'settings' that the report is opened with; there are no settings if it is opened from the menu.
    def show_operations(self, selector, selector_model, selector_dialog, item_key: str, settings: dict = None):
        self._selector = selector
        self._selector.setup_selector(selector_model, selector_dialog, self)
        if settings is not None:
            self.ui.ReportRange.setRange(settings['begin_ts'], settings['end_ts'])
            self._selector.selected_id = settings[item_key]
            if 'currency_id' in settings:
                self.ui.TotalCurrencyCombo.setIndex(settings['currency_id'])
        self.connect_signals_and_slots()
        self.updateReport()

    def connect_signals_and_slots(self):
        self.ui.ReportRange.changed.connect(self.updateReport)
        self._selector.changed.connect(self.updateReport)
        self.ui.TotalCurrencyCombo.changed.connect(self.updateReport)
        self._selection_restorer = TableSelectionRestorer(self.ui.ReportTableView)
        self.ui.ReportTableView.selectionModel().selectionChanged.connect(self.onOperationSelect)
        self.ui.OperationDetails.dbUpdated.connect(self._parent.dbUpdated)
        self.ui.SaveButton.pressed.connect(partial(self._parent.save_report, self.name, self.model))

    def refresh(self):
        self.model.refresh()

    # What the model shows, as arguments of its updateView()
    def _parameters(self) -> dict:
        return {'item_id': self._selector.selected_id, 'dates_range': self.ui.ReportRange.getRange(),
                'total_currency_id': self.ui.TotalCurrencyCombo.selected_id}

    @Slot()
    def updateReport(self):
        self.model.updateView(**self._parameters())

    @Slot()
    def onOperationSelect(self, selected, deselected):
        if self._selection_restorer.busy():
            return
        idx = selected.indexes()
        if idx:
            operation_type, oid = self.model.get_operation(idx[0].row())
            shown = self.ui.OperationDetails.show_operation(operation_type, oid)
        else:
            shown = self.ui.OperationDetails.show_operation(LedgerTransaction.NA, 0)
        if not shown:
            self._selection_restorer.restore(deselected)   # the user chose to stay with the unsaved operation
