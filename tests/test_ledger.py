from collections import defaultdict
from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo, prepare_db_ledger
from tests.helpers import d2t, create_stocks, create_actions, create_trades, create_quotes, \
    create_corporate_actions, create_stock_dividends, create_transfers, create_dividends, symbol_id_for, \
    create_conversions, create_swaps, create_bridges, \
    nth_operation, \
    operation_id
from jal.constants import BookAccount, PredefinedCategory, AssetLocation, Setup
from jal.db.db import JalDB
from jal.db.ledger import Ledger, LedgerAmounts
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.asset import JalAsset
from jal.db.peer import JalPeer
from jal.db.settings import JalSettings
from jal.db.operations import LedgerTransaction, LedgerError, AssetPayment, AssetIncome, CorporateAction, Transfer, \
    Conversion, Swap, Bridge, ChainAction, Trade


#-----------------------------------------------------------------------------------------------------------------------
def test_empty_ledger(prepare_db_ledger):
    # Build ledger from scratch
    ledger = Ledger()
    ledger.rebuild(from_timestamp=0)


def test_ledger(prepare_db_ledger):
    actions = [
        (1638349200, 1, 1, [(5, -100.0)]),
        (1638352800, 1, 1, [(6, -30.0), (8, 55.0)]),
        (1638356400, 1, 1, [(7, 84.0)])
    ]
    create_actions(actions)

    # Build ledger from scratch
    ledger = Ledger()
    ledger.rebuild(from_timestamp=0)

    # validate book amounts
    amounts = LedgerAmounts("amount_acc")
    expected_book_amounts = {
        BookAccount.Costs: Decimal('130'),
        BookAccount.Incomes: Decimal('-139'),
        BookAccount.Money: Decimal('9'),
        BookAccount.Assets: Decimal('0'),
        BookAccount.Liabilities: Decimal('0'),
        BookAccount.Transfers: Decimal('0')
    }
    for book in expected_book_amounts:
        assert amounts[(book, 1, 1)] == expected_book_amounts[book]

    actions = [
        (1638360000, 1, 1, [(5, -34.0)]),
        (1638363600, 1, 1, [(7, 11.0)])
    ]
    create_actions(actions)

    # Build ledger for recent transactions only
    ledger = Ledger()
    ledger.rebuild()

    # validate book amounts and values
    amounts = LedgerAmounts("amount_acc")
    values = LedgerAmounts("value_acc")
    expected_book_amounts = {
        BookAccount.Costs: Decimal('164'),
        BookAccount.Incomes: Decimal('-1.5E+2'),
        BookAccount.Money: Decimal('0'),
        BookAccount.Assets: Decimal('0'),
        BookAccount.Liabilities: Decimal('-14'),
        BookAccount.Transfers: Decimal('0')
    }
    expected_book_values = {
        BookAccount.Costs: Decimal('0'),
        BookAccount.Incomes: Decimal('0'),
        BookAccount.Money: Decimal('0'),
        BookAccount.Assets: Decimal('0'),
        BookAccount.Liabilities: Decimal('0'),
        BookAccount.Transfers: Decimal('0')
    }
    for book in expected_book_amounts:
        assert amounts[(book, 1, 1)] == expected_book_amounts[book]
        assert values[(book, 1, 1)] == expected_book_values[book]

    # Re-build from the middle - validation should pass again
    ledger.rebuild(from_timestamp=1638352800)
    for book in expected_book_amounts:
        assert amounts[(book, 1, 1)] == expected_book_amounts[book]
        assert values[(book, 1, 1)] == expected_book_values[book]


def test_ledger_rounding(prepare_db_fifo):
    create_stocks([('A', 'A SHARE'), ('B', 'B SHARE')], currency_id=1)  # id = 4, 5
    test_trades = [
        (1609567200, 1609653600, 4, 2.0, 100.0, 1.0),  # + 2 A @ 100.0
        (1609891200, 1609977600, 5, -1.0, 200.0, 1.0),   # -1 B @ 200.0
        (1610064000, 1610150400, 5, -1.0, 200.0, 1.0),   # -1 B @ 200.0
        (1610236800, 1610323200, 5, -1.0, 200.0, 1.0)    # -1 B @ 200.0
    ]
    create_trades(1, test_trades)
    test_corp_actions = [
        (1609729200, 4, 4, 2.0, 'Split 2 A -> 3 B', [(5, 3.0, 1.0)])
    ]
    create_corporate_actions(1, test_corp_actions)

    ledger = Ledger()
    ledger.rebuild(from_timestamp=0)

    amount = LedgerAmounts("amount")
    amount_acc = LedgerAmounts("amount_acc")
    value_acc = LedgerAmounts("value_acc")
    assert amount_acc[(BookAccount.Assets, 1, 5)] == Decimal('0')
    assert value_acc[(BookAccount.Assets, 1, 5)] == Decimal('0')
    assert amount_acc[(BookAccount.Incomes, 1, 2)] == Decimal('-10400')
    assert amount[(BookAccount.Incomes, 1, 2)] == Decimal('-133.34')

def test_buy_sell_change(prepare_db_fifo):
    # Prepare single stock
    create_stocks([('A', 'A SHARE')], currency_id=2)  # id = 4

    test_trades = [
        (1609567200, 1609653600, 4, 10.0, 100.0, 1.0),
        (1609729200, 1609815600, 4, -7.0, 200.0, 5.0)
    ]
    create_trades(1, test_trades)

    # insert action between trades to shift frontier
    create_actions([(1609642800, 1, 1, [(7, 100.0)])])

    # Build ledger
    ledger = Ledger()
    ledger.rebuild(from_timestamp=0)

    # Validate initial deal quantity
    trades = JalAccount(1).closed_trades_list()
    assert len(trades) == 1
    assert trades[0].qty() == Decimal('7')

    # Modify closing deal quantity
    nth_operation(LedgerTransaction.Trade, 2).update_qty(Decimal('-5'))

    # Re-build ledger from last actual data
    ledger.rebuild()

    # Check that deal quantity remains correct
    trades = JalAccount(1).closed_trades_list()
    assert len(trades) == 1
    assert trades[0].qty() == Decimal('5')

    trades = JalAccount(1).open_trades_list(JalAsset(4))
    assert len(trades) == 1

    # Add one more trade
    create_trades(1, [(1609815600, 1609902000, 4, -8.0, 150.0, 3.0)])

    # Re-build ledger from last actual data
    ledger.rebuild()

    # Check that deal quantity remains correct
    trades = JalAccount(1).closed_trades_list()
    assert len(trades) == 2
    open_trades = JalAccount(1).open_trades_list(JalAsset(4))
    assert len(open_trades) == 1

    nth_operation(LedgerTransaction.Trade, 2).delete()

    open_trades = JalAccount(1).open_trades_list(JalAsset(4))
    assert len(open_trades) == 1
    assert ledger.getCurrentFrontier() < 1609729200

    # Re-build ledger from last actual data
    ledger.rebuild()

    # Check that deal quantity remains correct
    trades = JalAccount(1).closed_trades_list()
    assert len(trades) == 1
    assert trades[0].qty() == Decimal('8')


