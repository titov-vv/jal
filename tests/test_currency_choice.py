import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import create_quotes, d2t
from jal.constants import AssetLocation, PredefinedAsset, SymbolId
from jal.db.account import JalAccountCreator
from jal.db.asset import JalAsset, JalAssetCreator
from jal.db.currency import CurrencyChoice
from jal.db.db import JalDB
from jal.db.symbol import JalSymbol
from jal.widgets.account_select import CurrencyComboBox
from jal.widgets.preferences_dialog import PreferencesDialog

RUB, USD, EUR = 1, 2, 3
RUB_N, USD_N, EUR_N, GBP_N, GEL_N = '643', '840', '978', '826', '981'     # ISO 4217 numbers


@pytest.fixture
def parent(prepare_db):
    holder = QWidget()
    yield holder
    holder.deleteLater()


def _item(key):
    return next(x for x in CurrencyChoice().items() if x.key == key)


def _ledger():
    return {x.symbol() for x in JalAsset.get_currencies()}


def _currency(code):
    return next(x for x in JalAsset.get_currencies() if x.symbol() == code)


def _add(*numbers):
    CurrencyChoice().apply({x.key for x in CurrencyChoice().items() if x.ticked} | set(numbers))


# ----------------------------------------------------------------------------------------------------------------------
def test_currency_file_is_sound():
    known = CurrencyChoice._known()
    assert len(known) == len({x['code'] for x in known}) == len({x['number'] for x in known})
    for x in known:
        assert len(x['code']) == 3 and x['code'].isupper() and len(x['number']) == 3 and x['number'].isdigit()
        assert x['en'] and x['ru'] and set(x['rates']) <= {"ECB", "CBR"}


def test_ticks_are_the_currencies_of_the_ledger(prepare_db):
    items = CurrencyChoice().items()
    assert {x.key for x in items if x.ticked} == {RUB_N, USD_N, EUR_N}
    assert [x.ticked for x in items[:4]] == [True, True, True, False]      # these are on top
    assert _item(GBP_N).texts[0] == 'GBP' and 'ECB' in _item(GBP_N).texts[2]
    assert _item(GEL_N).texts[2] == 'CBR'


def test_ticked_currency_is_added_and_unticked_removed(prepare_db):
    _add(GBP_N)
    gbp = _currency('GBP')
    listing = JalSymbol(gbp.listing_id())
    assert gbp.type() == PredefinedAsset.Money
    assert (listing.location(), listing.currency()) == (AssetLocation.BANK_ACCOUNT, gbp.id())
    assert listing.identifier(SymbolId.ISO4217_CODE) == GBP_N
    create_quotes(gbp.id(), EUR, [(d2t(260110), '1.15')])     # its own rates don't hold it
    assert _item(GBP_N).ticked and not _item(GBP_N).locked

    CurrencyChoice().apply({RUB_N, USD_N, EUR_N})
    assert _ledger() == {'RUB', 'USD', 'EUR'}
    assert JalDB._read("SELECT COUNT(*) FROM quotes") == 0


def test_nothing_changes_without_a_change_of_ticks(prepare_db):
    _add(GBP_N)
    before = JalDB._read_to_list("SELECT id, symbol FROM asset_symbol")
    _add()
    assert JalDB._read_to_list("SELECT id, symbol FROM asset_symbol") == before


# ----------------------------------------------------------------------------------------------------------------------
def _account(currency):
    JalAccountCreator(currency, 'X', 'Bank').commit()


def _residence(currency):
    JalDB._exec("INSERT INTO residence (since_timestamp, currency_id) VALUES (1700000000, :id)", [(":id", currency)], commit=True)


def _listing(currency):
    JalAssetCreator(PredefinedAsset.Stock, 'Share').commit().add_symbol('VOD', currency, AssetLocation.LSE_EXCHANGE)


def _price(currency):
    share = JalAssetCreator(PredefinedAsset.Stock, 'Share').commit()
    share.add_symbol('VOD', USD, AssetLocation.NYSE_EXCHANGE)
    create_quotes(share.id(), currency, [(d2t(260110), '5')])


def _payment(currency):
    account = JalAccountCreator(USD, 'X', 'Bank').commit()
    JalDB._exec("INSERT INTO actions (timestamp, account_id, peer_id, alt_currency_id) VALUES (1700000000, :account, 1, :id)",
                [(":account", account.id()), (":id", currency)], commit=True)


