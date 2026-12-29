from math import floor, log10
from PySide6.QtCore import Qt, Slot, QEvent, QMargins
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QApplication, QToolTip
from PySide6.QtCharts import QAreaSeries, QBarSet, QCategoryAxis, QChart, QChartView, QLineSeries, QStackedBarSeries, \
    QValueAxis
from jal.widgets.theme import is_dark_theme


# ----------------------------------------------------------------------------------------------------------------------
# Groups of NetWorthModel stacked on each other, debts below zero, and the line of their total. A few points are drawn as
# bars, many as areas. The points are numbered along the X axis, the dates are its labels.
class NetWorthChart(QChartView):
    MAX_BARS = 60
    MAX_LABELS = 24

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = None
        self._total_line = None
        self._lines = []       # bounds of the areas, a chart doesn't own them
        self.setRenderHint(QPainter.Antialiasing)
        self.setViewportMargins(0, 0, 0, 0)
        self.chart().legend().hide()      # the model's header and the filter are the legend
        self.chart().layout().setContentsMargins(0, 0, 0, 0)
        self.chart().setBackgroundRoundness(0)
        self.chart().setMargins(QMargins(0, 0, 0, 0))
        # The axes live as long as the chart: one that is removed while the chart is on the screen stays painted
        self._dates = QCategoryAxis(self)
        self._dates.setLabelsPosition(QCategoryAxis.AxisLabelsPositionOnValue)
        self._dates.setStartValue(-1)
        self._dates.setGridLineVisible(False)
        self._dates.setLabelsAngle(-90)
        self._amounts = QValueAxis(self)
        self._amounts.setTickType(QValueAxis.TicksDynamic)
        self._amounts.setTickAnchor(0)
        self._amounts.setLabelFormat("%.0f")
        self.chart().addAxis(self._dates, Qt.AlignBottom)
        self.chart().addAxis(self._amounts, Qt.AlignLeft)

    def setModel(self, model) -> None:
        self._model = model
        model.modelReset.connect(self.updateView)

    @Slot()
    def updateView(self):
        chart = self.chart()
        chart.removeAllSeries()
        self._total_line, self._lines = None, []
        chart.setTheme(QChart.ChartTheme.ChartThemeDark if is_dark_theme() else QChart.ChartTheme.ChartThemeLight)
        chart.setBackgroundBrush(QApplication.palette().base())
        count = self._model.points_count()
        has_data = bool(count and self._model.shown_groups())
        self._dates.setVisible(has_data)
        self._amounts.setVisible(has_data)
        if not has_data:
            return
        if count <= self.MAX_BARS:
            self._add_bars(count)
        else:
            self._add_areas(count)
        self._total_line = QLineSeries()
        for point in range(count):
            self._total_line.append(point, float(self._model.total(point)))
        self._total_line.setPen(QPen(QApplication.palette().text().color(), 2))
        chart.addSeries(self._total_line)
        self._update_axes(count)
        for series in chart.series():
            series.attachAxis(self._dates)
            series.attachAxis(self._amounts)

    def _add_bars(self, count: int) -> None:
        bars = QStackedBarSeries()
        bars.setBarWidth(0.8)
        for key in self._model.shown_groups():
            values = QBarSet('')
            values.append([float(self._model.value(point, key)) for point in range(count)])
            values.setColor(self._model.color(key))
            values.setBorderColor(QApplication.palette().base().color())
            bars.append(values)
        self.chart().addSeries(bars)

    def _add_areas(self, count: int) -> None:
        for sign in (1, -1):
            base = [0.0] * count
            for key in self._model.shown_groups():
                values = [float(self._model.value(point, key)) for point in range(count)]
                values = [x if x * sign > 0 else 0.0 for x in values]
                if not any(values):
                    continue
                upper, lower = QLineSeries(), QLineSeries()
                for point in range(count):
                    lower.append(point, base[point])
                    base[point] += values[point]
                    upper.append(point, base[point])
                self._lines += [upper, lower]
                area = QAreaSeries(upper, lower)
                area.setColor(self._model.color(key))
                area.setPen(QPen(Qt.NoPen))
                self.chart().addSeries(area)

    def _update_axes(self, count: int) -> None:
        for label in self._dates.categoriesLabels():
            self._dates.remove(label)
        for point in range(count - 1, -1, -count // self.MAX_LABELS)[::-1]:   # the last point always has a label
            self._dates.append(self._model.date(point), point)
        self._dates.setRange(-0.5, count - 0.5)
        stacks = [self._stack(point) for point in range(count)]
        lowest, highest = min(x[0] for x in stacks), max(x[1] for x in stacks)
        margin = (highest - lowest) * 0.03 or 1
        self._amounts.setTickInterval(self._tick_interval(highest - lowest))
        self._amounts.setRange(lowest - margin if lowest else 0, highest + margin)

    # 1, 2 or 5 with zeros, for 4 to 10 ticks in the given span
    @staticmethod
    def _tick_interval(span: float) -> float:
        if not span:
            return 1
        power = 10 ** floor(log10(span / 4))
        return max(x * power for x in (1, 2, 5) if x * power <= span / 4)

    # How far the values of the point reach below and above zero
    def _stack(self, point: int) -> tuple:
        values = [float(self._model.value(point, x)) for x in self._model.shown_groups()]
        return sum(x for x in values if x < 0), sum(x for x in values if x > 0)

    # The point and the group drawn at the position in the viewport: no group stands for the total, no point for nothing
    def item_at(self, position) -> tuple:
        if self._total_line is None:
            return None, None
        in_chart = self.chart().mapFromScene(self.mapToScene(position))
        if not self.chart().plotArea().contains(in_chart):
            return None, None
        place = self.chart().mapToValue(in_chart, self._total_line)
        point = min(max(round(place.x()), 0), self._model.points_count() - 1)
        sign, reached = (1 if place.y() >= 0 else -1), 0.0
        for key in self._model.shown_groups():
            value = float(self._model.value(point, key))
            if value * sign > 0:
                reached += value
                if abs(place.y()) <= abs(reached):
                    return point, key
        return point, None

    def viewportEvent(self, event):
        if event.type() == QEvent.ToolTip:
            point, key = self.item_at(event.pos())
            QToolTip.showText(event.globalPos(), '' if point is None else self._model.tooltip(point, key), self)
            return True
        return super().viewportEvent(event)