def test_stock_dividend_change(prepare_db_fifo):
    # Prepare single stock
    create_stocks([('A', 'A SHARE')], currency_id=2)   # id = 4

    test_trades = [
        (1628852820, 1629158400, 4, 2.0, 53.13, 0.34645725),
        (1628852820, 1629158400, 4, 8.0, 53.13, -0.0152),
        (1643628654, 1643760000, 4, 5.0, 47.528, 0.35125725),
        (1644351123, 1644523923, 4, -17.0, 60.0, 0.0)
    ]
    create_trades(1, test_trades)

    # Insert a stock dividend between trades
    stock_dividends = [
        (AssetIncome.StockDividend, 1643907900, 1, 4, 2.0, 2, 54.0, 0.0, 'Stock dividend +2 A')
    ]
    create_stock_dividends(stock_dividends)

    # insert action between trades and stock dividend to shift frontier
    create_actions([(1643746000, 1, 1, [(7, 100.0)])])

    # Build ledger
    ledger = Ledger()
    ledger.rebuild(from_timestamp=0)

    # Validate initial deal quantity
    trades = JalAccount(1).closed_trades_list()
    assert len(trades) == 4

    # Modify stock dividend
    nth_operation(LedgerTransaction.AssetIncome, 1).update_amount(Decimal('3.0'))

    # Re-build ledger from last actual data
    ledger.rebuild()

    # Check that deal quantity remains correct
    trades = JalAccount(1).closed_trades_list()
    assert len(trades) == 4

    # Put quotation back and rebuild
    create_quotes(4, 2, [(1643907900, 54.0)])

    # Re-build ledger from last actual data
    ledger.rebuild()

    # Check that deal quantity remains correct
    trades = JalAccount(1).closed_trades_list()
    assert len(trades) == 4


