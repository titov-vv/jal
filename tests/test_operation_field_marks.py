import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from decimal import Decimal
from PySide6.QtCore import QLocale
from PySide6.QtGui import QPalette, QStandardItemModel
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget, QLineEdit

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from tests.helpers import create_stocks, symbol_id_for
from jal.db.db import JalDB
from jal.constants import JalGlobals
from jal.db.helpers import reads_as_decimal, is_positive, delocalize_decimal, localize_decimal
from jal.widgets.delegates import FloatDelegate
from jal.widgets.field_marks import mark_invalid, is_marked
from jal.widgets.theme import Theme, Meaning
from jal.widgets.reference_selector import ReferenceSelectorWidget
from jal.widgets.trade_widget import TradeWidget
from jal.widgets.swap_widget import SwapWidget
from jal.widgets.income_spending_widget import IncomeSpendingWidget

ACCOUNT = 1


@pytest.fixture
def qapp_parent(project_root):
    parent = QWidget()
    yield parent
    parent.deleteLater()


@pytest.fixture
def stocks(prepare_db_fifo, monkeypatch):
    create_stocks([('A', 'Asset A'), ('B', 'Asset B')], currency_id=2)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args[3]) or QMessageBox.Ok)
    yield warnings


def _widget(widget_class):
    parent = QWidget()          # a parentless dialog is collected in a way that aborts the process
    widget = widget_class(parent=parent)
    widget._test_parent = parent
    return widget


def _set(widget, field, value):
    widget.model.setData(widget.model.index(0, widget.model.fieldIndex(field)), value)


def _trades() -> int:
    return JalDB._read("SELECT COUNT(*) FROM trades")


# ----------------------------------------------------------------------------------------------------------------------
def test_amount_text_reading():
    assert reads_as_decimal('') and reads_as_decimal(' ') and reads_as_decimal('12') and reads_as_decimal('-0.5')
    assert not reads_as_decimal('abc') and not reads_as_decimal('nan') and not reads_as_decimal('inf')
    assert is_positive('1E+1') and not is_positive('0') and not is_positive(None) and not is_positive('x')


@pytest.fixture
def locale_of():
    saved = QLocale()

    def switch(language, country):
        QLocale.setDefault(QLocale(language, country))
        JalGlobals.init_values()
    yield switch
    QLocale.setDefault(saved)
    JalGlobals.init_values()


# A group separator counts only between groups of three digits of the integer part; spaces count as one
@pytest.mark.parametrize("language, country, readable, unreadable", [
    (QLocale.English, QLocale.UnitedStates,
     {'1,234.5': '1234.5', '-1,234,567': '-1234567', '1 234.5': '1234.5', '1.5': '1.5'},
     ['1,5', '12,34', ',5', '1,2,3.4', '1.234,5', '1,234,56', '1234,567']),
    (QLocale.Russian, QLocale.Russia,
     {'1,5': '1.5', '1 234,5': '1234.5', '1\xa0234,5': '1234.5', '1.5': '1.5'},
     ['12 34', '1 23,4', '1,2 34']),
    (QLocale.German, QLocale.Germany,
     {'1.234,5': '1234.5', '1,5': '1.5', '1 234,5': '1234.5'},
     ['1.5', '12.34,5', '.5']),
])
def test_group_separators(locale_of, language, country, readable, unreadable):
    locale_of(language, country)
    for text, value in readable.items():
        assert reads_as_decimal(text), text
        assert delocalize_decimal(text) == Decimal(value), text
    for text in unreadable:
        assert not reads_as_decimal(text), text
        assert delocalize_decimal(text) == Decimal('0'), text
    for value in (Decimal('1234567.891'), Decimal('-1000'), Decimal('0.5')):
        assert delocalize_decimal(localize_decimal(value, 3)) == value       # what the app shows reads back


# A grid cell given text that doesn't read keeps its value instead of taking a zero
def test_grid_cell_keeps_value_on_unreadable_text(locale_of, qapp_parent):
    locale_of(QLocale.English, QLocale.UnitedStates)
    model = QStandardItemModel(1, 1)
    model.setData(model.index(0, 0), '7')
    delegate = FloatDelegate(2, parent=qapp_parent)
    editor = QLineEdit(qapp_parent)
    editor.setText('1,5')
    delegate.setModelData(editor, model, model.index(0, 0))
    assert model.data(model.index(0, 0)) == '7'
    editor.setText('1,500')
    delegate.setModelData(editor, model, model.index(0, 0))
    assert Decimal(model.data(model.index(0, 0))) == Decimal('1500')


