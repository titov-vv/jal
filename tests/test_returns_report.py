import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from decimal import Decimal

import pytest
from PySide6.QtCore import Qt, QDate, QPoint

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_actions, create_dividends, create_quotes, create_trades, create_transfers
from tests.test_account_holdings import wallet, WALLET, LINK, USD, EUR as RUB   # asset 1 is the rouble
from tests.test_net_worth_report import _rows
from jal.constants import AccountStatus, PredefinedAccountType, PredefinedCategory
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.clock import day_finish, day_start
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.db.portfolio import JalPortfolio
from jal.reports.net_worth import GroupBy, Step
from jal.reports.reports import Reports
from jal.reports.returns import ReturnsModel, ReturnsReportWindow, chart_step
from jal.widgets.net_worth_chart import ReportChart

D = Decimal
WHOLE, SECURITIES = 0, 1


# The wallet has 100 LINK for 1,000 borrowed dollars: they cost 12, then 15 since 10 February and 18 in 2022. In February
# it gets 1,500 dollars and a dividend of 20 with a tax of 3. A closed broker account got 500 roubles, which are 1,000
# dollars officially, and sent them to the wallet as 900. The bank isn't an investing account.
@pytest.fixture
def investments(wallet):
    broker = JalAccountCreator(currency_id=RUB, number='', name='Old broker', investing=1,
                               account_type=PredefinedAccountType.Broker).commit()
    bank = JalAccountCreator(currency_id=RUB, number='', name='Bank', investing=0).commit()
    create_quotes(LINK, USD, [(d2t(210210), D(15)), (d2t(220110), D(18))])
    create_actions([(d2t(210203), WALLET, 1, [(PredefinedCategory.Income, 1500.0)]),
                    (d2t(210205), broker.id(), 1, [(PredefinedCategory.Income, 500.0)]),
                    (d2t(210205), bank.id(), 1, [(PredefinedCategory.Income, 7000.0)])])
    create_transfers([(d2t(210206), broker.id(), D(500), WALLET, D(900), None)])
    create_dividends([(d2t(210217), WALLET, LINK, 20.0, 3.0, '')])
    broker.set_status(AccountStatus.Closed)
    Ledger().rebuild(from_timestamp=0)
    yield broker


def _window(begin=QDate(2021, 2, 1), end=QDate(2022, 2, 28)) -> ReturnsReportWindow:
    window = ReturnsReportWindow(Reports(None, None))
    window.ui.CurrencyCombo.setIndex(USD)
    window.ui.ReportRange.setRange(day_start(begin), day_finish(end))
    return window


# ----------------------------------------------------------------------------------------------------------------------
def test_rows(investments):
    window = _window()
    names = [window.model.headerData(x, Qt.Horizontal) for x in range(window.model.columnCount())]
    assert names == ['Account', 'At start', 'Put in', 'Taken out', 'At end', 'Earned, USD', 'Earned, % of money in',
                     'Return, % a year']
    # Prices gave 100 x 6 and the dividend 17; the exchange counts at the rate that was paid
    assert [x[:6] for x in _rows(window.model)] == [
        ['Total', 200, 2400, 0, 3217, 617],
        ['ETH wallet', 200, 2400, 0, 3217, 617],
        ['Old broker', 0, 1000, 1000, 0, 0]]
    total, _, broker = _rows(window.model)
    assert total[6] == D(617) / D(2700)      # 200 + 1,500 + 1,000 were in for a day, until the exchange took 100
    assert total[7] == pytest.approx(D('0.23'), abs=D('0.02'))
    assert broker[7] is None


def test_count_and_taxes(investments):
    window = _window()
    window.ui.BeforeTaxesCheck.setChecked(True)
    assert _rows(window.model)[0][3:6] == [3, 3217, 620]
    window.ui.CountCombo.setCurrentIndex(SECURITIES)
    assert [x[:6] for x in _rows(window.model)] == [['Total', 1200, 0, 20, 1800, 620], ['ETH wallet', 1200, 0, 20, 1800, 620]]
    window.ui.BeforeTaxesCheck.setChecked(False)
    assert _rows(window.model)[0][3:6] == [17, 1800, 617]
    assert 'All securities' in window.ui.HeadlineLbl.text()


@pytest.mark.parametrize('group_by, names', [
    (GroupBy.AccountType, ['Wallet', 'Broker account']), (GroupBy.Currency, ['USD', 'RUB']),
    (GroupBy.Tag, ['Mine', 'No tag']), (GroupBy.Account, ['ETH wallet', 'Old broker'])])
