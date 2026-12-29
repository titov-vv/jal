from math import floor, log10
from PySide6.QtCore import Qt, Slot, QEvent, QMargins
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QApplication, QToolTip
from PySide6.QtCharts import QAreaSeries, QBarCategoryAxis, QBarSet, QCategoryAxis, QChart, QChartView, \
    QHorizontalStackedBarSeries, QLineSeries, QStackedBarSeries, QValueAxis
from jal.widgets.theme import Theme, Meaning, is_dark_theme


# ----------------------------------------------------------------------------------------------------------------------
# A chart of a report model: it follows the colors of the application, is redrawn with the model and has no legend, as
# the model's header or the axis names what is drawn. item_at() of a descendant tells what a tooltip is about.
class ReportChart(QChartView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = None
        self.setRenderHint(QPainter.Antialiasing)
        self.setViewportMargins(0, 0, 0, 0)
        self.chart().legend().hide()
        self.chart().layout().setContentsMargins(0, 0, 0, 0)
        self.chart().setBackgroundRoundness(0)
        self.chart().setMargins(QMargins(0, 0, 0, 0))
        self._amounts = QValueAxis(self)
        self._amounts.setTickType(QValueAxis.TicksDynamic)
        self._amounts.setTickAnchor(0)
        self._amounts.setLabelFormat("%.0f")

    def setModel(self, model) -> None:
        self._model = model
        model.modelReset.connect(self.updateView)

    @Slot()
    def updateView(self):
        raise NotImplementedError

    def item_at(self, position) -> tuple:
        raise NotImplementedError

    def _clear(self) -> None:
        self.chart().removeAllSeries()
        self.chart().setTheme(QChart.ChartTheme.ChartThemeDark if is_dark_theme() else QChart.ChartTheme.ChartThemeLight)
        self.chart().setBackgroundBrush(QApplication.palette().base())

    # Fits the axis to the amounts from 'lowest' (not above zero) to 'highest' (not below it)
    def _fit_amounts(self, lowest: float, highest: float) -> None:
        margin = (highest - lowest) * 0.03 or 1
        self._amounts.setTickInterval(self._tick_interval(highest - lowest))
        self._amounts.setRange(lowest - margin if lowest else 0, highest + margin if highest or not lowest else 0)

    # 1, 2 or 5 with zeros, for 3 to 7 ticks in the given span: labels closer to each other than their height are cut
    @staticmethod
    def _tick_interval(span: float) -> float:
        if not span:
            return 1
        power = 10 ** floor(log10(span / 3))
        return max(x * power for x in (1, 2, 5) if x * power <= span / 3)

    def viewportEvent(self, event):
        if event.type() == QEvent.ToolTip:
            point, key = self.item_at(event.pos())
            QToolTip.showText(event.globalPos(), '' if point is None else self._model.tooltip(point, key), self)
            return True
        return super().viewportEvent(event)


# ----------------------------------------------------------------------------------------------------------------------
# A chart along time: points of the model are numbered along the X axis, their dates are its labels
class DatesChart(ReportChart):
    MAX_LABELS = 24

    def __init__(self, parent=None):
        super().__init__(parent)
        # The axes live as long as the chart: one that is removed while the chart is on the screen stays painted
        self._dates = QCategoryAxis(self)
        self._dates.setLabelsPosition(QCategoryAxis.AxisLabelsPositionOnValue)
        self._dates.setStartValue(-1)
        self._dates.setGridLineVisible(False)
        self._dates.setLabelsAngle(-90)
        self.chart().addAxis(self._dates, Qt.AlignBottom)
        self.chart().addAxis(self._amounts, Qt.AlignLeft)

    def _show_dates(self, count: int) -> None:
        for label in self._dates.categoriesLabels():
            self._dates.remove(label)
        for point in range(count - 1, -1, -count // self.MAX_LABELS)[::-1]:   # the last point always has a label
            self._dates.append(self._model.date(point), point)
        self._dates.setRange(-0.5, count - 0.5)

    def _attach_axes(self) -> None:
        for series in self.chart().series():
            series.attachAxis(self._dates)
            series.attachAxis(self._amounts)

    # The place in the viewport as a value of 'series', None outside the plot
    def _place(self, position, series):
        in_chart = self.chart().mapFromScene(self.mapToScene(position))
        return self.chart().mapToValue(in_chart, series) if self.chart().plotArea().contains(in_chart) else None

    def _nearest_point(self, x: float) -> int:
        return min(max(round(x), 0), self._model.points_count() - 1)


# ----------------------------------------------------------------------------------------------------------------------
# Groups of the model stacked on each other, those below zero downwards, and the line of their total. A few points are
# drawn as bars, many as areas.
class NetWorthChart(DatesChart):
    MAX_BARS = 60
    MAX_BORDERED = 60    # more bars than this are too thin to have a gap between their parts

    def __init__(self, parent=None):
        super().__init__(parent)
        self._total_line = None
        self._lines = []       # bounds of the areas, a chart doesn't own them

    @Slot()
    def updateView(self):
        self._clear()
        chart = self.chart()
        self._total_line, self._lines = None, []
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
        self._attach_axes()

    def _add_bars(self, count: int) -> None:
        bars = QStackedBarSeries()
        bars.setBarWidth(0.8)
        for key in self._model.shown_groups():
            values = QBarSet('')
            values.append([float(self._model.value(point, key)) for point in range(count)])
            values.setColor(self._model.color(key))
            if count <= self.MAX_BORDERED:
                values.setBorderColor(QApplication.palette().base().color())
            else:
                values.setPen(QPen(Qt.NoPen))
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
        self._show_dates(count)
        stacks = [self._stack(point) for point in range(count)]
        self._fit_amounts(min(x[0] for x in stacks), max(x[1] for x in stacks))

    # How far the values of the point reach below and above zero
    def _stack(self, point: int) -> tuple:
        values = [float(self._model.value(point, x)) for x in self._model.shown_groups()]
        return sum(x for x in values if x < 0), sum(x for x in values if x > 0)

    # The point and the group drawn at the position in the viewport: no group stands for the total, no point for nothing
    def item_at(self, position) -> tuple:
        if self._total_line is None:
            return None, None
        place = self._place(position, self._total_line)
        if place is None:
            return None, None
        point = self._nearest_point(place.x())
        sign, reached = (1 if place.y() >= 0 else -1), 0.0
        for key in self._model.shown_groups():
            value = float(self._model.value(point, key))
            if value * sign > 0:
                reached += value
                if abs(place.y()) <= abs(reached):
                    return point, key
        return point, None


# ----------------------------------------------------------------------------------------------------------------------
# What changed at every step. A change jumps from step to step, so areas are left for steps thinner than a few pixels.
class ChangesChart(NetWorthChart):
    MAX_BARS = 400


# ----------------------------------------------------------------------------------------------------------------------
# Reasons of the change over the whole period, the largest at the top, as bars that go from zero to the left or right
class ReasonsChart(ReportChart):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._reasons = []
        self._bars = None
        self._names = QBarCategoryAxis(self)
        self._names.setGridLineVisible(False)
        self.chart().addAxis(self._names, Qt.AlignLeft)
        self.chart().addAxis(self._amounts, Qt.AlignBottom)

    @Slot()
    def updateView(self):
        self._clear()
        self._bars = None
        self._reasons = self._model.reasons_by_size()[::-1]     # the axis goes upwards
        self._names.setVisible(bool(self._reasons))
        self._amounts.setVisible(bool(self._reasons))
        if not self._reasons:
            return
        amounts = [float(self._model.total(self._model.WHOLE, x)) for x in self._reasons]
        self._bars = QHorizontalStackedBarSeries()
        self._bars.setBarWidth(0.6)
        for sign, meaning in ((1, Meaning.POSITIVE), (-1, Meaning.NEGATIVE)):
            values = QBarSet('')
            values.append([x if x * sign > 0 else 0.0 for x in amounts])
            values.setColor(Theme.text(meaning))
            values.setPen(QPen(Qt.NoPen))
            self._bars.append(values)
        self.chart().addSeries(self._bars)
        self._names.setCategories([self._model.label(x) for x in self._reasons])
        self._fit_amounts(min(0.0, *amounts), max(0.0, *amounts))
        self._bars.attachAxis(self._names)
        self._bars.attachAxis(self._amounts)

    # Anywhere in the row of a reason counts, as its bar may be too short to point at
    def item_at(self, position) -> tuple:
        in_chart = self.chart().mapFromScene(self.mapToScene(position))
        area = self.chart().plotArea()
        if self._bars is None or not area.top() <= in_chart.y() < area.bottom():
            return None, None
        row = int((area.bottom() - in_chart.y()) / area.height() * len(self._reasons))
        return self._model.WHOLE, self._reasons[min(row, len(self._reasons) - 1)]


# ----------------------------------------------------------------------------------------------------------------------
# Value of investments and the money that was put into them (dashed): what is between the lines was earned or lost. The
# same money in a deposit is a line of its own, if there is one to compare with.
class ReturnsChart(DatesChart):
    MAX_MARKED = 60       # more points than this aren't marked on the lines

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lines = []

    def setModel(self, model) -> None:
        super().setModel(model)
        model.historyChanged.connect(self.updateView)

    @Slot()
    def updateView(self):
        self._clear()
        self._lines = []
        history = self._model.history()
        self._dates.setVisible(bool(history))
        self._amounts.setVisible(bool(history))
        if not history:
            return
        self._lines = [QLineSeries(), QLineSeries()]
        for line, values in zip(self._lines, zip(*history)):
            for point, value in enumerate(values):
                line.append(point, float(value))
        for line, color, style in zip(self._lines, self._model.line_colors(), (Qt.SolidLine, Qt.DashLine)):
            line.setPen(QPen(color, 2, style))
            line.setPointsVisible(len(history) <= self.MAX_MARKED)
        earned = QAreaSeries(*self._lines)
        shade = self._model.line_colors()[0]
        shade.setAlphaF(0.2)
        earned.setColor(shade)
        earned.setPen(QPen(Qt.NoPen))
        deposit = [float(x) for x in self._model.deposit()]
        for series in [earned, *self._lines] + ([self._deposit_line(deposit)] if deposit else []):
            self.chart().addSeries(series)
        self._show_dates(len(history))
        amounts = [float(x) for point in history for x in point] + deposit
        self._fit_amounts(min(0.0, *amounts), max(0.0, *amounts))
        self._attach_axes()

    def _deposit_line(self, balances: list) -> QLineSeries:
        line = QLineSeries(self)
        for point, balance in enumerate(balances):
            line.append(point, balance)
        line.setPen(QPen(self._model.deposit_color(), 2))
        return line

    def item_at(self, position) -> tuple:
        place = self._place(position, self._lines[0]) if self._lines else None
        return (None, None) if place is None else (self._nearest_point(place.x()), None)


# ----------------------------------------------------------------------------------------------------------------------
# What was earned at every step, in percent of the money that was in
class ReturnStepsChart(DatesChart):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._bars = None
        self._amounts.setLabelFormat("%g")

    @Slot()
    def updateView(self):
        self._clear()
        self._bars = None
        count = self._model.points_count()
        self._dates.setVisible(bool(count))
        self._amounts.setVisible(bool(count))
        if not count:
            return
        percents = [float(self._model.percent(x)) * 100 for x in range(count)]
        self._bars = QStackedBarSeries()
        self._bars.setBarWidth(0.7)
        for sign, meaning in ((1, Meaning.POSITIVE), (-1, Meaning.NEGATIVE)):
            values = QBarSet('')
            values.append([x if x * sign > 0 else 0.0 for x in percents])
            values.setColor(Theme.text(meaning))
            values.setPen(QPen(Qt.NoPen))
            self._bars.append(values)
        self.chart().addSeries(self._bars)
        self._show_dates(count)
        self._fit_amounts(min(0.0, *percents), max(0.0, *percents))
        self._attach_axes()

    # Anywhere above the date counts, as a bar may be too short to point at
    def item_at(self, position) -> tuple:
        place = self._place(position, self._bars) if self._bars else None
        return (None, None) if place is None else (self._nearest_point(place.x()), None)
