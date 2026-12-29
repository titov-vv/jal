from decimal import Decimal

import pytest
from PySide6.QtCore import QDate, QModelIndex, Qt
from PySide6.QtWidgets import QTreeView, QWidget

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_corporate_actions, create_dividends, create_quotes, create_stock_dividends, create_trades, create_transfers
from tests.test_account_holdings import wallet, WALLET, LINK, ARB, EUR, USD
from jal.constants import AccountStatus, PredefinedAccountType
from jal.db.account import JalAccountCreator
from jal.db.clock import day_finish, local_datetime
from jal.db.db import JalDB
from jal.db.held_returns import HeldReturns
from jal.models.holdings_model import HoldingsModel
from jal.db.ledger import Ledger
from jal.db.operations import AssetIncome, CorporateAction
from jal.db.portfolio import JalPortfolio, PortfolioLots
from jal.db.returns import YEAR

D = Decimal
NONE = JalPortfolio.Unassigned


# The wallet bought 100 LINK at 10 on 1 Jan 2021 and they cost 12 since; a dollar is half a euro
@pytest.fixture
def ledger(wallet):
    yield
    PortfolioLots.forget()    # its storage doesn't outlive the database of the test


def _end(date) -> int:
    return day_finish(local_datetime(d2t(date)).date())


def _second_wallet(currency_id=USD) -> int:
    return JalAccountCreator(currency_id=currency_id, number='', name='Other', investing=1, organization=1, precision=18,
                             account_type=PredefinedAccountType.Broker).commit().id()


# {portfolio: [(YYMMDD, amount)]} of what is held at the end of 'date'
def _flows(date, account_id=WALLET, asset_id=LINK, currency_id=USD, by_portfolio=False):
    Ledger().rebuild(from_timestamp=0)
    flows = HeldReturns(_end(date), currency_id, by_portfolio).flows(account_id, asset_id)
    return {tag: [(int(local_datetime(day).toString('yyMMdd')), round(amount, 10)) for day, amount in lot]
            for tag, lot in flows.items()} if flows is not None else None


def _model(date: QDate, grouping='', currency_id=USD, parent=None) -> HoldingsModel:
    Ledger().rebuild(from_timestamp=0)
    model = HoldingsModel(QTreeView(parent))
    model.updateView(currency_id=currency_id, date=date, grouping=grouping, min_status=AccountStatus.Active)
    return model


def _rows(model, asset_id=LINK) -> list:
    def walk(item):
        for i in range(item.childrenCount()):
            yield item.getChild(i)
            yield from walk(item.getChild(i))
    return [x for x in walk(model._root) if x.details()['asset_id'] == asset_id and not x.isGroup()]


# ----------------------------------------------------------------------------------------------------------------------
# The fee is a part of the cost, a payment comes without its tax and a later purchase has no right to it
def test_cost_and_payments(ledger):
    create_trades(WALLET, [(d2t(210301), d2t(210301), LINK, D(50), D(12), D(3))])
    create_dividends([(d2t(210201), WALLET, LINK, D(40), D(10), '')])
    assert _flows(210401) == {NONE: [(210101, 1000), (210201, -30), (210301, 603)]}


# What was sold leaves with its cost, its fee and what it was paid
def test_a_part_was_sold(ledger):
    create_dividends([(d2t(210201), WALLET, LINK, D(40), D(0), ''), (d2t(210401), WALLET, LINK, D(15), D(0), '')])
    create_trades(WALLET, [(d2t(210301), d2t(210301), LINK, D(-25), D(12), D(7))])
    assert _flows(210215) == {NONE: [(210101, 1000), (210201, -40)]}
    assert _flows(210501) == {NONE: [(210101, 750), (210201, -30), (210401, -15)]}


# A split changes the number of shares and nothing else
def test_a_split_and_a_sale(ledger):
    create_dividends([(d2t(210115), WALLET, LINK, D(40), D(0), '')])
    create_corporate_actions(WALLET, [(d2t(210201), CorporateAction.Split, LINK, D(100), '', [(LINK, D(400), D(1))])])
    assert _flows(210215) == {NONE: [(210101, 1000), (210115, -40)]}
    create_trades(WALLET, [(d2t(210301), d2t(210301), LINK, D(-300), D(3), D(0))])
    assert _flows(210401) == {NONE: [(210101, 250), (210115, -10)]}