def test_groups(investments, group_by, names):
    tag = JalDB._exec("INSERT INTO tags (pid, tag) VALUES (0, 'Mine')", commit=True).lastInsertId()
    JalAccount(WALLET).set_tag(tag)
    window = _window()
    window.ui.GroupCombo.setCurrentIndex(window.ui.GroupCombo.findData(group_by))
    assert [x[0] for x in _rows(window.model)] == ['Total'] + names
    assert _rows(window.model)[0][5] == 617
    assert window.model.headerData(0, Qt.Horizontal) == window.ui.GroupCombo.currentText()


# ----------------------------------------------------------------------------------------------------------------------
def test_summary_of_the_chosen_row(investments):
    window = _window()
    headline = window.ui.HeadlineLbl.text()
    assert headline.startswith('All investing accounts: earned 617 USD from 31/01/2021 to 28/02/2022, +')
    assert headline.endswith('% a year')
    assert window.ui.SummaryLbl.text() == '200 at the start, 2,400 put in, 0.00 taken out, 3,217 at the end'
    window.ui.ReportTableView.selectRow(2)
    assert window.ui.HeadlineLbl.text().startswith('Old broker: earned 0.00 USD')
    assert max(x[1] for x in window.model.history()) == 0       # it came and went between two points
    # The row stays chosen when the figures are counted in another way, and Total is chosen when it can't
    window.ui.BeforeTaxesCheck.setChecked(True)
    assert window.model.chosen() == 2 and window.ui.ReportTableView.currentIndex().row() == 2
    window.ui.CountCombo.setCurrentIndex(SECURITIES)
    assert window.model.chosen() == 0 and window.ui.ReportTableView.currentIndex().row() == 0


def test_summary_of_a_loss_in_a_short_period(investments):
    create_quotes(LINK, USD, [(d2t(210220), D(9))])
    window = _window(end=QDate(2021, 2, 28))
    window.ui.ReportTableView.selectRow(1)
    assert window.ui.HeadlineLbl.text() == 'ETH wallet: lost 283 USD from 31/01/2021 to 28/02/2021, -10.9 % of the money in'
    model = window.model
    assert 'too short a time' in model.data(model.index(1, model.YEARLY), Qt.ToolTipRole)


def test_tooltip_of_an_exchange(investments):
    model = _window().model
    assert model.data(model.index(0, model.PUT_IN), Qt.ToolTipRole).endswith(': -100.00 USD')
    assert model.data(model.index(1, model.PUT_IN), Qt.ToolTipRole) is None


def test_nothing_to_show(prepare_db):
    window = ReturnsReportWindow(Reports(None, None))
    assert window.model.rowCount() == 0 and window.ui.SummaryLbl.text() == ''
    assert 'no investments' in window.ui.HeadlineLbl.text()
    window.ui.CountCombo.setCurrentIndex(SECURITIES)
    window.close()


def test_period_before_the_first_operation(investments):
    window = _window(begin=QDate(2020, 1, 1), end=QDate(2020, 12, 31))
    assert window.model.rowCount() == 0 and window.model.history() == []


# ----------------------------------------------------------------------------------------------------------------------
def test_chart(investments):
    window = _window(end=QDate(2021, 6, 30))
    window.resize(1100, 700)
    window.show()
    chart, model = window.ui.ChartView, window.model
    assert model.history()[0] == (200, 200) and model.history()[-1] == (2917, 2600)
    area = chart.chart().plotArea()

    def at(part):
        place = QPoint(int(area.left() + area.width() * part), int(area.center().y()))
        return chart.item_at(chart.mapFromScene(chart.chart().mapToScene(place)))
    assert at(0.01) == (0, None) and at(0.99) == (model.points_count() - 1, None)
    assert chart.item_at(QPoint(0, 0)) == (None, None)
    assert model.tooltip(model.points_count() - 1).split('\n') == [
        'All investing accounts, 30/06/2021', 'Value: 2,917.00 USD', 'Money put in: 2,600.00', 'Earned since 31/01/2021: +317.00']
    lines = chart._lines
    window.ui.ReportTableView.selectRow(2)
    assert chart._lines is not lines and chart._lines[0].at(0).y() == 0


@pytest.mark.parametrize('end, step', [(QDate(2021, 3, 1), Step.Day), (QDate(2021, 12, 31), Step.Week), (QDate(2030, 1, 1), Step.Month)])
def test_step_of_the_chart(prepare_db, end, step):
    assert chart_step(day_start(QDate(2021, 1, 1)), day_finish(end)) == step


