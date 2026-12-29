import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from decimal import Decimal

import pytest
from PySide6.QtCore import Qt, QDate, QPoint
from PySide6.QtWidgets import QMessageBox

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_actions, create_quotes, create_swaps, create_trades, create_transfers
from tests.test_account_holdings import wallet, WALLET, LINK, ARB, USD, EUR as RUB   # asset 1 is the rouble
from jal.constants import PredefinedAccountType, PredefinedAsset, PredefinedCategory
from jal.db.account import JalAccountCreator
from jal.db.clock import day_finish, day_start
from jal.db.ledger import Ledger
from jal.reports.net_worth import NetWorthModel, NetWorthReportWindow, GroupBy, Step, history_points, step_end
from jal.reports.reports import Reports
from jal.widgets.theme import Theme

CASH, DEBTS, CRYPTO = NetWorthModel.Cash, NetWorthModel.Debts, PredefinedAsset.Crypto


# The wallet bought 100 LINK at 10 on credit on 1 Jan 2021: they are quoted at 12 and, since 10 Feb, at 20. A dollar is
# half a rouble. The bank got 1,000 roubles in January and spent 100 in February.
@pytest.fixture
def two_accounts(wallet):
    bank = JalAccountCreator(currency_id=RUB, number='', name='Bank', investing=0,
                             account_type=PredefinedAccountType.Bank).commit()
    create_actions([(d2t(210115), bank.id(), 1, [(PredefinedCategory.Income, 1000.0)]),
                    (d2t(210215), bank.id(), 1, [(PredefinedCategory.Fees, -100.0)])])
    create_quotes(LINK, USD, [(d2t(210210), Decimal('20'))])
    Ledger().rebuild(from_timestamp=0)
    yield bank


def _window(begin=QDate(2021, 1, 1), end=QDate(2021, 3, 31), step=Step.Month) -> NetWorthReportWindow:
    window = NetWorthReportWindow(Reports(None, None))
    window.ui.CurrencyCombo.setIndex(RUB)
    window.ui.StepCombo.setCurrentIndex(window.ui.StepCombo.findData(step))
    window.ui.ReportRange.setRange(day_start(begin), day_finish(end))
    return window


def _rows(model) -> list:
    return [[model.data(model.index(row, column)) for column in range(model.columnCount())]
            for row in range(model.rowCount())]


# ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("step, last", [(Step.Day, QDate(2024, 2, 7)), (Step.Week, QDate(2024, 2, 11)),
                                        (Step.Month, QDate(2024, 2, 29)), (Step.Quarter, QDate(2024, 3, 31)),
                                        (Step.Year, QDate(2024, 12, 31))])
def test_step_ends(step, last):
    assert step_end(QDate(2024, 2, 7), step) == last
    assert step_end(last, step) == last


def test_points_end_with_the_period(prepare_db):
    points = history_points(day_start(QDate(2026, 1, 15)), day_finish(QDate(2026, 3, 10)), 1, Step.Month)
    assert points == [day_finish(x) for x in (QDate(2026, 1, 14), QDate(2026, 1, 31), QDate(2026, 2, 28),
                                              QDate(2026, 3, 10))]


def test_values_total_and_change(two_accounts):
    model = _window().model
    assert model.shown_groups() == [CASH, CRYPTO, DEBTS]
    rows = _rows(model)
    # Bank, 100 LINK in roubles, the debt of 1,000 dollars, total, change, relative change
    assert [x[1:6] for x in rows] == [
        [Decimal('900'), Decimal('1000'), Decimal('-500'), Decimal('1400'), Decimal('0')],
        [Decimal('900'), Decimal('1000'), Decimal('-500'), Decimal('1400'), Decimal('300')],
        [Decimal('1000'), Decimal('600'), Decimal('-500'), Decimal('1100'), Decimal('1100')]]
    assert rows[0][6] == 0
    assert rows[1][6] == Decimal('300') / Decimal('1100')
    assert rows[2][6] is None        # there was nothing to grow from


def test_a_group_is_hidden_or_left_alone(two_accounts):
    window = _window()
    window.ui.ShowFilter.list.item(0).setCheckState(Qt.Unchecked)      # without cash
    assert window.model.shown_groups() == [CRYPTO, DEBTS]
    assert [x[3:5] for x in _rows(window.model)][1] == [Decimal('500'), Decimal('400')]
    assert window.model.headerData(3, Qt.Horizontal) == "Selected, RUB"
    window.ui.ShowFilter.invert_button.click()                         # cash only
    assert window.model.shown_groups() == [CASH]
    assert [x[2] for x in _rows(window.model)] == [Decimal('900'), Decimal('900'), Decimal('1000')]
    window.refresh()
    window.updateReport()
    assert window.model.shown_groups() == [CASH]                       # the choice survives a recalculation
    window.ui.ShowFilter.all_button.click()
    assert window.model.headerData(4, Qt.Horizontal) == "Total, RUB"


