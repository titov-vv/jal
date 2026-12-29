from datetime import datetime, timezone
from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import (d2t, create_actions, create_assets, create_cross_chain_swaps, create_dividends,
                           create_quotes, create_stock_dividends, create_trades, create_transfers, symbol_id_for)
from tests.test_account_holdings import wallet, WALLET, LINK, ARB, USD, EUR
from jal.constants import PredefinedAsset, PredefinedCategory
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.clock import day_finish, local_datetime
from jal.db.ledger import Ledger
from jal.db.net_worth import NetWorthHistory, Reason
from jal.db.operations import AssetIncome, LedgerTransaction, OpeningBalance
from jal.db.returns import InvestmentReturns, Return, yearly_rate

RUB = EUR     # asset 1 is the rouble
D = Decimal


def _t(year: int, month: int, day: int) -> int:
    return int(datetime(year, month, day, tzinfo=timezone.utc).timestamp())


def _end(date: int) -> int:
    return day_finish(local_datetime(d2t(date)).date())


def _return(start, end_value, flows=(), corrections=(), begin=_t(2020, 1, 1), end=_t(2022, 1, 1)) -> Return:
    return Return(begin, end, D(start), D(end_value), [(x, D(y)) for x, y in flows], [(x, D(y)) for x, y in corrections])


def _figures(result: Return) -> list:
    return [result.start_value, result.put_in, result.taken_out, result.earned, result.end_value]


# ----------------------------------------------------------------------------------------------------------------------
# The example of XIRR in the documentation of Excel: 37.34 % a year
def test_rate_of_the_excel_example():
    flows = [(_t(2008, 1, 1), D(10000)), (_t(2008, 3, 1), D(-2750)), (_t(2008, 10, 30), D(-4250)),
             (_t(2009, 2, 15), D(-3250))]
    assert yearly_rate(flows, _t(2009, 4, 1), D(2750)) == pytest.approx(D('0.373362535'), abs=D('1e-8'))


def test_rate_of_one_sum():
    begin, end = _t(2021, 1, 1), _t(2023, 1, 1)     # two years of 365 days
    assert yearly_rate([(begin, D(100))], end, D(121)) == pytest.approx(D('0.1'), abs=D('1e-9'))
    assert yearly_rate([(begin, D(100))], end, D(100)) == pytest.approx(D('0'), abs=D('1e-9'))
    assert yearly_rate([(begin, D(100))], end, D(25)) == pytest.approx(D('-0.5'), abs=D('1e-9'))


def test_no_rate_or_several_of_them():
    begin, end = _t(2021, 1, 1), _t(2023, 1, 1)
    assert yearly_rate([], end, D(0)) is None
    assert yearly_rate([(begin, D(0))], end, D(5)) is None
    assert yearly_rate([(begin, D(100))], end, D(0)) is None      # everything was lost
    assert yearly_rate([(begin, D(-100))], end, D(50)) is None    # only a gain, nothing was put in
    # 100 put in, 230 taken out, 132 put in: both 10 % and 20 % fit
    assert yearly_rate([(begin, D(100)), (_t(2022, 1, 1), D(-230))], end, D(-132)) is None


# ----------------------------------------------------------------------------------------------------------------------
def test_return_by_hand():
    middle = _t(2021, 1, 1)
    result = _return(1000, 1700, [(middle, 500), (middle + 5, -100)])
    assert _figures(result) == [1000, 500, 100, 300, 1700]
    assert result.most_money == 1500
    assert result.percent() == D(300) / D(1500)
    rate = float(result.yearly())
    years = (731 / 365, 1)
    assert 1000 * (1 + rate) ** years[0] + 400 * (1 + rate) ** years[1] == pytest.approx(1700, abs=0.01)


# An account with nothing in it earned nothing and has no percent
def test_return_of_nothing():
    result = _return(0, 0)
    assert _figures(result) == [0, 0, 0, 0, 0]
    assert result.percent() is None and result.yearly() is None
    owed = _return(-100, -10)                   # there was no money in it, only a debt
    assert owed.percent() is None and owed.yearly() is None


