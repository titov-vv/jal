from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_dividends, create_coupons, create_quotes, create_swaps, create_trades, create_transfers
from tests.test_account_holdings import wallet, WALLET, LINK, ARB, USD
from tests.test_returns import _figures
from jal.constants import PredefinedAccountType
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.clock import day_finish, local_datetime
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.db.portfolio import JalPortfolio, PortfolioLots, PortfolioShares
from jal.db.returns import InvestmentReturns

D = Decimal
NONE = JalPortfolio.Unassigned


# The wallet bought 100 LINK at 10 on 1 Jan 2021. They cost 12, and 20 since 10 February. A dollar is the currency.
@pytest.fixture
def tags(wallet):
    create_quotes(LINK, USD, [(d2t(210210), D(20))])
    yield [JalDB._exec("INSERT INTO tags (pid, tag) VALUES (0, :tag)", [(":tag", x)], commit=True).lastInsertId()
           for x in ('A', 'B')]
    PortfolioLots.forget()    # its storage doesn't outlive the database of the test


def _end(date) -> int:
    return day_finish(local_datetime(d2t(date)).date())


def _trade(timestamp) -> int:
    return JalDB._read("SELECT oid FROM trades WHERE timestamp=:ts", [(":ts", d2t(timestamp))])


# Rebuilds the ledger and checks that portfolios add up to what the accounts have in securities
def _returns(account_ids=(WALLET,), points=(210131, 210228)) -> InvestmentReturns:
    Ledger().rebuild(from_timestamp=0)
    accounts, points = [JalAccount(x) for x in account_ids], [_end(x) for x in points]
    whole = InvestmentReturns(accounts, points, USD, securities_only=True).result(list(account_ids))
    returns = InvestmentReturns(accounts, points, USD)
    returns.measure(True, False, by_portfolio=True)
    ids = returns.portfolios()
    assert _figures(returns.result(ids)) == pytest.approx(_figures(whole), abs=D('1e-15'))
    parts = [returns.result([x]) for x in ids]
    assert sum(x.earned for x in parts) == pytest.approx(whole.earned, abs=D('1e-15'))
    assert sum(x.end_value for x in parts) == pytest.approx(whole.end_value, abs=D('1e-15'))
    return returns


# ----------------------------------------------------------------------------------------------------------------------
def test_nothing_assigned(tags):
    returns = _returns()
    assert returns.portfolios() == [NONE]
    assert _figures(returns.result([NONE])) == [1200, 0, 0, 800, 2000]


# A sale gives the money to the portfolios of the lots it took, fees included
def test_a_sale_from_two_portfolios(tags):
    a, b = tags
    create_trades(WALLET, [(d2t(210205), d2t(210205), LINK, D(50), D(12), D(0)),
                           (d2t(210215), d2t(210215), LINK, D(-125), D(20), D(5))])
    JalPortfolio.assign(_trade(210205), a)
    returns = _returns()
    # 100 are of the old lot, 25 of the new one: 2,495 dollars are shared as 4 to 1
    assert _figures(returns.result([NONE])) == [1200, 0, 1996, 796, 0]
    assert _figures(returns.result([a])) == [0, 600, 499, 399, 500]
    assert _figures(returns.result([b])) == [0, 0, 0, 0, 0]


# A sale that is assigned takes the lots of its own portfolio first
def test_an_assigned_sale(tags):
    a, _ = tags
    create_trades(WALLET, [(d2t(210205), d2t(210205), LINK, D(50), D(12), D(0)),
                           (d2t(210215), d2t(210215), LINK, D(-50), D(20), D(0))])
    JalPortfolio.assign(_trade(210205), a)
    JalPortfolio.assign(_trade(210215), a)
    returns = _returns()
    assert _figures(returns.result([a])) == [0, 600, 1000, 400, 0]
    assert _figures(returns.result([NONE])) == [1200, 0, 0, 800, 2000]


