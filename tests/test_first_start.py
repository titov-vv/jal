import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QTranslator
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_ledger
from tests.helpers import d2t
from jal.constants import PredefinedCategory
from jal.db.account import JalAccount
from jal.db.country import JalCountry
from jal.db.currency import CurrencyChoice
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.db.operations import LedgerTransaction, OpeningBalance
from jal.db.residence import JalResidence
from jal.db.settings import JalSettings
from jal.widgets.account_dialog import AccountDialog
from jal.widgets.first_start_dialog import FirstStartDialog, SystemGuess
from jal.widgets.main_window import MainWindow
from jal.widgets.operations_widget import OperationsWidget

RUB, USD, EUR = 1, 2, 3
UNTOUCHED = [(946684800, RUB, 0, '')]


def _rows():
    return [tuple(x) for x in JalDB._read_to_list("SELECT since_timestamp, currency_id, country_id, timezone FROM residence")]


def _account(name, currency) -> int:
    JalDB._exec("INSERT INTO accounts (name, currency_id, status, investing, organization_id, account_type) "
                "VALUES (:name, :currency, 1, 0, 1, 1)", [(":name", name), (":currency", currency)], commit=True)
    JalDB.invalidate_cache()
    return JalDB._read("SELECT MAX(id) FROM accounts")


# An English computer in Portugal
@pytest.fixture
def computer(monkeypatch):
    monkeypatch.setattr(SystemGuess, 'language', staticmethod(lambda: 'en'))
    monkeypatch.setattr(SystemGuess, 'timezone', staticmethod(lambda: 'Europe/Lisbon'))


@pytest.fixture
def dialog(prepare_db, computer):
    window = FirstStartDialog()
    yield window
    window.done(QDialog.Rejected)
    window.deleteLater()


def _pick_country(dialog, code):
    dialog.ui.CountryCombo.setCurrentIndex(dialog._find_country(code))


def _pick_currency(dialog, code):
    combo = dialog.ui.CurrencyCombo
    index = next(i for i in range(combo.count()) if combo.itemData(i)[0] == code)
    combo.setCurrentIndex(index)
    combo.activated.emit(index)


def _currency(dialog):
    data = dialog.ui.CurrencyCombo.currentData()
    return data[0] if data else None


# ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("zone, country, currency", [
    ('Europe/Lisbon', 'pt', 'EUR'), ('Europe/Moscow', 'ru', 'RUB'), ('Europe/London', 'gb', 'GBP')])
def test_the_clock_tells_the_country(monkeypatch, zone, country, currency):
    monkeypatch.setattr(SystemGuess, 'timezone', staticmethod(lambda: zone))
    assert SystemGuess.country() == country
    assert SystemGuess.currency(country) == currency


def test_unknown_country_has_no_currency():
    assert SystemGuess.currency('xx') == ''


# ----------------------------------------------------------------------------------------------------------------------
def test_the_answers_are_saved(dialog):
    dialog.accept()
    assert dialog.result() == QDialog.Accepted
    assert _rows() == [(946684800, EUR, JalCountry(data={'code': 'pt'}, search=True).id(), 'Europe/Lisbon')]
    assert (JalResidence.currency(), JalResidence.timezone()) == (EUR, 'Europe/Lisbon')
    assert not JalDB.in_transaction()
    assert not FirstStartDialog.ask()       # it isn't asked again


def test_skip_changes_nothing(dialog):
    _pick_country(dialog, 'gb')
    dialog.ui.LanguageCombo.setCurrentIndex(dialog.ui.LanguageCombo.findData('ru'))
    before = JalDB.total_changes()
    dialog.reject()
    assert JalDB.total_changes() == before
    assert _rows() == UNTOUCHED and JalSettings().getLanguage() == 'en'


