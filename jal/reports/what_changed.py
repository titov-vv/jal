from __future__ import annotations
from decimal import Decimal

from PySide6.QtCore import Qt, Slot, QObject, QAbstractTableModel
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QHeaderView
from jal.ui.reports.ui_what_changed_report import Ui_WhatChangedReportWidget
from jal.reports.net_worth import HistoryReportWindow
from jal.reports.reports import Reports
from jal.db.account import JalAccount
from jal.db.asset import JalAsset
from jal.db.category import JalCategory
from jal.db.helpers import localize_decimal
from jal.db.net_worth import NetWorthHistory, Reason
from jal.db.valuation import ValuationGaps
from jal.widgets.custom.legend_filter import color_mark
from jal.widgets.delegates import FloatDelegate
from jal.widgets.helpers import ts2d
from jal.widgets.theme import Theme, Meaning

JAL_REPORT_CLASS = "WhatChangedReport"


# ----------------------------------------------------------------------------------------------------------------------
# Why the value changed: a row for the whole period and one per step, the latest first, with a column per reason.
# Charts join income and spending into one reason, Saved.
class WhatChangedModel(QAbstractTableModel):
    WHOLE = -1         # number of the point that stands for the whole period, the steps are numbered from zero
    Saved = 'saved'
    TOP_ITEMS = 3      # items named in a tooltip
    TOP_REASONS = 4    # reasons named in the summary
    MEASURED_ROWS = 50 # rows that set the width of the columns
    _ALWAYS = [Reason.Income, Reason.Spending, Reason.Payments, Reason.Gains, Reason.Prices, Reason.Rates, Reason.Costs,
               Reason.Transfers]
    _RARE = [Reason.Opening, Reason.Other]     # have a column only if there is something in it

    def __init__(self, parent_view):
        super().__init__(parent_view)
        self._view = parent_view
        self._points = []
        self._totals = []      # value of the accounts at every point, the first one is before the period
        self._changes = []     # {(reason, account_id, item): change} of every step
        self._sums = []        # {reason: change} of every step, the last one is of the whole period
        self._currency_name = ''
        self._bold = QFont()
        self._bold.setBold(True)
        self._float_delegate = FloatDelegate(2, allow_tail=False, empty_zero=True, parent=parent_view)
        self._change_delegate = FloatDelegate(2, allow_tail=False, colors=True, parent=parent_view)

    # 'history' is what NetWorthHistory.changes() gives for the 'points'
    def setHistory(self, points: list, history: list, currency_name: str) -> None:
        self.beginResetModel()
        self._points, self._currency_name = points, currency_name
        self._totals = [x[0] for x in history]
        self._changes = [x[1] for x in history[1:]]
        self._sums = []
        whole = {}
        for changes in self._changes:
            sums = {}
            for (reason, _, _), amount in changes.items():
                sums[reason] = sums.get(reason, Decimal('0')) + amount
                whole[reason] = whole.get(reason, Decimal('0')) + amount
            self._sums.append(sums)
        self._sums.append(whole)
        self.endResetModel()
        self.configureView()

    # ------------------------------------------------------------------------------------------------------------------
    def points_count(self) -> int:
        return len(self._changes)

    # Reasons in the order they are stacked in a chart
    def shown_groups(self) -> list:
        return [x for x in [self.Saved] + self._ALWAYS[2:] + self._RARE if any(self.value(i, x) for i in range(self.points_count()))]

    def reasons_by_size(self) -> list:
        return sorted([x for x in self.shown_groups() if self.value(self.WHOLE, x)],
                      key=lambda x: -abs(self.value(self.WHOLE, x)))

    def date(self, point: int) -> str:
        return ts2d(self._points[point + 1])

    def value(self, point: int, key) -> Decimal:
        if key == self.Saved:
            return self.value(point, Reason.Income) + self.value(point, Reason.Spending)
        return self._sums[point].get(key, Decimal('0'))

    # The whole change, or the one that has the given reason
    def total(self, point: int, key=None) -> Decimal:
        return sum(self._sums[point].values(), Decimal('0')) if key is None else self.value(point, key)

    def color(self, key):
        series = {self.Saved: 5, Reason.Income: 5, Reason.Spending: 5, Reason.Payments: 0, Reason.Gains: 1,
                  Reason.Prices: 2, Reason.Rates: 3, Reason.Costs: 4}
        if key in series:
            return Theme.series(series[key])
        return Theme.text(Meaning.MUTED) if key == Reason.Transfers else Theme.separator()

    def name(self, key) -> str:
        return {
            self.Saved: self.tr("Saved"),
            Reason.Income: self.tr("Income"),
            Reason.Spending: self.tr("Spending"),
            Reason.Payments: self.tr("Dividends, interest"),
            Reason.Gains: self.tr("Gains"),
            Reason.Prices: self.tr("Prices"),
            Reason.Rates: self.tr("Currency rates"),
            Reason.Costs: self.tr("Fees and taxes"),
            Reason.Transfers: self.tr("Transfers"),
            Reason.Opening: self.tr("Opening balances"),
            Reason.Other: self.tr("Other")
        }[key]

    # Name of the reason with its amount in the whole period
    def label(self, key) -> str:
        return f"{self.name(key)} {self._rounded(self.value(self.WHOLE, key), sign=True)}"

    def _meaning(self, key) -> str:
        return {
            self.Saved: self.tr("Income less spending"),
            Reason.Income: self.tr("What was earned, without dividends and interest"),
            Reason.Spending: self.tr("What was spent, without fees and taxes"),
            Reason.Payments: self.tr("Dividends and interest that were booked"),
            Reason.Gains: self.tr("Profit and loss of the deals that were closed"),
            Reason.Prices: self.tr("Change of the profit in what is held, with crypto rewards and yield not sold yet"),
            Reason.Rates: self.tr("Rates of the currencies of accounts"),
            Reason.Costs: self.tr("Fees and taxes that were paid"),
            Reason.Transfers: self.tr("Money and assets moved in or out, on their way, or lost in an exchange"),
            Reason.Opening: self.tr("What was owned when the records began"),
            Reason.Other: self.tr("Write-offs and what has no other reason")
        }[key]

    # ------------------------------------------------------------------------------------------------------------------
    # Two sentences: how much the value changed, and the largest reasons of it
    def summary(self) -> tuple:
        if not self._changes:
            return self.tr("There is nothing in this period"), ''
        before, now = self._totals[0], self._totals[-1]
        change = now - before
        amount = f"{self._rounded(abs(change))} {self._currency_name}"
        percent = ''
        if before > 0:
            percent = f" ({localize_decimal(change / before, 1, percent=True, sign=True)} %)"
        text = self.tr("From {} to {} you have {} more{}: {} → {}") if change >= 0 \
            else self.tr("From {} to {} you have {} less{}: {} → {}")
        headline = text.format(self.date(-1), self.date(self.points_count() - 1), amount, percent,
                               self._rounded(before), self._rounded(now))
        reasons = ", ".join(self._sentence(x) for x in self.reasons_by_size()[:self.TOP_REASONS])
        return headline, reasons[:1].upper() + reasons[1:]

    def _sentence(self, key) -> str:
        value = self.value(self.WHOLE, key)
        gave, took = {
            self.Saved: (self.tr("you kept {} of what you earned"), self.tr("you spent {} more than you earned")),
            Reason.Payments: (self.tr("dividends and interest gave {}"), self.tr("dividends and interest took {}")),
            Reason.Gains: (self.tr("closed deals gave {}"), self.tr("closed deals lost {}")),
            Reason.Prices: (self.tr("prices of what you hold added {}"), self.tr("prices of what you hold took {}")),
            Reason.Rates: (self.tr("currency rates added {}"), self.tr("currency rates took {}")),
            Reason.Costs: (self.tr("fees and taxes gave back {}"), self.tr("fees and taxes took {}")),
            Reason.Transfers: (self.tr("transfers brought {}"), self.tr("transfers took {}")),
            Reason.Opening: (self.tr("opening balances added {}"), self.tr("opening balances took {}")),
            Reason.Other: (self.tr("other reasons added {}"), self.tr("other reasons took {}"))
        }[key]
        return (gave if value > 0 else took).format(self._rounded(abs(value)))

    # Cents matter in small amounts only
    @staticmethod
    def _rounded(value: Decimal, sign: bool = False) -> str:
        return localize_decimal(value, 0 if abs(value) >= 100 else 2, sign=sign)

    def tooltip(self, point: int, key=None) -> str:
        name = self.tr("Change") if key is None else self.name(key)
        start = self.date(-1) if point == self.WHOLE else self.date(point - 1)
        end = self.date(self.points_count() - 1) if point == self.WHOLE else self.date(point)
        lines = [f"{name}, {start} - {end}",
                 f"{localize_decimal(self.total(point, key), 2, sign=True)} {self._currency_name}"]
        if key is not None:
            lines.append(self._meaning(key))
        if key in (Reason.Gains, Reason.Prices):
            both = self.value(point, Reason.Gains) + self.value(point, Reason.Prices)
            lines += ['', self.tr("A sale moves profit from Prices to Gains, together they are {}").format(
                localize_decimal(both, 2, sign=True))]
        items = self._largest_items(point, key)
        if items:
            lines += [''] + [f"{x}: {localize_decimal(amount, 2, sign=True)}" for x, amount in items]
        return '\n'.join(lines)

    # What is behind the change: categories, assets or accounts as the reason has them, accounts for the whole change
    def _largest_items(self, point: int, key) -> list:
        if key == Reason.Transfers:     # both sides of every transfer would be there
            return []
        reasons = (Reason.Income, Reason.Spending) if key == self.Saved else (key,)
        items = {}
        for changes in self._changes if point == self.WHOLE else [self._changes[point]]:
            for (reason, account_id, item), amount in changes.items():
                if key is None or reason in reasons:
                    owner = (Reason.Transfers, account_id) if key is None or not item else (reason, item)
                    items[owner] = items.get(owner, Decimal('0')) + amount
        largest = sorted(items.items(), key=lambda x: -abs(x[1]))[:self.TOP_ITEMS]
        return [(self._item_name(*owner), amount) for owner, amount in largest if amount]

    @staticmethod
    def _item_name(reason: int, item: int) -> str:
        if reason == Reason.Prices:
            return JalAsset(item).symbol()
        if reason in (Reason.Transfers, Reason.Rates, Reason.Opening):
            return JalAccount(item).name()
        return JalCategory(item).name()

    # ------------------------------------------------------------------------------------------------------------------
    def _columns(self) -> list:
        return self._ALWAYS + [x for x in self._RARE if any(x in sums for sums in self._sums)]

    def _column_reason(self, column: int):
        columns = self._columns()
        return columns[column - 1] if 1 <= column <= len(columns) else None

    def _row_point(self, row: int) -> int:
        return self.WHOLE if row == 0 else self.points_count() - row

    def rowCount(self, parent=None):
        return self.points_count() + 1 if self._changes else 0

    def columnCount(self, parent=None):
        return len(self._columns()) + 2

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation != Qt.Horizontal:
            return None
        key = self._column_reason(section)
        if role == Qt.DecorationRole and key is not None:
            return color_mark(self.color(key))
        if role == Qt.ToolTipRole and key is not None:
            return self._meaning(key)
        if role == Qt.DisplayRole:
            if section == 0:
                return self.tr("Date")
            return self.tr("Change") + ", " + self._currency_name if key is None else self.name(key)
        return None

    def headerWidth(self, section):
        return self._view.horizontalHeader().sectionSize(section)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        point, key = self._row_point(index.row()), self._column_reason(index.column())
        if role == Qt.DisplayRole:
            if index.column() == 0:
                return self.tr("Whole period") if point == self.WHOLE else self.date(point)
            return self.total(point, key)
        if role == Qt.FontRole and (point == self.WHOLE or index.column() == self.columnCount() - 1):
            return self._bold
        if role == Qt.ToolTipRole and index.column():
            return self.tooltip(point, key)
        return None

    def configureView(self):
        last = self.columnCount() - 1
        for column in range(last + 1):
            delegate = self._float_delegate if column else None
            self._view.setItemDelegateForColumn(column, self._change_delegate if column == last else delegate)
        self._view.horizontalHeader().setResizeContentsPrecision(self.MEASURED_ROWS)
        self._view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)


