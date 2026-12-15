from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_assets, create_actions, create_trades, create_transfers, create_bridges, \
    create_conversions, create_swaps, create_corporate_actions, create_quotes, operation_id
from jal.constants import BookAccount, PredefinedAsset, PredefinedCategory, PredefinedAccountType, SwapTreatment
from jal.db.account import JalAccountCreator
from jal.db.db import JalDB
from jal.db.ledger import Ledger, LedgerAmounts
from jal.db.operations import LedgerTransaction, CorporateAction

# Two buys of 1 A at 1.005 post 1.00 each on a 2-decimal account while the lots hold 2.01, so emptying the
# position leaves a 0.01 crumb that the operation has to pass on
ACC1, ACC2, USD = 1, 2, 2
A, B, C, D = 4, 5, 6, 7
T_BUY, T_OP = d2t(220101), d2t(220201)


@pytest.fixture
def crumb(prepare_db):
    for name in ('Acc1', 'Acc2'):
        JalAccountCreator(currency_id=USD, number='', name=name, investing=1, organization=1,
                          account_type=PredefinedAccountType.Broker).commit()
    create_assets([(x, f"Asset {x}", '', USD, PredefinedAsset.Crypto, 0) for x in ('A', 'B', 'C', 'D')])
    create_actions([(d2t(211201), ACC1, 1, [(PredefinedCategory.StartingBalance, 1000.0)])])
    create_trades(ACC1, [(T_BUY, T_BUY, A, 1.0, 1.005, 0.0), (T_BUY + 1, T_BUY + 1, A, 1.0, 1.005, 0.0)])
    yield


# Per operation: money rows by amount, asset rows (and assets in transit) by value - all in USD here
def _net(otype) -> Decimal:
    query = JalDB._exec("SELECT book_account, asset_id, amount, value FROM ledger WHERE otype=:otype AND oid=:oid",
                        [(":otype", otype), (":oid", operation_id(otype))])
    total = Decimal('0')
    while query.next():
        book, asset_id, amount, value = JalDB._read_record(query, cast=[int, int, Decimal, Decimal])
        carries_asset = book == BookAccount.Assets or (book == BookAccount.Transfers and asset_id != USD)
        total += value if carries_asset else amount
    return total


def _value(account_id, asset_id) -> Decimal:
    return LedgerAmounts("value_acc")[(BookAccount.Assets, account_id, asset_id)]


def test_transfer_carries_the_crumb(crumb):
    create_transfers([(T_OP, ACC1, 2.0, ACC2, 2.0, A)])
    Ledger().rebuild(from_timestamp=0)

    assert _net(LedgerTransaction.Transfer) == Decimal('0')
    assert _value(ACC1, A) == Decimal('0')
    assert _value(ACC2, A) == Decimal('2.00')


def test_bridge_carries_the_crumb(crumb):
    create_bridges([{'out_ts': T_OP, 'out_acc': ACC1, 'out_qty': 2.0, 'in_ts': T_OP + 60, 'in_acc': ACC2,
                     'in_qty': 2.0, 'asset': A}])
    Ledger().rebuild(from_timestamp=0)

    assert _net(LedgerTransaction.Bridge) == Decimal('0')
    assert _value(ACC2, A) == Decimal('2.00')


def test_conversion_carries_the_crumb(crumb):
    create_conversions(ACC1, [(T_OP, A, 2.0, B, 2.0)])
    Ledger().rebuild(from_timestamp=0)

    assert _net(LedgerTransaction.Conversion) == Decimal('0')
    assert _value(ACC1, B) == Decimal('2.00')


def test_swap_conversion_carries_the_crumb(crumb):
    create_swaps(ACC1, [(T_OP, A, 2.0, B, 2.0)], treatment=SwapTreatment.Conversion)
    Ledger().rebuild(from_timestamp=0)

    assert _net(LedgerTransaction.Swap) == Decimal('0')
    assert _value(ACC1, B) == Decimal('2.00')


# The sale is valued at 2 * 1.2345 = 2.469 and rounded once: 2.47 in, 2.00 out, the profit takes the rest
def test_swap_sale_is_rounded_once(crumb):
    create_quotes(A, USD, [(T_OP, 1.2345)])
    create_swaps(ACC1, [(T_OP, A, 2.0, B, 3.0)])
    Ledger().rebuild(from_timestamp=0)

    assert _net(LedgerTransaction.Swap) == Decimal('0')
    assert _value(ACC1, B) == Decimal('2.47')
    profit = JalDB._read("SELECT amount FROM ledger WHERE otype=:otype AND book_account=:incomes",
                         [(":otype", LedgerTransaction.Swap), (":incomes", BookAccount.Incomes)])
    assert Decimal(profit) == Decimal('-0.47')


def test_symbol_change_carries_the_crumb(crumb):
    create_corporate_actions(ACC1, [(T_OP, CorporateAction.SymbolChange, A, 2.0, 'A -> B', [(B, 2.0, 1.0)])])
    Ledger().rebuild(from_timestamp=0)

    assert _net(LedgerTransaction.CorporateAction) == Decimal('0')
    assert _value(ACC1, B) == Decimal('2.00')


def test_write_off_costs_what_the_books_held(crumb):
    create_corporate_actions(ACC1, [(T_OP, CorporateAction.WriteOff, A, 2.0, 'A written off', [])])
    Ledger().rebuild(from_timestamp=0)

    assert _net(LedgerTransaction.CorporateAction) == Decimal('0')
    assert LedgerAmounts("amount_acc")[(BookAccount.Costs, ACC1, USD)] == Decimal('2.00')


# A fee paid in A empties the position: its cost is what the books held, not the lots' 2.01
def test_asset_fee_costs_what_the_books_held(crumb):
    create_trades(ACC1, [(T_BUY + 2, T_BUY + 2, C, 1.0, 1.0, 0.0)])
    create_conversions(ACC1, [(T_OP, C, 1.0, D, 1.0, A, 2.0)])
    Ledger().rebuild(from_timestamp=0)

    assert _net(LedgerTransaction.Conversion) == Decimal('0')
    assert _value(ACC1, A) == Decimal('0')
    assert LedgerAmounts("amount_acc")[(BookAccount.Costs, ACC1, USD)] == Decimal('2.00')
