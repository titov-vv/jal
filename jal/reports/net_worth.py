from __future__ import annotations
from decimal import Decimal
from functools import partial

from PySide6.QtCore import Qt, Slot, QCoreApplication, QObject, QAbstractTableModel, QDate
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QHeaderView
from jal.constants import AccountStatus, PredefinedAccountType, PredefinedAsset
from jal.ui.reports.ui_net_worth_report import Ui_NetWorthReportWidget
from jal.reports.reports import Reports
from jal.db.account import JalAccount
from jal.db.asset import JalAsset
from jal.db.clock import day_finish, local_datetime, today_finish
from jal.models.common_models import AccountListModel
from jal.db.helpers import localize_decimal
from jal.db.net_worth import NetWorthHistory
from jal.db.staking import JalStakingBox
from jal.db.tag import JalTag
from jal.db.valuation import ValuationGaps
from jal.widgets.account_dialog import AccountListDialog
from jal.widgets.custom.legend_filter import color_mark
from jal.widgets.delegates import FloatDelegate, set_grids_metrics
from jal.db.display_format import ts2d
from jal.widgets.mdi import MdiWidget
from jal.widgets.theme import Theme, Meaning

JAL_REPORT_CLASS = "NetWorthReport"


class Step:
    Day, Week, Month, Quarter, Year = range(5)


class GroupBy:
    AssetType, AccountType, Currency, Tag, Account, Portfolio = range(6)


