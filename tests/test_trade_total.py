import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from decimal import Decimal

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from tests.helpers import create_stocks, d2t, symbol_id_for
from jal.constants import AccountData, BookAccount
from jal.db.account import JalAccount
from jal.db.db import JalDB
from jal.db.helpers import delocalize_decimal, derived_price
from jal.db.ledger import Ledger
from jal.db.operations import LedgerTransaction
from jal.widgets.field_marks import is_marked
from jal.widgets.trade_widget import TradeWidget


@pytest.fixture
def widget(prepare_db_fifo, monkeypatch):
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: QMessageBox.Ok)
    create_stocks([('A', 'A SHARE')], currency_id=2)
    parent = QWidget()
    trade = TradeWidget(parent=parent)
    trade.createNew(account_id=1)
    trade.model.setData(trade.model.index(0, trade.model.fieldIndex("symbol_id")), symbol_id_for(4, 2))
    parent.show()
    yield trade
    parent.close()
    parent.deleteLater()


# Types the text into the field as the user does and leaves it with Enter
def _type(editor, text, enter=True):
    editor.selectAll()
    QTest.keyClick(editor, Qt.Key_Delete)
    QTest.keyClicks(editor, text)
    if enter:
        QTest.keyClick(editor, Qt.Key_Return)
    QApplication.processEvents()   # Enter hands the text over to the model from the event queue


def _shown(editor):
    return delocalize_decimal(editor.text()) if editor.text() else None


def _price(widget) -> Decimal:
    return Decimal(widget.model.record(0).value("price"))


def _stored(oid) -> list:
    return JalDB._read("SELECT qty, price FROM trades WHERE oid=:oid", [(":oid", oid)])


def _last_oid() -> int:
    return JalDB._read("SELECT MAX(oid) FROM trades")


def _store(qty, price, fee=None) -> int:
    data = {'timestamp': d2t(260801), 'settlement': d2t(260803), 'account_id': 1, 'symbol_id': symbol_id_for(4, 2),
            'qty': Decimal(qty), 'price': Decimal(price), 'note': ''}
    if fee is not None:
        data['fees'] = [{'account_id': 1, 'amount': Decimal(fee)}]
    return LedgerTransaction.create_new(LedgerTransaction.Trade, data).oid()


# ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize('qty, price, total', [('10', '294.25', '2942.5'), ('-10', '294.25', '2942.5'), ('3', '0', '0')])
def test_price_gives_the_total(widget, qty, price, total):
    _type(widget.ui.qty_edit, qty)
    _type(widget.ui.price_edit, price)
    assert _shown(widget.ui.total_edit) == Decimal(total)
    assert _price(widget) == Decimal(price)


@pytest.mark.parametrize('order', ['quantity first', 'total first'])
@pytest.mark.parametrize('qty, price', [('3', '333.3333333333333333333333333'), ('-3', '333.3333333333333333333333333'),
                                        ('8', '125')])
def test_total_gives_the_price(widget, qty, price, order):
    fields = [(widget.ui.qty_edit, qty), (widget.ui.total_edit, '1000')]
    for editor, text in fields if order == 'quantity first' else reversed(fields):
        _type(editor, text)
    assert _price(widget) == Decimal(price)
    assert _shown(widget.ui.price_edit) == Decimal(price)
    assert _shown(widget.ui.total_edit) == Decimal('1000')


# The last typed of the price and the total stays when the quantity changes
def test_quantity_keeps_what_was_typed_last(widget):
    _type(widget.ui.qty_edit, '4')
    _type(widget.ui.total_edit, '1000')
    _type(widget.ui.qty_edit, '5')
    assert (_price(widget), _shown(widget.ui.total_edit)) == (Decimal('200'), Decimal('1000'))
    _type(widget.ui.price_edit, '300')
    _type(widget.ui.qty_edit, '2')
    assert (_price(widget), _shown(widget.ui.total_edit)) == (Decimal('300'), Decimal('600'))


# The money that leaves the account is the typed total to the last cent, and the lot closes without a crumb
@pytest.mark.parametrize('qty, total', [('3', '1000'), ('7', '0.01'), ('0.00012345', '99.99'), ('1234567', '9876543.21')])
def test_the_ledger_takes_the_typed_total(widget, qty, total):
    _type(widget.ui.qty_edit, qty)
    _type(widget.ui.total_edit, total)
    widget.saveChanges()
    assert not widget.modified
    Ledger().rebuild(from_timestamp=0)
    money = JalDB._read_to_list("SELECT amount FROM ledger WHERE oid=:oid AND book_account IN (:money, :credit)",
                                [(":oid", _last_oid()), (":money", BookAccount.Money),
                                 (":credit", BookAccount.Liabilities)])
    assert sum([Decimal(x) for x in money]) == -Decimal(total)


