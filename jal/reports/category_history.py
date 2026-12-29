from decimal import Decimal
from html import escape

from PySide6.QtCore import QObject, Signal

from jal.constants import PredefinedCategory
from jal.db.asset import JalAsset
from jal.db.category import JalCategory
from jal.db.helpers import localize_decimal, now_ts
from jal.widgets.helpers import month_start_ts, month_end_ts, week_start_ts, week_end_ts
from jal.widgets.theme import Theme


# ----------------------------------------------------------------------------------------------------------------------
# What the chart of the income & spending report draws: one category of the report, either by period and split into its
# subcategories, or its last year against the year before. What was spent is drawn upwards.
class CategoryHistory(QObject):
    ByPeriod, Years, Nothing = range(3)     # what is drawn
    TOTAL = 0                               # id of the row that sums up everything
    Other = -1                              # key of the part made of the categories that have no colour of their own
    Current, Previous = 'current', 'previous'   # keys of the parts when years are compared
    MONTHS = 12
    NOISE = Decimal('1E-9')                 # what is left of converted amounts when they are subtracted

    modelReset = Signal()     # named as the signal of an item model, it is what a chart listens to

    def __init__(self, parent=None):
        super().__init__(parent)
        self._root = None
        self._periods = []         # what month_list() or week_list() gives
        self._currency = 0
        self._mode = self.ByPeriod
        self._category = PredefinedCategory.Spending
        self._item = None          # row of the report that is drawn
        self._points = []          # periods along the X axis
        self._parts = {}           # {key: values of every point}
        self._totals = []
        self._folded = []          # ids of categories that are parts of Other
        self._turnovers = {}       # {(category_id, year, number): amount}, as every one is a query

    # Takes the tree of the report, whose items have amounts of 'periods'
    def setReport(self, root, periods: list, currency_id: int) -> None:
        self._root, self._periods, self._currency = root, periods, currency_id
        self._turnovers = {}
        self._update()

    def setCategory(self, category_id: int) -> None:
        if category_id != self._category:
            self._category = category_id
            self._update()

    def setMode(self, mode: int) -> None:
        if mode != self._mode:
            self._mode = mode
            self._update()

    # Id of the category that is drawn, None if there is nothing to draw
    def category(self):
        return self._item.id if self._item is not None else None

    def _update(self) -> None:
        self._points, self._parts, self._totals, self._folded = [], {}, [], []
        self._item = None
        if self._root is not None:    # a category without operations isn't in the report
            for category_id in (self._category, PredefinedCategory.Spending, self.TOTAL):
                self._item = self._item or self._find(self._root, category_id)
        if self._item is not None and self._mode == self.ByPeriod:
            self._split_by_category()
        elif self._item is not None and self._mode == self.Years:
            self._compare_years()
        self.modelReset.emit()

    @classmethod
    def _find(cls, item, category_id: int):
        if item.id == category_id:
            return item
        return next((x for x in (cls._find(child, category_id) for child in cls._children(item)) if x is not None), None)

    @staticmethod
    def _children(item) -> list:
        return [item.getChild(i) for i in range(item.childrenCount())]

    # Spending of a category goes upwards. The total has both directions, so it is drawn as it is
    def _direction(self, total: Decimal) -> int:
        return -1 if total < 0 and self._item.id != self.TOTAL else 1

    def _amounts(self, item) -> list:
        return [Decimal(item.getAmount(x['year'], x['number'])) for x in self._periods]

    # {category_id: amounts of its periods} of subcategories, the largest first. What is booked on the category itself is
    # under its own id
    def _subcategories(self, item) -> dict:
        parts = {child.id: self._amounts(child) for child in self._children(item)}
        own = [total - sum(x) for total, x in zip(self._amounts(item), zip(*parts.values()))] if parts \
            else self._amounts(item)
        if any(abs(x) > self.NOISE for x in own) or not parts:
            parts[item.id] = own
        return dict(sorted(parts.items(), key=lambda x: -abs(sum(x[1]))))

    def _split_by_category(self) -> None:
        self._points = self._periods
        sign = self._direction(sum(self._amounts(self._item)))
        self._totals = [x * sign for x in self._amounts(self._item)]
        parts = [(key, [x * sign for x in values]) for key, values in self._subcategories(self._item).items()]
        self._parts = dict(parts[:Theme.SERIES_COUNT])
        rest = parts[Theme.SERIES_COUNT:]
        if rest:
            self._folded = [key for key, _ in rest]
            self._parts[self.Other] = [sum(x) for x in zip(*[values for _, values in rest])]

    # The year before is counted here, as the report may start later
    def _compare_years(self) -> None:
        last = self._periods[-1]
        last_number = max([x['number'] for x in self._periods if x['year'] == last['year'] and x['begin_ts'] <= now_ts()],
                          default=last['number'])
        category = JalCategory(self._item.id)
        self._points = [self._period(last['year'], x) for x in range(1, self._item.periods + 1)]
        current = [self._turnover(category, x) if x['number'] <= last_number else Decimal('0') for x in self._points]
        previous = [self._turnover(category, self._period(last['year'] - 1, x['number'])) for x in self._points]
        sign = self._direction(sum(current) + sum(previous))
        self._totals = [x * sign for x in current]
        self._parts = {self.Previous: [x * sign for x in previous], self.Current: self._totals}
        self._last_number = last_number

    def _period(self, year: int, number: int) -> dict:
        start, end = (month_start_ts, month_end_ts) if self._item.periods == self.MONTHS else (week_start_ts, week_end_ts)
        return {'year': year, 'number': number, 'begin_ts': start(year, number), 'end_ts': end(year, number)}

    # Turnover of the category with everything under it
    def _turnover(self, category: JalCategory, period: dict) -> Decimal:
        key = (category.id(), period['year'], period['number'])
        if key not in self._turnovers:
            self._turnovers[key] = category.get_turnover(period['begin_ts'], period['end_ts'], self._currency) + \
                sum(self._turnover(x, period) for x in category.get_child_categories())
        return self._turnovers[key]

    # ------------------------------------------------------------------------------------------------------------------
    def points_count(self) -> int:
        return len(self._points)

    def compares_years(self) -> bool:
        return self._mode == self.Years

    def keys(self) -> list:
        return list(self._parts)

    def values(self, key) -> list:
        return self._parts[key]

    def totals(self) -> list:
        return self._totals

    # The total is drawn as a line where parts of it go in both directions
    def has_total_line(self) -> bool:
        return self._item.id == self.TOTAL and self._mode == self.ByPeriod

    def color(self, key):
        if key in (self.Other, self.Previous):
            return Theme.separator()
        if key == self.Current:
            return Theme.series(0)
        return Theme.series(self._color_index(key))

    # A category drawn alone keeps the colour it has among its neighbours
    def _color_index(self, key: int) -> int:
        keys = self.keys()
        if len(keys) == 1 and key != self.TOTAL:
            keys = list(self._subcategories(self._item.getParent()))[:Theme.SERIES_COUNT]
        return keys.index(key) if key in keys else 0

    # {category_id: colour} to mark the rows of the report with, it is the legend of the chart
    def colors(self) -> dict:
        if self._mode != self.ByPeriod:
            return {}
        marks = {x: self.color(x) for x in self._parts if x != self.Other}
        marks.update({x: self.color(self.Other) for x in self._folded})
        return marks

    # Average of the periods that are over, None if there are none: the current one would pull it down
    def average(self):
        finished = self._finished() if self._mode == self.ByPeriod else []
        return sum(self._totals[x] for x in finished) / len(finished) if finished else None

    def _finished(self) -> list:
        return [i for i, x in enumerate(self._points) if x['end_ts'] < now_ts()]

    # ------------------------------------------------------------------------------------------------------------------
    def date(self, point: int) -> str:
        period = self._points[point]
        name = self._item.period_name(period['number'])
        return name if self._mode == self.Years else f"{name} {period['year'] % 100:02d}"

    # [(point, text)] for the X axis, not more than 'limit' of them: the longer the history, the rarer are the labels
    def labels(self, limit: int) -> list:
        if len(self._points) <= limit:
            return [(i, self.date(i)) for i in range(len(self._points))]
        for step in (2, 3, 6) if self._item.periods == self.MONTHS else (2, 4, 13, 26):
            points = [i for i, x in enumerate(self._points) if x['number'] % step == 1 and x['number'] < 53]
            if len(points) <= limit:
                return [(i, self.date(i)) for i in points]
        years = [i for i, x in enumerate(self._points) if x['number'] == 1]
        return [(i, str(self._points[i]['year'])) for i in years[::-(-len(years) // limit)]]

    # What is drawn, above the chart
    def title(self) -> str:
        if self._item is None:
            return ''
        currency = JalAsset(self._currency).symbol()
        title = f"<b>{escape(self._item.name)}</b>, {currency}"
        if self._mode == self.ByPeriod:
            average = self.average()
            return title if average is None else title + "&nbsp;&nbsp;&nbsp; ···· " + \
                self.tr("average {}").format(localize_decimal(average, 0 if abs(average) >= 100 else 2))
        year = self._points[0]['year']
        for key, name in ((self.Current, year), (self.Previous, year - 1)):
            title += f"&nbsp;&nbsp;&nbsp; <span style='color:{self.color(key).name()}'>■</span> {name}"
        return title + self._difference()

    # The same finished periods of both years
    def _difference(self) -> str:
        finished = [x for x in self._finished() if self._points[x]['number'] <= self._last_number]
        if not finished:
            return ''
        current, previous = (sum(self._parts[key][x] for x in finished) for key in (self.Current, self.Previous))
        period = self.date(finished[0]) + (f"–{self.date(finished[-1])}" if len(finished) > 1 else '')
        text = self.tr("{}: {} against {}").format(period, localize_decimal(current, 0), localize_decimal(previous, 0))
        if previous > 0:
            text += f" ({localize_decimal(Decimal('100') * (current / previous - 1), 1, sign=True)} %)"
        return "&nbsp;&nbsp;&nbsp; " + text

    def tooltip(self, point: int, key) -> str:
        if self._mode == self.Years:
            year = self._points[point]['year']
            lines = [f"{name}: {localize_decimal(self._parts[x][point], 2)}"
                     for x, name in ((self.Current, year), (self.Previous, year - 1))]
        else:
            lines = [f"{self._item.name}: {localize_decimal(self._totals[point], 2)}"]
            if key is not None and len(self._parts) > 1:
                name = self.tr("Other categories") if key == self.Other else JalCategory(key).name()
                lines.insert(0, f"{name}: {localize_decimal(self._parts[key][point], 2)}")
        return '\n'.join([self.date(point)] + lines)