def test_fifo(prepare_db_fifo):
    # Prepare an account to transfer asset from
    transfer_account = JalAccountCreator(currency_id=2, number='12345', name='Transfer Acc.', investing=1,
                                         organization=1, precision=10).commit()
    assert transfer_account.id() == 2
    create_actions([(d2t(240101), 2, 1, [(PredefinedCategory.Income, 1000.0)])])
    # Prepare trades and corporate actions setup
    test_assets = [
        ('A', 'A SHARE'),   # asset_id == 4, single buy and sell operation
        ('B', 'B SHARE'),   # 1 buy operation closed with 2 sells
        ('C', 'C SHARE'),   # 2 buy operations closed with 1 sell
        ('D', 'D SHARE'),   # 1 short sell with 2 buy operations
        ('E', 'E SHARE'),   # 2 short sells closed with 1 buy operation
        ('F', 'F SHARE'),   # multiple buy-sell operations with 11 deals as result
        ('G1', 'G SHARE BEFORE'),    # 1 buy operation that is closed with symbol change
        ('G2', 'G SHARE AFTER'),     # this stock appears after symbol change, then spins-off H and closed with 1 sell
        ('H', 'H SPIN-OFF FROM G'),  # spun-off from G2 and closed with single sell
        ('K', 'K SHARE'),   # 1 buy closed with symbol change to M
        ('L', 'L SHARE'),   # buy, buy, sell in 1 day (1 deal), split 1:2, conversion to M
        ('M', 'M SHARE'),   # symbol change from K and 2 conversions from L, then split 5:1, 1 sell (3 deals)
        ('N', 'N WITH STOCK DIVIDEND'),  # 5 buy, then 1 stock dividend, then sell 1 and 5 (3 deals)
        ('O', 'O SHARE'),   # buy/sell, buy/sell
        ('P', 'P SHARE'),   # buy/sell, sell/buy, sell/sell/buy (4 deals)
        ('Q', 'Q SHARE'),   # 3 buy via 2 sells and buy/sell (5 deals in total)
        ('R', 'WITH ASSET TRANSFER')  # id == 20, buy on 2 different accounts, transfer and sell (3 deals)
    ]
    create_stocks(test_assets, currency_id=2)

    test_corp_actions = [
        (1606899600, 3, 10, 100.0, 'Symbol change G1 -> G2', [(11, 100.0, 1.0)]),
        (1606986000, 2, 11, 100.0, 'Spin-off H from G2', [(11, 100.0, 0.8), (12, 20.0, 0.2)]),
        (d2t(201214), 4, 14, 15.0, 'Split L 15 -> 30', [(14, 30.0, 1.0)]),
        (d2t(201215), 3, 13, 5.0, 'Another symbol change K -> M', [(15, 5.0, 1.0)]),
        (d2t(201216), 1, 14, 30.0, 'Merger 30 L into 20 M', [(15, 20.0, 1.0)]),
        (d2t(201217), 4, 15, 25.0, 'Split M 25 -> 5', [(15, 5.0, 1.0)])
    ]
    create_corporate_actions(1, test_corp_actions)

    stock_dividends = [
        (AssetIncome.StockDividend, 1608368400, 1, 16, 1.0, 2, 1050.0, 60.0, 'Stock dividend +1 N')
    ]
    create_stock_dividends(stock_dividends)

    test_trades = [
        (1609567200, 1609653600, 4, 10.0, 100.0, 1.0),
        (1609653600, 1609740000, 4, -10.0, 200.0, 5.0),
        (1609653600, 1609740000, 5, 10.0, 100.0, 1.0),
        (1609740000, 1609826400, 5, -3.0, 200.0, 2.0),
        (1609740000, 1609826400, 5, -7.0, 50.0, 3.0),
        (1609826400, 1609912800, 6, 2.0, 100.0, 2.0),
        (1609912800, 1609999200, 6, 8.0, 200.0, 2.0),
        (1609999200, 1610085600, 6, -10.0, 50.0, 2.0),
        (1610085600, 1610172000, 7, -100.0, 1.0, 1.0),
        (1610172000, 1610258400, 7, 50.0, 2.0, 1.0),
        (1610258400, 1610344800, 7, 50.0, 1.5, 1.0),
        (1610344800, 1610431200, 8, -1.3, 100.0, 1.0),
        (1610431200, 1610517600, 8, -1.7, 200.0, 1.0),
        (1610517600, 1610604000, 8, 3.0, 50.0, 1.0),
        (1610604000, 1610690400, 9, 10.0, 100.0, 0.0),
        (1610690400, 1610776800, 9, -7.0, 200.0, 0.0),
        (1610776800, 1610863200, 9, -5.0, 200.0, 0.0),
        (1610863200, 1610949600, 9, -10.0, 200.0, 0.0),
        (1610949600, 1611036000, 9, -8.0, 200.0, 0.0),
        (1611036000, 1611122400, 9, 40.0, 100.0, 0.0),
        (1611122400, 1611208800, 9, -11.0, 200.0, 0.0),
        (1611208800, 1611295200, 9, -18.0, 200.0, 0.0),
        (1611295200, 1611381600, 9, 15.0, 300.0, 0.0),
        (1611381600, 1611468000, 9, -3.0, 200.0, 0.0),
        (1611468000, 1611554400, 9, -2.0, 200.0, 0.0),
        (1611554400, 1611640800, 9, -1.0, 200.0, 0.0),
        (1606813200, 1606856400, 10, 100.0, 10.0, 0.0),
        (1607072400, 1607115600, 11, -100.0, 20.0, 0.0),
        (1607158800, 1607202000, 12, -20.0, 10.0, 0.0),
        (d2t(201210), d2t(201210), 13, 5.0, 20.0, 0.0),
        (d2t(201211), d2t(201211), 14, 10.0, 25.0, 0.0),
        (d2t(201212), d2t(201212), 14, 10.0, 50.0, 0.0),
        (d2t(201213), d2t(201213), 14, -5.0, 40.0, 0.0),
        (1608195600, 1608238800, 15, -5.0, 200.0, 1.0),
        (1608282000, 1608325200, 16, 5.0, 1000.0, 0.0),
        (1608454800, 1608498000, 16, -1.0, 1000.0, 0.0),
        (1608541200, 1608584400, 16, -5.0, 1100.0, 0.0),
        (1608616800, 1608670800, 17, 8.0, 130.0, 0.0),
        (1608624000, 1608670800, 17, -8.0, 120.0, 0.0),
        (1608620400, 1608670800, 17, 22.0, 110.0, 0.0),
        (1608627600, 1608670800, 17, -22.0, 120.0, 0.0),
        (1608703200, 1608757200, 18, 1.0, 1000.0, 0.0),
        (1608706800, 1608757200, 18, -1.0, 2000.0, 0.0),
        (1608710400, 1608757200, 18, -1.0, 1900.0, 0.0),
        (1608714000, 1608757200, 18, 1.0, 2700.0, 0.0),
        (1608717600, 1608757200, 18, -1.0, 3000.0, 0.0),
        (1608721200, 1608757200, 18, -1.0, 2000.0, 0.0),
        (1608724800, 1608757200, 18, 2.0, 2500.0, 0.0),
        (d2t(210405), d2t(210406), 19, +5.0, 100, 0.0),
        (d2t(210405), d2t(210406), 19, +12.0, 100, 0.0),
        (d2t(210405), d2t(210406), 19, +8.0, 100, 0.0),
        (d2t(210409), d2t(210410), 19, -20.0, 200, 0.0),
        (d2t(210409), d2t(210410), 19, -5.0, 200, 0.0),
        (d2t(210501), d2t(210502), 19, +10.0, 200, 0.0),
        (d2t(210510), d2t(210511), 19, -10.0, 100, 0.0),
        (d2t(240503), d2t(210504), 20, +10.0, 200, 0.0),  # Buy the same asset R after transfer
        (d2t(240507), d2t(210508), 20, -3.0, 200, 0.0),   # Sell asset R after transfer in 3 different operations
        (d2t(240509), d2t(210510), 20, -10.0, 200, 0.0),
        (d2t(240511), d2t(210512), 20, -7.0, 200, 0.0)
    ]
    create_trades(1, test_trades)

    transfer_trades = [
        (d2t(240501), d2t(240502), 20, +10.0, 100, 0.0)   # Buy asset R for further transfer to another account
    ]
    create_trades(2, transfer_trades)
    create_transfers([(d2t(240505), 2, 10.0, 1, 0.0, 20)])  # Move asset R from acc.id2 to acc.id1 (with no currency/value change)

    # Build ledger
    ledger = Ledger()
    ledger.rebuild(from_timestamp=0)

    # Check single deal
    trades = JalAccount(1).closed_trades_list(asset=JalAsset(4))
    assert len(trades) == 1
    assert trades[0].profit() == Decimal('994.0')
    assert trades[0].fee() == Decimal('6.0')

    # One buy multiple sells
    trades = JalAccount(1).closed_trades_list(asset=JalAsset(5))
    assert len(trades) == 2
    assert sum([x.profit() for x in trades]) == Decimal('-56')
    assert sum([x.fee() for x in trades]) == Decimal('6')

    # Multiple buy one sell
    trades = JalAccount(1).closed_trades_list(asset=JalAsset(6))
    assert len(trades) == 2
    assert sum([x.profit() for x in trades]) == Decimal('-1306')
    assert sum([x.fee() for x in trades]) == Decimal('6')

    # One sell multiple buys
    trades = JalAccount(1).closed_trades_list(asset=JalAsset(7))
    assert len(trades) == 2
    assert sum([x.profit() for x in trades]) == Decimal('-78')
    assert sum([x.fee() for x in trades]) == Decimal('3')

    # Multiple sells one buy
    trades = JalAccount(1).closed_trades_list(asset=JalAsset(8))
    assert len(trades) == 2
    assert sum([x.profit() for x in trades]) == Decimal('317')
    assert sum([x.fee() for x in trades]) == Decimal('3')

    # Multiple buys and sells
    trades = JalAccount(1).closed_trades_list(asset=JalAsset(9))
    assert len(trades) == 11
    assert sum([x.profit() for x in trades]) == Decimal('3500')
    assert sum([x.fee() for x in trades]) == Decimal('0')

    trades = JalAccount(1).closed_trades_list(asset=JalAsset(19))
    assert len(trades) == 5
    assert [x.qty() for x in trades if x.asset().id() == 19] == [Decimal('5'), Decimal('12'), Decimal('3'), Decimal('5'), Decimal('10')]

    # Symbol change
    trades = JalAccount(1).closed_trades_list(asset=JalAsset(10))
    assert len(trades) == 0
    trades = JalAccount(1).closed_trades_list(asset=JalAsset(11))
    assert len(trades) == 1
    assert sum([x.profit() for x in trades]) == Decimal('1200')

    # Spin-off
    trades = JalAccount(1).closed_trades_list(asset=JalAsset(12))
    assert len(trades) == 1
    assert sum([x.profit() for x in trades]) == Decimal('0')

    # Multiple corp actions
    trades = JalAccount(1).closed_trades_list(asset=JalAsset(13))
    assert len(trades) == 0
    trades = JalAccount(1).closed_trades_list(asset=JalAsset(14))
    assert len(trades) == 1
    assert trades[0].profit() == Decimal('75')
    trades = JalAccount(1).closed_trades_list(asset=JalAsset(15))
    assert len(trades) == 3
    # The merger of 30 L into 20 M and the split of 25 M into 5 both allocate what they produce over the lots they
    # carry, so the lots hold the position exactly and the crumb of the 2/3 ratio sits in the lot the allocation gave
    # the remainder to - the second one here, rather than in whatever the last deal had to make up.
    assert [x.qty() for x in trades] == [Decimal('1'), Decimal('1.3333333333333333333333333333334'),
                                         Decimal('2.6666666666666666666666666666666')]
    assert sum([x.qty() for x in trades]) == Decimal('5')   # the whole position was sold, all of it is in the deals
    assert [x.profit() for x in trades] == [Decimal('99.80'), Decimal('141.4000000000000000000000000'),
                                                Decimal('32.799999999999999999999999999997')]
    assert JalAccount(1).open_trades_list(JalAsset(15)) == []   # and no dust position is left behind

    # Stock dividend
    trades = JalAccount(1).closed_trades_list(asset=JalAsset(16))
    assert len(trades) == 3
    assert sum([x.profit() for x in trades]) == Decimal('450')
    assert sum([x.profit() for x in trades if x.close_operation().timestamp() == 1608454800]) == Decimal('0')
    assert sum([x.profit() for x in trades if x.open_operation().timestamp() == 1608368400]) == Decimal('50')

    # Order of buy/sell
    trades = JalAccount(1).closed_trades_list(asset=JalAsset(17))
    assert len(trades) == 2
    assert sum([x.profit() for x in trades]) == Decimal('140')
    trades = JalAccount(1).closed_trades_list(asset=JalAsset(18))
    assert len(trades) == 4
    assert sum([x.qty() for x in trades]) == Decimal('-2')
    assert sum([x.profit() for x in trades]) == Decimal('200')

    # Deals with transfer
    trades = JalAccount(1).closed_trades_list(asset=JalAsset(20))
    assert len(trades) == 4
    assert [x.qty() for x in trades] == [Decimal('3'), Decimal('7'), Decimal('3'), Decimal('7')]
    assert [x.profit() for x in trades] == [Decimal('300'), Decimal('700'), Decimal('0'), Decimal('0')]

    # totals
    trades = JalAccount(1).closed_trades_list()
    assert len(trades) == 44
    assert len([x for x in trades if x.open_operation().type() == LedgerTransaction.Trade]) == 43

    # validate final amounts
    # validate book amounts and values
    amounts = LedgerAmounts("amount_acc")
    values = LedgerAmounts("value_acc")
    assert amounts[BookAccount.Money, 1, 1] == Decimal('0')
    assert amounts[BookAccount.Money, 1, 2] == Decimal('20200')
    for asset_id in range(4, 18):
        assert values[BookAccount.Assets, 1, asset_id] == Decimal('0')