# A mark paints the field and taking it away gives the field back its inherited colors
def test_a_mark_paints_and_clears(qapp_parent):
    editor = QLineEdit(qapp_parent)
    plain = editor.palette().color(QPalette.Base)
    mark_invalid(editor)
    assert is_marked(editor)
    assert editor.palette().color(QPalette.Base) == Theme.fill(Meaning.NEGATIVE)
    mark_invalid(editor, False)
    assert not is_marked(editor)
    assert editor.palette().color(QPalette.Base) == plain

    selector = ReferenceSelectorWidget(qapp_parent, validate=False)
    mark_invalid(selector)
    assert selector.name.palette().color(QPalette.Base) == Theme.fill(Meaning.NEGATIVE)
    mark_invalid(selector, False)
    assert selector.name.palette().color(QPalette.Base) == QApplication.palette(selector.name).color(QPalette.Base)


# Each refused trade marks the field its rule is about; a zero price is a valid trade
def test_trade_rules_mark_their_fields(stocks):
    widget = _widget(TradeWidget)
    widget.createNew(account_id=ACCOUNT)
    before = _trades()

    widget.saveChanges()
    assert is_marked(widget.ui.symbol_widget) and not is_marked(widget.ui.account_widget)
    assert len(stocks) == 1

    _set(widget, "symbol_id", symbol_id_for(4, 2))
    assert not is_marked(widget.ui.symbol_widget)      # an edit takes the marks away
    widget.saveChanges()
    assert is_marked(widget.ui.qty_edit)
    assert _trades() == before

    _set(widget, "qty", '5')
    widget.saveChanges()
    assert not is_marked(widget.ui.qty_edit)
    assert _trades() == before + 1


# Text that isn't a number stays in its field and out of the model, and the save is refused on it
def test_unreadable_amount_is_refused(stocks):
    widget = _widget(TradeWidget)
    widget.createNew(account_id=ACCOUNT)
    _set(widget, "symbol_id", symbol_id_for(4, 2))
    _set(widget, "qty", '5')
    widget.ui.price_edit.setText('1o.5')
    widget.mapper.submit()
    assert widget.ui.price_edit.text() == '1o.5'
    assert widget.model.record(0).value("price") == '0'

    before = _trades()
    widget.saveChanges()
    assert is_marked(widget.ui.price_edit)
    assert _trades() == before

    widget.revertChanges()
    assert not is_marked(widget.ui.price_edit)


# A fee amount that isn't a number marks the fee field and nothing is saved
def test_unreadable_fee_amount_is_refused(stocks):
    widget = _widget(TradeWidget)
    widget.createNew(account_id=ACCOUNT)
    _set(widget, "symbol_id", symbol_id_for(4, 2))
    _set(widget, "qty", '5')
    widget.fee_widget.attach()
    widget.fee_widget.amount.setText('two')
    widget.fee_widget._mapper.submit()

    before = _trades()
    widget.saveChanges()
    assert is_marked(widget.fee_widget.amount)
    assert _trades() == before


# Only the symbol that is missing is marked, and both are marked when they name one asset
def test_swap_marks_the_wrong_symbol(stocks):
    widget = _widget(SwapWidget)
    widget.createNew(account_id=ACCOUNT)
    _set(widget, "out_symbol_id", symbol_id_for(4, 2))
    widget.saveChanges()
    assert is_marked(widget.ui.in_symbol_widget) and not is_marked(widget.ui.out_symbol_widget)

    _set(widget, "in_symbol_id", symbol_id_for(4, 2))
    widget.saveChanges()
    assert is_marked(widget.ui.in_symbol_widget) and is_marked(widget.ui.out_symbol_widget)

    _set(widget, "in_symbol_id", symbol_id_for(5, 2))
    widget.saveChanges()
    assert is_marked(widget.ui.out_qty) and is_marked(widget.ui.in_qty)


# A line without a category puts the cursor into its category cell
def test_missing_category_points_at_its_cell(stocks):
    widget = _widget(IncomeSpendingWidget)
    widget.createNew(account_id=ACCOUNT)
    _set(widget, "peer_id", 1)
    widget.add_child()   # the second line, a new operation has one already
    model = widget.details_model
    model.setData(model.index(0, model.fieldIndex("category_id")), 1)
    widget.saveChanges()
    current = widget.ui.details_table.currentIndex()
    assert (current.row(), current.column()) == (1, model.fieldIndex("category_id"))
    assert len(stocks) == 1
