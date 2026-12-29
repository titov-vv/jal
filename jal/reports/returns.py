from __future__ import annotations
from collections import namedtuple
from decimal import Decimal
from html import escape

from PySide6.QtCore import Qt, Signal, Slot, QObject, QAbstractTableModel
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QHeaderView
from jal.constants import AccountStatus
from jal.ui.reports.ui_returns_report import Ui_ReturnsReportWidget
from jal.reports.net_worth import GroupBy, Step, account_group, account_group_name, account_group_title, \
    history_points, rounded, step_end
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
from jal.db.display_format import ts2d
from jal.widgets.mdi import MdiWidget
from jal.widgets.theme import Theme, Meaning

JAL_REPORT_CLASS = "ReturnsReport"


# How often the value is taken for the chart: a line of up to about 60 points, or of months for a long period
def chart_step(begin: int, end: int) -> int:
    days = local_datetime(begin).date().daysTo(local_datetime(end).date())
    return Step.Day if days <= 62 else Step.Week if days <= 420 else Step.Month


# ----------------------------------------------------------------------------------------------------------------------
# A table of returns: what was earned by whom or when, a row each. The first row is the whole of them.
class ReturnsTableModel(QAbstractTableModel):
    Row = namedtuple('Row', ['key', 'name', 'owner_ids', 'result', 'percent', 'yearly'])
    NAME, START, PUT_IN, TAKEN_OUT, END, EARNED, PERCENT, YEARLY = range(8)
    MEASURED_ROWS = 50          # rows that set the width of the columns

    def __init__(self, parent_view):
        super().__init__(parent_view)
        self._view = parent_view
        self._returns = None
        self._points = []
        self._currency_name = ''
        self._securities_only = False
        self._rows = []
        self._bold = QFont()
        self._bold.setBold(True)
        self._float_delegate = FloatDelegate(2, allow_tail=False, empty_zero=True, parent=parent_view)
        self._change_delegate = FloatDelegate(2, allow_tail=False, colors=True, parent=parent_view)
        self._percent_delegate = FloatDelegate(2, allow_tail=False, colors=True, percent=True, parent=parent_view)

    # The rates take a while to find, so they are kept
    def _row(self, key, name: str, owner_ids: list, first: int = 0, last: int = -1) -> Row:
        result = self._returns.result(owner_ids, first, last)
        return self.Row(key, name, owner_ids, result, result.percent(), result.yearly())

    # Title of the first column
    def _title(self) -> str:
        raise NotImplementedError

    # ------------------------------------------------------------------------------------------------------------------
    def rowCount(self, parent=None):
        return len(self._rows)

    def columnCount(self, parent=None):
        return self.YEARLY + 1

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation != Qt.Horizontal:
            return None
        if role == Qt.ToolTipRole:
            return self._meaning(section)
        if role == Qt.DisplayRole:
            return [self._title(), self.tr("At start"), self.tr("Put in"), self.tr("Taken out"),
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
# What investing accounts earned: a row for all of them and one per group, the most valuable first. The chart and the
# summary are about one of the rows.
class ReturnsModel(ReturnsTableModel):
    historyChanged = Signal()   # the chart has to show another row
    TOTAL = 'total'

    def __init__(self, parent_view):
        super().__init__(parent_view)
        self._accounts = []
        self._charted = []      # numbers of the points in the chart
        self._group_by = GroupBy.Account
        self._chosen = 0        # number of the row in the chart
        self._history = []      # (value, money put in) of the chosen row at every point of the chart
        self._deposit_rate = Decimal('0')   # of the deposit to compare with, 0 - there is none
        self._deposit = []      # what the deposit would have at the same points

    # 'returns' are calculated for 'accounts' at 'points', of them 'charted' are drawn
    def setReturns(self, returns: InvestmentReturns, points: list, charted: list, accounts: list, currency_name: str) -> None:
        self._returns, self._points, self._accounts, self._currency_name = returns, points, accounts, currency_name
        self._charted = [points.index(x) for x in charted]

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

    # ------------------------------------------------------------------------------------------------------------------
    def names(self) -> list:
        return [x.name for x in self._rows]

    # The row in the chart, None if there are no rows
    def chosen_row(self):
        return self._rows[self._chosen] if self._rows else None

    def chosen(self) -> int:
        return self._chosen

    def choose(self, row: int) -> None:
        if row != self._chosen and 0 <= row < len(self._rows):
            self._chosen = row
            self._load_history()
            self.historyChanged.emit()

    def _load_history(self) -> None:
        history = self._returns.history(self._rows[self._chosen].owner_ids) if self._rows else []
        self._history = [history[x] for x in self._charted] if history else []
        self._load_deposit()

    # Compares with a deposit at the yearly 'rate' (0.03 is 3 %), 0 stops it
    def setDepositRate(self, rate: Decimal) -> None:
        self._deposit_rate = rate
        self._load_deposit()
        self.historyChanged.emit()

    def _load_deposit(self) -> None:
        self._deposit = []
        if self._history and self._deposit_rate:
            points = [self._points[x] for x in self._charted]
            self._deposit = self._rows[self._chosen].result.deposit(self._deposit_rate, points)

    # What a deposit would have at every point of the chart, empty if there is nothing to compare with
    def deposit(self) -> list:
        return self._deposit

    # What the chart draws: (value, money put in) of every point, what was there at the start is money put in
    def history(self) -> list:
        return self._history

    def line_colors(self) -> tuple:
        return Theme.series(0), Theme.text(Meaning.MUTED)

    @staticmethod
    def deposit_color():
        return Theme.series(1)

    def points_count(self) -> int:
        return len(self._history)

    def date(self, point: int) -> str:
        return ts2d(self._points[self._charted[point]])

    def tooltip(self, point: int, _key=None) -> str:
        value, money = self._history[point]
        lines = [f"{self.subject()}, {self.date(point)}",
                 self.tr("Value: {} {}").format(localize_decimal(value, 2), self._currency_name),
                 self.tr("Money put in: {}").format(localize_decimal(money, 2)),
                 self.tr("Earned since {}: {}").format(self.date(0), localize_decimal(value - money, 2, sign=True))]
        if self._deposit:
            lines.append(self.tr("In a deposit: {}").format(localize_decimal(self._deposit[point], 2)))
        return '\n'.join(lines)

    # ------------------------------------------------------------------------------------------------------------------
    # The answer in one sentence, and where it comes from in another one
    def summary(self) -> tuple:
        if not self._rows:
            return self.tr("There were no investments in this period"), ''
        row = self._rows[self._chosen]
        result = row.result
        text = self.tr("{}: earned {} {} from {} to {}") if result.earned >= 0 else self.tr("{}: lost {} {} from {} to {}")
        headline = text.format(self.subject(), rounded(abs(result.earned)), self._currency_name,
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

    # What the same money would have earned in the deposit, '' if there is nothing to compare with
    def deposit_summary(self) -> str:
        if not self._deposit:
            return ''
        result = self._rows[self._chosen].result
        ahead = result.end_value - self._deposit[-1]
        text = self.tr("The same money in a deposit at {} % would have earned {} {}: you are {} ahead") if ahead >= 0 \
            else self.tr("The same money in a deposit at {} % would have earned {} {}: you are {} behind")
        return text.format(localize_decimal(self._deposit_rate, 2, percent=True), rounded(result.earned - ahead),
                           self._currency_name, rounded(abs(ahead)))

    def subject(self) -> str:
        row = self._rows[self._chosen]
        if row.key == self.TOTAL:
            return self.tr("All securities") if self._securities_only else self.tr("All investing accounts")
        if self._group_by == GroupBy.Portfolio or not self._securities_only:
            return row.name
        return self.tr("{}, securities only").format(row.name)

    # ------------------------------------------------------------------------------------------------------------------
    def _title(self) -> str:
        return account_group_title(self._group_by)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DecorationRole and section in (self.END, self.PUT_IN):
            return color_mark(self.line_colors()[0 if section == self.END else 1])    # they name the lines of the chart
        return super().headerData(section, orientation, role)

    def _cell_tooltip(self, row, column: int):
        if column == self.NAME and self._group_by == GroupBy.Portfolio and row.key == JalPortfolio.Unassigned:
            return self.tr("Lots that have no portfolio, and payments for what was in no lot")
        return super()._cell_tooltip(row, column)


# ----------------------------------------------------------------------------------------------------------------------
# What one of the rows of ReturnsModel earned at every step: the whole period and the steps below it, the latest first
class ReturnStepsModel(ReturnsTableModel):
    def __init__(self, parent_view):
        super().__init__(parent_view)
        self._step = Step.Month
        self._subject = ''

    # Steps are parts of the period between the points of 'returns'; those before the first money and after the last
    # one are left out
    def show(self, returns: InvestmentReturns, points: list, groups: ReturnsModel, currency_name: str, securities_only: bool,
             step: int) -> None:
        self.beginResetModel()
        self._returns, self._points, self._currency_name = returns, points, currency_name
        self._securities_only, self._step = securities_only, step
        self._rows, self._subject = [], ''
        if chosen := groups.chosen_row():
            self._subject = groups.subject()
            ends = self._step_ends()
            steps = [self._row(first, ts2d(points[last]), chosen.owner_ids, first, last) for first, last in zip([0] + ends, ends)]
            filled = [i for i, x in enumerate(steps) if not x.result.is_empty()]
            steps = steps[filled[0]:filled[-1] + 1] if filled else []
            self._rows = [chosen._replace(name=self.tr("Whole period"))] + steps[::-1]
        self.endResetModel()
        self.configureView()

    # Numbers of the points where steps end; the last one ends the period even if its step isn't over
    def _step_ends(self) -> list:
        days = [local_datetime(x).date() for x in self._points]
        return [i for i, day in enumerate(days) if i and (i == len(days) - 1 or step_end(day, self._step) == day)]

    # ------------------------------------------------------------------------------------------------------------------
    # The chart numbers the steps from zero, the earliest first
    def points_count(self) -> int:
        return max(len(self._rows) - 1, 0)

    def date(self, point: int) -> str:
        return self._rows[-1 - point].name

    def percent(self, point: int) -> Decimal:
        return self._rows[-1 - point].percent or Decimal('0')

    def tooltip(self, point: int, _key=None) -> str:
        row = self._rows[-1 - point]
        lines = [self._subject, self.tr("{} to {}").format(ts2d(self._points[row.key]), row.name),
                 self.tr("Earned: {} {}").format(localize_decimal(row.result.earned, 2, sign=True), self._currency_name)]
        if row.percent is not None:
            lines.append(self.tr("{} % of the money in").format(localize_decimal(row.percent, 2, percent=True, sign=True)))
        return '\n'.join(lines)

    # ------------------------------------------------------------------------------------------------------------------
    def _title(self) -> str:
        return self.tr("Date")

    # A yearly return is told for whole years only
    def columnCount(self, parent=None):
        return super().columnCount() - (0 if self._step == Step.Year else 1)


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
        self._returns = None     # what the displayed figures are of
        self._points = []
        self._count = 0          # the item of CountCombo that was chosen for accounts
        for group_by in (GroupBy.Account, GroupBy.AccountType, GroupBy.Tag, GroupBy.Currency,
                         GroupBy.Portfolio):
            self.ui.GroupCombo.addItem(account_group_title(group_by), group_by)
        self.ui.CountCombo.addItem(self.tr("Whole accounts"), False)
        self.ui.CountCombo.addItem(self.tr("Securities only"), True)
        for name, step in [(self.tr("Month"), Step.Month), (self.tr("Quarter"), Step.Quarter), (self.tr("Year"), Step.Year)]:
            self.ui.StepCombo.addItem(name, step)
        self.ui.CurrencyCombo.setIndex(JalAsset.get_base_currency())
        self.model = ReturnsModel(self.ui.ReportTableView)
        self.ui.ReportTableView.setModel(self.model)
        self.ui.ChartView.setModel(self.model)
        self.steps_model = ReturnStepsModel(self.ui.StepsTableView)
        self.ui.StepsTableView.setModel(self.steps_model)
        self.ui.StepsChartView.setModel(self.steps_model)
        self.connect_signals_and_slots()
        self.updateReport()

    def connect_signals_and_slots(self):
        self.ui.ReportRange.changed.connect(self.updateReport)
        self.ui.CurrencyCombo.changed.connect(self.updateReport)
        self.ui.GroupCombo.currentIndexChanged.connect(self.onGroupChange)
        self.ui.CountCombo.currentIndexChanged.connect(self.updateView)
        self.ui.BeforeTaxesCheck.toggled.connect(self.updateView)
        self.ui.DepositSpin.valueChanged.connect(self.onDepositChange)
        self.ui.ReportTableView.selectionModel().currentRowChanged.connect(self.onRowChange)
        self.ui.ReportTableView.doubleClicked.connect(self.ui.StepsButton.click)
        self.ui.ShowCombo.currentIndexChanged.connect(self.onShowChange)
        self.ui.StepsButton.toggled.connect(self.onViewChange)
        self.ui.StepCombo.currentIndexChanged.connect(self._show_steps)
        self.ui.SaveButton.pressed.connect(
            lambda: self._parent.save_report(self.name, self.ui.TableStack.currentWidget().model()))
        self.ui.SaveChartButton.pressed.connect(lambda: self._parent.save_chart(self.ui.ChartStack.currentWidget()))

    def refresh(self):
        self.refresh_when_shown(self.updateReport)

    # Calculates values of the accounts anew
    @Slot()
    def updateReport(self):
        begin, end = self.ui.ReportRange.getRange()
        currency_id = self.ui.CurrencyCombo.selected_id
        accounts = JalAccount.get_all_accounts(investing_only=True, min_status=AccountStatus.Closed, include_hidden=True)
        first, last = NetWorthHistory(accounts).start(), min(end, today_finish())
        charted = history_points(begin, last, first, chart_step(max(begin, first), last)) if first else []
        points = sorted(set(charted + (history_points(begin, last, first, Step.Month) if first else [])))
        gaps = ValuationGaps()
        returns = InvestmentReturns(accounts, points, currency_id, gaps=gaps)
        if self._parent.calculate(returns.calculate(), returns.work(points)) is None:
            self._restore_controls()      # given up by the user: what is displayed stays
            return
        self._shown = (begin, end, currency_id)
        self._returns, self._points = returns, points
        self.model.setReturns(returns, points, charted, accounts, JalAsset(currency_id).symbol())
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
        self.ui.ShowCombo.blockSignals(True)
        self.ui.ShowCombo.clear()
        self.ui.ShowCombo.addItems(self.model.names())
        self.ui.ShowCombo.blockSignals(False)
        self.ui.ReportTableView.selectRow(self.model.chosen())
        self._show_chosen()

    # The row to show may be chosen in the table and in the list, which follow each other
    @Slot()
    def onRowChange(self, current, _previous):
        if current.isValid():
            self.model.choose(current.row())
            self._show_chosen()

    @Slot()
    def onShowChange(self, row: int):
        self.ui.ReportTableView.selectRow(row)

    def _show_chosen(self) -> None:
        self.ui.ShowCombo.blockSignals(True)
        self.ui.ShowCombo.setCurrentIndex(self.model.chosen() if self.model.rowCount() else -1)
        self.ui.ShowCombo.blockSignals(False)
        headline, moved = self.model.summary()
        self.ui.HeadlineLbl.setText(headline)
        self.ui.SummaryLbl.setText(moved)
        self._show_deposit()
        self._show_steps()

    @Slot()
    def onDepositChange(self, percent: float):
        self.model.setDepositRate(Decimal(str(percent)) / 100)
        self._show_deposit()

    # The mark has the color of the line in the chart
    def _show_deposit(self) -> None:
        text = self.model.deposit_summary()
        self.ui.DepositSummaryLbl.setText(
            f'<span style="color:{self.model.deposit_color().name()}">&#9632;</span> {escape(text)}' if text else '')
        self.ui.DepositSummaryLbl.setVisible(bool(text))

    @Slot()
    def onViewChange(self, by_step: bool):
        self.ui.ChartStack.setCurrentWidget(self.ui.StepsChartView if by_step else self.ui.ChartView)
        self.ui.TableStack.setCurrentWidget(self.ui.StepsTableView if by_step else self.ui.ReportTableView)
        self.ui.StepCombo.setEnabled(by_step)
        self._show_steps()

    # Steps take a while to calculate, so it is done only when they are looked at
    @Slot()
    def _show_steps(self):
        if self.ui.StepsButton.isChecked() and self._shown is not None:
            self.steps_model.show(self._returns, self._points, self.model, JalAsset(self._shown[2]).symbol(),
                                  self.ui.CountCombo.currentData(), self.ui.StepCombo.currentData())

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