# A group keeps its color whatever else is shown
def test_colors_follow_the_group(two_accounts):
    window = _window()
    before = window.model.color(CRYPTO)
    window.ui.ShowFilter.list.item(0).setCheckState(Qt.Unchecked)
    assert window.model.color(CRYPTO) == before


@pytest.mark.parametrize("group_by, names", [(GroupBy.AccountType, {'Bank account', 'Wallet'}),
                                             (GroupBy.Currency, {'RUB', 'USD'}), (GroupBy.Tag, {'No tag'}),
                                             (GroupBy.Account, {'Bank', 'ETH wallet'})])
def test_groupings_have_the_same_total(two_accounts, group_by, names):
    window = _window()
    window.ui.GroupCombo.setCurrentIndex(window.ui.GroupCombo.findData(group_by))
    assert {x[1] for x in window.model.groups()} == names
    assert [window.model.total(x) for x in range(3)] == [Decimal('1100'), Decimal('1400'), Decimal('1400')]


def test_the_smallest_groups_are_folded(wallet):
    count = Theme.SERIES_COUNT + 3
    accounts = [JalAccountCreator(currency_id=RUB, number='', name=f'A{i}', investing=0).commit() for i in range(count)]
    create_actions([(d2t(210115), x.id(), 1, [(PredefinedCategory.Income, 10000.0 + i)])
                    for i, x in enumerate(accounts)])
    Ledger().rebuild(from_timestamp=0)
    window = _window()
    window.ui.GroupCombo.setCurrentIndex(window.ui.GroupCombo.findData(GroupBy.Account))
    groups = window.model.groups()
    assert len(groups) == Theme.SERIES_COUNT + 1
    assert groups[0][1] == f'A{count - 1}' and groups[-1][1] == 'Other'
    # A0-A2 and the wallet: 100 x 12 less 1,000 dollars
    assert window.model.value(2, NetWorthModel.Other) == Decimal('30003') + Decimal('100')
    assert window.model.total(2) == sum(range(10000, 10000 + count)) + Decimal('100')
    assert 'A2: ' in window.model.tooltip(2, NetWorthModel.Other)


# Money moved between own accounts doesn't change the total
def test_transfer_keeps_the_total(two_accounts):
    create_transfers([(d2t(210305), two_accounts.id(), Decimal('300'), WALLET, Decimal('600'), None)])
    Ledger().rebuild(from_timestamp=0)
    model = _window().model
    assert [model.total(x) for x in range(3)] == [Decimal('1100'), Decimal('1400'), Decimal('1400')]


def test_tooltip(two_accounts):
    model = _window().model
    lines = model.tooltip(1, CRYPTO).split('\n')
    assert lines[0].startswith('Crypto-currency, ')
    assert lines[1] == '1,000.00 RUB, 71.4 % of all'
    assert lines[2].startswith('+400.00 (+66.7 %) since ')
    assert len(lines) == 3                    # one account holds it all
    assert model.tooltip(1).split('\n')[1:2] + model.tooltip(1).split('\n')[-2:] == \
           ['1,400.00 RUB', 'Bank: 900.00', 'ETH wallet: 500.00']


# ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("step", [Step.Month, Step.Day])      # bars and areas
def test_chart_finds_what_is_under_the_mouse(two_accounts, step):
    window = _window(step=step)
    window.resize(1100, 700)
    window.show()
    chart, model = window.ui.ChartView, window.model
    last = model.points_count() - 1

    def at(point, value):
        place = chart.chart().mapToPosition(QPoint(point, value), chart._total_line)
        return chart.item_at(chart.mapFromScene(chart.chart().mapToScene(place)))
    assert at(last, 450) == (last, CASH)
    assert at(last, 1500) == (last, CRYPTO)
    assert at(last, -250) == (last, DEBTS)
    assert at(0, 1800) == (0, None)
    assert chart.item_at(QPoint(1, 1)) == (None, None)
    assert chart._dates.categoriesLabels()[-1] == model.date(last)


def test_chart_is_emptied_and_drawn_again(two_accounts):
    window = _window()
    chart = window.ui.ChartView.chart()
    assert len(chart.series()) == 2
    window.ui.ReportRange.setRange(day_start(QDate(2020, 1, 1)), day_finish(QDate(2020, 3, 1)))   # before the ledger
    assert window.model.rowCount() == 0 and chart.series() == []
    assert window.ui.ChartView.item_at(QPoint(100, 100)) == (None, None)
    window.ui.ReportRange.setRange(day_start(QDate(2021, 1, 1)), day_finish(QDate(2021, 3, 1)))
    assert len(chart.series()) == 2 and len(chart.axes()) == 2