def test_open_price(prepare_db_fifo):
    test_assets = [
        ('A', 'A SHARE'),  # id == 4
        ('B', 'B SHARE'),
        ('C', 'C SHARE'),
        ('D', 'D SHARE')   # id == 7
    ]
    create_stocks(test_assets, currency_id=2)

    test_trades = [
        (d2t(240501), d2t(240501), 4, 20.0, 100.0, 0),
        (d2t(240502), d2t(240502), 4, 20.0, 120.0, 0),
        (d2t(240503), d2t(240503), 4, 10.0, 110.0, 0),
        (d2t(240504), d2t(240504), 4, -5.0, 110.0, 0),
        (d2t(240505), d2t(240505), 4, -5.0, 110.0, 0),
        (d2t(240501), d2t(240501), 5, 20.0, 100.0, 0),
        (d2t(240503), d2t(240503), 5, -1.0, 400.0, 0),
        (d2t(240505), d2t(240505), 5, -1.0, 300.0, 0)
    ]
    create_trades(1, test_trades)

    test_corp_actions = [
        (d2t(240502), 4, 5, 20.0, 'Split 20 B -> 5 B', [(5, 5.0, 1.0)]),
        (d2t(240504), 2, 5, 4.0, 'Spin-off 1 C from 4 B', [(5, 4.0, 0.75), (6, 1.0, 0.25)]),
        (d2t(240506), 2, 5, 3.0, 'Spin-off 2 D from 3 B', [(5, 3.0, 0.5), (7, 2.0, 0.5)])
    ]
    create_corporate_actions(1, test_corp_actions)

    # Build ledger
    ledger = Ledger()
    ledger.rebuild(from_timestamp=0)

    # A lot holds the quantity it really has, while its price is still the price of the operation that opened it
    # scaled by an adjustment coefficient - so quantity is read as it is and price both ways.
    values = lambda x: (x.open_qty(), x.open_price(adjusted=True), x.open_price())
    positions = [values(x) for x in JalAccount(1).open_trades_list(asset=JalAsset(4))]
    assert positions == [
        (Decimal('10'), Decimal('100'), Decimal('100')),
        (Decimal('20'), Decimal('120'), Decimal('120')),
        (Decimal('10'), Decimal('110'), Decimal('110'))
    ]
    positions = [values(x) for x in JalAccount(1).open_trades_list(asset=JalAsset(5))]
    assert positions == [(Decimal('3'), Decimal('150'), Decimal('100'))]
    positions = [values(x) for x in JalAccount(1).open_trades_list(asset=JalAsset(6))]
    assert positions == [(Decimal('1'), Decimal('400'), Decimal('100'))]
    positions = [values(x) for x in JalAccount(1).open_trades_list(asset=JalAsset(7))]
    assert positions == [(Decimal('2'), Decimal('225'), Decimal('100'))]


def test_asset_transfer(prepare_db):
    peer = JalPeer(data={'name': 'Test Peer', 'parent': 0}, create=True)
    account1 = JalAccountCreator(currency_id=2, number='U7654321', name='account.USD', investing=1,
                                 organization=1, precision=10).commit()
    account2 = JalAccountCreator(currency_id=1, number='U7654321', name='account.RUB', investing=1,
                                 organization=1, precision=10).commit()
    assert account1.id() == 1
    assert account2.id() == 2

    # Create starting balance
    create_actions([(d2t(220101), 1, 1, [(1, 1000.0)])])

    # Prepare single stock
    create_stocks([('A.USD', 'A SHARE')], currency_id=2)   # id = 4
    JalAsset(4).add_symbol('A.RUB', 1, location_id=AssetLocation.UNDEFINED)

    create_trades(1, [(d2t(220201), d2t(220203), 4, 2.0, 100.0, 1.0)])  # Buy A on account.USD in 2 transactions
    create_trades(1, [(d2t(220205), d2t(220207), 4, 3.0, 100.0, 1.0)])
    create_trades(2, [(d2t(220211), d2t(220213), 4, -5.0, 8000.0, 5.0)]) # Sell A from account.RUB in one shot

    create_transfers([(d2t(220207), 1, 5.0, 2, 37500.0, 4)])   # Move A from account.USD to account.RUB with new cost basis of 37500 RUB

    # Build ledger
    ledger = Ledger()
    ledger.rebuild(from_timestamp=0)

    amount = LedgerAmounts("amount")
    value = LedgerAmounts("value")
    assert amount[BookAccount.Transfers, 1, 4] == Decimal('5')
    assert amount[BookAccount.Transfers, 2, 4] == Decimal('-5')
    assert value[BookAccount.Transfers, 1, 4] == Decimal('5E+2')
    assert value[BookAccount.Transfers, 2, 4] == Decimal('-3.75E+4')
    trades = JalAccount(1).closed_trades_list()
    assert len(trades) == 0
    assert sum([x.profit() for x in trades]) == Decimal('0')   # sum of open trades fee
    trades = JalAccount(2).closed_trades_list()
    assert len(trades) == 2
    assert sum([x.profit() for x in trades]) == Decimal('2345')

    # Modify closing deal quantity
    nth_operation(LedgerTransaction.Trade, 3).update_price(Decimal('7700'))

    # Build ledger from given date
    ledger = Ledger()
    ledger.rebuild()

    trades = JalAccount(1).closed_trades_list()
    assert len(trades) == 0
    assert sum([x.profit() for x in trades]) == Decimal('0')
    trades = JalAccount(2).closed_trades_list()
    assert len(trades) == 2
    assert sum([x.profit() for x in trades]) == Decimal('845')


