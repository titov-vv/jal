import os
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QMessageBox, QStyle, QWidget

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import create_trades
from tests.test_lot_decisions import lots, USD_ACC, EUR_ACC, A, T3, T4
from jal.constants import AccountStatus, PredefinedAccountType
from jal.data_export.csv_export import CsvExport
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.ledger import Ledger
from jal.db.peer import JalPeer
from jal.db.settings import FolderFor, JalSettings
import jal.widgets.csv_export_dialog as module
from jal.widgets.csv_export_dialog import CsvExportDialog
from jal.widgets.main_window import MainWindow

CLOSED_ACC, BOX_ACC = 3, 4


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / 'csv'
    path.mkdir()
    return path


# Records the texts of the messages; 'answer' is given to a question
@pytest.fixture
def messages(monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: shown.append(args[2]))
    monkeypatch.setattr(QMessageBox, 'question', lambda *args, **kwargs: (shown.append(args[2]), shown_answer[0])[1])
    shown_answer = [QMessageBox.No]
    yield shown, shown_answer


@pytest.fixture
def dialog(lots, folder):
    JalAccountCreator(currency_id=2, number='N-3', name='Old account', investing=0,
                      organization=JalPeer(data={'name': 'Some bank', 'parent': 0}, create=True).id()).commit()
    JalAccountCreator(currency_id=2, number='', name='Term box', investing=0, organization=1,
                      account_type=PredefinedAccountType.Deposit).commit()
    JalAccount(CLOSED_ACC).set_status(AccountStatus.Closed)
    Ledger().rebuild(from_timestamp=0)
    parent = QWidget()
    dialog = CsvExportDialog(parent)
    dialog.folder.setText(str(folder))
    yield dialog
    parent.deleteLater()


def _ok(dialog):
    return dialog.buttons.button(QDialogButtonBox.Ok)


def _click_all(dialog):
    dialog.accounts._on_all_pressed()
    dialog.accounts._on_all_clicked(False)


# ----------------------------------------------------------------------------------------------------------------------
def test_every_account_is_offered(dialog):
    assert sorted(dialog.accounts.selected_ids()) == [USD_ACC, EUR_ACC, CLOSED_ACC, BOX_ACC]
    assert dialog.period.getRange()[0] == 0
    assert dialog.selected.text().endswith("4 / 4")


def _group(dialog, name):
    return next(x for x in dialog.accounts._groups if x.text(0).startswith(name))


def _states(dialog) -> dict:
    return {x.text(0): x.checkState(0) for x in dialog.accounts._groups}


def test_accounts_are_grouped_by_type(dialog):
    assert _states(dialog) == {'Cash  (1 / 1)': Qt.Checked, 'Broker account  (2 / 2)': Qt.Checked,
                               'Term deposit  (1 / 1)': Qt.Checked}
    assert not _group(dialog, 'Broker').isExpanded()
    old = _group(dialog, 'Cash').child(0)
    assert [old.text(i) for i in range(5)] == ['Old account', 'USD', 'N-3', 'Some bank', 'Closed']


# A click on a group ticks or clears all its accounts, and the group follows its accounts
def test_group_checkbox(dialog):
    _group(dialog, 'Term').setCheckState(0, Qt.Unchecked)
    assert sorted(dialog.accounts.selected_ids()) == [USD_ACC, EUR_ACC, CLOSED_ACC]
    assert dialog.accounts.all.checkState() == Qt.PartiallyChecked
    assert dialog.selected.text().endswith("3 / 4")
    brokers = _group(dialog, 'Broker')
    brokers.child(0).setCheckState(0, Qt.Unchecked)
    assert _states(dialog)['Broker account  (1 / 2)'] == Qt.PartiallyChecked
    brokers.setCheckState(0, Qt.Checked)
    assert _states(dialog)['Broker account  (2 / 2)'] == Qt.Checked


# A group ticks only what the search shows; a search by the name of a group shows all of it
def test_group_checkbox_with_search(dialog):
    dialog.search.setText('acc usd')
    brokers = _group(dialog, 'Broker')
    assert brokers.isExpanded() and _group(dialog, 'Cash').isHidden()
    brokers.setCheckState(0, Qt.Unchecked)
    assert sorted(dialog.accounts.selected_ids()) == [EUR_ACC, CLOSED_ACC, BOX_ACC]
    dialog.search.setText('broker')
    assert [brokers.child(i).isHidden() for i in range(2)] == [False, False]
    assert brokers.checkState(0) == Qt.PartiallyChecked
    dialog.search.setText('')
    assert not brokers.isExpanded() and not _group(dialog, 'Cash').isHidden()