def test_opens_by_day_on_one_account(two_accounts):
    window = NetWorthReportWindow(Reports(None, None), {'begin_ts': day_start(QDate(2021, 2, 1)),
                                                        'end_ts': day_finish(QDate(2021, 2, 28)), 'account_id': WALLET})
    assert window.ui.ReportAccountEdit.name.text() == 'ETH wallet'
    assert window.model.points_count() == 28
    assert window.model.total(27) == Decimal('1000')      # dollars: 100 LINK at 20 less 1,000
    window.ui.ReportAccountEdit.on_clean_button_clicked()
    assert window.model.total(27) == Decimal('2800')      # and 1,800 dollars, that are 900 roubles, of the bank


def test_empty_ledger(prepare_db):
    window = NetWorthReportWindow(Reports(None, None))
    assert window.model.rowCount() == 0
    assert window.ui.ChartView.chart().series() == []


# ----------------------------------------------------------------------------------------------------------------------
def _slow(count):
    yield from range(count)


def test_short_calculation_shows_no_progress(prepare_db):
    reports, shown = Reports(None, None), []
    reports.show_progress.connect(shown.append)
    assert reports.calculate(_slow(5), [1] * 5) == [0, 1, 2, 3, 4]
    assert reports.calculate(_slow(0), []) == []
    assert shown == []


def test_long_calculation_shows_progress_and_stops(prepare_db, monkeypatch):
    reports, shown, percents = Reports(None, None), [], []
    monkeypatch.setattr(Reports, 'PROGRESS_AFTER', 0)
    reports.show_progress.connect(shown.append)
    reports.update_progress.connect(percents.append)
    assert reports.calculate(_slow(4), [1, 1, 1, 1]) == [0, 1, 2, 3]
    assert percents == [25.0, 50.0, 75.0, 100.0]
    reports.update_progress.connect(lambda _: reports.on_cancel())
    assert reports.calculate(_slow(4), [1, 1, 1, 1]) is None
    assert shown == [True, False, True, False]


def test_very_long_calculation_is_confirmed(prepare_db, monkeypatch):
    reports, asked = Reports(None, None), []
    monkeypatch.setattr(Reports, 'PROGRESS_AFTER', 0)
    monkeypatch.setattr(Reports, 'ASK_ABOVE', -1)
    for answer, result in ((QMessageBox.No, None), (QMessageBox.Yes, [0, 1])):
        monkeypatch.setattr(QMessageBox, 'question', lambda *args, a=answer: asked.append(args[2]) or a)
        assert reports.calculate(_slow(2), [1, 1]) == result
    assert len(asked) == 2


def test_a_stopped_calculation_leaves_the_window_as_it_was(two_accounts, monkeypatch):
    window = _window()
    before = _rows(window.model)
    monkeypatch.setattr(Reports, 'calculate', lambda *_: None)
    window.ui.StepCombo.setCurrentIndex(window.ui.StepCombo.findData(Step.Day))
    assert window.ui.StepCombo.currentData() == Step.Month
    assert _rows(window.model) == before


# 200 LINK at 20 dollars are bought and 50 sold in March, half of a rouble each dollar
def test_tooltip_tells_what_was_bought(two_accounts):
    create_trades(WALLET, [(d2t(210305), d2t(210305), LINK, Decimal('200'), Decimal('19'), Decimal('0')),
                           (d2t(210306), d2t(210306), LINK, Decimal('-50'), Decimal('21'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)
    window = _window()
    line = 'of it trades +1,500.00, prices and other 0.00'
    assert line in window.model.tooltip(2, CRYPTO).replace('+0.00', '0.00').split('\n')
    assert window.model.change(2, CRYPTO)[0] == Decimal('1500')      # the price stood still
    assert 'of it trades' not in window.model.tooltip(1, CRYPTO)           # nothing was traded in February
    assert 'of it trades' not in window.model.tooltip(2) + window.model.tooltip(2, DEBTS)
    window.ui.GroupCombo.setCurrentIndex(window.ui.GroupCombo.findData(GroupBy.Account))
    assert 'of it trades' not in window.model.tooltip(2, WALLET)           # the money was paid from the same account


# An asset changed for another of the same type is no purchase
def test_swap_within_a_type_buys_nothing(two_accounts):
    create_swaps(WALLET, [(d2t(210305), LINK, 10, ARB, 400)])         # 10 x 20 = 400 x 0.5
    Ledger().rebuild(from_timestamp=0)
    assert 'of it trades' not in _window().model.tooltip(2, CRYPTO)


# The price went from 12 to 20 dollars and 10 LINK were bought at that price: 100 roubles of trades, 400 of prices
def test_tooltip_splits_the_change(two_accounts):
    create_trades(WALLET, [(d2t(210215), d2t(210215), LINK, Decimal('10'), Decimal('20'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)
    lines = _window().model.tooltip(1, CRYPTO).split('\n')
    assert lines[2].startswith('+500.00 (')
    assert lines[3] == 'of it trades +100.00, prices and other +400.00'
