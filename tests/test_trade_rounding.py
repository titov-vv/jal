from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from tests.helpers import d2t, create_assets, create_actions, create_trades
from jal.constants import BookAccount, PredefinedAsset, PredefinedCategory
from jal.db.db import JalDB
from jal.db.ledger import Ledger, LedgerAmounts
from jal.db.operations import LedgerTransaction

# A trade on a 2-decimal account posts money, asset value, fee and profit that net to zero
ACC, USD, A = 1, 2, 4


@pytest.fixture
def asset(prepare_db_fifo):
    create_assets([('A', 'Asset A', '', USD, PredefinedAsset.Stock, 0)])   # id = 4
    create_actions([(d2t(211201), ACC, 1, [(PredefinedCategory.StartingBalance, 1000.0)])])
    yield


def _rows(oid) -> dict:
    query = JalDB._exec("SELECT book_account, amount, value FROM ledger WHERE otype=:otype AND oid=:oid",
                        [(":otype", LedgerTransaction.Trade), (":oid", oid)])
    rows = {}
    while query.next():
        book, amount, value = JalDB._read_record(query, cast=[int, Decimal, Decimal])
        rows[book] = rows.get(book, Decimal('0')) + (value if book == BookAccount.Assets else amount)
    return rows


def _trade_oids() -> list:
    query = JalDB._exec("SELECT oid FROM trades ORDER BY timestamp")
    oids = []
    while query.next():
        oids.append(JalDB._read_record(query, cast=[int]))
    return oids


def test_opening_trade_asset_takes_the_crumb(asset):
    create_trades(ACC, [(d2t(220101), d2t(220101), A, 1.0, 53.485, 0.005)])
    Ledger().rebuild(from_timestamp=0)

    rows = _rows(_trade_oids()[0])
    assert rows == {BookAccount.Money: Decimal('-53.49'), BookAccount.Assets: Decimal('53.49')}


def test_closing_trade_profit_takes_the_crumb(asset):
    create_trades(ACC, [(d2t(220101), d2t(220101), A, 3.0, 1.115, 0.0),
                        (d2t(220201), d2t(220201), A, -1.0, 2.015, 0.025)])
    Ledger().rebuild(from_timestamp=0)

    rows = _rows(_trade_oids()[1])
    assert rows == {BookAccount.Money: Decimal('1.99'), BookAccount.Assets: Decimal('-1.12'),
                    BookAccount.Costs: Decimal('0.02'), BookAccount.Incomes: Decimal('-0.89')}


# Closing the short empties the position with a cent left in its value, which the profit absorbs
def test_short_round_trip_balances(asset):
    Ledger().rebuild(from_timestamp=0)
    money_before = LedgerAmounts("amount_acc")[(BookAccount.Money, ACC, USD)]
    profit_before = LedgerAmounts("amount_acc")[(BookAccount.Incomes, ACC, USD)]
    create_trades(ACC, [(d2t(220101), d2t(220101), A, -1.0, 1.115, 0.0),
                        (d2t(220201), d2t(220201), A, -1.0, 1.135, 0.0),
                        (d2t(220301), d2t(220301), A, 2.0, 1.0, 0.0)])
    Ledger().rebuild(from_timestamp=0)

    assert LedgerAmounts("value_acc")[(BookAccount.Assets, ACC, A)] == Decimal('0')
    money = LedgerAmounts("amount_acc")[(BookAccount.Money, ACC, USD)] - money_before
    profit = LedgerAmounts("amount_acc")[(BookAccount.Incomes, ACC, USD)] - profit_before
    assert money == Decimal('0.26')         # 1.12 + 1.14 received, 2.00 paid back
    assert profit == -money
