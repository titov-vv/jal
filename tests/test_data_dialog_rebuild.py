import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QModelIndex, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from jal.db.settings import JalSettings
from jal.widgets.account_dialog import AccountListDialog
from jal.widgets.assets_dialogs import SymbolListDialog, QuotesListDialog
from jal.widgets.main_window import MainWindow
from jal.widgets.reference_dialogs import PeerListDialog, CategoryListDialog, TagsListDialog, ResidenceDialog, \
    TokenBlacklistDialog

DIALOGS = [AccountListDialog, SymbolListDialog, PeerListDialog, CategoryListDialog, TagsListDialog, QuotesListDialog,
           TokenBlacklistDialog, ResidenceDialog]


@pytest.fixture
def window(prepare_db_fifo):
    main_window = MainWindow(None)
    yield main_window
    main_window.close()
    main_window.deleteLater()


@pytest.fixture
def rebuilds(window, monkeypatch):
    calls = []
    monkeypatch.setattr(window.ledger, 'rebuild', lambda *args, **kwargs: calls.append(args))
    return calls


# Opens the dialog the way the menu does, runs 'action' on it while it is on screen and leaves it by 'leave'
def _visit(window, dialog_class, action=None, leave='close'):
    visited, errors = [], []   # an exception inside a slot is only printed by Qt, so it is carried out by hand

    def on_screen():
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, dialog_class)
        visited.append(dialog.windowTitle())
        try:
            if action:
                action(dialog)
        except Exception as e:
            errors.append(e)
        finally:
            getattr(dialog, leave)()
    QTimer.singleShot(0, on_screen)
    window.onDataDialog(dialog_class)
    assert not errors and len(visited) == 1, errors
    return visited[0]


def _rename(dialog):
    assert dialog.model.setData(dialog.model.index(1, 0, QModelIndex()), 'Renamed')   # row 0 is the hidden root
    assert dialog.ui.CommitBtn.isEnabled()


# ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize('leave', ['close', 'reject'])
@pytest.mark.parametrize('dialog_class', DIALOGS)
def test_looking_at_a_list_does_not_rebuild_the_ledger(window, rebuilds, dialog_class, leave):
    title = _visit(window, dialog_class, leave=leave)
    assert rebuilds == []
    assert JalSettings().getStr('DlgGeometry_' + title)    # the layout was written nevertheless


def test_a_change_rebuilds_the_ledger(window, rebuilds):
    def rename_and_commit(dialog):
        _rename(dialog)
        dialog.OnCommit()
    _visit(window, CategoryListDialog, rename_and_commit)
    assert len(rebuilds) == 1


# The edit is written by closeEvent() itself, after the user agrees to save it
def test_an_edit_saved_at_close_rebuilds_the_ledger(window, rebuilds, monkeypatch):
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: QMessageBox.Save)
    _visit(window, CategoryListDialog, _rename)
    assert len(rebuilds) == 1
