import pytest
from PySide6.QtCore import Qt

from tests.fixtures import project_root, data_path, prepare_db
from jal.constants import AssetLocation, PredefinedAccountType
from jal.data_import.statements import StatementChoice, Statements
from jal.db.account import JalAccountCreator
from jal.db.settings import JalSettings
from jal.net.chain_fetchers.fetchers import BlockchainChoice
from jal.widgets.helpers import menu_label
from jal.widgets.main_window import MainWindow
from jal.widgets.preferences_dialog import PreferencesDialog


@pytest.fixture
def window(prepare_db):
    main_window = MainWindow(None)
    yield main_window
    main_window.close()
    main_window.deleteLater()


# Unticks the given rows of a list and presses 'Ok' in the dialog that the main window opens
def _untick(monkeypatch, window, key, names):
    def answer(dialog):
        ticks = dialog._editors[key].list
        for row in [ticks.topLevelItem(i) for i in range(ticks.topLevelItemCount())]:
            row.setCheckState(0, Qt.Unchecked if names is None or row.text(0) in names else Qt.Checked)
        dialog.accept()
        return True
    monkeypatch.setattr(PreferencesDialog, 'exec', answer)
    window.showPreferences()


def _labels(menu):
    return [menu_label(x.text()).removesuffix('...') for x in menu.actions()]


def test_everything_is_in_the_menu_at_first(window):
    assert all(x.ticked and not x.locked for choice in (StatementChoice, BlockchainChoice) for x in choice().items())
    assert _labels(window.ui.menuStatement) == [menu_label(x['name']) for x in window.statements.items]
    assert _labels(window.ui.menuBlockchain) == [menu_label(x['name']) for x in window.chain_fetchers.items]


def test_a_stale_statement_says_so(prepare_db):
    assert [menu_label(x['name']) for x in Statements(None).items if x['name'].endswith("(old layout)")] == \
           ["VTB Investments (old layout)"]


def test_unticked_statement_leaves_the_menu_and_returns(window, monkeypatch):
    everything = _labels(window.ui.menuStatement)
    _untick(monkeypatch, window, StatementChoice.KEY, ["Bitget", "Revolut"])
    assert JalSettings().getStr(StatementChoice.KEY) == 'bitget,revolut'
    assert _labels(window.ui.menuStatement) == [x for x in everything if x not in ("Bitget", "Revolut")]

    # The items that stay load the module they are named after
    chosen = []
    window.statementGroup.triggered.disconnect()
    window.statementGroup.triggered.connect(lambda x: chosen.append(window.statements.items[x.data()]['name']))
    for action in window.ui.menuStatement.actions():
        action.trigger()
    assert [menu_label(x) for x in chosen] == _labels(window.ui.menuStatement)

    _untick(monkeypatch, window, StatementChoice.KEY, [])
    assert _labels(window.ui.menuStatement) == everything


def test_a_menu_without_items_is_hidden(window, monkeypatch):
    _untick(monkeypatch, window, BlockchainChoice.KEY, None)
    assert window.ui.menuBlockchain.actions() == []
    assert not window.ui.menuBlockchain.menuAction().isVisible() and window.ui.menuStatement.menuAction().isVisible()
    _untick(monkeypatch, window, BlockchainChoice.KEY, [])
    assert window.ui.menuBlockchain.menuAction().isVisible()


# What is stored is the hidden modules, so one that JAL gets later is shown without asking
def test_a_new_module_is_shown(prepare_db):
    JalSettings().setValue(StatementChoice.KEY, "bitget,removed_module")
    assert [x.key for x in StatementChoice().items() if not x.ticked] == ['bitget']


def test_wallets_of_a_blockchain_are_named(prepare_db):
    for i, name in enumerate(["Savings", "Daily"]):
        JalAccountCreator(2, '', name, account_type=PredefinedAccountType.Wallet, chain=AssetLocation.ETH_BLOCKCHAIN,
                          address='0x' + str(i + 1) * 40).commit()
    wallets = {x.texts[0]: x.texts[1] for x in BlockchainChoice().items()}
    assert set(wallets.pop("Ethereum").split(', ')) == {"Savings", "Daily"}
    assert set(wallets.values()) == {''}