@pytest.mark.parametrize('qty, with_fee', [('10', '1001.5'), ('-10', '998.5')])
def test_fee_is_added_to_a_purchase_and_taken_from_a_sale(widget, qty, with_fee):
    _type(widget.ui.qty_edit, qty)
    _type(widget.ui.total_edit, '1000')
    assert _shown(widget.ui.total_with_fee) == Decimal('1000')
    widget.fee_widget.add_button.click()
    _type(widget.fee_widget.amount, '1.5', enter=False)     # it follows the typing
    assert _shown(widget.ui.total_with_fee) == Decimal(with_fee)
    assert _shown(widget.ui.total_edit) == Decimal('1000')
    assert _price(widget) == Decimal('100')
    widget.fee_widget.del_button.click()
    assert _shown(widget.ui.total_with_fee) == Decimal('1000')


# Looking at a trade, or editing anything else in it, leaves its price as it is stored
def test_a_stored_price_is_not_touched(widget):
    price = '33.33333333333333333333333333'
    oid = _store('3', price, fee='2')
    widget.revertChanges()
    widget.set_id(oid)
    assert not widget.modified
    assert _shown(widget.ui.total_edit) == Decimal('100')
    assert _shown(widget.ui.total_with_fee) == Decimal('102')
    widget.ui.total_edit.setFocus()
    QTest.keyClick(widget.ui.total_edit, Qt.Key_Return)     # nothing was typed
    assert not widget.modified
    _type(widget.ui.note, 'a remark')
    widget.saveChanges()
    assert _stored(oid) == ['3', price]


# A saved trade starts anew: its price stays when the quantity is changed
def test_price_leads_again_after_a_save(widget):
    _type(widget.ui.qty_edit, '4')
    _type(widget.ui.total_edit, '1000')
    widget.saveChanges()
    widget.set_id(_last_oid())
    _type(widget.ui.qty_edit, '5')
    assert (_price(widget), _shown(widget.ui.total_edit)) == (Decimal('250'), Decimal('1250'))


def test_revert_brings_the_total_back(widget):
    oid = _store('10', '5')
    widget.revertChanges()
    widget.set_id(oid)
    _type(widget.ui.total_edit, '70')
    assert _price(widget) == Decimal('7')
    widget.revertChanges()
    assert (_price(widget), _shown(widget.ui.total_edit)) == (Decimal('5'), Decimal('50'))
    assert not widget.modified


def test_copy_shows_its_total(widget):
    oid = _store('10', '5')
    widget.revertChanges()
    widget.set_id(oid)
    widget.copyNew()
    assert _shown(widget.ui.total_edit) == Decimal('50')


# A text that isn't a number stays in the field and the trade isn't saved with the old price
def test_unreadable_total_is_refused(widget):
    _type(widget.ui.qty_edit, '10')
    _type(widget.ui.price_edit, '5')
    before = JalDB._read("SELECT COUNT(*) FROM trades")
    _type(widget.ui.total_edit, '1o')
    assert widget.ui.total_edit.text() == '1o'
    assert _price(widget) == Decimal('5')
    widget.saveChanges()
    assert is_marked(widget.ui.total_edit)
    assert JalDB._read("SELECT COUNT(*) FROM trades") == before
    _type(widget.ui.total_edit, '60')
    assert not is_marked(widget.ui.total_edit)
    widget.saveChanges()
    assert [Decimal(x) for x in _stored(_last_oid())] == [10, 6]


@pytest.mark.parametrize('typed', ['', '70'])
def test_emptied_total_brings_the_price_back(widget, typed):
    _type(widget.ui.qty_edit, '10')
    _type(widget.ui.price_edit, '5')
    _type(widget.ui.total_edit, typed, enter=False)
    _type(widget.ui.total_edit, '')
    assert (_price(widget), _shown(widget.ui.total_edit)) == (Decimal('5'), Decimal('50'))


# Totals have as many decimals as the account keeps
def test_total_follows_the_precision_of_the_account(widget):
    JalAccount(1).set_data(AccountData.Precision, 8)
    JalDB.invalidate_cache()
    _type(widget.ui.qty_edit, '0.5')
    _type(widget.ui.price_edit, '0.00001234')
    assert _shown(widget.ui.total_edit) == Decimal('0.00000617')


