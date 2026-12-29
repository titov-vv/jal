import re
from decimal import Decimal
from pathlib import Path

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_assets, create_actions, create_trades, create_cross_chain_swaps, \
    create_swaps, symbol_id_for
from jal.constants import AssetLocation, PredefinedAsset, PredefinedCategory, PredefinedAccountType
from jal.data_import.statement import JSF
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.asset import JalAsset
from jal.db.operations import IncomeSpending, LedgerTransaction, Swap, Trade
from jal.db.symbol import JalSymbol
from jal.net import jupiter
from jal.net.chain_fetchers.solana import SolanaFetcher

ETH, USDC = 4, 5
ACC1, ACC2 = 1, 2
DAY = 86400


@pytest.fixture
def accounts(prepare_db):
    for name in ('Chain1', 'Chain2'):
        JalAccountCreator(currency_id=2, number='', name=name, investing=1, organization=1,
                          account_type=PredefinedAccountType.Broker).commit()
    create_assets([('ETH', 'Ethereum', '', 2, PredefinedAsset.Crypto, 0),      # ID = 4
                   ('USDC', 'USD Coin', '', 2, PredefinedAsset.Crypto, 0)])     # ID = 5


def test_an_account_name_is_taken(accounts):
    assert JalAccount.name_exists('Chain1')
    assert not JalAccount.name_exists('Chain') and not JalAccount.name_exists('')


def test_trade_numbers_of_a_day(accounts):
    day = d2t(210105)
    create_trades(ACC1, [(day, day, ETH, 1.0, 10.0, 0.0, 'first'), (day + DAY - 1, day + DAY, ETH, 1.0, 10.0, 0.0, 'last'),
                         (day - 1, day, ETH, 1.0, 10.0, 0.0, 'before'), (day + DAY, day + DAY, ETH, 1.0, 10.0, 0.0, 'after'),
                         (day, day, USDC, 1.0, 1.0, 0.0, 'other asset')])
    create_trades(ACC2, [(day, day, ETH, 1.0, 10.0, 0.0, 'other account')])
    assert sorted(Trade.numbers(ACC1, ETH, day, day + DAY)) == ['first', 'last']
    assert Trade.numbers(ACC2, USDC, day, day + DAY) == []


def test_amounts_of_a_category(accounts):
    create_actions([(d2t(210101), ACC1, 1, [(PredefinedCategory.Interest, 1.5), (PredefinedCategory.Fees, -0.5)]),
                    (d2t(210102), ACC1, 1, [(PredefinedCategory.Interest, 2.0)]),
                    (d2t(210102), ACC2, 1, [(PredefinedCategory.Interest, 7.0)])])
    amounts = sorted(tuple(x) for x in IncomeSpending.category_amounts(ACC1, PredefinedCategory.Interest))
    assert amounts == [(d2t(210101), Decimal('1.5')), (d2t(210102), Decimal('2'))]


def test_swaps_that_name_their_transaction(accounts):
    create_swaps(ACC1, [(d2t(210101), ETH, 1, USDC, 10)])    # has no hash
    swap = {'ts': d2t(210102), 'acc': ACC1, 'out_asset': ETH, 'out_qty': 1,
            'in_ts': d2t(210102), 'in_acc': ACC2, 'in_asset': USDC, 'in_qty': 10}
    first, second = create_cross_chain_swaps([swap | {'hash': '0x1'}, swap | {'hash': '0x2', 'out_qty': 2}])
    assert [(x['oid'], x['tx_hash']) for x in Swap.with_transaction()] == [(first, '0x1'), (second, '0x2')]
    assert [x['oid'] for x in Swap.with_transaction(first)] == [second]


# A ticker several listings share at one location names none of them
def test_a_listing_is_found_by_its_ticker(accounts):
    chain = AssetLocation.CRYPTO_LOCATIONS[0]
    listing = JalAsset(ETH).add_symbol('COIN', 2, chain)
    assert JalSymbol.find_by_ticker(chain, 'COIN').id() == listing
    assert JalSymbol.find_by_ticker(chain, 'NONE').id() == 0
    assert JalAsset.ids_by_listing('coin', chain, PredefinedAsset.Crypto) == [ETH]
    assert JalAsset.ids_by_listing('coin', chain, PredefinedAsset.Stock) == []
    JalAsset(USDC).add_symbol('COIN', 2, chain)
    assert JalSymbol.find_by_ticker(chain, 'COIN').id() == 0
    assert sorted(JalAsset.ids_by_listing('COIN', chain, PredefinedAsset.Crypto)) == [ETH, USDC]


# An order is waiting for its account if a pending send of this very wallet went to the address with the orders' note
def test_a_stored_order_makes_the_address_a_vault(accounts):
    fetcher = SolanaFetcher.__new__(SolanaFetcher)
    fetcher._account = JalAccount(ACC1)
    fetcher._data = {JSF.TRANSFERS: []}
    note = f"Sent to {jupiter.ORDERS_PROTOCOL}"

    def send(account, address, text, arrived_at=None):
        LedgerTransaction.create_new(LedgerTransaction.Transfer, {
            'withdrawal_timestamp': d2t(210101), 'withdrawal_account': account, 'withdrawal': Decimal('1'),
            'deposit_timestamp': d2t(210101), 'deposit_account': arrived_at, 'deposit': Decimal('0'),
            'symbol_id': symbol_id_for(ETH, 2), 'number': address, 'counterparty_address': address, 'note': text})
    send(ACC1, 'order', note)
    send(ACC1, 'no note', None)
    send(ACC1, 'another note', "Sent somewhere")
    send(ACC2, 'another wallet', note)
    send(ACC1, 'settled', note, arrived_at=ACC2)
    addresses = ('order', 'no note', 'another note', 'another wallet', 'settled', 'unknown')
    assert [x for x in addresses if fetcher._is_unboxed_vault(x)] == ['order']


# A query belongs to the class that owns the table, other code calls that class
def test_the_database_is_not_queried_from_outside(project_root):
    root = Path(project_root) / 'jal'
    assert (root / 'db' / 'db.py').exists()
    found = [str(x) for x in root.rglob('*.py')
             if x.relative_to(root).parts[0] not in ('db', 'updates')
             and re.search(r"\bJalDB(\(\))?\._(exec|read)", x.read_text(encoding='utf-8'))]
    assert found == []
