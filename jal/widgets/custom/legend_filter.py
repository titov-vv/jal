from PySide6.QtCore import Qt, QPoint, Signal, Slot
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QFrame, QGridLayout, QListWidget, QListWidgetItem, QPushButton


# ----------------------------------------------------------------------------------------------------------------------
# A square of the color a series is drawn with
def color_mark(color: QColor, size: int = 12) -> QIcon:
    mark = QPixmap(size, size)
    mark.fill(color)
    return QIcon(mark)


# ----------------------------------------------------------------------------------------------------------------------
# The legend of a chart as a drop-down list, where a checkbox of every series tells if it is shown
class LegendFilter(QPushButton):
    changed = Signal()
    _KEY_ROLE = Qt.UserRole

    def __init__(self, parent=None):
        super().__init__(parent)
        self._popup = QFrame(self, Qt.Popup)
        self._popup.setFrameShape(QFrame.StyledPanel)
        layout = QGridLayout(self._popup)
        self.list = QListWidget(self._popup)
        self.list.setSizeAdjustPolicy(QListWidget.AdjustToContents)
        self.all_button = QPushButton(self.tr("All"), self._popup)
        self.invert_button = QPushButton(self.tr("Invert"), self._popup)
        self.invert_button.setToolTip(self.tr("Shows what is hidden and hides what is shown"))
        layout.addWidget(self.list, 0, 0, 1, 2)
        layout.addWidget(self.all_button, 1, 0)
        layout.addWidget(self.invert_button, 1, 1)

        self.clicked.connect(self._show_list)
        self.list.itemChanged.connect(self._on_change)
        self.all_button.clicked.connect(lambda: self._set_states(lambda _: True))
        self.invert_button.clicked.connect(lambda: self._set_states(lambda shown: not shown))
        self._update_text()

    # 'series' is a list of (key, name, color), those with a key in 'hidden' are left unchecked
    def set_series(self, series: list, hidden: set) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for key, name, color in series:
            item = QListWidgetItem(color_mark(color), name, self.list)
            item.setData(self._KEY_ROLE, key)
            item.setCheckState(Qt.Unchecked if key in hidden else Qt.Checked)
        self.list.blockSignals(False)
        self._update_text()

    def hidden(self) -> set:
        return {x.data(self._KEY_ROLE) for x in self._items() if x.checkState() != Qt.Checked}

    def _items(self) -> list:
        return [self.list.item(i) for i in range(self.list.count())]

    @Slot()
    def _show_list(self):
        self._popup.adjustSize()
        self._popup.move(self.mapToGlobal(QPoint(0, self.height())))
        self._popup.show()

    def _set_states(self, state_of) -> None:
        self.list.blockSignals(True)
        for item in self._items():
            item.setCheckState(Qt.Checked if state_of(item.checkState() == Qt.Checked) else Qt.Unchecked)
        self.list.blockSignals(False)
        self._on_change()

    @Slot()
    def _on_change(self):
        self._update_text()
        self.changed.emit()

    def _update_text(self) -> None:
        shown = self.list.count() - len(self.hidden())
        self.setText((self.tr("All") if shown == self.list.count()
                      else self.tr("{} of {}").format(shown, self.list.count())) + "  ▾")