# A calculation that was given up leaves the report and its controls as they were
def test_given_up_calculation(investments, monkeypatch):
    window = _window()
    rows, period = _rows(window.model), window.ui.ReportRange.getRange()
    monkeypatch.setattr(Reports, 'calculate', lambda *_: None)
    window.ui.ReportRange.setRange(day_start(QDate(2021, 1, 1)), day_finish(QDate(2021, 6, 30)))
    window.ui.CurrencyCombo.setIndex(RUB)
    assert _rows(window.model) == rows
    assert window.ui.ReportRange.getRange() == period and window.ui.CurrencyCombo.selected_id == USD


# An account that was emptied and closed still tells what it earned while the money was there
@pytest.mark.parametrize('sold, price, taken, earned, percent, yearly', [
    (d2t(220110), D(18), D(1300), 300, D('0.3'), D('0.3')),        # a year: 1,000 dollars became 1,300
    (d2t(210310), D(18), D(1300), 300, D('0.3'), None),            # two months are too short for a yearly rate
    (d2t(220110), D('0.0002'), D('400.01'), D('-599.99'), D('-0.59999'), D('-0.6'))])
def test_closed_account(wallet, sold, price, taken, earned, percent, yearly):
    closed = JalAccountCreator(currency_id=USD, number='', name='Closed broker', investing=1,
                               account_type=PredefinedAccountType.Broker).commit()
    bank = JalAccountCreator(currency_id=USD, number='', name='Bank', investing=0).commit()
    create_actions([(d2t(210105), bank.id(), 1, [(PredefinedCategory.Income, 1000.0)])])
    create_transfers([(d2t(210110), bank.id(), D(1000), closed.id(), D(1000), None),
                      (sold + 3600, closed.id(), taken, bank.id(), taken, None)])
    create_trades(closed.id(), [(d2t(210110) + 60, d2t(210110), LINK, D(50), D(12), D(0)), (sold, sold, LINK, D(-50), price, D(0))])
    Ledger().rebuild(from_timestamp=0)
    closed.set_status(AccountStatus.Closed)
    model = _window(begin=QDate(2021, 1, 1), end=QDate(2024, 12, 31)).model
    row = next(x for x in _rows(model) if x[0] == 'Closed broker')
    assert row[1:7] == [0, 1000, taken, 0, earned, percent]
    assert row[7] is None if yearly is None else row[7] == pytest.approx(yearly, abs=D('0.001'))


# ----------------------------------------------------------------------------------------------------------------------
def test_portfolios(investments):
    tag = JalDB._exec("INSERT INTO tags (pid, tag) VALUES (0, 'Mine')", commit=True).lastInsertId()
    create_trades(WALLET, [(d2t(210215), d2t(210215), LINK, D(100), D(15), D(0))])
    Ledger().rebuild(from_timestamp=0)
    window = _window()
    window.ui.GroupCombo.setCurrentIndex(window.ui.GroupCombo.findData(GroupBy.Portfolio))
    assert window.ui.CountCombo.currentIndex() == SECURITIES and not window.ui.CountCombo.isEnabled()
    assert [x[0] for x in _rows(window.model)] == ['Total', 'Unassigned']
    total = _rows(window.model)[0][1:]
    JalPortfolio.assign(JalDB._read("SELECT oid FROM trades WHERE timestamp=:ts", [(":ts", d2t(210215))]), tag)
    window.updateReport()
    # Both halves cost 18 in the end; the dividend is shared by them. The second one was bought at 15
    assert [x[:6] for x in _rows(window.model)] == [
        ['Total', 1200, 1500, 17, 3600, 917], ['Mine', 0, 1500, D('8.5'), 1800, D('308.5')],
        ['Unassigned', 1200, 0, D('8.5'), 1800, D('608.5')]]
    assert _rows(window.model)[0][1:] == total
    assert 'payments for what was in no lot' in window.model.data(window.model.index(2, 0), Qt.ToolTipRole)
    window.ui.ReportTableView.selectRow(1)
    assert window.ui.HeadlineLbl.text().startswith('Mine: earned 309 USD')
    window.ui.GroupCombo.setCurrentIndex(0)       # the choice made for accounts is back
    assert window.ui.CountCombo.currentIndex() == WHOLE and window.ui.CountCombo.isEnabled()
    assert _rows(window.model)[0][4] > 3600 - 1500


# Labels that have less room than their height are cut to dots
@pytest.mark.parametrize('span', [1, 3, 7.4, 1979.9, 2000, 9999, 12623])
def test_ticks_leave_room_for_labels(span):
    assert 3 <= span / ReportChart._tick_interval(span) <= 7.6