# A real mouse click on the checkbox of a partly ticked group ticks it, the next one clears it
def test_mouse_click_on_group(dialog):
    dialog.show()
    tree = dialog.accounts.tree
    brokers = _group(dialog, 'Broker')
    brokers.child(0).setCheckState(0, Qt.Unchecked)
    box = QPoint(tree.indentation() + tree.style().pixelMetric(QStyle.PM_IndicatorWidth) // 2 + 3,
                 tree.visualItemRect(brokers).center().y())
    for state in (Qt.Checked, Qt.Unchecked):
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, box)
        assert brokers.checkState(0) == state
    assert sorted(dialog.accounts.selected_ids()) == [CLOSED_ACC, BOX_ACC]


# "All" works on the accounts the search left, the others keep their state
def test_search_and_all(dialog):
    _click_all(dialog)
    assert dialog.accounts.selected_ids() == [] and not _ok(dialog).isEnabled()
    dialog.search.setText(' acc EUR')
    assert dialog.accounts.all.checkState() == Qt.Unchecked
    _click_all(dialog)
    assert dialog.accounts.selected_ids() == [EUR_ACC] and _ok(dialog).isEnabled()
    dialog.search.setText('')
    assert dialog.accounts.all.checkState() == Qt.PartiallyChecked
    assert dialog.selected.text().endswith("1 / 4")
    dialog.search.setText('nothing like this')
    assert not dialog.accounts.all.isEnabled() and dialog.accounts.selected_ids() == [EUR_ACC]


@pytest.mark.parametrize("text, enabled", [('', False), ('csv', False), ('{}/missing', False), (' {} ', True)])
def test_folder_has_to_exist(dialog, folder, text, enabled):
    dialog.folder.setText(text.format(folder))
    assert _ok(dialog).isEnabled() == enabled


def test_export_writes_files_and_remembers_folder(dialog, folder, messages):
    _ok(dialog).click()
    assert dialog.result() == QDialog.Accepted and messages[0] == []
    assert sorted(os.listdir(folder)) == sorted(CsvExport.COLUMNS)
    assert Path(JalSettings().getRecentFolder(FolderFor.Export)) == folder


# The dialog hands over what it shows
def test_accounts_and_period_are_passed(dialog, monkeypatch):
    asked = []

    class Refused(CsvExport):
        def refusal(self):
            asked.append((list(self._accounts), self._begin, self._end))
            return 'no'
    monkeypatch.setattr(module, 'CsvExport', Refused)
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: None)
    dialog.period.setRange(T3, T4)
    _group(dialog, 'Broker').child(0).setCheckState(0, Qt.Unchecked)
    dialog.accept()
    assert asked == [(sorted(dialog.accounts.selected_ids()), *dialog.period.getRange())]
    assert asked[0][1] == T3 and len(asked[0][0]) == 3


def test_existing_files_are_replaced_on_consent_only(dialog, folder, messages):
    (folder / CsvExport.ASSETS).write_text("mine")
    dialog.accept()
    assert dialog.result() != QDialog.Accepted
    assert os.listdir(folder) == [CsvExport.ASSETS] and (folder / CsvExport.ASSETS).read_text() == "mine"
    assert CsvExport.ASSETS in messages[0][0] and CsvExport.BALANCES not in messages[0][0]
    messages[1][0] = QMessageBox.Yes
    dialog.accept()
    assert dialog.result() == QDialog.Accepted and (folder / CsvExport.ASSETS).read_text(encoding="utf-8") != "mine"


def test_incomplete_ledger_is_reported(dialog, folder, messages):
    create_trades(USD_ACC, [(T3, T3, A, 1, 100, 0, "after the rebuild")])
    Ledger().refresh_sequence()
    dialog.accept()
    assert len(messages[0]) == 1 and dialog.result() != QDialog.Accepted and not os.listdir(folder)


def test_write_failure_is_reported(dialog, folder, messages, monkeypatch):
    def failed(self, _folder):
        raise PermissionError("no access")
    monkeypatch.setattr(CsvExport, 'save', failed)
    dialog.accept()
    assert "no access" in messages[0][0] and dialog.result() != QDialog.Accepted


def test_menu_opens_the_dialog(lots, monkeypatch):
    opened = []
    monkeypatch.setattr(CsvExportDialog, 'exec', lambda self: opened.append(self.parent()))
    window = MainWindow(None)
    window.ui.menuExport.actions()[0].trigger()
    assert opened == [window]
    window.close()
    window.deleteLater()