# A new asset takes its share of the cost and of the fee
def test_a_spin_off_shares_the_cost(ledger):
    create_trades(WALLET, [(d2t(210110), d2t(210110), LINK, D(100), D(10), D(20))])
    create_corporate_actions(WALLET, [(d2t(210201), CorporateAction.SpinOff, LINK, D(200), '',
                                       [(LINK, D(200), D('0.75')), (ARB, D(50), D('0.25'))])])
    assert _flows(210301) == {NONE: [(210101, 750), (210110, 765)]}
    assert _flows(210301, asset_id=ARB) == {NONE: [(210101, 250), (210110, 255)]}


# A lot moved to another account keeps its purchase and what it was paid before
def test_a_transfer(ledger):
    other = _second_wallet()
    create_dividends([(d2t(210115), WALLET, LINK, D(40), D(0), '')])
    create_transfers([(d2t(210201), WALLET, D(25), other, D(250), LINK)])
    create_dividends([(d2t(210301), other, LINK, D(5), D(0), '')])
    assert _flows(210401) == {NONE: [(210101, 750), (210115, -30)]}
    assert _flows(210401, account_id=other) == {NONE: [(210101, 250), (210115, -10), (210301, -5)]}


# A broker pays to an account that holds nothing for the one that does
def test_a_payment_to_another_account_of_the_broker(ledger):
    JalDB._exec("INSERT INTO agents (pid, name) VALUES (0, 'Broker')", commit=True)
    broker = JalDB._read("SELECT id FROM agents WHERE name='Broker'")
    JalDB._exec("UPDATE accounts SET organization_id=:id WHERE id=:account", [(":id", broker), (":account", WALLET)], commit=True)
    other = _second_wallet()
    JalDB._exec("UPDATE accounts SET organization_id=:id WHERE id=:account", [(":id", broker), (":account", other)], commit=True)
    JalDB().invalidate_cache()
    create_dividends([(d2t(210201), other, LINK, D(40), D(0), '')])
    assert _flows(210401) == {NONE: [(210101, 1000), (210201, -40)]}


# Shares received as a dividend cost nothing but their tax; those received as pay cost what they were given for
def test_granted_shares(ledger):
    create_stock_dividends([(AssetIncome.StockDividend, d2t(210201), WALLET, LINK, D(2), USD, D(11), D(3), ''),
                            (AssetIncome.StockVesting, d2t(210202), WALLET, LINK, D(4), USD, D(11), D(0), '')])
    assert _flows(210401) == {NONE: [(210101, 1000), (210201, 3), (210202, 44)]}


# Every flow is converted at the rate of its own day
def test_the_common_currency(ledger):
    create_quotes(USD, EUR, [(d2t(210201), D('0.8'))])
    create_dividends([(d2t(210201), WALLET, LINK, D(40), D(0), '')])
    assert _flows(210401, currency_id=EUR) == {NONE: [(210101, 500), (210201, -32)]}


def test_a_short_position_has_no_return(ledger):
    create_trades(WALLET, [(d2t(210201), d2t(210201), ARB, D(-10), D(1), D(0))])
    assert _flows(210401, asset_id=ARB) is None


# ----------------------------------------------------------------------------------------------------------------------
# 1,000 dollars in, 50 out in the middle, 1,200 now: at the rate shown the money put in grows to exactly that
def test_yearly_return_of_a_position(ledger):
    create_dividends([(d2t(211231), WALLET, LINK, D(50), D(0), '')])
    model = _model(QDate(2022, 12, 31))
    growth = float(_rows(model)[0].yearly(model._date)) / 100 + 1
    begin, paid, end = _end(210101), _end(211231), _end(221231)
    assert 1000 * growth ** ((end - begin) / YEAR) - 50 * growth ** ((end - paid) / YEAR) == pytest.approx(1200, abs=1e-6)


# A group is one sum of money and not an average; money and positions without a cost don't disturb it
def test_yearly_return_of_a_group(ledger):
    create_trades(WALLET, [(d2t(210101), d2t(210101), ARB, D(1000), D(1), D(0))])
    model = _model(QDate(2021, 12, 31), 'account_id;asset_id')
    rates = [_rows(model, x)[0].yearly(model._date) for x in (LINK, ARB)]
    years = (_end(211231) - _end(210101)) / YEAR
    assert [(1 + float(x) / 100) ** years for x in rates] == pytest.approx([1.2, 0.5])
    account = model._root.getChild(0)
    assert (1 + float(account.yearly(model._date)) / 100) ** years == pytest.approx(1700 / 2000)


