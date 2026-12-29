# A long number or text in a field is shown from its first character, and the text of the field is never changed by that
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from decimal import Decimal

import pytest
from PySide6.QtCore import Qt, QEvent, QPoint
from PySide6.QtGui import QHelpEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QToolTip, QVBoxLayout, QWidget

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from tests.helpers import create_stocks, d2t, symbol_id_for
from jal.db.db import JalDB
from jal.db.operations import LedgerTransaction
from jal.widgets.custom.amount_edit import AmountEdit
from jal.widgets.custom.elided_edit import ElidedEdit
from jal.widgets.swap_widget import SwapWidget
from jal.widgets.trade_widget import TradeWidget

LONG = '18.123084321029542398564293865423657'


@pytest.fixture
def form(prepare_db):
    window = QWidget()
    layout = QVBoxLayout(window)
    other, amount = QLineEdit(window), AmountEdit(window)
    layout.addWidget(other)
    layout.addWidget(amount)
    window.resize(140, 90)
    window.show()
    window.activateWindow()
    other.setFocus()
    QApplication.processEvents()
    yield other, amount
    window.close()
    window.deleteLater()


def _picture(widget):
    return widget.grab().toImage()


def test_a_long_number_is_shown_from_its_first_digit(form):
    _, amount = form
    amount.setText(LONG)
    assert amount.is_cut() and amount.cursorPosition() == 0
    assert amount.text() == LONG
    cut = _picture(amount)
    amount.setText(LONG[:-6] + '000000')      # the end isn't seen
    assert _picture(amount) == cut
    amount.setText('9' + LONG[1:])            # the beginning is
    assert _picture(amount) != cut


def test_a_short_number_is_drawn_as_qt_draws_it(form):
    _, amount = form
    amount.setText('18.12')
    assert not amount.is_cut()
    plain = QLineEdit(amount.parentWidget())
    plain.setAlignment(amount.alignment())
    plain.setText('18.12')
    plain.setCursorPosition(0)
    plain.setGeometry(amount.geometry())
    plain.show()
    assert _picture(plain) == _picture(amount)


def test_editing_shows_the_cursor_and_leaving_returns_to_the_start(form):
    other, amount = form
    amount.setText(LONG)
    amount.setFocus(Qt.TabFocusReason)
    assert amount.selectedText() == LONG and amount.cursorPosition() == 0
    QTest.keyClick(amount, Qt.Key_End)
    QTest.keyClicks(amount, '9')
    assert amount.text() == LONG + '9' and amount.cursorPosition() == len(LONG) + 1
    other.setFocus()
    assert amount.cursorPosition() == 0 and amount.text() == LONG + '9'


def test_the_tooltip_gives_the_whole_number(form, monkeypatch):
    _, amount = form
    shown = []
    monkeypatch.setattr(QToolTip, "showText", lambda pos, text, *args: shown.append(text))
    amount.setToolTip('What is paid')
    amount.setText(LONG)
    QApplication.sendEvent(amount, QHelpEvent(QEvent.ToolTip, QPoint(5, 5), QPoint(5, 5)))
    assert shown == [LONG + '\nWhat is paid']


def test_number(form):
    _, amount = form
    for text, number in (('', Decimal('0')), (LONG, Decimal(LONG)), ('-1.5', Decimal('-1.5')), ('1.2.3', None), ('x', None)):
        amount.setText(text)
        assert amount.number() == number


# Showing a trade, entering and leaving its long fields must not change what is stored
def test_a_stored_trade_keeps_every_digit(prepare_db_fifo):
    create_stocks([('A', 'A share')], currency_id=2)
    oid = LedgerTransaction.create_new(LedgerTransaction.Trade, {
        'timestamp': d2t(260801), 'settlement': d2t(260803), 'account_id': 1, 'symbol_id': symbol_id_for(4, 2),
        'qty': Decimal('1234.123456789012345678'), 'price': Decimal('0.123456789012345678901234567'), 'note': ''}).oid()
    stored = JalDB._read("SELECT qty, price FROM trades WHERE oid=:oid", [(":oid", oid)])
    parent = QWidget()
    widget = TradeWidget(parent)
    widget.set_id(oid)
    parent.show()
    for editor in (widget.ui.qty_edit, widget.ui.price_edit):
        assert editor.cursorPosition() == 0
        editor.setFocus(Qt.TabFocusReason)
        QTest.keyClick(editor, Qt.Key_End)
        editor.clearFocus()
    assert not widget.modified
    widget.ui.note.setText('x')
    widget.mapper.submit()
    widget.saveChanges()
    assert JalDB._read("SELECT qty, price FROM trades WHERE oid=:oid", [(":oid", oid)]) == stored
    parent.close()
    parent.deleteLater()


# The delegate Qt gives a mapped text field sets the text past ElidedEdit.setText()
def test_stored_texts_are_shown_from_their_first_character(prepare_db_fifo):
    create_stocks([('A', 'A share')], currency_id=2)
    tx_hash = '0x' + '1234567890abcdef' * 4
    LedgerTransaction.create_new(LedgerTransaction.Swap, {
        'timestamp': d2t(260801), 'tx_hash': tx_hash, 'account_id': 1, 'out_symbol_id': symbol_id_for(4, 2),
        'out_qty': Decimal('1'), 'in_symbol_id': symbol_id_for(4, 2), 'in_qty': Decimal('1'), 'note': 'a note ' * 60})
    parent = QWidget()
    widget = SwapWidget(parent)
    widget.set_id(JalDB._read("SELECT MAX(oid) FROM swaps"))
    assert widget.ui.tx_hash.text() == tx_hash
    for editor in (widget.ui.tx_hash, widget.ui.note, widget.ui.out_symbol_widget.name):
        assert isinstance(editor, ElidedEdit) and editor.text() and editor.cursorPosition() == 0
    parent.deleteLater()
