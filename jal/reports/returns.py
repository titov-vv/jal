from __future__ import annotations
from collections import namedtuple
from decimal import Decimal

from PySide6.QtCore import Qt, Signal, Slot, QObject, QAbstractTableModel
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QHeaderView
from jal.constants import AccountStatus
from jal.ui.reports.ui_returns_report import Ui_ReturnsReportWidget
from jal.reports.net_worth import GroupBy, Step, account_group, account_group_name, account_group_title, \
    history_points, rounded
from jal.reports.reports import Reports
from jal.db.account import JalAccount
from jal.db.asset import JalAsset
from jal.db.clock import local_datetime, today_finish
from jal.db.helpers import localize_decimal
from jal.db.net_worth import NetWorthHistory
from jal.db.portfolio import JalPortfolio
from jal.db.returns import InvestmentReturns
from jal.db.tag import JalTag
from jal.db.valuation import ValuationGaps
from jal.widgets.custom.legend_filter import color_mark
from jal.widgets.custom.portfolio_combo import PortfolioCombo
from jal.widgets.delegates import FloatDelegate, set_grids_metrics
from jal.widgets.helpers import ts2d
from jal.widgets.mdi import MdiWidget
from jal.widgets.theme import Theme, Meaning

JAL_REPORT_CLASS = "ReturnsReport"


# How often the value is taken for the chart: a line of up to about 60 points, or of months for a long period
def chart_step(begin: int, end: int) -> int:
    days = local_datetime(begin).date().daysTo(local_datetime(end).date())
    return Step.Day if days <= 62 else Step.Week if days <= 420 else Step.Month