# A yearly rate of money that was in for days would be absurd
def test_yearly_rate_needs_time():
    begin, end = _t(2021, 1, 1), _t(2021, 12, 31)
    assert _return(100, 110, begin=begin, end=end).yearly() is not None             # the shortest year
    assert _return(100, 110, begin=begin, end=_t(2021, 12, 1)).yearly() is None
    late = _return(0, 110, [(_t(2021, 12, 15), 100)], begin=begin, end=_t(2022, 6, 1))
    assert late.yearly() is None and late.percent() == D('0.1')                     # an old period, but new money
    # Savings that grow for years are never at their most for half of the time
    grown = _return(0, 1100, [(_t(2012 + i, 1, 1), 100) for i in range(10)], begin=_t(2012, 1, 1))
    assert grown.yearly() is not None
    assert _return(0, 1100, [(_t(2020, 6, 1), 10), (_t(2021, 6, 1), 1000)]).yearly() is None
    # Money was in for two years, but nearly all of it for one month only
    assert _return(10, 1015, [(_t(2021, 12, 1), 1000)]).yearly() is None
    assert _return(10, 15, [(_t(2020, 2, 1), 1000), (_t(2020, 3, 1), -1000)]).yearly() is None


# What was exchanged is worth what was received for it, so 100 put in and exchanged with a loss of 8 are 92 put in
def test_corrections_change_the_money_put_in():
    day = _t(2020, 6, 1)
    result = _return(0, 95, [(day, 100)], [(day, -120), (day, 112)])
    assert _figures(result) == [0, 92, 0, 3, 95] and result.correction == -8
    assert result.most_money == 92
    # There is nothing to correct in this period, so the rest is taken out
    result = _return(50, 40, [], [(day, -8)])
    assert _figures(result) == [50, 0, 8, -2, 40]


# ----------------------------------------------------------------------------------------------------------------------
# The wallet bought 100 LINK at 10 for borrowed money. Later it gets 1,500 dollars, sells 40 LINK at 15 with a fee of 10,
# gets a dividend of 20 with a tax of 3, and buys food for 30. LINK costs 12, then 15.
@pytest.fixture
def year(wallet):
    create_quotes(LINK, USD, [(d2t(210210), D(15))])
    create_actions([(d2t(210203), WALLET, 1, [(PredefinedCategory.Income, 1500.0)]),
                    (d2t(210220), WALLET, 1, [(PredefinedCategory.Spending, -30.0)])])
    create_trades(WALLET, [(d2t(210215), d2t(210215), LINK, D(-40), D(15), D(10))])
    create_dividends([(d2t(210217), WALLET, LINK, 20.0, 3.0, '')])
    Ledger().rebuild(from_timestamp=0)
    yield


POINTS = [210131, 210228]


def _returns(accounts: list, currency_id: int = USD, points: list = None, **options) -> InvestmentReturns:
    points = [_end(x) for x in (POINTS if points is None else points)]
    return InvestmentReturns([JalAccount(x) for x in accounts], points, currency_id, **options)


def test_whole_account(year):
    result = _returns([WALLET]).result([WALLET])
    # Prices gave 100 x 3 = 300, the dividend 17, the fee took 10
    assert _figures(result) == [200, 1500, 30, 307, 1977]


def test_before_taxes(year):
    result = _returns([WALLET], before_taxes=True).result([WALLET])
    assert _figures(result) == [200, 1500, 33, 310, 1977]
    result = _returns([WALLET], securities_only=True, before_taxes=True).result([WALLET])
    assert result.earned == 310


def test_securities_only(year):
    result = _returns([WALLET], securities_only=True).result([WALLET])
    # 590 came from the sale and 17 from the dividend, 60 LINK are left
    assert _figures(result) == [1200, 0, 607, 307, 900]
    result = _returns([WALLET], points=[201231, 210228], securities_only=True).result([WALLET])
    assert _figures(result) == [0, 1000, 607, 507, 900]