#-----------------------------------------------------------------------------------------------------------------------
# The price granted shares were received at is stored ON THE PAYMENT and is what values them, so a vesting is
# complete on its own: it needs no quote of that very second in the price series, and the ledger no longer has to
# be given one before it will book the lot. This is what the old pairing by exact timestamp made impossible - the
# price lived in 'quotes' and a first-ever import, which creates the asset, could have none.
def test_a_vesting_is_valued_by_its_own_price_without_any_quote(prepare_db_fifo):
    create_stocks([('A', 'A SHARE')], currency_id=2)   # id = 4
    create_stock_dividends([(AssetIncome.StockVesting, 1643907900, 1, 4, 2.0, 2, 54.0, 0.0, 'Vested +2 A')])
    JalDB._exec("DELETE FROM quotes")      # not one price of this asset is known to the database

    ledger = Ledger()
    ledger.rebuild(from_timestamp=0)

    assert LedgerAmounts("value")[BookAccount.Assets, 1, 4] == Decimal('108')   # 2 shares at the stated 54


#-----------------------------------------------------------------------------------------------------------------------
# A valued receipt is balanced by an Incomes row of the same value: Dividends for a stock dividend, Income for a
# vesting, with the broker as peer. A crypto income enters at zero cost and books none.
@pytest.mark.parametrize("subtype, category, booked", [
    (AssetIncome.StockDividend, PredefinedCategory.Dividends, Decimal('108')),
    (AssetIncome.StockVesting, PredefinedCategory.Income, Decimal('108')),
    (AssetIncome.StakingReward, None, Decimal('0'))])
def test_asset_income_books_its_value_as_income(prepare_db_fifo, subtype, category, booked):
    create_stocks([('A', 'A SHARE')], currency_id=2)   # id = 4
    create_stock_dividends([(subtype, 1643907900, 1, 4, 2.0, 2, 54.0, 0.0, 'Received +2 A')])

    Ledger().rebuild(from_timestamp=0)

    oid = operation_id(LedgerTransaction.AssetIncome)
    rows = JalDB._exec("SELECT book_account, opart, amount, value, category_id, peer_id FROM ledger "
                       "WHERE otype=:otype AND oid=:oid", [(":otype", LedgerTransaction.AssetIncome), (":oid", oid)])
    total = Decimal('0')
    incomes = []
    while rows.next():
        book, opart, amount, value, category_id, peer_id = JalDB._read_record(rows)
        total += Decimal(value) if book == BookAccount.Assets else Decimal(amount)
        if book == BookAccount.Incomes:
            incomes.append((opart, Decimal(amount), category_id, peer_id))
    assert total == Decimal('0')
    assert LedgerAmounts("value")[BookAccount.Assets, 1, 4] == booked
    if category is None:
        assert incomes == []
    else:
        assert incomes == [(AssetIncome.PART_VALUE, -booked, category, JalAccount(1).organization())]
        income_part = nth_operation(LedgerTransaction.AssetIncome, opart=AssetIncome.PART_VALUE)
        assert income_part.value_change(part_only=True) == [booked]   # money, not the 2 shares


#-----------------------------------------------------------------------------------------------------------------------
# A stock dividend's tax on an account without cash is borrowed, so the next purchase borrows only its own cost
def test_stock_dividend_tax_without_cash_takes_credit(prepare_db):
    JalAccountCreator(currency_id=2, number='U7654321', name='No cash', investing=1, organization=1).commit()   # 1
    create_stocks([('A', 'A SHARE')], currency_id=2)   # id = 4
    create_stock_dividends([(AssetIncome.StockDividend, d2t(220101), 1, 4, 2.0, 2, 54.0, 10.68, 'Dividend +2 A')])
    create_trades(1, [(d2t(220201), d2t(220201), 4, 1.0, 50.0, 0.35)])

    Ledger().rebuild(from_timestamp=0)

    amounts = LedgerAmounts("amount_acc")
    assert amounts[BookAccount.Money, 1, 2] == Decimal('0')
    assert amounts[BookAccount.Liabilities, 1, 2] == Decimal('-61.03')   # 10.68 tax + 50.35 purchase
    for otype in (LedgerTransaction.AssetIncome, LedgerTransaction.Trade):
        rows = JalDB._exec("SELECT book_account, amount, value FROM ledger WHERE otype=:otype",
                           [(":otype", otype)])
        total = Decimal('0')
        while rows.next():
            book, amount, value = JalDB._read_record(rows, cast=[int, Decimal, Decimal])
            total += value if book == BookAccount.Assets else amount
        assert total == Decimal('0')


#-----------------------------------------------------------------------------------------------------------------------
# ... and the price travels with the operation, so moving the payment cannot come apart from it. Under the pairing
# by exact timestamp this very edit orphaned the price and the next rebuild stopped on the payment it could no
# longer value.
def test_a_vesting_keeps_its_price_when_its_timestamp_is_edited(prepare_db_fifo):
    create_stocks([('A', 'A SHARE')], currency_id=2)   # id = 4
    create_stock_dividends([(AssetIncome.StockVesting, 1643907900, 1, 4, 2.0, 2, 54.0, 0.0, 'Vested +2 A')])
    JalDB._exec("DELETE FROM quotes")
    JalDB._exec("UPDATE asset_payments SET timestamp=:moved WHERE oid=1", [(":moved", 1643907900 - 7200)])

    ledger = Ledger()
    ledger.rebuild(from_timestamp=0)

    assert nth_operation(LedgerTransaction.AssetIncome, 1).price() == Decimal('54')
    assert LedgerAmounts("value")[BookAccount.Assets, 1, 4] == Decimal('108')


#-----------------------------------------------------------------------------------------------------------------------
# A vesting that states no price is refused rather than opened at a zero basis, which would report the whole
# proceeds as gain when the shares are sold. Recoverable and reported as such: the quantity is already right and
# only the valuation is missing, so stating it and rebuilding completes the operation.
def test_a_vesting_without_a_price_stops_the_rebuild_recoverably(prepare_db_fifo):
    create_stocks([('A', 'A SHARE')], currency_id=2)   # id = 4
    create_stock_dividends([(AssetIncome.StockVesting, 1643907900, 1, 4, 2.0, 2, 54.0, 0.0, 'Vested +2 A')])
    JalDB._exec("UPDATE asset_incomes SET price='' WHERE oid=:oid",   # ... while the series still holds the price
                [(":oid", operation_id(LedgerTransaction.AssetIncome))])

    ledger = Ledger()
    with pytest.raises(LedgerError):      # re-raised under pytest, reported to the user in the running application
        ledger.rebuild(from_timestamp=0)

    assert ledger.stopped_by is not None
    assert LedgerAmounts("value")[BookAccount.Assets, 1, 4] == Decimal('0')


#-----------------------------------------------------------------------------------------------------------------------
# The processing order of the ledger. Until it was stated at the call sites it rested on the ORDER BY inside the
# 'operation_sequence' view, which a flattened query plan was free to ignore - and processing out of order does not
# raise, it consumes the wrong FIFO lots and gets the basis silently wrong.
_COLLISION = d2t(220301)   # every operation below happens at this one second, so only the rank decides
_EARLIER = d2t(220101)


