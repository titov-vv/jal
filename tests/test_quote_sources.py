# The quote download dialog lists exchange rates and the places that have something to download between its dates
import pytest
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QWidget

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from tests.helpers import d2t, create_trades
from jal.constants import AssetLocation, PredefinedAccountType, PredefinedAsset
from jal.db.account import JalAccountCreator
from jal.db.asset import JalAssetCreator
from jal.db.ledger import Ledger
from jal.net.downloader import QuotesUpdateDialog

RATES = AssetLocation.BANK_ACCOUNT
NYSE = AssetLocation.NYSE_EXCHANGE
LSE = AssetLocation.LSE_EXCHANGE


@pytest.fixture
def parent(prepare_db_fifo):   # KEPT is held for good, SOLD was held in January 2021 only
    ids = {}
    for ticker, place in (('KEPT', NYSE), ('SOLD', LSE), ('NEVER', AssetLocation.XETRA_EXCHANGE)):
        creator = JalAssetCreator(PredefinedAsset.Stock, ticker)
        creator.add_symbol(ticker, 2, location_id=place)
        ids[ticker] = creator.commit().id()
    create_trades(1, [(d2t(210105), d2t(210105), ids['KEPT'], 1, 10, 0),
                      (d2t(210105), d2t(210105), ids['SOLD'], 1, 10, 0),
                      (d2t(210120), d2t(210120), ids['SOLD'], -1, 10, 0),
                      (d2t(210210), d2t(210210), ids['KEPT'], 1, 10, 0)])
    Ledger().rebuild(from_timestamp=0)
    widget = QWidget()
    yield widget
    widget.deleteLater()


def _dialog(parent, begin=QDate(2021, 1, 1), end=QDate(2021, 1, 31)) -> QuotesUpdateDialog:
    dialog = QuotesUpdateDialog(parent)
    dialog.ui.EndDateEdit.setDate(end)
    dialog.ui.StartDateEdit.setDate(begin)
    return dialog


def _tick(dialog, source, state):
    items = [dialog.ui.SourcesList.item(i) for i in range(dialog.ui.SourcesList.count())]
    next(x for x in items if x.data(Qt.UserRole + 1) == source).setCheckState(state)


def test_rates_are_named_and_only_places_in_use_are_listed(parent):
    dialog = _dialog(parent)
    assert dialog.ui.SourcesList.item(0).text() == "Exchange rates (central banks)"
    assert set(dialog.getSourceList()) == {RATES, NYSE, LSE}
    assert dialog.ui.AllSourcesCheck.checkState() == Qt.Checked


def test_the_list_follows_the_dates(parent):
    dialog = _dialog(parent, begin=QDate(2021, 3, 1), end=QDate(2021, 3, 31))
    assert set(dialog.getSourceList()) == {RATES, NYSE}        # nothing was sold in March
    dialog.ui.StartDateEdit.setDate(QDate(2021, 1, 10))
    assert set(dialog.getSourceList()) == {RATES, NYSE, LSE}


def test_an_unticked_place_stays_unticked_when_the_dates_change(parent):
    dialog = _dialog(parent)
    _tick(dialog, LSE, Qt.Unchecked)
    dialog.ui.StartDateEdit.setDate(QDate(2021, 1, 25))        # LSE leaves the list
    dialog.ui.StartDateEdit.setDate(QDate(2021, 1, 1))         # and comes back
    assert set(dialog.getSourceList()) == {RATES, NYSE}
    assert dialog.ui.AllSourcesCheck.checkState() == Qt.PartiallyChecked
    _tick(dialog, LSE, Qt.Checked)
    dialog.ui.StartDateEdit.setDate(QDate(2021, 1, 2))
    assert set(dialog.getSourceList()) == {RATES, NYSE, LSE}


# A wallet's chain is asked for balances, so it is listed even when nothing the wallet holds is priced there
def test_the_chain_of_a_wallet_is_listed(parent):
    JalAccountCreator(currency_id=2, number='', name='Wallet', investing=1, organization=1,
                      account_type=PredefinedAccountType.Wallet, address='0x' + '1' * 40,
                      chain=AssetLocation.ETH_BLOCKCHAIN).commit()
    assert AssetLocation.ETH_BLOCKCHAIN in _dialog(parent).getSourceList()