def test_a_missing_currency_is_added(dialog):
    _pick_country(dialog, 'gb')
    assert _currency(dialog) == 'GBP'
    dialog.accept()
    assert JalResidence.currency() not in (0, RUB, USD, EUR)
    symbols = JalDB._read_to_list("SELECT symbol FROM currencies ORDER BY symbol")
    assert symbols == ['EUR', 'GBP', 'RUB', 'USD']


def test_a_picked_currency_stays_when_the_country_changes(dialog):
    _pick_currency(dialog, 'USD')
    _pick_country(dialog, 'gb')
    assert _currency(dialog) == 'USD'


def test_a_currency_without_rates_is_told_about(dialog):
    assert dialog.ui.NoRatesLbl.isHidden()
    _pick_currency(dialog, 'AFN')
    assert not dialog.ui.NoRatesLbl.isHidden()


def test_country_is_required(dialog):
    assert dialog.ui.SaveBtn.isEnabled()
    dialog.ui.CountryCombo.setCurrentIndex(-1)
    assert not dialog.ui.SaveBtn.isEnabled()


def test_language_changes_at_once_and_keeps_the_answers(dialog):
    _pick_country(dialog, 'gb')
    dialog.ui.LanguageCombo.setCurrentIndex(dialog.ui.LanguageCombo.findData('ru'))
    assert dialog.ui.CountryCombo.currentData()[1] == 'gb'
    assert dialog.ui.CountryCombo.currentText() == 'Великобритания'
    assert _currency(dialog) == 'GBP'
    assert dialog.ui.SaveBtn.text() == 'Сохранить'
    dialog.accept()
    assert JalSettings().getLanguage() == 'ru'


# The predefined names are translated by jal.py once the translation is loaded
def test_predefined_names_follow_the_language(prepare_db, project_root):
    translator = QTranslator()
    assert translator.load(os.path.join(project_root, "jal", "languages", "ru.qm"))
    QApplication.installTranslator(translator)
    try:
        JalDB().retranslate()
    finally:
        QApplication.removeTranslator(translator)
    name = JalDB._read("SELECT name FROM categories WHERE id=:id", [(":id", PredefinedCategory.Income)])
    assert name == 'Приход'


def test_a_failure_leaves_the_window_open_and_the_ledger_as_it_was(dialog, monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, 'critical', lambda *args: shown.append(args[-1]))
    monkeypatch.setattr(JalResidence, 'state', classmethod(lambda cls, *args: False))
    _pick_country(dialog, 'gb')
    dialog.ui.LanguageCombo.setCurrentIndex(dialog.ui.LanguageCombo.findData('ru'))
    dialog.accept()
    assert len(shown) == 1 and dialog.result() != QDialog.Accepted
    assert _rows() == UNTOUCHED and JalSettings().getLanguage() == 'en'
    assert JalDB._read("SELECT COUNT(*) FROM currencies") == 3
    assert not JalDB.in_transaction()


# ----------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def asked(monkeypatch):
    shown = []
    monkeypatch.setattr(FirstStartDialog, 'exec', lambda self: shown.append(self) or QDialog.Rejected)
    return shown


def test_a_new_ledger_is_asked_until_it_has_an_account(prepare_db, computer, asked):
    assert not FirstStartDialog.ask() and not FirstStartDialog.ask()
    assert len(asked) == 2
    _account('Card', EUR)
    FirstStartDialog.ask()
    assert len(asked) == 2


@pytest.mark.parametrize("change", [
    "UPDATE residence SET currency_id=2", "UPDATE residence SET country_id=1", "UPDATE residence SET timezone='Asia/Tokyo'",
    "UPDATE residence SET since_timestamp=1600000000", "DELETE FROM residence",
    "INSERT INTO residence (since_timestamp, currency_id) VALUES (1600000000, 2)"])
def test_a_residence_stated_by_the_user_is_never_asked_nor_overwritten(prepare_db, asked, change):
    JalDB._exec(change, commit=True)
    JalResidence.invalidate_cache()
    rows = _rows()
    assert not FirstStartDialog.ask() and asked == []
    assert not JalResidence.state(EUR, 1, '') and _rows() == rows