# ----------------------------------------------------------------------------------------------------------------------
class WhatChangedReport(QObject):
    def __init__(self):
        super().__init__()
        self.name = self.tr("&What changed")
        self.window_class = "WhatChangedReportWindow"


# ----------------------------------------------------------------------------------------------------------------------
class WhatChangedReportWindow(HistoryReportWindow):
    def __init__(self, parent: Reports, settings: dict = None):
        super().__init__(parent, Ui_WhatChangedReportWidget())
        self.name = self.tr("What changed")
        self.model = WhatChangedModel(self.ui.ReportTableView)
        self.ui.ReportTableView.setModel(self.model)
        self.ui.ReasonsView.setModel(self.model)
        self.ui.StepsView.setModel(self.model)
        self.connect_signals_and_slots()
        self._start(settings)

    def connect_signals_and_slots(self):
        self.ui.StepsButton.toggled.connect(self.onChartChange)
        self.ui.SaveButton.pressed.connect(lambda: self._parent.save_report(self.name, self.model))
        self.ui.SaveChartButton.pressed.connect(lambda: self._parent.save_chart(self.ui.ChartStack.currentWidget()))

    def _steps(self, history: NetWorthHistory, points: list, currency_id: int, gaps: ValuationGaps) -> tuple:
        return history.changes(points, currency_id, gaps), history.work(points, with_changes=True)

    def _display(self, history: NetWorthHistory, points: list, results: list, currency_id: int) -> None:
        self.model.setHistory(points, results, JalAsset(currency_id).symbol())
        headline, reasons = self.model.summary()
        self.ui.HeadlineLbl.setText(headline)
        self.ui.SummaryLbl.setText(reasons)

    @Slot()
    def onChartChange(self, by_step: bool):
        self.ui.ChartStack.setCurrentWidget(self.ui.StepsView if by_step else self.ui.ReasonsView)