def test_derived_price_gives_the_total_back():
    for amount, qty in [('1000', '3'), ('0.01', '7'), ('9876543.21', '-1234567')]:
        back = derived_price(Decimal(amount), Decimal(qty)) * abs(Decimal(qty))
        assert abs(back - Decimal(amount)) < Decimal('1E-18')


# ----------------------------------------------------------------------------------------------------------------------
def _stored_qty(widget) -> Decimal:
    return Decimal(widget.model.record(0).value("qty"))


def _is_sale(widget) -> bool:
    assert widget.ui.buy_button.isChecked() != widget.ui.sell_button.isChecked()
    return widget.ui.sell_button.isChecked()


def test_new_trade_is_a_purchase(widget):
    assert not _is_sale(widget)
    _type(widget.ui.qty_edit, '10')
    assert _stored_qty(widget) == 10


@pytest.mark.parametrize('switch_first', [True, False])
def test_switch_gives_the_sign(widget, switch_first):
    if switch_first:
        widget.ui.sell_button.click()
    _type(widget.ui.qty_edit, '10')
    if not switch_first:
        widget.ui.sell_button.click()
    assert _stored_qty(widget) == -10
    assert _shown(widget.ui.qty_edit) == 10
    widget.ui.buy_button.click()
    assert _stored_qty(widget) == 10


# A quantity that is still being typed isn't lost by the switch
def test_switch_takes_an_unfinished_quantity(widget):
    _type(widget.ui.qty_edit, '12', enter=False)
    widget.ui.sell_button.click()
    assert _stored_qty(widget) == -12
    assert _shown(widget.ui.qty_edit) == 12


# A minus always means a sale, it doesn't turn a sale into a purchase
@pytest.mark.parametrize('sale_chosen', [True, False])
def test_typed_minus_means_a_sale(widget, sale_chosen):
    if sale_chosen:
        widget.ui.sell_button.click()
    _type(widget.ui.qty_edit, '-10')
    _type(widget.ui.price_edit, '5')
    assert _is_sale(widget)
    assert _shown(widget.ui.qty_edit) == 10
    widget.saveChanges()
    assert [Decimal(x) for x in _stored(_last_oid())] == [-10, 5]


def test_minus_put_before_a_stored_quantity(widget):
    oid = _store('10', '5')
    widget.revertChanges()
    widget.set_id(oid)
    widget.ui.qty_edit.home(False)
    QTest.keyClicks(widget.ui.qty_edit, '-')
    assert _is_sale(widget) and widget.modified
    QTest.keyClick(widget.ui.qty_edit, Qt.Key_Return)
    QApplication.processEvents()
    widget.saveChanges()
    assert [Decimal(x) for x in _stored(oid)] == [-10, 5]


def test_switch_follows_the_trade_on_view(widget):
    purchase, sale = _store('10', '5'), _store('-7.123456789', '5')
    widget.revertChanges()
    for oid, is_sale, qty in ((sale, True, '7.123456789'), (purchase, False, '10'), (sale, True, '7.123456789')):
        widget.set_id(oid)
        assert (_is_sale(widget), _shown(widget.ui.qty_edit)) == (is_sale, Decimal(qty))
    widget.ui.buy_button.click()
    assert widget.modified
    widget.revertChanges()
    assert _is_sale(widget) and not widget.modified
    widget.copyNew()
    assert _is_sale(widget)
    widget.createNew(account_id=1)
    assert not _is_sale(widget)


# Leaving the quantity untouched keeps a stored sale as it is, to the last digit
def test_a_stored_sale_is_not_touched(widget):
    oid = _store('-7.123456789', '5')
    widget.revertChanges()
    widget.set_id(oid)
    widget.ui.qty_edit.setFocus()
    QTest.keyClick(widget.ui.qty_edit, Qt.Key_Return)
    QApplication.processEvents()
    assert not widget.modified
    _type(widget.ui.note, 'a remark')
    widget.saveChanges()
    assert _stored(oid) == ['-7.123456789', '5']


def test_fee_follows_the_switch(widget):
    _type(widget.ui.qty_edit, '10')
    _type(widget.ui.total_edit, '1000')
    widget.fee_widget.add_button.click()
    _type(widget.fee_widget.amount, '1.5', enter=False)
    widget.ui.sell_button.click()
    assert _shown(widget.ui.total_with_fee) == Decimal('998.5')
    assert (_price(widget), _shown(widget.ui.total_edit)) == (Decimal('100'), Decimal('1000'))
    widget.ui.buy_button.click()
    assert _shown(widget.ui.total_with_fee) == Decimal('1001.5')
