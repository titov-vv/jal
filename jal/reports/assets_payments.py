from decimal import Decimal
from functools import partial
from PySide6.QtCore import Qt, Slot, QObject, QAbstractTableModel
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QHeaderView
from jal.constants import Setup
from jal.reports.reports import Reports
from jal.db.operations import AssetPayment, AssetIncome
from jal.db.helpers import localize_decimal
from jal.db.account import JalAccount
from jal.db.asset import JalAsset
from jal.db.portfolio import PortfolioLots
from jal.models.common_models import AccountListModel
from jal.ui.reports.ui_assets_payments_report import Ui_AssetsPaymentsReportWidget
from jal.widgets.delegates import FloatDelegate, set_grids_metrics
from jal.widgets.mdi import MdiWidget
from jal.widgets.custom.portfolio_combo import PortfolioCombo
from jal.db.display_format import ts2dt
from jal.widgets.helpers import date_column_width, restore_columns
from jal.widgets.account_dialog import AccountListDialog

JAL_REPORT_CLASS = "AssetsPaymentsReport"

# ----------------------------------------------------------------------------------------------------------------------
class AssetsPaymentsModel(QAbstractTableModel):
    def __init__(self, parent_view):
        super().__init__(parent_view)
        self._columns = [self.tr("Date"), self.tr("Symbol"), self.tr("Asset"), self.tr("Type"),
                         self.tr("Amount"), self.tr("Tax"), self.tr("Note")]
        self._view = parent_view
        self._data = []   # (operation, amount, tax): a portfolio's part of them when one is chosen
        self._account_id = 0
        self._portfolio = None   # a tag id, JalPortfolio.Unassigned or None for every payment
        self._begin = self._end = 0
        self._float_delegate = None
        self._total = Decimal('0')
        self._total_tax = Decimal('0')
        self._currency = ''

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

    def data(self, index, role=Qt.DisplayRole, field=''):
        if role == Qt.DisplayRole:
            return self.data_text(*self._data[index.row()], index.column())

    def data_text(self, dividend, amount, tax, column):
        if column == 0:
            return ts2dt(dividend.timestamp(), dividend.timestamp_is_day())
        if column == 1:
            return dividend.asset().symbol()
        if column == 2:
            return dividend.asset().name()
        if column == 3:
            # Asked of the operation rather than read out of a list indexed by subtype: a subtype number means
            # something only together with the class that declares it, and this report holds both halves of the
            # split payment. A list also ends one entry short of the class the first time a subtype is added.
            return dividend.name()
        if column == 4:
            return amount
        if column == 5:
            return tax
        if column == 6:
            return dividend.note()
        return ''

    def footerData(self, section: int, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            if section == 3 and self._currency:
                return self.tr("Total of payments in {}:").format(self._currency)
            if section == 4:
                return localize_decimal(self._total, precision=2)
            if section == 5:
                return localize_decimal(self._total_tax, precision=2)
            if section == 6 and self._portfolio is not None:
                return self.tr("Shared out by the quantity each portfolio held, for management only")
        elif role == Qt.FontRole:
            font = QFont()
            font.setBold(True)
            return font
        elif role == Qt.TextAlignmentRole:
            if section == 4 or section == 5:
                return Qt.AlignRight | Qt.AlignVCenter
            else:
                return Qt.AlignLeft | Qt.AlignVCenter
        return None

    def updateView(self, account_id, dates, portfolio=None):
        update = False
        if self._portfolio != portfolio:
            self._portfolio = portfolio
            update = True
        if self._account_id != account_id:
            self._account_id = account_id
            update = True
        if self._begin != dates[0]:
            self._begin = dates[0]
            update = True
        if self._end != dates[1]:
            self._end = dates[1]
            update = True
        if update:
            self.prepareData()
            self.configureView()

    def prepareData(self):
        self.beginResetModel()
        dividends = AssetPayment.get_list(self._account_id) + AssetIncome.get_list(self._account_id)
        dividends.sort(key=lambda x: x.timestamp())
        dividends = [x for x in dividends if self._begin <= x.timestamp() <= self._end]
        if self._portfolio is None:
            self._data = [(x, x.amount(), x.tax()) for x in dividends]
        else:
            parts = [(x, PortfolioLots.payment_parts(x).get(self._portfolio)) for x in dividends]
            self._data = [(x, *part) for x, part in parts if part is not None]
        # An asset income's amount is a quantity of that asset, so only payments in money are totalled
        self._total = sum([x[1] for x in self._data if isinstance(x[0], AssetPayment)], Decimal('0'))
        self._total_tax = sum([x[2] for x in self._data], Decimal('0'))
        self._currency = JalAsset(JalAccount(self._account_id).currency()).symbol() if self._account_id else ''
        self.endResetModel()

    def configureView(self):
        self._float_delegate = FloatDelegate(2, allow_tail=False)
        self._view.setItemDelegateForColumn(4, self._float_delegate)
        self._view.setItemDelegateForColumn(5, self._float_delegate)
        self._view.setColumnWidth(0, date_column_width(self._view))
        self._view.setColumnWidth(2, 200)
        if self._view.horizontalHeader().count():  # Next line crashes if there are no columns (count==0)
            self._view.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        restore_columns(self._view, Setup.COLUMNS_STATE_PREFIX, dates=[0])

# ----------------------------------------------------------------------------------------------------------------------
class AssetsPaymentsReport(QObject):
    def __init__(self):
        super().__init__()
        self.name = self.tr("Assets' pay&ments")
        self.window_class = "AssetsPaymentsReportWindow"

# ----------------------------------------------------------------------------------------------------------------------
class AssetsPaymentsReportWindow(MdiWidget):
    def __init__(self, parent: Reports, settings: dict = None):
        super().__init__(parent.mdi_area())
        self.ui = Ui_AssetsPaymentsReportWidget()
        self.ui.setupUi(self)
        set_grids_metrics(self)
        self.ui.ReportAccountEdit.setup_selector(AccountListModel, AccountListDialog, self)
        self.ui.ReportAccountEdit.name.setPlaceholderText(self.tr("Choose an account"))   # empty until one is chosen
        self._parent = parent
        self.name = self.tr("Assets' payments")

        self.payments_model = AssetsPaymentsModel(self.ui.ReportTableView)
        self.ui.ReportTableView.setModel(self.payments_model)

        self.connect_signals_and_slots()

    def connect_signals_and_slots(self):
        self.ui.ReportAccountEdit.changed.connect(self.updateReport)
        self.ui.ReportRange.changed.connect(self.updateReport)
        self.ui.PortfolioCombo.currentIndexChanged.connect(self.updateReport)
        self.ui.SaveButton.pressed.connect(partial(self._parent.save_report, self.name, self.ui.ReportTableView.model()))

    @Slot()
    def updateReport(self):
        portfolio = self.ui.PortfolioCombo.selected()
        if portfolio is not None:
            PortfolioCombo.prepare_lots(self)
        self.ui.ReportTableView.model().updateView(account_id=self.ui.ReportAccountEdit.selected_id,
                                                   dates=self.ui.ReportRange.getRange(), portfolio=portfolio)