# Every flow is converted at the rate of its day, what was earned has the change of the rate in it
def test_another_currency(year):
    create_quotes(USD, RUB, [(d2t(210218), D('0.6'))])
    result = _returns([WALLET], RUB).result([WALLET])
    assert _figures(result) == [D(100), D(750), D(18), D('354.2'), D('1186.2')]


# What was earned is what the reasons of the change say, whatever the currency
@pytest.mark.parametrize('currency_id', [USD, RUB])
def test_earned_agrees_with_the_reasons_of_changes(year, currency_id):
    create_quotes(USD, RUB, [(d2t(210218), D('0.6'))])
    result = _returns([WALLET], currency_id).result([WALLET])
    _, (_, changes) = NetWorthHistory([JalAccount(WALLET)]).changes([_end(x) for x in POINTS], currency_id)
    earned = sum((x for (reason, _, _), x in changes.items()
                  if reason in (Reason.Payments, Reason.Gains, Reason.Prices, Reason.Rates, Reason.Costs, Reason.Other)), D(0))
    assert result.earned == pytest.approx(earned, abs=D('1e-15'))


# Parts of a period add up to the whole of it
def test_parts_of_a_period(year):
    returns = _returns([WALLET], points=[210131, 210205, 210216, 210228])
    parts = [returns.result([WALLET], i, i + 1) for i in range(3)]
    whole = returns.result([WALLET])
    assert sum(x.earned for x in parts) == whole.earned == 307
    assert sum(x.put_in for x in parts) == whole.put_in and sum(x.taken_out for x in parts) == whole.taken_out
    assert returns.history([WALLET]) == [(200, 200), (1700, 1700), (1990, 1700), (1977, 1670)]


# ----------------------------------------------------------------------------------------------------------------------
# An asset moves at its price. It is a flow for each of the accounts, but not for both of them together
def test_asset_moved_between_accounts(wallet):
    other = JalAccountCreator(currency_id=USD, number='', name='Second', investing=1).commit().id()
    create_transfers([(d2t(210205), WALLET, D(50), other, D(500), LINK)])
    Ledger().rebuild(from_timestamp=0)
    for securities_only in (False, True):
        returns = _returns([WALLET, other], securities_only=securities_only)
        assert _figures(returns.result([other])) == [0, 600, 0, 0, 600]
        assert returns.result([WALLET]).taken_out == 600 and returns.result([WALLET]).earned == 0
        both = returns.result([WALLET, other])
        assert (both.put_in, both.taken_out, both.earned) == (0, 0, 0)


# 250 roubles are 500 dollars by the official rate, but only 450 were received for them
def test_exchange_at_the_real_rate(wallet):
    bank = JalAccountCreator(currency_id=RUB, number='', name='Roubles', investing=1).commit().id()
    create_actions([(d2t(210203), bank, 1, [(PredefinedCategory.Income, 250.0)])])     # 500 dollars officially
    create_transfers([(d2t(210204), bank, D(250), WALLET, D(450), None)])
    Ledger().rebuild(from_timestamp=0)
    returns = _returns([WALLET, bank])
    both = returns.result([WALLET, bank])
    assert _figures(both) == [200, 450, 0, 0, 650] and both.correction == -50
    # Each account alone has its own side of the exchange
    assert _figures(returns.result([WALLET])) == [200, 450, 0, 0, 650]
    assert _figures(returns.result([bank])) == [0, 500, 500, 0, 0]


# Money that left and hasn't come yet isn't in any account
def test_money_on_its_way(wallet):
    create_transfers([(d2t(210225), WALLET, D(25), None, D(0), None)])
    Ledger().rebuild(from_timestamp=0)
    assert _figures(_returns([WALLET]).result([WALLET])) == [200, 0, 25, 0, 175]


