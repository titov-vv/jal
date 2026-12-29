import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from decimal import Decimal

import pytest
from PySide6.QtCore import Qt, QPointF
from PySide6.QtWidgets import QWidget, QApplication

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_ledger
from tests.helpers import d2t, create_actions
from jal.constants import PredefinedCategory
from jal.db.asset import JalAsset
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.db.settings import JalSettings
from jal.reports import category_history
from jal.reports.category_history import CategoryHistory
from jal.reports.income_spending import IncomeSpendingReportWindow
from jal.reports.reports import Reports
from jal.widgets.theme import Theme

INCOME, SPENDING, FEES = PredefinedCategory.Income, PredefinedCategory.Spending, PredefinedCategory.Fees


def _category(name, parent=SPENDING) -> int:
    return JalDB._exec("INSERT INTO categories (pid, name) VALUES (:pid, :name)", [(":pid", parent), (":name", name)],
                       commit=True).lastInsertId()


def _book(lines) -> None:     # [(day, category, amount)]
    create_actions([(d2t(day), 1, 1, [(category, amount)]) for day, category, amount in lines])
    Ledger().rebuild(from_timestamp=0)


@pytest.fixture
def report(prepare_db_ledger, monkeypatch):
    monkeypatch.setattr(category_history, 'now_ts', lambda: d2t(210415))    # April isn't over
    parent = QWidget()

    def open_report(begin=210101, end=210430, period=0):
        window = IncomeSpendingReportWindow(Reports(None, None), {'period': period, 'begin_ts': d2t(begin),
                                                                  'end_ts': d2t(end), 'currency_id': 1})
        window.setParent(parent)
        window.resize(1200, 700)
        window.show()
        parent.show()
        QApplication.processEvents()
        return window
    yield open_report
    parent.deleteLater()


def _select(window, category_id):
    window.ui.ReportTreeView.setCurrentIndex(window.income_spending_model.category_index(category_id))


def _values(window, key) -> list:
    return [float(x) for x in window.history.values(key)]


# ----------------------------------------------------------------------------------------------------------------------
def test_spending_is_split_and_averaged(report):
    food, home = _category('Food'), _category('Home')
    milk = _category('Milk', food)
    _book([(210105, food, -30.0), (210106, milk, -10.0), (210107, home, -100.0), (210110, INCOME, 500.0),
           (210205, food, -50.0), (210305, home, -200.0), (210306, food, 5.0), (210405, food, -7.0)])
    window = report()
    history = window.history
    assert history.category() == SPENDING and history.keys() == [home, food]     # the largest is at the bottom
    assert _values(window, home) == [100, 0, 200, 0] and _values(window, food) == [40, 50, -5, 7]
    assert history.average() == Decimal('385') / 3                               # without April
    assert 'Spending' in history.title() and '128' in history.title()
    assert history.colors() == {home: Theme.series(0), food: Theme.series(1)}
    assert [x[1] for x in history.labels(24)] == ['Jan 21', 'Feb 21', 'Mar 21', 'Apr 21']
    index = window.income_spending_model.category_index(food)
    assert not index.data(Qt.DecorationRole).isNull()
    assert window.income_spending_model.category_index(milk).data(Qt.DecorationRole) is None

    _select(window, food)      # what is booked on the category itself is a part, too
    assert history.keys() == [food, milk]
    assert _values(window, food) == [30, 50, -5, 7] and _values(window, milk) == [10, 0, 0, 0]
    _select(window, home)      # alone, in the colour it had in the stack
    assert history.keys() == [home] and history.color(home) == Theme.series(0)
    _select(window, milk)
    assert history.color(milk) == Theme.series(1) and float(history.average()) == pytest.approx(10 / 3)


# The amounts drawn are those of the table
def test_the_total_goes_both_ways(report):
    food = _category('Food')
    _book([(210105, food, -30.0), (210110, INCOME, 500.0), (210205, food, -50.0)])
    window = report()
    _select(window, CategoryHistory.TOTAL)
    assert _values(window, INCOME) == [500, 0, 0, 0] and _values(window, SPENDING) == [-30, -50, 0, 0]
    assert [float(x) for x in window.history.totals()] == [470, -50, 0, 0]
    assert len(window.ui.ChartView.chart().series()) == 3       # bars, the total and the average


# Amounts converted at a rate don't add up to the last digit, which isn't money booked on the parent
def test_rounding_is_not_a_part(report, monkeypatch):
    food, home = _category('Food'), _category('Home')
    _book([(210105, food, -30.0), (210106, home, -100.0), (210205, home, -10.0)])
    monkeypatch.setattr(JalAsset, 'quote', lambda *args, **kwargs: (1, Decimal(1) / Decimal(3)))
    window = report()
    window.ui.CurrencyCombo.setIndex(2)
    root = window.income_spending_model.category_index(SPENDING).internalPointer()
    root._amounts[0][1] += Decimal('1E-26')
    window.history.setReport(*window.income_spending_model.report())
    assert window.history.keys() == [home, food] and SPENDING not in window.history.colors()


