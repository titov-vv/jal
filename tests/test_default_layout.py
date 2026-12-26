import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_ledger
from jal.widgets.main_window import MainWindow
from jal.widgets.operations_widget import OperationsWidget


# Shows the main window in the given size and returns it with its operations window
def _start(size=None):
    window = MainWindow(None)
    if size is not None:
        window.resize(*size)
    window.show()
    QApplication.processEvents()
    return window, window.findChild(OperationsWidget)


def _finish(window):
    window.close()
    window.deleteLater()


def _balances_width(operations) -> int:
    return operations.ui.BalanceOperationsSplitter.sizes()[0]


# ----------------------------------------------------------------------------------------------------------------------
# Every column of Balances is in view when nothing is stored yet, on a small screen as well
@pytest.mark.parametrize('size', [(1280, 720), (1366, 768), (1440, 860), (1920, 1000)])
def test_balances_are_in_full_view_at_the_first_start(prepare_db_ledger, size):
    window, operations = _start(size)
    view = operations.ui.BalancesTreeView
    header = view.header()
    needed = sum(max(view.sizeHintForColumn(i), header.sectionSizeHint(i)) for i in range(header.count())
                 if not header.isSectionHidden(i))
    assert needed > 0
    assert view.viewport().width() >= needed
    assert header.length() <= view.viewport().width()
    _finish(window)


# A wider window gives its room to the list of operations
def test_balances_keep_their_width_in_a_wider_window(prepare_db_ledger):
    window, operations = _start((1440, 860))
    assert _balances_width(operations) == OperationsWidget.BALANCES_WIDTH
    window.resize(1920, 1000)
    QApplication.processEvents()
    assert _balances_width(operations) == OperationsWidget.BALANCES_WIDTH
    _finish(window)


def test_the_first_window_fits_the_screen(prepare_db_ledger):
    window = MainWindow(None)
    screen = window.screen().availableSize()
    assert window.width() <= screen.width() and window.height() <= screen.height()
    _finish(window)


# The default gives way to what the user has set
def test_the_split_of_the_user_is_restored(prepare_db_ledger):
    window, operations = _start((1440, 860))
    operations.ui.BalanceOperationsSplitter.setSizes([300, 1136])
    chosen = _balances_width(operations)
    assert chosen != OperationsWidget.BALANCES_WIDTH
    _finish(window)
    window, operations = _start((1440, 860))
    assert _balances_width(operations) == chosen
    _finish(window)
