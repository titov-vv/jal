# A date column is wide enough for its text, the margins of the cell and the icon of the row, in any font
import base64

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon, QPixmap, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QApplication, QTableView, QTreeView, QWidget

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from tests.helpers import create_actions, d2t
from jal.constants import PredefinedCategory
from jal.db.ledger import Ledger
from jal.db.settings import JalSettings
from jal.widgets.delegates import set_grids_metrics
from jal.db.display_format import DateFormat
from jal.widgets.helpers import columns_state_key, date_column_width, local_time, restore_columns
from jal.widgets.operations_widget import OperationsWidget


@pytest.fixture
def parent(prepare_db_fifo):
    widget = QWidget()
    yield widget
    DateFormat.invalidate()
    widget.deleteLater()


# True if the first cell is drawn as it is in a column with room to spare. The size Qt asks for a cell isn't enough
# to compare with: it is a pixel or two less than the text needs not to be cut
def _is_whole(view) -> bool:
    width = view.columnWidth(0)
    pictures = []
    for extra in (0, 60):
        view.setColumnWidth(0, width + extra)
        QApplication.processEvents()
        cell = view.visualRect(view.model().index(0, 0))
        cell.setWidth(width - 4)   # without the grid line and the edge of the focus frame
        pictures.append(view.viewport().grab(cell).toImage())
    view.setColumnWidth(0, width)
    return pictures[0] == pictures[1]


@pytest.mark.parametrize("layout", list(DateFormat.LAYOUTS))
@pytest.mark.parametrize("view_class", [QTableView, QTreeView])
@pytest.mark.parametrize("points", [7, 10, 16])
@pytest.mark.parametrize("time, icon", [(True, False), (True, True), (False, False), (False, True)])
def test_a_date_fits_its_column(parent, layout, view_class, points, time, icon):
    DateFormat._current = layout
    view = view_class(parent)
    font = view.font()
    font.setPointSize(points)
    view.setFont(font)
    set_grids_metrics(parent)
    text = local_time(d2t(261028) + 20 * 3600).strftime(DateFormat.datetime() if time else DateFormat.date())
    item = QStandardItem(text)
    if icon:
        pixmap = QPixmap(QSize(64, 64))
        pixmap.fill()
        item.setIcon(QIcon(pixmap))
    model = QStandardItemModel(view)
    model.appendRow(item)
    view.setModel(model)
    view.setColumnWidth(0, date_column_width(view, time=time, icon=icon))
    if view_class is QTreeView:
        view.header().setStretchLastSection(False)
        view.setRootIsDecorated(False)
    view.resize(700, 120)
    parent.show()
    assert _is_whole(view)
    if layout == DateFormat.EU:   # the check does see a cut date
        view.setColumnWidth(0, view.columnWidth(0) - 20)
        assert not _is_whole(view)


def test_the_operations_list_shows_whole_dates(parent):
    create_actions([(d2t(210104), 1, 1, [(PredefinedCategory.Income, 1.0)])])
    Ledger().rebuild(from_timestamp=0)
    window = OperationsWidget(parent)
    view = window.ui.OperationsTableView
    window.ui.DateRange.setRange(0, d2t(210301))
    parent.resize(1200, 800)
    window.resize(1200, 800)
    parent.show()
    QApplication.processEvents()
    assert view.model().index(0, 0).data() and _is_whole(view)


# A layout stored with too narrow dates gets them widened; the other widths, and a wider date, are the user's
def test_a_stored_layout_keeps_dates_readable(parent):
    def table():
        view = QTableView(parent)
        view.setObjectName('DatesTable')
        view.setModel(QStandardItemModel(1, 3, view))
        for column in (0, 1):
            view.setColumnWidth(column, date_column_width(view))
        return view

    first = table()
    enough = date_column_width(first)
    for column, width in ((0, enough - 20), (1, enough + 30), (2, 60)):
        first.setColumnWidth(column, width)
    JalSettings().setValue(columns_state_key(first, 'Test_'), base64.encodebytes(first.horizontalHeader().saveState().data()).decode('utf-8'))
    second = table()
    restore_columns(second, 'Test_', dates=[0, 1])
    assert [second.columnWidth(x) for x in range(3)] == [enough, enough + 30, 60]
