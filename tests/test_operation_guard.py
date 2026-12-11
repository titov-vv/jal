import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from jal.widgets.main_window import MainWindow
from jal.widgets.mdi import MdiWidget


@pytest.fixture
def window(prepare_db):
    main_window = MainWindow(None)
    yield main_window
    main_window._operations_running = 0   # a failed test must not leave close() asking about a running operation
    main_window.close()
    main_window.deleteLater()


# While a long operation runs only Stop stays usable - a floating window too, as it isn't inside the central widget
def test_long_operation_disables_every_window(window):
    floating = window.ui.windowArea.addWindow(MdiWidget(), floating=True)
    tab = window.ui.windowArea.addWindow(MdiWidget())
    window.onToggleProgressDisplay(True)
    window.onToggleProgressDisplay(True)     # operations nest
    assert not floating.isEnabled() and not tab.isEnabled() and not window.ui.MainMenu.isEnabled()
    assert window.CancelButton.isEnabled()
    window.onToggleProgressDisplay(False)
    assert not floating.isEnabled()          # the outer one still runs
    window.onToggleProgressDisplay(False)
    assert floating.isEnabled() and tab.isEnabled() and window.ui.MainMenu.isEnabled()
    floating.close()
