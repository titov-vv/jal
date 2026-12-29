import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from decimal import Decimal

from PySide6.QtCore import Qt, QDate, QPoint

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_quotes, create_trades
from tests.test_account_holdings import wallet, WALLET, LINK, USD, EUR as RUB   # asset 1 is the rouble
from tests.test_net_worth_report import two_accounts, _rows
from jal.db.clock import day_finish, day_start
from jal.db.ledger import Ledger
from jal.db.net_worth import Reason
from jal.reports.net_worth import Step
from jal.reports.reports import Reports
from jal.reports.what_changed import WhatChangedModel, WhatChangedReportWindow

SAVED, WHOLE = WhatChangedModel.Saved, WhatChangedModel.WHOLE


def _window(begin=QDate(2021, 2, 1), end=QDate(2021, 3, 31), step=Step.Month) -> WhatChangedReportWindow:
    window = WhatChangedReportWindow(Reports(None, None))
    window.ui.CurrencyCombo.setIndex(RUB)
    window.ui.StepCombo.setCurrentIndex(window.ui.StepCombo.findData(step))
    window.ui.ReportRange.setRange(day_start(begin), day_finish(end))
    return window


# See two_accounts: in February LINK rose from 12 to 20 dollars of half a rouble, and the bank took a fee of 100
def test_table(two_accounts):
    model = _window().model
    assert [model.headerData(x, Qt.Horizontal) for x in (0, 1, 5, 9)] == ['Date', 'Income', 'Prices', 'Change, RUB']
    assert [[x[5], x[7], x[9]] for x in _rows(model)] == [
        [Decimal('400'), Decimal('-100'), Decimal('300')],       # whole period
        [Decimal('0'), Decimal('0'), Decimal('0')],              # March
        [Decimal('400'), Decimal('-100'), Decimal('300')]]
    assert _rows(model)[0][0] == 'Whole period'


def test_rare_reasons_have_no_column(two_accounts):
    model = _window().model
    assert model.columnCount() == 10
    names = [model.headerData(x, Qt.Horizontal) for x in range(10)]
    assert 'Other' not in names and 'Opening balances' not in names


def test_summary(two_accounts):
    window = _window()
    headline = window.ui.HeadlineLbl.text()
    assert '300 RUB more (+27.3 %): 1,100 → 1,400' in headline
    assert window.ui.SummaryLbl.text() == 'Prices of what you hold added 400, fees and taxes took 100'
    create_quotes(LINK, USD, [(d2t(210301), Decimal('2'))])
    window.refresh()
    window.updateReport()
    assert '600 RUB less (-54.5 %): 1,100 → 500' in window.ui.HeadlineLbl.text()
    assert window.ui.SummaryLbl.text().startswith('Prices of what you hold took 500')


def test_saved_joins_income_and_spending(two_accounts):
    model = _window(begin=QDate(2021, 1, 10), end=QDate(2021, 1, 31)).model
    assert model.shown_groups() == [SAVED]
    assert model.value(WHOLE, SAVED) == Decimal('1000')
    assert model.tooltip(WHOLE, SAVED).split('\n')[1:] == ['+1,000.00 RUB', 'Income less spending', '', 'Income: +1,000.00']


def test_tooltip_of_a_sale_gives_the_sum(two_accounts):
    create_trades(WALLET, [(d2t(210315), d2t(210315), LINK, Decimal('-100'), Decimal('20'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)
    model = _window(begin=QDate(2021, 3, 1)).model
    assert (model.value(0, Reason.Gains), model.value(0, Reason.Prices)) == (Decimal('500'), Decimal('-500'))
    assert 'together they are 0.00' in model.tooltip(0, Reason.Gains).replace('+0.00', '0.00')
    assert model.tooltip(0, Reason.Prices).endswith('LINK: -500.00')


def test_charts(two_accounts):
    window = _window()
    window.resize(1100, 700)
    window.show()
    reasons, steps = window.ui.ReasonsView, window.ui.StepsView
    assert window.ui.ChartStack.currentWidget() is reasons
    area = reasons.chart().plotArea()

    def at(part):       # 0 is the top of the plot, 1 is its bottom
        place = QPoint(int(area.center().x()), int(area.top() + area.height() * part))
        return reasons.item_at(reasons.mapFromScene(reasons.chart().mapToScene(place)))
    assert at(0.25) == (WHOLE, Reason.Prices)          # the largest is at the top
    assert at(0.75) == (WHOLE, Reason.Costs)
    assert reasons._names.categories() == ['Fees and taxes -100', 'Prices +400']
    window.ui.StepsButton.click()
    assert window.ui.ChartStack.currentWidget() is steps

    def step_at(point, value):
        place = steps.chart().mapToPosition(QPoint(point, value), steps._total_line)
        return steps.item_at(steps.mapFromScene(steps.chart().mapToScene(place)))
    window.ui.ChartStack.layout().activate()
    assert step_at(0, 350) == (0, Reason.Prices)
    assert step_at(0, -50) == (0, Reason.Costs)
    window.ui.WholeButton.click()
    assert window.ui.ChartStack.currentWidget() is reasons


def test_nothing_to_show(prepare_db):
    window = WhatChangedReportWindow(Reports(None, None))
    assert window.model.rowCount() == 0
    assert window.ui.HeadlineLbl.text() == 'There is nothing in this period'
    assert window.ui.ReasonsView.item_at(QPoint(50, 50)) == (None, None)


def test_a_stopped_calculation_leaves_the_window_as_it_was(two_accounts, monkeypatch):
    window = _window()
    before, headline = _rows(window.model), window.ui.HeadlineLbl.text()
    monkeypatch.setattr(Reports, 'calculate', lambda *_: None)
    window.ui.StepCombo.setCurrentIndex(window.ui.StepCombo.findData(Step.Day))
    assert window.ui.StepCombo.currentData() == Step.Month
    assert (_rows(window.model), window.ui.HeadlineLbl.text()) == (before, headline)


# Both windows can be open at once and count to the same change
def test_agrees_with_net_worth(two_accounts):
    from tests.test_net_worth_report import _window as net_worth_window
    changes = _window(begin=QDate(2021, 1, 1)).model
    worth = net_worth_window().model
    assert [changes.total(x) for x in range(3)] == [worth.change(x)[0] for x in range(3)]