@pytest.mark.parametrize("use", [_account, _residence, _listing, _price, _payment])
def test_used_currency_is_locked_and_stays(prepare_db, use):
    _add(GBP_N)
    use(_currency('GBP').id())
    JalDB().invalidate_cache()
    assert _item(GBP_N).locked and _item(GBP_N).texts[3]
    CurrencyChoice().apply({USD_N, EUR_N})
    assert 'GBP' in _ledger()


# A table that starts to refer to currencies has to be either counted as a use or added here
def test_every_reference_to_a_currency_is_known(prepare_db):
    counted = {('accounts', 'currency_id'), ('residence', 'currency_id'), ('asset_symbol', 'currency_id'),
               ('quotes', 'currency_id'), ('actions', 'alt_currency_id')}
    own = {('asset_symbol', 'asset_id'), ('asset_data', 'asset_id'), ('quotes', 'asset_id')}    # goes with the currency
    calculated = {('ledger', 'asset_id'), ('trades_opened', 'asset_id'), ('trades_closed', 'asset_id'),
                  ('chain_balances', 'asset_id'), ('receivables', 'asset_id')}
    references = set()
    for table in JalDB._read_to_list("SELECT name FROM sqlite_master WHERE type='table'"):
        for row in JalDB._read_to_list(f"SELECT \"from\" AS field, \"table\" AS target FROM pragma_foreign_key_list('{table}')", named=True):
            if row['target'] == 'assets':
                references.add((table, row['field']))
    assert references == counted | own | calculated


# ----------------------------------------------------------------------------------------------------------------------
def test_currencies_rates_are_kept_in(prepare_db):
    JalDB._exec("UPDATE residence SET currency_id=:usd", [(":usd", USD)], commit=True)
    assert _item(EUR_N).locked and _item(USD_N).locked       # rates of the ECB and prices of crypto
    assert not _item(RUB_N).locked
    _add(GEL_N)                                                # only the CBR has its rate
    assert _item(RUB_N).locked
    CurrencyChoice().apply({USD_N, EUR_N})
    assert _ledger() == {'USD', 'EUR', 'RUB'}                 # it was in use until GEL left
    CurrencyChoice().apply({USD_N, EUR_N})
    assert _ledger() == {'USD', 'EUR'}
    CurrencyChoice().apply({USD_N, EUR_N, GEL_N})
    assert _ledger() == {'USD', 'EUR', 'GEL', 'RUB'}          # comes together with the rates it keeps


def test_currency_unknown_to_iso_is_shown(prepare_db):
    old = JalAssetCreator(PredefinedAsset.Money, 'Croatian kuna').commit()
    old.add_symbol('HRK', old.id(), AssetLocation.BANK_ACCOUNT)
    item = _item(f"#{old.id()}")
    assert item.ticked and not item.locked and item.texts[:2] == ('HRK', 'Croatian kuna')
    # An import creates a currency without the number, and it is the same currency all the same
    pound = JalAssetCreator(PredefinedAsset.Money, '').commit()
    pound.add_symbol('GBP', pound.id(), AssetLocation.BANK_ACCOUNT)
    assert _item(GBP_N).ticked
    _add(GBP_N)
    assert [x.symbol() for x in JalAsset.get_currencies()].count('GBP') == 1


# ----------------------------------------------------------------------------------------------------------------------
def _rows(ticks):
    return {ticks.list.topLevelItem(i).text(0): ticks.list.topLevelItem(i) for i in range(ticks.list.topLevelItemCount())}


def test_preferences_page(parent):
    dialog = PreferencesDialog(parent)
    ticks = dialog._editors['Currencies']
    rows = _rows(ticks)
    assert not rows['EUR'].flags() & Qt.ItemIsUserCheckable and rows['GBP'].flags() & Qt.ItemIsUserCheckable
    ticks.search.setText('  POUND ')
    assert not rows['GBP'].isHidden() and rows['EUR'].isHidden()
    rows['GBP'].setCheckState(0, Qt.Checked)
    ticks.search.setText('zzz')                               # a hidden row keeps its tick
    dialog.reject()
    assert 'GBP' not in _ledger()
    dialog.accept()
    assert _ledger() == {'RUB', 'USD', 'EUR', 'GBP'}


def test_currency_box_follows_the_list(parent):
    _add(GBP_N)
    box = CurrencyComboBox(parent)
    box.setIndex(_currency('GBP').id())
    _add(GEL_N)
    box.reload()
    assert box.currentText() == 'GBP' and box.findText('GEL') != -1
    CurrencyChoice().apply({RUB_N, USD_N, EUR_N})
    box.reload()
    assert box.findText('GBP') == -1 and box.selected_id == JalAsset.get_base_currency() and box.currentText() == 'RUB'
