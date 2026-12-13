from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from tests.helpers import d2t, create_assets, create_actions, create_trades, create_quotes, create_transfers, \
    create_bridges, create_cross_chain_swaps
from jal.constants import BookAccount, PredefinedAsset, PredefinedCategory, PredefinedAccountType, SwapTreatment
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.asset import JalAsset
from jal.db.ledger import Ledger, LedgerAmounts

# A value in transit is rounded once, to the coarser precision of the two legs, so the legs cancel in Transfers
COARSE, FINE, EUR_ACC = 1, 2, 3        # USD precision 2 (the fixture's), USD precision 18, EUR precision 18
USD, A, B = 2, 4, 5
T_BUY, T_OUT, T_IN = d2t(220101), d2t(220201), d2t(220203)
BASIS = Decimal('1.111111111')          # of the one A that travels


@pytest.fixture
def wallets(prepare_db_fifo):
    JalAccountCreator(currency_id=USD, number='', name='Fine', investing=1, organization=1, precision=18,
                      account_type=PredefinedAccountType.Broker).commit()   # id = 2
    JalAccountCreator(currency_id=3, number='', name='Fine EUR', investing=1, organization=1, precision=18,
                      account_type=PredefinedAccountType.Broker).commit()   # id = 3
    create_assets([('A', 'Asset A', '', USD, PredefinedAsset.Crypto, 0),    # id = 4
                   ('B', 'Asset B', '', USD, PredefinedAsset.Crypto, 0)])   # id = 5
    create_actions([(d2t(211201), FINE, 1, [(PredefinedCategory.StartingBalance, 100.0)])])
    create_trades(FINE, [(T_BUY, T_BUY, A, 3.0, BASIS, 0.0)])
    yield


def _transit(asset_id, column="value_acc") -> Decimal:
    amounts = LedgerAmounts(column)
    return sum(amounts[(BookAccount.Transfers, account, asset_id)] for account in (COARSE, FINE, EUR_ACC))


def test_asset_transfer_legs_cancel(wallets):
    create_transfers([(T_OUT, FINE, 1, COARSE, 1, A)])
    Ledger().rebuild(from_timestamp=0)

    assert _transit(A) == Decimal('0')
    assert LedgerAmounts("value_acc")[(BookAccount.Assets, COARSE, A)] == Decimal('1.11')
    assert LedgerAmounts("value_acc")[(BookAccount.Assets, FINE, A)] == 3 * BASIS - Decimal('1.11')
    lot = JalAccount(COARSE).open_trades_list(JalAsset(A))[0]
    assert lot.open_price(adjusted=True) == BASIS          # the lot itself keeps its full cost


def test_bridge_legs_cancel(wallets):
    create_bridges([{'asset': A, 'out_ts': T_OUT, 'out_acc': FINE, 'out_qty': 1,
                     'in_ts': T_IN, 'in_acc': COARSE, 'in_qty': 1}])
    Ledger().rebuild(from_timestamp=0)

    assert _transit(A) == Decimal('0')
    assert LedgerAmounts("value_acc")[(BookAccount.Assets, FINE, A)] == 3 * BASIS - Decimal('1.11')


def test_cross_chain_conversion_swap_legs_cancel(wallets):
    create_cross_chain_swaps([{'ts': T_OUT, 'acc': FINE, 'out_asset': A, 'out_qty': 1, 'in_ts': T_IN,
                               'in_acc': COARSE, 'in_asset': B, 'in_qty': 2, 'treatment': SwapTreatment.Conversion}])
    Ledger().rebuild(from_timestamp=0)

    assert _transit(A) == Decimal('0')
    assert LedgerAmounts("value_acc")[(BookAccount.Assets, COARSE, B)] == Decimal('1.11')


# Sale proceeds are not rounded: the arriving lot opens from them, at the price the source deal closed at
def test_cross_chain_sale_swap_proceeds_are_not_rounded(wallets):
    create_quotes(A, USD, [(T_OUT, 1.23456789)])
    create_cross_chain_swaps([{'ts': T_OUT, 'acc': FINE, 'out_asset': A, 'out_qty': 1,
                               'in_ts': T_IN, 'in_acc': COARSE, 'in_asset': B, 'in_qty': 2}])
    Ledger().rebuild(from_timestamp=0)

    lot = JalAccount(COARSE).open_trades_list(JalAsset(B))[0]
    assert lot.open_price() == Decimal('1.23456789') / 2


# Accounts in different currencies never cancel in one currency: the parked value keeps the source's precision
def test_cross_currency_transit_is_not_rounded(wallets):
    create_quotes(USD, 3, [(T_IN, 0.9)])
    create_bridges([{'asset': A, 'out_ts': T_OUT, 'out_acc': FINE, 'out_qty': 1,
                     'in_ts': T_IN, 'in_acc': EUR_ACC, 'in_qty': 1}])
    Ledger().rebuild(from_timestamp=0)

    assert LedgerAmounts("value_acc")[(BookAccount.Transfers, FINE, A)] == BASIS
    assert LedgerAmounts("value_acc")[(BookAccount.Transfers, EUR_ACC, A)] == -BASIS * Decimal('0.9')