# The last day of the step that 'day' belongs to
def step_end(day: QDate, step: int) -> QDate:
    if step == Step.Day:
        return day
    if step == Step.Week:
        return day.addDays(7 - day.dayOfWeek())
    months = {Step.Month: 1, Step.Quarter: 3, Step.Year: 12}[step]
    return QDate(day.year(), (day.month() - 1) // months * months + 1, 1).addMonths(months).addDays(-1)


# The end of every step from the day of 'begin' (not before 'first') to the day of 'end', which is the last point
# even in the middle of a step. The point before them is the end of the day before: the first change starts from it.
def history_points(begin: int, end: int, first: int, step: int) -> list:
    day, last = local_datetime(max(begin, first)).date(), local_datetime(end).date()
    if day > last:
        return []
    points = [day_finish(day.addDays(-1))]
    while day <= last:
        finish = min(step_end(day, step), last)
        points.append(day_finish(finish))
        day = finish.addDays(1)
    return points


# What an account is grouped by: a type, or an id of a currency, a tag or the account itself
def account_group(account: JalAccount, group_by: int) -> int:
    if group_by == GroupBy.AccountType:
        return account.account_type()
    if group_by == GroupBy.Currency:
        return account.currency()
    if group_by == GroupBy.Tag:
        return JalStakingBox.listed_tag(account).id()
    return account.id()


def account_group_title(group_by: int) -> str:
    return {
        GroupBy.AssetType: QCoreApplication.translate("NetWorthReportWindow", "Asset type"),
        GroupBy.AccountType: QCoreApplication.translate("NetWorthReportWindow", "Account type"),
        GroupBy.Currency: QCoreApplication.translate("NetWorthReportWindow", "Currency"),
        GroupBy.Tag: QCoreApplication.translate("NetWorthReportWindow", "Account tag"),
        GroupBy.Account: QCoreApplication.translate("NetWorthReportWindow", "Account"),
        GroupBy.Portfolio: QCoreApplication.translate("NetWorthReportWindow", "Portfolio")
    }[group_by]


# Name of such a group, an empty one for accounts without a tag
def account_group_name(key: int, group_by: int) -> str:
    if group_by == GroupBy.AccountType:
        return PredefinedAccountType().get_name(key)
    if group_by == GroupBy.Currency:
        return JalAsset(key).symbol()
    if group_by == GroupBy.Tag:
        return JalTag(key).name()
    return JalAccount(key).name()


# An amount for a sentence: cents matter in small amounts only
def rounded(value: Decimal, sign: bool = False) -> str:
    return localize_decimal(value, 0 if abs(value) >= 100 else 2, sign=sign)


# ----------------------------------------------------------------------------------------------------------------------
# One row per point, the latest first: the value of every group shown, their total and its change since the point before
class NetWorthModel(QAbstractTableModel):
    Debts, Other = 'debts', 'other'    # keys of the groups that aren't an item of the grouping
    Cash, Deposits = 'cash', 'deposits'
    MEASURED_ROWS = 50                 # rows that set the width of the columns
    TOP_ACCOUNTS = 3                   # accounts named in a tooltip
    # Order of asset types from the bottom of the chart
    _TYPES = [Cash, Deposits, PredefinedAsset.Bond, PredefinedAsset.Stock, PredefinedAsset.ETF, PredefinedAsset.Fund,
              PredefinedAsset.Crypto, PredefinedAsset.Commodity, PredefinedAsset.Derivative, PredefinedAsset.Forex]

    def __init__(self, parent_view):
        super().__init__(parent_view)
        self._view = parent_view
        self._points = []
        self._cells = []          # {(account_id, asset_id): value} of every point
        self._currency_name = ''
        self._traded = None       # tells what was bought and sold between two moments, see NetWorthHistory.traded()
        self._group_by = GroupBy.AssetType
        self._groups = []         # keys of all the groups in the order they are stacked
        self._folded = set()      # keys of the groups that are parts of Other
        self._values = []         # {key: value} of every point
        self._hidden = set()
        self._shown = []          # keys of the groups that aren't hidden
        self._totals = []         # their sum at every point
        self._keys = {}           # {(account_id, asset_id): key}, a debt aside
        self._bold = QFont()
        self._bold.setBold(True)
        self._float_delegate = FloatDelegate(2, allow_tail=False, empty_zero=True, parent=parent_view)
        self._change_delegate = FloatDelegate(2, allow_tail=False, colors=True, parent=parent_view)
        self._percent_delegate = FloatDelegate(2, allow_tail=False, colors=True, percent=True, parent=parent_view)

    # The first of 'points' isn't displayed, the change of the second one is counted from it
    def setHistory(self, points: list, cells: list, currency_name: str, traded) -> None:
        self.beginResetModel()
        self._traded = traded
        self._points, self._cells, self._currency_name = points, cells, currency_name
        self._regroup()
        self.endResetModel()
        self.configureView()

    def setGroupBy(self, group_by: int) -> None:
        self.beginResetModel()
        self._group_by = group_by
        self._hidden = set()
        self._regroup()
        self.endResetModel()
        self.configureView()

    def setHidden(self, keys: set) -> None:
        self.beginResetModel()
        self._hidden = keys
        self._sum_up()
        self.endResetModel()
        self.configureView()

    def hidden(self) -> set:
        return self._hidden

    # ------------------------------------------------------------------------------------------------------------------
    def _regroup(self) -> None:
        self._keys = {}
        self._folded = set()
        self._values = [self._grouped(x) for x in self._cells]
        peak = {}
        for values in self._values:
            for key, value in values.items():
                peak[key] = max(peak.get(key, Decimal('0')), abs(value))
        by_size = sorted([x for x in peak if x != self.Debts and peak[x]], key=lambda x: -peak[x])
        if len(by_size) > Theme.SERIES_COUNT:
            self._folded = set(by_size[Theme.SERIES_COUNT:])
            by_size = by_size[:Theme.SERIES_COUNT]
            for values in self._values:
                values[self.Other] = sum((values.pop(x) for x in self._folded if x in values), Decimal('0'))
        if self._group_by == GroupBy.AssetType:
            by_size.sort(key=self._TYPES.index)
        self._groups = by_size + ([self.Other] if self._folded else []) + ([self.Debts] if peak.get(self.Debts) else [])
        self._hidden = self._hidden & set(self._groups)
        self._sum_up()

    def _sum_up(self) -> None:
        self._shown = [x for x in self._groups if x not in self._hidden]
        self._totals = [sum((values.get(x, Decimal('0')) for x in self._shown), Decimal('0')) for values in self._values]

    def _grouped(self, cells: dict) -> dict:
        values = {}
        for cell, value in cells.items():
            key = self._key(cell, value)
            values[key] = values.get(key, Decimal('0')) + value
        return values

    # The group a value belongs to. A debt is a group of its own among asset types only: elsewhere it lowers its group.
    def _key(self, cell: tuple, value: Decimal):
        if cell not in self._keys:
            account = JalAccount(cell[0])
            if self._group_by != GroupBy.AssetType:
                key = account_group(account, self._group_by)
            else:
                key = JalAsset(cell[1]).type()
                if key == PredefinedAsset.Money:
                    key = self.Deposits if account.account_type() == PredefinedAccountType.Deposit else self.Cash
            self._keys[cell] = key
        key = self._keys[cell]
        return self.Debts if value < 0 and key in (self.Cash, self.Deposits) else key

    def _name(self, key) -> str:
        own = {self.Cash: self.tr("Cash and banks"), self.Deposits: self.tr("Term deposits"),
               self.Debts: self.tr("Debts"), self.Other: self.tr("Other")}
        if key in own:
            return own[key]
        if self._group_by != GroupBy.AssetType:
            return account_group_name(key, self._group_by) or self.tr("No tag")
        return PredefinedAsset().get_name(key)

    def color(self, key):
        if key == self.Debts:
            return Theme.text(Meaning.MUTED)
        if key == self.Other:
            return Theme.separator()
        return Theme.series(self._groups.index(key))

    # ------------------------------------------------------------------------------------------------------------------
    # All the groups as (key, name, color)
    def groups(self) -> list:
        return [(x, self._name(x), self.color(x)) for x in self._groups]

    def shown_groups(self) -> list:
        return self._shown

    def points_count(self) -> int:
        return max(len(self._points) - 1, 0)

    # Methods below number the points from zero, the earliest first, and -1 is the point before them
    def date(self, point: int) -> str:
        return ts2d(self._points[point + 1])

    def value(self, point: int, key) -> Decimal:
        return self._values[point + 1].get(key, Decimal('0'))

    # The sum of the groups shown, or the value of one group
    def total(self, point: int, key=None) -> Decimal:
        return self._totals[point + 1] if key is None else self.value(point, key)

    # Change since the point before, in money and relative to it (None if there was nothing to grow from)
    def change(self, point: int, key=None) -> tuple:
        now, before = self.total(point, key), self.total(point - 1, key)
        if key == self.Debts:
            return now - before, None
        return now - before, (now - before) / before if before > 0 else None

    def tooltip(self, point: int, key=None) -> str:
        value = self.total(point, key)
        everything = sum(self._values[point + 1].values(), Decimal('0'))
        name = self._total_name() if key is None else self._name(key)
        lines = [f"{name}, {self.date(point)}", f"{self._money(value)} {self._currency_name}"]
        if everything > 0 and value != everything:
            lines[-1] += ", " + self.tr("{} % of all").format(localize_decimal(value / everything, 1, percent=True))
        change, relative = self.change(point, key)
        text = localize_decimal(change, 2, sign=True)
        if relative is not None:
            text += f" ({localize_decimal(relative, 1, percent=True, sign=True)} %)"
        lines.append(self.tr("{} since {}").format(text, self.date(point - 1)))
        if bought := self._bought(point, key):
            lines.append(self.tr("of it trades {}, prices and other {}").format(
                localize_decimal(bought, 2, sign=True), localize_decimal(round(change, 2) - bought, 2, sign=True)))
        accounts = self._largest_accounts(point, key)
        if len(accounts) > 1:
            lines += ['', self.tr("Largest accounts:")] + [f"{x}: {self._money(amount)}" for x, amount in accounts]
        return '\n'.join(lines)

    @staticmethod
    def _money(value: Decimal) -> str:
        return localize_decimal(value, 2)

    # How much of the change was bought (+) or sold (-). Only a type of assets has it: in an account and in the total
    # the money that was paid makes up for it.
    def _bought(self, point: int, key) -> Decimal:
        if self._group_by != GroupBy.AssetType or key in (None, self.Cash, self.Deposits, self.Debts):
            return Decimal('0')
        bought = Decimal('0')
        for cell, value in self._traded(self._points[point], self._points[point + 1]).items():
            group = self._key(cell, value)
            if (self.Other if group in self._folded else group) == key:
                bought += value
        return round(bought, 2)

    def _largest_accounts(self, point: int, key) -> list:
        accounts = {}
        for cell, value in self._cells[point + 1].items():
            group = self._key(cell, value)
            group = self.Other if group in self._folded else group
            if (group not in self._hidden) if key is None else (group == key):
                accounts[cell[0]] = accounts.get(cell[0], Decimal('0')) + value
        largest = sorted(accounts.items(), key=lambda x: -abs(x[1]))[:self.TOP_ACCOUNTS]
        return [(JalAccount(account_id).name(), value) for account_id, value in largest if value]

    # ------------------------------------------------------------------------------------------------------------------
    def _total_name(self) -> str:
        return self.tr("Selected") if self._hidden else self.tr("Total")

    def rowCount(self, parent=None):
        return self.points_count()

    def columnCount(self, parent=None):
        return len(self.shown_groups()) + 4

    # Which group the column shows, None for the other columns
    def _column_group(self, column: int):
        shown = self.shown_groups()
        return shown[column - 1] if 1 <= column <= len(shown) else None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation != Qt.Horizontal:
            return None
        key = self._column_group(section)
        if role == Qt.DecorationRole and key is not None:
            return color_mark(self.color(key))
        if role == Qt.DisplayRole:
            if key is not None:
                return self._name(key)
            if section == 0:
                return self.tr("Date")
            return [self._total_name() + ", " + self._currency_name, self.tr("Change"),
                    self.tr("Change, %")][section - len(self.shown_groups()) - 1]
        return None

    def headerWidth(self, section):
        return self._view.horizontalHeader().sectionSize(section)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        point = self.points_count() - 1 - index.row()
        column, key = index.column(), self._column_group(index.column())
        if role == Qt.DisplayRole:
            if column == 0:
                return self.date(point)
            if key is not None:
                return self.value(point, key)
            return [self.total(point), *self.change(point)][column - len(self.shown_groups()) - 1]
        if role == Qt.FontRole and column == len(self.shown_groups()) + 1:
            return self._bold
        if role == Qt.ToolTipRole and column:
            return self.tooltip(point, key)
        return None

    def configureView(self):
        count = self.columnCount()
        for column in range(count):
            delegate = self._float_delegate if column else None
            if column == count - 2:
                delegate = self._change_delegate
            if column == count - 1:
                delegate = self._percent_delegate
            self._view.setItemDelegateForColumn(column, delegate)
        self._view.horizontalHeader().setResizeContentsPrecision(self.MEASURED_ROWS)
        self._view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)