def test_small_categories_are_grey(report):
    ids = [_category(f'C{i}') for i in range(11)]
    _book([(210105, x, -100.0 + i) for i, x in enumerate(ids)])
    window = report()
    history = window.history
    assert history.keys() == ids[:Theme.SERIES_COUNT] + [CategoryHistory.Other]
    assert _values(window, CategoryHistory.Other)[0] == 92 + 91 + 90
    marks = history.colors()
    assert set(marks) == set(ids) and len({marks[x].name() for x in ids[8:]}) == 1
    assert 'Other categories: 273' in history.tooltip(0, CategoryHistory.Other)
    _select(window, ids[10])
    assert history.color(ids[10]) == Theme.series(0)


# The year before is outside the period of the report
def test_year_against_year(report):
    food = _category('Food')
    milk = _category('Milk', food)
    _book([(200110, food, -80.0), (200310, milk, -20.0), (200410, food, -1000.0), (201210, food, -40.0),
           (210110, food, -90.0), (210210, milk, -60.0), (210410, food, -5.0)])
    window = report(210201)
    _select(window, food)
    window.ui.ChartCombo.setCurrentIndex(CategoryHistory.Years)
    assert _values(window, CategoryHistory.Previous) == [80, 0, 20, 1000] + [0] * 7 + [40]
    assert _values(window, CategoryHistory.Current) == [90, 60, 0, 5] + [0] * 8
    assert 'Jan–Mar: 150 against 100 (+50.0 %)' in window.history.title()     # April isn't over
    assert window.history.colors() == {} and window.history.average() is None
    assert window.history.tooltip(0, None).splitlines() == ['Jan', '2021: 90.00', '2020: 80.00']
    assert JalSettings().getInt("SpendingChart") == CategoryHistory.Years


def test_a_long_history_has_fewer_labels(report):
    food = _category('Food')
    _book([(20115, food, -80.0), (210110, food, -90.0)])
    window = report(20101)
    assert window.history.points_count() == 232
    assert window.history.labels(232)[0] == (0, 'Jan 02')
    assert window.history.labels(80)[1] == (3, 'Apr 02')
    assert window.history.labels(24)[-1] == (228, '2021') and len(window.history.labels(24)) == 20
    assert len(window.history.labels(10)) == 10
    assert len(window.ui.ChartView.chart().series()) == 2


def test_weeks(report):
    food = _category('Food')
    _book([(210105, food, -80.0), (210113, food, -90.0)])
    window = report(210104, 210418, 1)
    assert window.ui.ChartCombo.itemText(0) == "By week"
    assert _values(window, food)[:3] == [80, 90, 0] and window.history.points_count() == 15
    assert float(window.history.average()) == pytest.approx(170 / 14)
    window.ui.ChartCombo.setCurrentIndex(CategoryHistory.Years)
    assert window.history.points_count() == 53


# A category stays chosen when the report is read again, and Spending is shown when it has gone
def test_the_choice_of_a_category(report):
    food, home = _category('Food'), _category('Home')
    _book([(210105, food, -30.0), (210205, home, -50.0)])
    window = report()
    _select(window, food)
    window.income_spending_model.prepareData()
    assert window.history.category() == food
    assert window.ui.ReportTreeView.currentIndex() == window.income_spending_model.category_index(food)
    window.ui.ReportRange.setRange(d2t(210201), d2t(210430))
    assert window.history.category() == SPENDING
    window.ui.ReportRange.setRange(d2t(210101), d2t(210430))


def test_nothing_to_draw(report):
    window = report()
    assert window.history.category() is None and window.history.points_count() == 0 and window.history.title() == ''
    window.ui.ChartCombo.setCurrentIndex(CategoryHistory.Nothing)
    assert not window.ui.ChartView.isVisible() and not window.ui.ChartTitleLbl.isVisible()
    assert window.ui.ChartView.chart().series() == []


def test_a_tooltip_names_what_is_under_the_cursor(report):
    food, home = _category('Food'), _category('Home')
    _book([(210105, food, -30.0), (210106, home, -100.0), (210205, home, -10.0)])
    window = report()
    view = window.ui.ChartView

    def at(x, y):
        place = view.chart().mapToPosition(QPointF(x, y), view.chart().series()[0])
        return view.item_at(view.mapFromScene(view.chart().mapToScene(place)))
    assert at(0, 50) == (0, home) and at(0, 115) == (0, food) and at(1, 100) == (1, None)
    assert window.history.tooltip(0, food).splitlines() == ['Jan 21', 'Food: 30.00', 'Spending: 130.00']