@pytest.fixture
def two_accounts_and_an_asset(prepare_db_fifo):
    other = JalAccountCreator(currency_id=2, number='U2', name='Other', investing=1, organization=1).commit()
    create_stocks([('A', 'Asset A')], currency_id=2)   # asset id 4
    yield other.id()


# The rank is not the operation type, and this is the case that proves it: a corporate action is otype 5 and a trade
# is otype 3, yet the corporate action must be processed FIRST - a split has to resize the lots before a sale of the
# same second consumes them.
def test_the_sequence_ranks_a_corporate_action_ahead_of_a_trade(two_accounts_and_an_asset):
    create_actions([(_COLLISION, 1, 1, [(PredefinedCategory.Spending, 10.0)])])
    create_dividends([(_COLLISION, 1, 4, Decimal('5'), Decimal('0'), '')])
    create_trades(1, [(_COLLISION, _COLLISION, 4, Decimal('10'), Decimal('100'), Decimal('0'))])
    create_corporate_actions(1, [(_COLLISION, CorporateAction.Split, 4, Decimal('10'), '',
                                  [(4, Decimal('20'), Decimal('1'))])])
    create_transfers([(_COLLISION, 1, Decimal('1'), two_accounts_and_an_asset, Decimal('1'), None)])

    # Operations written straight to the database emit no dbUpdated, so nothing has refreshed the stored
    # sequence for them - see the rebuild, which refreshes before it reads.
    Ledger.refresh_sequence()

    order = [row['otype'] for row in Ledger.get_operations_sequence(_COLLISION, _COLLISION)]

    assert order.index(LedgerTransaction.CorporateAction) < order.index(LedgerTransaction.Trade)
    assert order.index(LedgerTransaction.CorporateAction) < order.index(LedgerTransaction.Transfer)
    # The whole rank in one go. The transfer contributes a part per leg, so it is counted once here
    assert [o for o in order if o != LedgerTransaction.Transfer] == \
           [LedgerTransaction.IncomeSpending, LedgerTransaction.AssetPayment,
            LedgerTransaction.CorporateAction, LedgerTransaction.Trade]


# One operation contributes several parts and they carry their own order: a transfer is withdrawn (-1), charged its
# fee (0) and deposited (1). 'reports/operations_base.py' rebuilds an operation from that number, so it is not free.
# Two transfers, because the part outranks the id: every withdrawal of the second goes before any fee of it, and
# that interleaving is what tells this order apart from one that groups by operation instead.
def test_the_part_outranks_the_id_within_one_kind(two_accounts_and_an_asset):
    for _ in range(2):
        LedgerTransaction.create_new(LedgerTransaction.Transfer, {
            'withdrawal_timestamp': _COLLISION, 'withdrawal_account': 1, 'withdrawal': Decimal('5'),
            'deposit_timestamp': _COLLISION, 'deposit_account': two_accounts_and_an_asset, 'deposit': Decimal('5'),
            'symbol_id': symbol_id_for(4, 2), 'fee_account': 1, 'fee': Decimal('1'), 'number': str(_)})
    first, second = JalDB._read_to_list("SELECT oid FROM transfers ORDER BY oid")

    Ledger.refresh_sequence()

    parts = [(row['opart'], row['oid']) for row in Ledger.get_operations_sequence(_COLLISION, _COLLISION)]

    assert parts == [(Transfer.Outgoing, first), (Transfer.Outgoing, second),
                     (Transfer.Fee, first), (Transfer.Fee, second),
                     (Transfer.Incoming, first), (Transfer.Incoming, second)]


# Within one kind at one second the id is the last tie-break - which is what makes the renumbering of delta 71 safe
# only as far as it preserves each type's own order. This one states the contract rather than guards it: a branch of
# the view reads a single table, and SQLite scans a rowid table in id order, so the rows arrive sorted even when the
# tie-break is not asked for. It is written down because the rule is load-bearing, not because it can fail today.
def test_operations_of_one_kind_break_the_tie_by_id(two_accounts_and_an_asset):
    create_trades(1, [(_COLLISION, _COLLISION, 4, Decimal('1'), Decimal('10'), Decimal('0')),
                      (_COLLISION, _COLLISION, 4, Decimal('2'), Decimal('10'), Decimal('0')),
                      (_COLLISION, _COLLISION, 4, Decimal('3'), Decimal('10'), Decimal('0'))])

    Ledger.refresh_sequence()

    oids = [row['oid'] for row in Ledger.get_operations_sequence(_COLLISION, _COLLISION)]

    assert len(oids) == 3 and oids == sorted(oids)


# The rebuild reads the same sequence the operations tab does, so it must post in the order the sequence lists.
# The split is what makes this measurable: it doubles the position, and the sale of the same second is priced
# against the doubled one - which only holds if the corporate action really is processed first.
def test_the_rebuild_posts_in_the_order_the_sequence_lists(two_accounts_and_an_asset):
    create_trades(1, [(_EARLIER, _EARLIER, 4, Decimal('10'), Decimal('100'), Decimal('0'))])
    create_corporate_actions(1, [(_COLLISION, CorporateAction.Split, 4, Decimal('10'), '',
                                  [(4, Decimal('20'), Decimal('1'))])])
    create_trades(1, [(_COLLISION, _COLLISION, 4, Decimal('-20'), Decimal('60'), Decimal('0'))])
    sale = JalDB._read("SELECT MAX(oid) FROM trades")

    Ledger().rebuild(from_timestamp=0)

    # Compared by operation and not by part: 'ledger.opart' is the POSTING part, a different numbering that shares
    # small integers with the sequence part (a trade posts Trade.PART_PROFIT and PART_FEE, neither of which the
    # sequence ever lists). Only the operation is common to both.
    action_rows = JalDB._read_to_list("SELECT id FROM ledger WHERE otype=:t", [(":t", LedgerTransaction.CorporateAction)])
    sale_rows = JalDB._read_to_list("SELECT id FROM ledger WHERE otype=:t AND oid=:oid",
                                    [(":t", LedgerTransaction.Trade), (":oid", sale)])
    assert action_rows and sale_rows
    assert max(action_rows) < min(sale_rows), "the sale was posted before the split that resized its lots"
    # The whole doubled position was sold, so the split had been applied to it first. The split books a closed deal
    # of its own (it closes the pre-split lot and opens the post-split one), so the sale is selected by its id.
    closed = JalDB._read_to_list("SELECT close_qty FROM trades_closed WHERE close_otype=:t AND close_oid=:oid",
                                 [(":t", LedgerTransaction.Trade), (":oid", sale)])
    assert len(closed) == 1 and Decimal(closed[0]) == Decimal('20')