def test_provided_currency_is_not_added_twice(prepare_db):
    assert CurrencyChoice().provide('EUR') == EUR
    pound = CurrencyChoice().provide('GBP')
    assert pound and CurrencyChoice().provide('GBP') == pound
    assert CurrencyChoice().provide('???') == 0


# ----------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def main_window(prepare_db):
    window = MainWindow(None)
    window.show()
    QApplication.processEvents()
    yield window
    window.close()
    window.deleteLater()


def _shown(operations) -> list:
    ui = operations.ui
    return [x.objectName() for x in (ui.OperationsTableView, ui.NoAccountsLbl, ui.NoOperationsLbl, ui.CreateAccountBtn,
                                     ui.OpeningBalanceBtn, ui.ImportStatementBtn) if x.isVisible()]


NO_ACCOUNTS = ['NoAccountsLbl', 'CreateAccountBtn', 'ImportStatementBtn']
NO_OPERATIONS = ['NoOperationsLbl', 'OpeningBalanceBtn', 'ImportStatementBtn']


def _open_balance(account_id):
    LedgerTransaction.create_new(LedgerTransaction.OpeningBalance, {
        'timestamp': d2t(240101), 'type': OpeningBalance.Money, 'account_id': account_id, 'amount': '100'})


def test_the_panel_leads_to_the_first_operation(main_window, monkeypatch):
    operations = main_window.findChild(OperationsWidget)
    assert _shown(operations) == NO_ACCOUNTS
    assert not operations.ui.ImportStatementBtn.menu().isEmpty()

    def create(dialog):
        dialog.ui.NameEdit.setText('Card')
        dialog._mapper.submit()
        dialog.accept()
        return dialog.result()
    monkeypatch.setattr(AccountDialog, 'exec', create)
    operations.ui.CreateAccountBtn.click()
    account_id = JalDB._read("SELECT id FROM accounts WHERE name='Card'")
    assert _shown(operations) == NO_OPERATIONS
    assert operations.operations_model.getAccount() == account_id     # its opening balance is entered next

    operations.ui.OpeningBalanceBtn.click()
    editor = operations.ui.OperationsTabs.currentWidget()
    assert editor.operation_type == LedgerTransaction.OpeningBalance
    assert editor.ui.account_widget.selected_id == account_id
    operations.ui.OperationsTabs.widgets[LedgerTransaction.OpeningBalance].revertChanges()

    _open_balance(account_id)
    main_window.ledger.rebuild()
    assert _shown(operations) == ['OperationsTableView']


def test_a_cancelled_account_leaves_the_panel(main_window, monkeypatch):
    operations = main_window.findChild(OperationsWidget)
    monkeypatch.setattr(AccountDialog, 'exec', lambda dialog: dialog.reject() or QDialog.Rejected)
    operations.ui.CreateAccountBtn.click()
    assert _shown(operations) == NO_ACCOUNTS and not JalAccount.any_exists()


# A rebuild of a ledger without operations doesn't tell that it is over
def test_the_panel_notices_an_account_made_from_the_menu(main_window):
    class Dialog(QDialog):
        data_changed = True

        def exec(self):
            _account('Card', EUR)
    main_window.onDataDialog(Dialog)
    assert _shown(main_window.findChild(OperationsWidget)) == NO_OPERATIONS


# An empty list of a period or of a search isn't an empty ledger
def test_the_panel_stays_away_from_a_ledger_with_operations(prepare_db):
    account_id = _account('Card', EUR)
    _open_balance(account_id)
    Ledger().rebuild(from_timestamp=0)
    window = MainWindow(None)
    window.show()
    QApplication.processEvents()
    operations = window.findChild(OperationsWidget)
    operations.operations_model.setDateRange(d2t(200101), d2t(200102))
    operations.refresh()
    assert _shown(operations) == ['OperationsTableView']
    window.close()
    window.deleteLater()