# ----------------------------------------------------------------------------------------------------------------------
class NetWorthReport(QObject):
    def __init__(self):
        super().__init__()
        self.name = self.tr("&Net worth")
        self.window_class = "NetWorthReportWindow"


# ----------------------------------------------------------------------------------------------------------------------
# A window with the history of one account or of all of them: its form has ReportRange, StepCombo, CurrencyCombo,
# ReportAccountEdit and ValuationNoteLbl. A descendant gives the form, calculates the history and displays it.
class HistoryReportWindow(MdiWidget):
    def __init__(self, parent: Reports, form):
        super().__init__(parent.mdi_area())
        self.ui = form
        self.ui.setupUi(self)
        set_grids_metrics(self)
        self._parent = parent
        self._shown = None        # values of the controls the displayed history was calculated with
        for name, step in [(self.tr("Day"), Step.Day), (self.tr("Week"), Step.Week), (self.tr("Month"), Step.Month),
                           (self.tr("Quarter"), Step.Quarter), (self.tr("Year"), Step.Year)]:
            self.ui.StepCombo.addItem(name, step)
        self.ui.ReportAccountEdit.setup_selector(AccountListModel, AccountListDialog, self)
        self.ui.ReportAccountEdit.setValidation(False)
        self.ui.ReportAccountEdit.name.setPlaceholderText(self.tr("All accounts"))

    # Steps of the calculation and the work each of them takes, see Reports.calculate()
    def _steps(self, history: NetWorthHistory, points: list, currency_id: int, gaps: ValuationGaps) -> tuple:
        raise NotImplementedError

    def _display(self, history: NetWorthHistory, points: list, results: list, currency_id: int) -> None:
        raise NotImplementedError

    # Shows the first history. 'settings' choose one account, by day and in its currency
    def _start(self, settings: dict = None) -> None:
        begin, end = self.ui.ReportRange.getRange()
        if settings is None:
            self._set_controls((begin, end, Step.Month, 0, JalAsset.get_base_currency()))
        else:
            account = JalAccount(settings['account_id'])
            self._set_controls((settings['begin_ts'], settings['end_ts'], Step.Day, account.id(), account.currency()))
        self.ui.ReportRange.changed.connect(self.updateReport)
        self.ui.StepCombo.currentIndexChanged.connect(self.updateReport)
        self.ui.ReportAccountEdit.changed.connect(self.updateReport)
        self.ui.CurrencyCombo.changed.connect(self.updateReport)
        self.updateReport()

    def refresh(self):
        self.refresh_when_shown(self.updateReport)

    def _controls(self) -> tuple:
        return (*self.ui.ReportRange.getRange(), self.ui.StepCombo.currentData(),
                self.ui.ReportAccountEdit.selected_id, self.ui.CurrencyCombo.selected_id)

    def _set_controls(self, values: tuple) -> None:
        begin, end, step, account_id, currency_id = values
        widgets = [self.ui.ReportRange, self.ui.StepCombo, self.ui.ReportAccountEdit, self.ui.CurrencyCombo]
        for widget in widgets:
            widget.blockSignals(True)
        if self.ui.ReportRange.getRange() != (begin, end):
            self.ui.ReportRange.setRange(begin, end)
        self.ui.StepCombo.setCurrentIndex(self.ui.StepCombo.findData(step))
        self.ui.ReportAccountEdit.selected_id = account_id
        self.ui.CurrencyCombo.selected_id = currency_id
        for widget in widgets:
            widget.blockSignals(False)

    @Slot()
    def updateReport(self):
        begin, end, step, account_id, currency_id = self._controls()
        accounts = [JalAccount(account_id)] if account_id else \
            JalAccount.get_all_accounts(min_status=AccountStatus.Closed, include_hidden=True)
        history = NetWorthHistory(accounts)
        first = history.start()
        points = history_points(begin, min(end, today_finish()), first, step) if first else []
        gaps = ValuationGaps()
        results = self._parent.calculate(*self._steps(history, points, currency_id, gaps))
        if results is None:     # given up by the user: what is displayed stays, and the controls go back to it
            if self._shown is not None:
                self._set_controls(self._shown)
            return
        self._shown = self._controls()
        self._display(history, points, results, currency_id)
        self.ui.ValuationNoteLbl.showGaps(gaps)