# ----------------------------------------------------------------------------------------------------------------------
# What investing accounts earned: a row for all of them and one per group, the most valuable first. The chart and the
# summary are about one of the rows.
class ReturnsModel(QAbstractTableModel):
    historyChanged = Signal()   # the chart has to show another row
    Row = namedtuple('Row', ['key', 'name', 'owner_ids', 'result', 'percent', 'yearly'])
    TOTAL = 'total'
    NAME, START, PUT_IN, TAKEN_OUT, END, EARNED, PERCENT, YEARLY = range(8)
    MEASURED_ROWS = 50          # rows that set the width of the columns

    def __init__(self, parent_view):
        super().__init__(parent_view)
        self._view = parent_view
        self._returns = None
        self._points = []
        self._accounts = []
        self._currency_name = ''
        self._group_by = GroupBy.Account
        self._securities_only = False
        self._rows = []
        self._chosen = 0        # number of the row in the chart
        self._history = []      # (value, money put in) of the chosen row at every point
        self._bold = QFont()
        self._bold.setBold(True)
        self._float_delegate = FloatDelegate(2, allow_tail=False, empty_zero=True, parent=parent_view)
        self._change_delegate = FloatDelegate(2, allow_tail=False, colors=True, parent=parent_view)
        self._percent_delegate = FloatDelegate(2, allow_tail=False, colors=True, percent=True, parent=parent_view)

    # 'returns' are calculated for 'accounts' at 'points'
    def setReturns(self, returns: InvestmentReturns, points: list, accounts: list, currency_name: str) -> None:
        self._returns, self._points, self._accounts, self._currency_name = returns, points, accounts, currency_name

    # Fills the rows; the same row stays chosen if it is still there
    def show(self, group_by: int, securities_only: bool, before_taxes: bool) -> None:
        chosen = self._rows[self._chosen].key if self._rows and group_by == self._group_by else self.TOTAL
        self.beginResetModel()
        self._group_by, self._securities_only = group_by, securities_only
        self._rows, self._chosen = [], 0
        if self._points:
            self._returns.measure(securities_only, before_taxes, by_portfolio=group_by == GroupBy.Portfolio)
            self._rows = self._portfolio_rows() if group_by == GroupBy.Portfolio else self._account_rows()
            if self._rows:
                everything = [x for row in self._rows for x in row.owner_ids]
                self._rows.insert(0, self._row(self.TOTAL, self.tr("Total"), everything))
        self._chosen = next((i for i, x in enumerate(self._rows) if x.key == chosen), 0)
        self._load_history()
        self.endResetModel()
        self.configureView()

    def _account_rows(self) -> list:
        groups = {}
        for account in self._accounts:
            groups.setdefault(account_group(account, self._group_by), []).append(account.id())
        rows = [self._row(key, account_group_name(key, self._group_by) or self.tr("No tag"), ids)
                for key, ids in groups.items()]
        return self._sorted([x for x in rows if not x.result.is_empty()])

    # Lots without a portfolio always have a row, the last one
    def _portfolio_rows(self) -> list:
        rows = [self._row(x, JalTag(x).name(), [x]) for x in self._returns.portfolios() if x != JalPortfolio.Unassigned]
        rows = self._sorted([x for x in rows if not x.result.is_empty()])
        return rows + [self._row(JalPortfolio.Unassigned, self.tr("Unassigned"), [JalPortfolio.Unassigned])]

    @staticmethod
    def _sorted(rows: list) -> list:
        return sorted(rows, key=lambda x: (-x.result.end_value, -x.result.put_in, x.name))

    # The rates take a while to find, so they are kept
    def _row(self, key, name: str, owner_ids: list) -> Row:
        result = self._returns.result(owner_ids)
        return self.Row(key, name, owner_ids, result, result.percent(), result.yearly())

    # ------------------------------------------------------------------------------------------------------------------
    def chosen(self) -> int:
        return self._chosen

    def choose(self, row: int) -> None:
        if row != self._chosen and 0 <= row < len(self._rows):
            self._chosen = row
            self._load_history()
            self.historyChanged.emit()

    def _load_history(self) -> None:
        self._history = self._returns.history(self._rows[self._chosen].owner_ids) if self._rows else []

    # What the chart draws: (value, money put in) of every point, what was there at the start is money put in
    def history(self) -> list:
        return self._history

    def line_colors(self) -> tuple:
        return Theme.series(0), Theme.text(Meaning.MUTED)

    def points_count(self) -> int:
        return len(self._history)

    def date(self, point: int) -> str:
        return ts2d(self._points[point])

    def tooltip(self, point: int, _key=None) -> str:
        value, money = self._history[point]
        return '\n'.join([f"{self._subject()}, {self.date(point)}",
                          self.tr("Value: {} {}").format(localize_decimal(value, 2), self._currency_name),
                          self.tr("Money put in: {}").format(localize_decimal(money, 2)),
                          self.tr("Earned since {}: {}").format(self.date(0), localize_decimal(value - money, 2, sign=True))])

    # ------------------------------------------------------------------------------------------------------------------
    # The answer in one sentence, and where it comes from in another one
    def summary(self) -> tuple:
        if not self._rows:
            return self.tr("There were no investments in this period"), ''
        row = self._rows[self._chosen]
        result = row.result
        text = self.tr("{}: earned {} {} from {} to {}") if result.earned >= 0 else self.tr("{}: lost {} {} from {} to {}")
        headline = text.format(self._subject(), rounded(abs(result.earned)), self._currency_name,
                               self.date(0), self.date(-1))
        if row.yearly is not None:
            headline += ", " + self.tr("{} % a year").format(localize_decimal(row.yearly, 1, percent=True, sign=True))
        elif row.percent is not None:
            headline += ", " + self.tr("{} % of the money in").format(localize_decimal(row.percent, 1, percent=True, sign=True))
        moved = self.tr("{} put in, {} taken out, {} at the end").format(
            rounded(result.put_in), rounded(result.taken_out), rounded(result.end_value))
        if result.start_value:
            moved = self.tr("{} at the start").format(rounded(result.start_value)) + ", " + moved
        return headline, moved

    def _subject(self) -> str:
        row = self._rows[self._chosen]
        if row.key == self.TOTAL:
            return self.tr("All securities") if self._securities_only else self.tr("All investing accounts")
        if self._group_by == GroupBy.Portfolio or not self._securities_only:
            return row.name
        return self.tr("{}, securities only").format(row.name)

    # ------------------------------------------------------------------------------------------------------------------
    def rowCount(self, parent=None):
        return len(self._rows)

    def columnCount(self, parent=None):
        return self.YEARLY + 1

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation != Qt.Horizontal:
            return None
        if role == Qt.DecorationRole and section in (self.END, self.PUT_IN):    # they name the lines of the chart
            return color_mark(self.line_colors()[0 if section == self.END else 1])
        if role == Qt.ToolTipRole:
            return self._meaning(section)
        if role == Qt.DisplayRole:
            return [account_group_title(self._group_by), self.tr("At start"), self.tr("Put in"), self.tr("Taken out"),
                    self.tr("At end"), self.tr("Earned") + ", " + self._currency_name, self.tr("Earned, % of money in"),
                    self.tr("Return, % a year")][section]
        return None

    def _meaning(self, column: int):
        if column == self.PUT_IN:
            return self.tr("Cost of what was bought or moved in, with fees") if self._securities_only \
                else self.tr("Money and assets that came from outside, pay among them")
        if column == self.TAKEN_OUT:
            return self.tr("Proceeds of sales, dividends and interest, and assets moved out") if self._securities_only \
                else self.tr("Money and assets that went outside, spending among them")
        return {
            self.EARNED: self.tr("What is at the end and was taken out, less what was at the start and was put in"),
            self.PERCENT: self.tr("What was earned to the most money that was in at once"),
            self.YEARLY: self.tr("The yearly interest that would give the same on the same money and dates (XIRR)")
        }.get(column)

    def headerWidth(self, section):
        return self._view.horizontalHeader().sectionSize(section)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row, column = self._rows[index.row()], index.column()
        if role == Qt.DisplayRole:
            result = row.result
            return [row.name, result.start_value, result.put_in, result.taken_out, result.end_value, result.earned,
                    row.percent, row.yearly][column]
        if role == Qt.FontRole and (index.row() == 0 or column == self.YEARLY):
            return self._bold
        if role == Qt.ToolTipRole:
            return self._cell_tooltip(row, column)
        return None

    def _cell_tooltip(self, row: Row, column: int):
        result = row.result
        if column == self.NAME and self._group_by == GroupBy.Portfolio and row.key == JalPortfolio.Unassigned:
            return self.tr("Lots that have no portfolio, and payments for what was in no lot")
        if column in (self.PUT_IN, self.TAKEN_OUT) and round(result.correction, 2):
            return self.tr("Currencies exchanged between the accounts count at the rate really paid, not at the "
                           "official one: {} {}").format(localize_decimal(result.correction, 2, sign=True), self._currency_name)
        if column == self.YEARLY and row.yearly is None:
            return self.tr("No single yearly rate fits this money") if result.is_long_enough() \
                else self.tr("The money was in for too short a time to tell a yearly rate")
        if column == self.PERCENT and row.percent is not None:
            return self.tr("The most money that was in at once: {} {}").format(localize_decimal(result.most_money, 2),
                                                                             self._currency_name)
        return None

    def configureView(self):
        for column in range(self.columnCount()):
            delegate = self._float_delegate if column else None
            if column == self.EARNED:
                delegate = self._change_delegate
            if column in (self.PERCENT, self.YEARLY):
                delegate = self._percent_delegate
            self._view.setItemDelegateForColumn(column, delegate)
        self._view.horizontalHeader().setResizeContentsPrecision(self.MEASURED_ROWS)
        self._view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)