# The parts of a position have a return of their own, and together they are the position
def test_portfolios(ledger):
    tag = JalDB._exec("INSERT INTO tags (pid, tag) VALUES (0, 'A')", commit=True).lastInsertId()
    create_trades(WALLET, [(d2t(210301), d2t(210301), LINK, D(50), D(12), D(0))])
    JalPortfolio.assign(JalDB._read("SELECT oid FROM trades WHERE timestamp=:ts", [(":ts", d2t(210301))]), tag)
    create_dividends([(d2t(210201), WALLET, LINK, D(40), D(0), ''), (d2t(210401), WALLET, LINK, D(15), D(0), '')])
    assert _flows(210501, by_portfolio=True) == {NONE: [(210101, 1000), (210201, -40), (210401, -10)],
                                                 tag: [(210301, 600), (210401, -5)]}
    model = _model(QDate(2022, 12, 31), 'portfolio_id')
    parts = {x.details()['portfolio_id']: x.details() for x in _rows(model)}
    assert {x: (parts[x]['held'], len(parts[x]['flows'])) for x in parts} == {NONE: (1200, 3), tag: (600, 2)}
    whole = _model(QDate(2022, 12, 31))
    assert model._root.yearly(model._date) == pytest.approx(whole._root.yearly(whole._date))


# A dash of a kind: no figure, and the tooltip says why
def test_no_yearly_return(ledger):
    create_stock_dividends([(AssetIncome.StockDividend, d2t(210102), WALLET, ARB, D(5), USD, D('0.5'), D(0), '')])
    parent = QWidget()
    model = _model(QDate(2021, 3, 1), parent=parent)
    column = model.fieldIndex('yearly')
    assert model.headerData(column, Qt.Horizontal) == '% a year, USD'
    assert 'since it was bought' in model.headerData(column, Qt.Horizontal, Qt.ToolTipRole)
    tips = {}
    for row in range(model.rowCount(QModelIndex())):
        index = model.index(row, column, QModelIndex())
        assert index.data() is None
        tips[index.internalPointer().details()['asset']] = index.data(Qt.ToolTipRole)
    assert 'too short' in tips['LINK'] and 'cost nothing' in tips['ARB']


# Money and payments of an asset that became another one go on with it
def test_a_merger(ledger):
    create_dividends([(d2t(210115), WALLET, LINK, D(40), D(0), '')])
    create_corporate_actions(WALLET, [(d2t(210201), CorporateAction.Merger, LINK, D(100), '', [(ARB, D(20), D(1))])])
    assert _flows(210301, asset_id=ARB) == {NONE: [(210101, 1000), (210115, -40)]}
    assert _flows(210301) == {}


# ----------------------------------------------------------------------------------------------------------------------
# {asset: (profit, its part made by the price)} and tooltips of the profit; the currency with the id EUR is named RUB here
def _profits(model) -> tuple:
    column, profits, tips = model.fieldIndex('p/l_common'), {}, {}
    for row in range(model.rowCount(QModelIndex())):
        index = model.index(row, column, QModelIndex())
        details = index.internalPointer().details()
        profits[details['asset']] = (index.data(), details.get('p/l_price'))
        tips[details['asset']] = index.data(Qt.ToolTipRole)
    return profits, tips


# 1,000 dollars were 500 euro. 1,200 dollars at 0.4 are 480: the price gave 80 and the dollar took 100
def test_profit_is_split_into_price_and_currency(ledger):
    create_quotes(USD, EUR, [(d2t(210201), D('0.4'))])
    parent = QWidget()
    model = _model(QDate(2021, 2, 1), currency_id=EUR, parent=parent)
    profits, tips = _profits(model)
    assert profits['LINK'] == (-20, 80) and not profits['USD'][0]
    paid, price, currency = tips['LINK'].splitlines()
    assert '500.00 RUB (0.5000 RUB/USD on 01/01/2021)' in paid
    assert '+80.00 RUB' in price and '-100.00 RUB (0.4000 RUB/USD now)' in currency
    column = model.fieldIndex('p/l_common')
    assert model.headerData(column, Qt.Horizontal) == 'P/L, RUB' and model.headerData(column + 1, Qt.Horizontal) == 'Value, RUB'
    details = _model(QDate(2021, 2, 1), 'account_id', EUR, parent)._root.getChild(0).details()
    assert (details['p/l_common'], details['p/l_price'], details['cost_common']) == (-20, 80, 500)


