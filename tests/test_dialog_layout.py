import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QWidget

from tests.fixtures import project_root, data_path, prepare_db
from jal.constants import PredefinedAccountType
from jal.db.account import JalAccountCreator
from jal.widgets.account_dialog import AccountDialog
from jal.widgets.assets_dialogs import SymbolListDialog
from jal.widgets.reference_dialogs import TagsListDialog
from jal.widgets.symbol_dialog import SymbolDialog


def test_symbol_list_dialog_restores_size_and_columns(prepare_db):
    owner = QWidget()
    dialog = SymbolListDialog(owner)
    dialog.resize(711, 533)
    dialog.ui.DataView.setColumnWidth(dialog.model.fieldIndex("symbol"), 137)
    dialog.close()
    dialog = SymbolListDialog(owner)
    assert (dialog.width(), dialog.height()) == (711, 533)
    assert dialog.ui.DataView.columnWidth(dialog.model.fieldIndex("symbol")) == 137


def test_account_dialog_restores_size_and_columns(prepare_db):
    owner = QWidget()
    JalAccountCreator(currency_id=2, number='ACC-1', name='Bank', organization=1,
                      account_type=PredefinedAccountType.Bank).commit()
    dialog = AccountDialog(owner)
    dialog.setSelectedId(1)
    dialog.resize(777, 555)
    dialog.ui.DataTable.setColumnWidth(dialog._data_model.fieldIndex("datatype"), 151)
    dialog.reject()
    dialog = AccountDialog(owner)
    assert (dialog.width(), dialog.height()) == (777, 555)
    assert dialog.ui.DataTable.columnWidth(dialog._data_model.fieldIndex("datatype")) == 151


def test_container_account_dialog_keeps_stored_size(prepare_db):
    owner = QWidget()
    dialog = AccountDialog(owner)
    dialog.resize(777, 555)
    dialog.reject()
    dialog = AccountDialog(owner)
    dialog.edit_container("Deposit")
    dialog.reject()
    dialog = AccountDialog(owner)
    assert (dialog.width(), dialog.height()) == (777, 555)


def test_symbol_dialog_restores_size_and_splitters(prepare_db):
    owner = QWidget()
    dialog = SymbolDialog(owner)
    dialog.setSelectedId(2)
    dialog.resize(750, 550)
    dialog.ui.HSplitter.setSizes([300, 500])
    sizes = dialog.ui.HSplitter.sizes()
    dialog.reject()
    dialog = SymbolDialog(owner)
    assert (dialog.width(), dialog.height()) == (750, 550)
    assert dialog.ui.HSplitter.sizes() == sizes


# Esc goes through reject(), which has to store the layout the same way the Close button does
def test_escape_stores_reference_dialog_size(prepare_db):
    owner = QWidget()
    dialog = TagsListDialog(owner)
    dialog.resize(611, 433)
    QTimer.singleShot(0, lambda: QTest.keyClick(dialog, Qt.Key_Escape))
    assert dialog.exec() == QDialog.Rejected
    dialog = TagsListDialog(owner)
    assert (dialog.width(), dialog.height()) == (611, 433)