# The stored sequence must be the view, exactly - it is the only claim commit-worthy at this stage, because nothing
# reads 'ledger_sequence' yet. Every branch of the view is present below (each operation type, both transfer legs and
# its fee, the fee of a conversion, a swap and a bridge), and half of them collide on one second so that the type
# rank, the part and the id all have to decide something. Compared row for row IN ORDER: 'seq_no' is the rowid, so
# what is asserted is that INSERT ... SELECT ... ORDER BY really did lay the rows down in the order it was given.
# One of every operation type and of every part they contribute, with all but two of them on ONE second, so that the
# type rank, the part and the id each have to decide something. Two transfers, because the part has to outrank the
# id and not merely agree with it.
def _a_ledger_with_every_branch(other) -> None:
    create_stocks([('GAS', 'Native coin')], currency_id=2)    # asset 5
    create_actions([(_EARLIER, 1, 1, [(PredefinedCategory.Spending, 10.0)])])
    create_trades(1, [(_EARLIER, _EARLIER, 4, Decimal('10'), Decimal('100'), Decimal('1'))])
    create_dividends([(_COLLISION, 1, 4, Decimal('5'), Decimal('0'), '')])
    LedgerTransaction.create_new(LedgerTransaction.ChainAction, {
        'timestamp': _COLLISION, 'type': ChainAction.Authorization, 'account_id': 1, 'number': 'approve',
        'fee': Decimal('0.5'), 'fee_symbol_id': symbol_id_for(5, 2), 'fee_account': 1})
    create_corporate_actions(1, [(_COLLISION, CorporateAction.Split, 4, Decimal('10'), '',
                                  [(4, Decimal('20'), Decimal('1'))])])
    create_trades(1, [(_COLLISION, _COLLISION, 4, Decimal('-1'), Decimal('120'), Decimal('0'))])
    for number in ('1', '2'):
        LedgerTransaction.create_new(LedgerTransaction.Transfer, {
            'withdrawal_timestamp': _COLLISION, 'withdrawal_account': 1, 'withdrawal': Decimal('5'),
            'deposit_timestamp': _COLLISION, 'deposit_account': other, 'deposit': Decimal('5'),
            'symbol_id': symbol_id_for(4, 2), 'fee_account': 1, 'fee': Decimal('1'), 'number': number})
    create_conversions(1, [(_COLLISION, 4, Decimal('2'), 5, Decimal('2'), 5, Decimal('0.5'))])
    create_swaps(1, [(_COLLISION, 4, Decimal('1'), 5, Decimal('3'), 5, Decimal('0.5'))])
    create_bridges([{'out_ts': _COLLISION, 'out_acc': 1, 'out_qty': 1, 'in_ts': _COLLISION, 'in_acc': other,
                     'in_qty': 1, 'asset': 4, 'fee_asset': 5, 'fee_qty': '0.5'}])


# Every branch the classes declare is reachable and none of them is empty. Until delta 74 this was a parity test
# against the view; what outlives that oracle is the half it was never the view's to confirm - that asking eight
# classes for their own parts produces every part, once each.
def test_every_declared_branch_produces_its_part(two_accounts_and_an_asset):
    _a_ledger_with_every_branch(two_accounts_and_an_asset)

    Ledger.refresh_sequence()

    parts = defaultdict(set)
    for otype, opart in JalDB._read_to_list("SELECT o.otype, s.opart FROM ledger_sequence AS s "
                                            "JOIN operations AS o ON o.id=s.operation_id"):
        parts[otype].add(opart)

    assert parts[LedgerTransaction.Transfer] == {Transfer.Outgoing, Transfer.Fee, Transfer.Incoming}
    assert parts[LedgerTransaction.Conversion] == {Conversion.Whole, Conversion.Fee}
    assert parts[LedgerTransaction.Swap] == {Swap.Whole, Swap.Fee}
    assert parts[LedgerTransaction.Bridge] == {Bridge.Outgoing, Bridge.Fee, Bridge.Incoming}
    assert parts[LedgerTransaction.ChainAction] == {ChainAction.Whole, ChainAction.Fee}
    for without_parts in (LedgerTransaction.IncomeSpending, LedgerTransaction.AssetPayment,
                          LedgerTransaction.CorporateAction, LedgerTransaction.Trade):
        assert parts[without_parts] == {0}, "an operation with no legs and no fee part contributes exactly one row"


# A refresh is a full replacement and not an accumulation - absorb_residues() calls it up to 32 times in a row.
# The second claim is the foreign key: every part names an operation that exists, and 'operations.id' IS the 'oid'
# the view reports since delta 71, so the row count is also the count of parts with a root.
def test_a_refresh_replaces_the_sequence_and_leaves_no_orphan(two_accounts_and_an_asset):
    create_trades(1, [(_EARLIER, _EARLIER, 4, Decimal('10'), Decimal('100'), Decimal('1'))])
    create_transfers([(_COLLISION, 1, Decimal('1'), two_accounts_and_an_asset, Decimal('1'), None)])

    Ledger.refresh_sequence()
    once = JalDB._read("SELECT COUNT(*) FROM ledger_sequence")
    Ledger.refresh_sequence()

    assert once == JalDB._read("SELECT COUNT(*) FROM ledger_sequence")
    assert once == JalDB._read("SELECT COUNT(*) FROM ledger_sequence AS s "
                               "JOIN operations AS o ON o.id=s.operation_id")


# THE GOLDEN ORDER. The rank is a class attribute now, so changing it needs no migration and leaves no trace - a
# one-character edit moves FIFO lot consumption on every timestamp where two kinds meet, and nothing else in the
# suite would notice. This is what pays for that: the whole sequence of a ledger holding every branch, written out.
# Read it as the domain rule it is - a corporate action settles the lots before a trade or a transfer of the same
# second touches them, and an income/spending entry and a payment come before all three.
_GOLDEN_ORDER = [
    # (operation type, part) at _EARLIER - only two operations, and they still rank action before trade
    (LedgerTransaction.IncomeSpending, 0),
    (LedgerTransaction.Trade, 0),
    # ... and at _COLLISION, where everything else happens at one and the same second
    (LedgerTransaction.AssetPayment, 0),
    # rank 2 as well, and otype 10: the three halves of the payment split share one place in the order, so the part
    # number is what separates them here and the id is what orders the two base rows
    (LedgerTransaction.ChainAction, ChainAction.Whole),
    (LedgerTransaction.ChainAction, ChainAction.Fee),
    (LedgerTransaction.CorporateAction, 0),      # rank 3: BEFORE the trade and the transfers, though otype 5
    (LedgerTransaction.Trade, 0),                # rank 4, otype 3
    (LedgerTransaction.Transfer, Transfer.Outgoing),   # rank 5, otype 4 - both transfers, part before id
    (LedgerTransaction.Transfer, Transfer.Outgoing),
    (LedgerTransaction.Transfer, Transfer.Fee),
    (LedgerTransaction.Transfer, Transfer.Fee),
    (LedgerTransaction.Transfer, Transfer.Incoming),
    (LedgerTransaction.Transfer, Transfer.Incoming),
    (LedgerTransaction.Conversion, Conversion.Whole),
    (LedgerTransaction.Conversion, Conversion.Fee),
    (LedgerTransaction.Swap, Swap.Whole),
    (LedgerTransaction.Swap, Swap.Fee),
    (LedgerTransaction.Bridge, Bridge.Outgoing),
    (LedgerTransaction.Bridge, Bridge.Fee),
    (LedgerTransaction.Bridge, Bridge.Incoming),
]