# A dividend goes to those who held the shares before the ex-date
def test_a_dividend_is_shared(tags):
    a, _ = tags
    create_trades(WALLET, [(d2t(210205), d2t(210205), LINK, D(300), D(12), D(0)),
                           (d2t(210217), d2t(210217), LINK, D(400), D(20), D(0))])
    JalPortfolio.assign(_trade(210205), a)
    create_dividends([(d2t(210218), WALLET, LINK, 40.0, 4.0, '')])
    JalDB._exec("UPDATE asset_payments SET ex_date=:ts", [(":ts", d2t(210216))], commit=True)
    returns = _returns()
    assert returns.result([a]).taken_out == 27 and returns.result([NONE]).taken_out == 9


# Interest that comes with a sale of everything belongs to those who sold
def test_interest_of_a_sale(tags):
    a, _ = tags
    JalPortfolio.assign(_trade(210101), a)
    create_trades(WALLET, [(d2t(210215), d2t(210215), LINK, D(-100), D(20), D(0))])
    create_coupons([(d2t(210215), WALLET, LINK, 30.0, 0.0, '', '')])
    returns = _returns()
    assert returns.result([a]).taken_out == 2030 and returns.result([NONE]).is_empty()


# A broker may hold shares on one account and pay dividends to another one
def test_a_dividend_paid_to_another_account(tags):
    a, _ = tags
    broker = JalDB._exec("INSERT INTO agents (pid, name) VALUES (0, 'Broker')", commit=True).lastInsertId()
    ids = [JalAccountCreator(currency_id=USD, number='', name=x, investing=1, organization=broker,
                             account_type=PredefinedAccountType.Broker).commit().id() for x in ('Shares', 'Money')]
    create_trades(ids[0], [(d2t(210205), d2t(210205), LINK, D(10), D(12), D(0))])
    JalPortfolio.assign(_trade(210205), a)
    create_dividends([(d2t(210218), ids[1], LINK, 40.0, 4.0, '')])
    returns = _returns([WALLET] + ids)
    assert _figures(returns.result([a])) == [0, 120, 36, 116, 200]


# A short position is in no portfolio: a purchase that closes it and opens a long one is split
def test_a_short_position(tags):
    a, _ = tags
    create_trades(WALLET, [(d2t(210205), d2t(210205), LINK, D(-140), D(12), D(0)),
                           (d2t(210206), d2t(210206), LINK, D(100), D(12), D(0))])
    JalPortfolio.assign(_trade(210101), a)
    JalPortfolio.assign(_trade(210206), a)
    returns = _returns()
    assert _figures(returns.result([a])) == pytest.approx([1200, 720, 1200, 480, 1200], abs=D('1e-15'))
    assert _figures(returns.result([NONE])) == pytest.approx([0, 480, 480, 0, 0], abs=D('1e-15'))


# The lot received in a sale swap belongs to the portfolio of the swap: the other one gives it away at its price
def test_a_swap_into_another_portfolio(tags):
    a, b = tags
    create_quotes(ARB, USD, [(d2t(210201), D(2))])
    create_swaps(WALLET, [(d2t(210215), LINK, 50, ARB, 500)])
    swap = JalDB._read("SELECT oid FROM swaps")
    JalPortfolio.assign(_trade(210101), a)
    JalPortfolio.assign(swap, b)
    returns = _returns()
    first, second, both = returns.result([a]), returns.result([b]), returns.result([a, b])
    assert _figures(first) == [1200, 0, 1000, 800, 1000]
    assert _figures(second) == [0, 1000, 0, 0, 1000]
    assert (both.put_in, both.taken_out, both.earned) == (0, 0, 800)


# A lot keeps its portfolio when it moves to another account
def test_a_moved_lot(tags):
    a, _ = tags
    other = JalAccountCreator(currency_id=USD, number='', name='Second', investing=1).commit().id()
    JalPortfolio.assign(_trade(210101), a)
    create_transfers([(d2t(210215), WALLET, D(50), other, D(500), LINK)])
    returns = _returns([WALLET, other])
    assert _figures(returns.result([a])) == [1200, 0, 0, 800, 2000]


def test_shares_of_nothing(tags):
    shares = PortfolioShares([WALLET])
    assert shares.held(WALLET, ARB, _end(210228)) == {NONE: 1}
    assert shares.of_operation(10 ** 6, WALLET) == {NONE: 1}
    assert PortfolioShares([]).portfolios() == {NONE}
