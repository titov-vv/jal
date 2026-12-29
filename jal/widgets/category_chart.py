from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QFontMetrics, QPen
from PySide6.QtWidgets import QApplication
from PySide6.QtCharts import QBarSeries, QBarSet, QLineSeries, QStackedBarSeries

from jal.widgets.net_worth_chart import DatesChart


# ----------------------------------------------------------------------------------------------------------------------
# Bars of CategoryHistory: parts of a category stacked on each other with a dotted line at the average of their total,
# or two years side by side
class CategoryChart(DatesChart):
    MAX_BORDERED = 60     # more bars than this are too thin to have a gap between their parts

    def __init__(self, parent=None):
        super().__init__(parent)
        self._bars = None
        self._dates.setLabelsAngle(0)

    @Slot()
    def updateView(self):
        self._clear()
        self._bars = None
        count = self._model.points_count()
        self._dates.setVisible(bool(count))
        self._amounts.setVisible(bool(count))
        if not count:
            return
        self._bars = QBarSeries() if self._model.compares_years() else QStackedBarSeries()
        self._bars.setBarWidth(0.7)
        for key in self._model.keys():
            values = QBarSet('')
            values.append([float(x) for x in self._model.values(key)])
            values.setColor(self._model.color(key))
            if count <= self.MAX_BORDERED:
                values.setBorderColor(QApplication.palette().base().color())
            else:
                values.setPen(QPen(Qt.NoPen))
            self._bars.append(values)
        self.chart().addSeries(self._bars)
        if self._model.has_total_line():
            self._add_line(enumerate(self._model.totals()), Qt.SolidLine)
        if self._model.average() is not None:
            self._add_line([(-0.5, self._model.average()), (count - 0.5, self._model.average())], Qt.DotLine)
        self._show_dates(count)
        self._fit_amounts(*self._bounds(count))
        self._attach_axes()

    def _add_line(self, points, style) -> None:
        line = QLineSeries()
        for x, y in points:
            line.append(x, float(y))
        line.setPen(QPen(QApplication.palette().text().color(), 2, style))
        self.chart().addSeries(line)

    # The lowest and the highest place that bars reach, zero is always between them
    def _bounds(self, count: int) -> tuple:
        points = [[float(self._model.values(key)[x]) for key in self._model.keys()] for x in range(count)]
        if self._model.compares_years():
            return min(0.0, *(min(x) for x in points)), max(0.0, *(max(x) for x in points))
        return min(sum(y for y in x if y < 0) for x in points), max(sum(y for y in x if y > 0) for x in points)

    # As many labels as there is room for
    def _show_dates(self, count: int) -> None:
        for label in self._dates.categoriesLabels():
            self._dates.remove(label)
        width = QFontMetrics(self._dates.labelsFont()).horizontalAdvance("wk00 00") + 12
        for point, text in self._model.labels(max(self.width() // width, 2)):
            self._dates.append(text, point)
        self._dates.setRange(-0.5, count - 0.5)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._bars is not None and event.size().width() != event.oldSize().width():
            self._show_dates(self._model.points_count())

    def item_at(self, position) -> tuple:
        place = self._place(position, self._bars) if self._bars is not None else None
        if place is None:
            return None, None
        point = self._nearest_point(place.x())
        if not self._model.compares_years():
            sign, reached = (1 if place.y() >= 0 else -1), 0.0
            for key in self._model.keys():
                value = float(self._model.values(key)[point])
                reached += value if value * sign > 0 else 0.0
                if value * sign > 0 and abs(place.y()) <= abs(reached):
                    return point, key
        return point, None