def test_the_sequence_holds_the_golden_order(two_accounts_and_an_asset):
    _a_ledger_with_every_branch(two_accounts_and_an_asset)

    Ledger.refresh_sequence()

    # From _EARLIER, so that the list below is exactly what _a_ledger_with_every_branch() built - the fixture
    # opens the account with a starting balance of its own, years before any of it.
    order = [(row['otype'], row['opart']) for row in Ledger.get_operations_sequence(_EARLIER, _COLLISION)]
    assert order == _GOLDEN_ORDER


# The ranks themselves, stated once so that a class losing its declaration is a failure here and not a silent
# reordering. 0 is the base class default and no operation may keep it.
def test_every_operation_class_declares_its_rank():
    ranks = {x.__name__: x.LedgerRank for x in LedgerTransaction.operation_classes()}

    assert ranks == {'OpeningBalance': 0, 'IncomeSpending': 1, 'AssetPayment': 2, 'AssetIncome': 2, 'ChainAction': 2,
                     'CorporateAction': 3, 'Trade': 4, 'Transfer': 5, 'Conversion': 6, 'Swap': 7, 'Bridge': 8}
    # Rank 2 is the one that is SHARED, and on purpose: the halves of the split payment are one place in the
    # processing order, and a rank of its own for any of them would move FIFO lot consumption wherever two of them
    # meet in the same second. Every other rank belongs to one class alone.
    payment_family = {name for name, rank in ranks.items() if rank == AssetPayment.LedgerRank}
    assert payment_family == {'AssetPayment', 'AssetIncome', 'ChainAction'}
    assert len(set(ranks.values())) == len(ranks) - len(payment_family) + 1


#-----------------------------------------------------------------------------------------------------------------------
# A rebuild runs in one transaction of its own and leaves none open behind it
def test_a_rebuild_commits_its_own_transaction(two_accounts_and_an_asset):
    create_trades(1, [(_EARLIER, _EARLIER, 4, Decimal('10'), Decimal('100'), Decimal('0'))])

    Ledger().rebuild(from_timestamp=0)

    assert not JalDB.in_transaction()
    assert JalDB._read("SELECT COUNT(*) FROM ledger") > 0


# An editor's pending edits are joined: the rebuild leaves the transaction open and commits nothing of it
def test_a_rebuild_inside_an_open_transaction_leaves_it_undecided(two_accounts_and_an_asset):
    JalDB().start_transaction()
    create_trades(1, [(_EARLIER, _EARLIER, 4, Decimal('10'), Decimal('100'), Decimal('0'))])

    Ledger().rebuild(from_timestamp=0)

    assert JalDB.in_transaction()
    assert JalDB._read("SELECT COUNT(*) FROM ledger") > 0
    JalDB().rollback_transaction()
    assert JalDB._read("SELECT COUNT(*) FROM trades") == 0
    assert JalDB._read("SELECT COUNT(*) FROM ledger") == 0


# Every table a rebuild writes, row by row
def _rebuilt_tables() -> dict:
    return {table: JalDB._read_to_list(f"SELECT * FROM {table} ORDER BY id")
            for table in ('ledger', 'ledger_totals', 'trades_opened', 'trades_closed')}


# Replaces Trade.processLedger with one that raises 'error' from the 'n'-th trade processed on
def _trade_fails_from(monkeypatch, n: int, error: Exception):
    original = Trade.processLedger
    calls = [0]

    def failing(self, ledger):
        calls[0] += 1
        if calls[0] >= n:
            raise error
        original(self, ledger)
    monkeypatch.setattr(Trade, 'processLedger', failing)


# An unexpected exception rolls the rebuild back: the ledger, the lots and the RebuildDB flag stay as they were
def test_a_crashed_rebuild_leaves_the_previous_ledger(two_accounts_and_an_asset, monkeypatch):
    create_trades(1, [(_EARLIER, _EARLIER, 4, Decimal('10'), Decimal('100'), Decimal('0')),
                      (_EARLIER + 60, _EARLIER + 60, 4, Decimal('-4'), Decimal('120'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)
    before = _rebuilt_tables()
    assert before['ledger'] and before['trades_opened'] and before['trades_closed']
    JalSettings().setValue('RebuildDB', 1)
    _trade_fails_from(monkeypatch, 2, RuntimeError("a bug"))

    with pytest.raises(RuntimeError):
        Ledger().rebuild(from_timestamp=0)

    assert not JalDB.in_transaction()
    assert _rebuilt_tables() == before
    assert JalSettings().getInt('RebuildDB') == 1


# A LedgerError is an expected stop: what was written before it is kept, nothing after it
def test_a_rebuild_stopped_by_a_ledger_error_keeps_what_it_wrote(two_accounts_and_an_asset, monkeypatch):
    create_trades(1, [(_EARLIER, _EARLIER, 4, Decimal('10'), Decimal('100'), Decimal('0')),
                      (_EARLIER + 60, _EARLIER + 60, 4, Decimal('-4'), Decimal('120'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)
    _trade_fails_from(monkeypatch, 2, LedgerError("no quote"))

    with pytest.raises(LedgerError):
        Ledger().rebuild(from_timestamp=0)

    assert not JalDB.in_transaction()
    assert JalDB._read("SELECT COUNT(*) FROM ledger WHERE timestamp=:ts", [(":ts", _EARLIER)]) > 0
    assert JalDB._read("SELECT COUNT(*) FROM ledger WHERE timestamp=:ts", [(":ts", _EARLIER + 60)]) == 0
    assert JalDB._read("SELECT COUNT(*) FROM trades_closed") == 0


# A crash inside an editor's transaction undoes only the rebuild: the editor's pending edits stay pending
def test_a_crashed_rebuild_inside_an_open_transaction_keeps_it_open(two_accounts_and_an_asset, monkeypatch):
    JalDB().start_transaction()
    create_trades(1, [(_EARLIER, _EARLIER, 4, Decimal('10'), Decimal('100'), Decimal('0'))])
    _trade_fails_from(monkeypatch, 1, RuntimeError("a bug"))

    with pytest.raises(RuntimeError):
        Ledger().rebuild(from_timestamp=0)

    assert JalDB.in_transaction()
    assert JalDB._read("SELECT COUNT(*) FROM trades") == 1
    JalDB().rollback_transaction()


# ... and the ledger it had wiped is back as it was before the rebuild
def test_a_crashed_rebuild_inside_an_open_transaction_restores_the_ledger(two_accounts_and_an_asset, monkeypatch):
    create_trades(1, [(_EARLIER, _EARLIER, 4, Decimal('10'), Decimal('100'), Decimal('0')),
                      (_EARLIER + 60, _EARLIER + 60, 4, Decimal('-4'), Decimal('120'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)
    before = _rebuilt_tables()
    JalDB().start_transaction()
    _trade_fails_from(monkeypatch, 2, RuntimeError("a bug"))

    with pytest.raises(RuntimeError):
        Ledger().rebuild(from_timestamp=0)

    assert JalDB.in_transaction()
    assert _rebuilt_tables() == before
    JalDB().rollback_transaction()