# ----------------------------------------------------------------------------------------------------------------------
class NetWorthReportWindow(HistoryReportWindow):
    # 'settings' open the window on one account
    def __init__(self, parent: Reports, settings: dict = None):
        super().__init__(parent, Ui_NetWorthReportWidget())
        self.name = self.tr("Net worth")
        for group_by in (GroupBy.AssetType, GroupBy.AccountType, GroupBy.Currency, GroupBy.Tag, GroupBy.Account):
            self.ui.GroupCombo.addItem(account_group_title(group_by), group_by)
        self.model = NetWorthModel(self.ui.ReportTableView)
        self.ui.ReportTableView.setModel(self.model)
        self.ui.ChartView.setModel(self.model)
        self.connect_signals_and_slots()
        self._start(settings)

    def connect_signals_and_slots(self):
        self.ui.GroupCombo.currentIndexChanged.connect(self.onGroupChange)
        self.ui.ShowFilter.changed.connect(self.onFilterChange)
        self.ui.SaveButton.pressed.connect(partial(self._parent.save_report, self.name, self.model))
        self.ui.SaveChartButton.pressed.connect(partial(self._parent.save_chart, self.ui.ChartView))

    def _steps(self, history: NetWorthHistory, points: list, currency_id: int, gaps: ValuationGaps) -> tuple:
        return history.values(points, currency_id, gaps), history.work(points)

    def _display(self, history: NetWorthHistory, points: list, results: list, currency_id: int) -> None:
        self.model.setHistory(points, results, JalAsset(currency_id).symbol(),
                              partial(history.traded, currency_id=currency_id))
        self.ui.ShowFilter.set_series(self.model.groups(), self.model.hidden())

    @Slot()
    def onGroupChange(self):
        self.model.setGroupBy(self.ui.GroupCombo.currentData())
        self.ui.ShowFilter.set_series(self.model.groups(), self.model.hidden())

    @Slot()
    def onFilterChange(self):
        self.model.setHidden(self.ui.ShowFilter.hidden())