# Every purchase has its own rate, and a sale takes the first of them away
def test_profit_of_several_purchases(ledger):
    create_quotes(USD, EUR, [(d2t(210201), D('0.8')), (d2t(210301), D('0.5'))])
    create_trades(WALLET, [(d2t(210201), d2t(210201), LINK, D(50), D(10), D(0))])
    parent = QWidget()
    profits, tips = _profits(_model(QDate(2021, 3, 1), currency_id=EUR, parent=parent))
    assert profits['LINK'] == (900 - 500 - 400, 150)
    assert 'average rate 0.6000 RUB/USD' in tips['LINK']
    create_trades(WALLET, [(d2t(210301), d2t(210301), LINK, D(-100), D(12), D(0))])
    assert _profits(_model(QDate(2021, 3, 1), currency_id=EUR, parent=parent))[0]['LINK'] == (300 - 400, 50)


# What was paid is known by the purchase, whatever happened to the lot later
def test_profit_after_a_transfer_and_a_spin_off(ledger):
    create_quotes(USD, EUR, [(d2t(210201), D('0.8'))])
    other = _second_wallet()
    create_transfers([(d2t(210205), WALLET, D(25), other, D(250), LINK)])
    create_corporate_actions(WALLET, [(d2t(210210), CorporateAction.SpinOff, LINK, D(75), '',
                                       [(LINK, D(75), D('0.8')), (ARB, D(50), D('0.2'))])])
    Ledger().rebuild(from_timestamp=0)
    returns = HeldReturns(_end(210301), EUR)
    assert returns.costs(other, LINK) == {NONE: (125, _end(210101))}
    assert returns.costs(WALLET, LINK) == {NONE: (300, _end(210101))}
    assert returns.costs(WALLET, ARB) == {NONE: (75, _end(210101))}


def test_profit_in_the_currency_of_the_account(ledger):
    parent = QWidget()
    model = _model(QDate(2021, 2, 1), parent=parent)
    profits, tips = _profits(model)
    assert profits['LINK'] == (200, 200)
    assert tips['LINK'].splitlines()[0].endswith('1,000.00 USD') and '0.00 USD' in tips['LINK'].splitlines()[2]


def test_profit_of_a_short_position(ledger):
    create_trades(WALLET, [(d2t(210201), d2t(210201), ARB, D(-10), D(1), D(0))])
    parent = QWidget()
    model = _model(QDate(2021, 2, 1), parent=parent)
    row = _rows(model, ARB)[0].details()
    assert row['p/l_common'] == row['p/l'] and row['cost_common'] == row['value_i'] == -10
    assert _profits(model)[1]['ARB'].startswith('Received: 10.00')


# Parts of a position add up to it
def test_profit_by_portfolio(ledger):
    create_quotes(USD, EUR, [(d2t(210301), D('0.8'))])
    tag = JalDB._exec("INSERT INTO tags (pid, tag) VALUES (0, 'A')", commit=True).lastInsertId()
    create_trades(WALLET, [(d2t(210301), d2t(210301), LINK, D(50), D(12), D(0))])
    JalPortfolio.assign(JalDB._read("SELECT oid FROM trades WHERE timestamp=:ts", [(":ts", d2t(210301))]), tag)
    parts = {x.details()['portfolio_id']: x.details() for x in _rows(_model(QDate(2021, 3, 1), 'portfolio_id', EUR))}
    whole = _rows(_model(QDate(2021, 3, 1), currency_id=EUR))[0].details()
    assert parts[tag]['p/l_common'] == 0 and parts[NONE]['p/l_common'] == 960 - 500
    assert whole['p/l_common'] == 460 and whole['cost_common'] == 980


# Without the rate of the purchase the profit would look like the whole value
def test_profit_without_a_rate(ledger):
    JalDB._exec("DELETE FROM quotes WHERE asset_id=:usd", [(":usd", USD)], commit=True)
    create_quotes(USD, EUR, [(d2t(210201), D('0.8'))])
    JalDB().invalidate_cache()
    parent = QWidget()
    model = _model(QDate(2021, 2, 1), currency_id=EUR, parent=parent)
    profits, tips = _profits(model)
    assert profits['LINK'][0] is None and "isn't known" in tips['LINK']
    assert model.gaps().missing() == []