# Shares given as pay are money put in, a reward is earned
def test_pay_in_shares_and_rewards(wallet):
    create_stock_dividends([(AssetIncome.StockVesting, d2t(210205), WALLET, LINK, D(10), USD, D(12), D(0), '')])
    LedgerTransaction.create_new(LedgerTransaction.AssetIncome, {
        'timestamp': d2t(210206), 'type': AssetIncome.StakingReward, 'account_id': WALLET,
        'symbol_id': symbol_id_for(LINK, USD), 'amount': '2', 'note': ''})
    Ledger().rebuild(from_timestamp=0)
    assert _figures(_returns([WALLET]).result([WALLET])) == [200, 120, 0, 24, 344]
    assert _figures(_returns([WALLET], securities_only=True).result([WALLET])) == [1200, 120, 0, 24, 1344]


# The profit made before the records began isn't earned in the period: what was owned is put in at its price of the day,
# or at its cost if there is no price yet
@pytest.mark.parametrize('securities_only', [False, True])
def test_opening_balances(wallet, securities_only):
    create_assets([('NEW', 'Quoted later', '', USD, PredefinedAsset.Stock, 0)])
    create_quotes(ARB + 1, USD, [(d2t(210210), D(3))])
    for asset_id, qty, price in ((LINK, '5', '1'), (ARB, '10', '1'), (ARB + 1, '4', '2')):
        LedgerTransaction.create_new(LedgerTransaction.OpeningBalance, {
            'timestamp': d2t(210205), 'type': OpeningBalance.Asset, 'account_id': WALLET,
            'symbol_id': symbol_id_for(asset_id, USD), 'amount': qty, 'price': price})
    LedgerTransaction.create_new(LedgerTransaction.OpeningBalance, {
        'timestamp': d2t(210206), 'type': OpeningBalance.Money, 'account_id': WALLET, 'amount': '100'})
    Ledger().rebuild(from_timestamp=0)
    result = _returns([WALLET], securities_only=securities_only).result([WALLET])
    assert result.put_in == 60 + 5 + 8 + (0 if securities_only else 100)
    assert result.earned == 4


# A swap between chains takes the proceeds along, so no account has a loss or a gain of the whole position
def test_swap_between_chains(wallet):
    other = JalAccountCreator(currency_id=USD, number='', name='Second', investing=1).commit().id()
    create_cross_chain_swaps([{'ts': d2t(210205), 'acc': WALLET, 'out_asset': LINK, 'out_qty': 10,
                               'in_ts': d2t(210206), 'in_acc': other, 'in_asset': ARB, 'in_qty': 240}])
    Ledger().rebuild(from_timestamp=0)
    returns = _returns([WALLET, other], securities_only=True)
    first, second, both = returns.result([WALLET]), returns.result([other]), returns.result([WALLET, other])
    assert (first.taken_out, first.earned) == (120, 0)
    assert (second.put_in, second.earned) == (120, 0)
    assert (both.put_in, both.taken_out, both.earned) == (0, 0, 0)


def test_no_accounts(wallet):
    assert _figures(_returns([]).result([])) == [0, 0, 0, 0, 0]


# The deposit has the same flows, so at the yearly rate of the investments it ends with the same value
def test_deposit(year):
    result = _return(1000, 1600, [(_t(2020, 7, 1), 500), (_t(2021, 3, 1), -200)])
    assert result.deposit(result.yearly(), [_t(2022, 1, 1)])[0] == pytest.approx(D(1600), abs=D('1e-6'))
    before, after, end = result.deposit(D('0.1'), [_t(2020, 6, 30), _t(2020, 7, 1), _t(2022, 1, 1)])
    assert before == pytest.approx(1000 * D('1.1') ** (D(181) / 365))      # money that comes later isn't there yet
    assert after == pytest.approx(1000 * D('1.1') ** (D(182) / 365) + 500)
    assert end == pytest.approx(1000 * D('1.1') ** (D(731) / 365) + 500 * D('1.1') ** (D(549) / 365)
                                - 200 * D('1.1') ** (D(306) / 365))
    assert _return(0, 0).deposit(D('0.1'), [_t(2022, 1, 1)]) == [0]