# ----------------------------------------------------------------------------------------------------------------------
class ReturnsReport(QObject):
    def __init__(self):
        super().__init__()
        self.name = self.tr("&Returns")
        self.window_class = "ReturnsReportWindow"


# ----------------------------------------------------------------------------------------------------------------------
class ReturnsReportWindow(MdiWidget):
    def __init__(self, parent: Reports, settings: dict = None):
        super().__init__(parent.mdi_area())
        self.ui = Ui_ReturnsReportWidget()
        self.ui.setupUi(self)
        set_grids_metrics(self)
        self._parent = parent
        self.name = self.tr("Returns")
        self._shown = None       # the period and the currency that are displayed
        self._count = 0          # the item of CountCombo that was chosen for accounts
        for group_by in (GroupBy.Account, GroupBy.AccountType, GroupBy.Tag, GroupBy.Currency,
                         GroupBy.Portfolio):
            self.ui.GroupCombo.addItem(account_group_title(group_by), group_by)
        self.ui.CountCombo.addItem(self.tr("Whole accounts"), False)
        self.ui.CountCombo.addItem(self.tr("Securities only"), True)
        self.ui.CurrencyCombo.setIndex(JalAsset.get_base_currency())
        self.model = ReturnsModel(self.ui.ReportTableView)
        self.ui.ReportTableView.setModel(self.model)
        self.ui.ChartView.setModel(self.model)
        self.connect_signals_and_slots()
        self.updateReport()

    def connect_signals_and_slots(self):
        self.ui.ReportRange.changed.connect(self.updateReport)
        self.ui.CurrencyCombo.changed.connect(self.updateReport)
        self.ui.GroupCombo.currentIndexChanged.connect(self.onGroupChange)
        self.ui.CountCombo.currentIndexChanged.connect(self.updateView)
        self.ui.BeforeTaxesCheck.toggled.connect(self.updateView)
        self.ui.ReportTableView.selectionModel().currentRowChanged.connect(self.onRowChange)
        self.ui.SaveButton.pressed.connect(lambda: self._parent.save_report(self.name, self.model))
        self.ui.SaveChartButton.pressed.connect(lambda: self._parent.save_chart(self.ui.ChartView))

    def refresh(self):
        self.refresh_when_shown(self.updateReport)

    # Calculates values of the accounts anew
    @Slot()
    def updateReport(self):
        begin, end = self.ui.ReportRange.getRange()
        currency_id = self.ui.CurrencyCombo.selected_id
        accounts = JalAccount.get_all_accounts(investing_only=True, min_status=AccountStatus.Closed, include_hidden=True)
        first, last = NetWorthHistory(accounts).start(), min(end, today_finish())
        points = history_points(begin, last, first, chart_step(max(begin, first), last)) if first else []
        gaps = ValuationGaps()
        returns = InvestmentReturns(accounts, points, currency_id, gaps=gaps)
        if self._parent.calculate(returns.calculate(), returns.work(points)) is None:
            self._restore_controls()      # given up by the user: what is displayed stays
            return
        self._shown = (begin, end, currency_id)
        self.model.setReturns(returns, points, accounts, JalAsset(currency_id).symbol())
        self.updateView()
        self.ui.ValuationNoteLbl.showGaps(gaps)

    # Idle money is in no portfolio, so portfolios count securities only. The choice made for accounts comes back after.
    @Slot()
    def onGroupChange(self):
        by_portfolio = self.ui.GroupCombo.currentData() == GroupBy.Portfolio
        if by_portfolio and self.ui.CountCombo.isEnabled():
            self._count = self.ui.CountCombo.currentIndex()
        self.ui.CountCombo.blockSignals(True)
        self.ui.CountCombo.setCurrentIndex(self.ui.CountCombo.findData(True) if by_portfolio else self._count)
        self.ui.CountCombo.blockSignals(False)
        self.ui.CountCombo.setEnabled(not by_portfolio)
        self.updateView()

    # Displays what is calculated in another way
    @Slot()
    def updateView(self):
        if self._shown is None:
            return
        if self.ui.GroupCombo.currentData() == GroupBy.Portfolio:
            PortfolioCombo.prepare_lots(self)
        self.model.show(self.ui.GroupCombo.currentData(), self.ui.CountCombo.currentData(),
                        self.ui.BeforeTaxesCheck.isChecked())
        self.ui.ReportTableView.selectRow(self.model.chosen())
        self._show_summary()

    @Slot()
    def onRowChange(self, current, _previous):
        if current.isValid():
            self.model.choose(current.row())
            self._show_summary()

    def _show_summary(self) -> None:
        headline, moved = self.model.summary()
        self.ui.HeadlineLbl.setText(headline)
        self.ui.SummaryLbl.setText(moved)

    def _restore_controls(self) -> None:
        if self._shown is None:
            return
        begin, end, currency_id = self._shown
        for widget in (self.ui.ReportRange, self.ui.CurrencyCombo):
            widget.blockSignals(True)
        if self.ui.ReportRange.getRange() != (begin, end):
            self.ui.ReportRange.setRange(begin, end)
        self.ui.CurrencyCombo.selected_id = currency_id
        for widget in (self.ui.ReportRange, self.ui.CurrencyCombo):
            widget.blockSignals(False)
