import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_ledger
from tests.helpers import d2t
from jal.constants import PredefinedCategory
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QStyleOptionViewItem, QWidget
from jal.db.category import JalCategory
from jal.db.db import JalDB
from jal.db.peer import JalPeer
from jal.db.operations import LedgerTransaction
from jal.widgets.income_spending_widget import IncomeSpendingWidget
from jal.widgets.reference_selector import ReferenceSelectorWidget
from jal.widgets.theme import Theme, Meaning

NUMBER = "503340855:FS 0421/000317"


def _widget() -> IncomeSpendingWidget:
    parent = QWidget()
    widget = IncomeSpendingWidget(parent=parent)
    widget._test_parent = parent   # keeps the parent alive as long as the widget
    return widget


def _add_line(widget, amount):
    widget.add_child()
    _fill_line(widget, widget.details_model.rowCount() - 1, amount)


def _fill_line(widget, row, amount):
    model = widget.details_model
    model.setData(model.index(row, model.fieldIndex("category_id")), PredefinedCategory.Fees)
    model.setData(model.index(row, model.fieldIndex("amount")), amount)


def _count() -> int:
    return JalDB._read("SELECT COUNT(*) FROM actions")


# ----------------------------------------------------------------------------------------------------------------------
# A new operation typed by hand is stored with an empty number
def test_new_operation_is_saved(prepare_db_ledger):
    before = _count()
    widget = _widget()
    widget.createNew(account_id=1)
    widget.model.setData(widget.model.index(0, widget.model.fieldIndex("peer_id")), 1)
    _fill_line(widget, 0, '-5.00')
    widget.saveChanges()
    assert _count() == before + 1
    assert JalDB._read("SELECT number FROM actions WHERE oid=(SELECT MAX(oid) FROM actions)") == ''


# A copy of an imported receipt is not the same fiscal document
def test_copy_of_a_receipt_has_no_number(prepare_db_ledger):
    oid = LedgerTransaction.create_new(LedgerTransaction.IncomeSpending, {
        'timestamp': d2t(260814), 'account_id': 1, 'peer_id': 1, 'number': NUMBER,
        'lines': [{'category_id': PredefinedCategory.Fees, 'amount': Decimal('-11.94'), 'note': 'Lidl'}]}).id()
    before = _count()
    widget = _widget()
    widget.set_id(oid)
    widget.copyNew()
    widget.saveChanges()
    assert _count() == before + 1
    assert JalDB._read("SELECT COUNT(*) FROM actions WHERE number=:number", [(":number", NUMBER)]) == 1


# The fiscal id of an imported receipt is shown but can't be edited
def test_number_is_shown_read_only(prepare_db_ledger):
    oid = LedgerTransaction.create_new(LedgerTransaction.IncomeSpending, {
        'timestamp': d2t(260814), 'account_id': 1, 'peer_id': 1, 'number': NUMBER,
        'lines': [{'category_id': PredefinedCategory.Fees, 'amount': Decimal('-11.94'), 'note': 'Lidl'}]}).id()
    widget = _widget()
    widget.set_id(oid)
    assert widget.ui.number.text() == NUMBER
    assert widget.ui.number.isReadOnly()


def _select_cells(view, cells):
    view.clearSelection()
    for row, column in cells:
        view.selectionModel().select(view.model().index(row, column), QItemSelectionModel.Select)


def _amounts(widget) -> list:
    model = widget.details_model
    return [int(Decimal(model.record(row).value("amount"))) for row in range(model.rowCount())]


# A line is removed once, however many of its cells are selected, and it doesn't take its neighbours along
def test_unsaved_lines_are_removed_by_row(prepare_db_ledger):
    widget = _widget()
    widget.createNew(account_id=1)
    _fill_line(widget, 0, '-1')
    for amount in ('-2', '-3', '-4', '-5'):
        _add_line(widget, amount)
    _select_cells(widget.ui.details_table, [(1, 2), (1, 3)])   # two cells of one line
    widget.delete_child()
    assert _amounts(widget) == [-1, -3, -4, -5]
    _select_cells(widget.ui.details_table, [(0, 4), (2, 2), (2, 4)])   # cells of two lines
    widget.delete_child()
    assert _amounts(widget) == [-3, -5]


def test_nothing_selected_removes_no_line(prepare_db_ledger):
    oid = LedgerTransaction.create_new(LedgerTransaction.IncomeSpending, {
        'timestamp': d2t(260814), 'account_id': 1, 'peer_id': 1,
        'lines': [{'category_id': PredefinedCategory.Fees, 'amount': Decimal('-1')}]}).id()
    widget = _widget()
    widget.set_id(oid)
    widget.ui.details_table.clearSelection()
    widget.delete_child()
    assert _amounts(widget) == [-1]
    assert not widget.modified


# Saved lines stay in the list, struck out, until the operation is saved; an unsaved one goes at once
def test_saved_and_unsaved_lines_are_removed_together(prepare_db_ledger):
    oid = LedgerTransaction.create_new(LedgerTransaction.IncomeSpending, {
        'timestamp': d2t(260814), 'account_id': 1, 'peer_id': 1,
        'lines': [{'category_id': PredefinedCategory.Fees, 'amount': Decimal(x)} for x in ('-1', '-2', '-3')]}).id()
    widget = _widget()
    widget.set_id(oid)
    _add_line(widget, '-4')
    _add_line(widget, '-5')
    _select_cells(widget.ui.details_table, [(1, 2), (1, 4), (3, 2), (3, 4)])
    widget.delete_child()
    assert widget.modified
    assert [x for x in range(widget.details_model.rowCount()) if widget.details_model.row_is_deleted(x)] == [1]
    widget.saveChanges()
    assert [Decimal(x) for x in JalDB._read_to_list(
        "SELECT amount FROM action_details WHERE pid=:oid ORDER BY id", [(":oid", oid)])] == [-1, -3, -5]


def test_copy_needs_a_selected_line(prepare_db_ledger):
    oid = LedgerTransaction.create_new(LedgerTransaction.IncomeSpending, {
        'timestamp': d2t(260814), 'account_id': 1, 'peer_id': 1,
        'lines': [{'category_id': PredefinedCategory.Fees, 'amount': Decimal(x)} for x in ('-1', '-2')]}).id()
    widget = _widget()
    assert not widget.ui.copy_button.isEnabled()
    widget.set_id(oid)
    assert not widget.ui.copy_button.isEnabled()
    widget.copy_child()
    assert _amounts(widget) == [-1, -2]

    _select_cells(widget.ui.details_table, [(1, 2)])
    assert widget.ui.copy_button.isEnabled()
    widget.ui.copy_button.click()
    assert _amounts(widget) == [-1, -2, -2]

    widget.set_id(oid)   # the lines are read again, and the selection is gone with the old ones
    assert not widget.ui.details_table.selectionModel().hasSelection()
    assert not widget.ui.copy_button.isEnabled()


# ----------------------------------------------------------------------------------------------------------------------
def _on_screen(widget):
    widget._test_parent.resize(1200, 400)
    widget._test_parent.show()
    widget._test_parent.activateWindow()
    QApplication.processEvents()


def _type_and_pick(field, text):
    QTest.keyClicks(field, text)
    popup = field.completer().popup()
    assert popup.isVisible()
    QTest.keyClick(popup, Qt.Key_Down)
    QTest.keyClick(popup, Qt.Key_Return)
    QApplication.processEvents()


# One empty line, however many times a new operation is started
def test_new_operation_starts_with_one_line(prepare_db_ledger):
    widget = _widget()
    for _ in range(2):
        widget.createNew(account_id=1)
        assert _amounts(widget) == [0]
        assert not widget.details_model.record(0).value("category_id")


def test_copy_gets_no_extra_line(prepare_db_ledger):
    oid = LedgerTransaction.create_new(LedgerTransaction.IncomeSpending, {
        'timestamp': d2t(260814), 'account_id': 1, 'peer_id': 1,
        'lines': [{'category_id': PredefinedCategory.Fees, 'amount': Decimal('-1')}]}).id()
    widget = _widget()
    widget.set_id(oid)
    widget.copyNew()
    assert _amounts(widget) == [-1]


def test_untouched_line_is_not_saved(prepare_db_ledger, monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: shown.append(args))
    before = _count()
    widget = _widget()
    widget.createNew(account_id=1)
    widget.model.setData(widget.model.index(0, widget.model.fieldIndex("peer_id")), 1)
    widget.saveChanges()
    assert len(shown) == 1
    assert _count() == before


def test_reverted_new_operation_leaves_no_line(prepare_db_ledger):
    widget = _widget()
    widget.createNew(account_id=1)
    widget.revertChanges()
    assert widget.details_model.rowCount() == 0
    assert not widget.modified


# The editor of the category is opened by the choice of a peer, and a pick in it fills the line
def test_chosen_peer_leads_to_the_category(prepare_db_ledger):
    JalPeer(data={'name': 'Super Market', 'parent': 0}, create=True)
    widget = _widget()
    widget.createNew(account_id=1)
    _on_screen(widget)
    widget.ui.peer_widget.name.setFocus()
    _type_and_pick(widget.ui.peer_widget.name, 'market')

    table, model = widget.ui.details_table, widget.details_model
    category = model.index(0, model.fieldIndex("category_id"))
    assert table.currentIndex() == category
    editor = table.findChild(ReferenceSelectorWidget)
    assert editor is not None and editor.isVisible()
    _type_and_pick(editor.name, 'Fees')
    table.commitData(editor)
    assert category.data() == PredefinedCategory.Fees


# Neither a saved operation nor a line that has its category already takes the cursor away
def test_peer_change_stays_in_place_when_the_line_is_filled(prepare_db_ledger):
    oid = LedgerTransaction.create_new(LedgerTransaction.IncomeSpending, {
        'timestamp': d2t(260814), 'account_id': 1, 'peer_id': 1,
        'lines': [{'category_id': PredefinedCategory.Fees, 'amount': Decimal('-1')}]}).id()
    JalPeer(data={'name': 'Super Market', 'parent': 0}, create=True)
    widget = _widget()
    _on_screen(widget)
    widget.set_id(oid)
    widget.ui.peer_widget.name.setFocus()
    widget.ui.peer_widget.name.selectAll()
    _type_and_pick(widget.ui.peer_widget.name, 'market')
    assert widget._test_parent.focusWidget() is widget.ui.peer_widget.name

    widget.revertChanges()
    widget.createNew(account_id=1)
    _fill_line(widget, 0, '-1')
    widget.ui.peer_widget.name.setFocus()
    _type_and_pick(widget.ui.peer_widget.name, 'market')
    assert widget._test_parent.focusWidget() is widget.ui.peer_widget.name


# ----------------------------------------------------------------------------------------------------------------------
def _new_category(parent) -> int:
    JalDB._exec("INSERT INTO categories(pid, name) VALUES(:pid, :name)", [(":pid", parent), (":name", f"Sub {parent}")],
                commit=True)
    return JalDB._read("SELECT MAX(id) FROM categories")


@pytest.mark.parametrize('category, sign', [
    (PredefinedCategory.Spending, -1), (PredefinedCategory.Fees, -1), (PredefinedCategory.Taxes, -1),
    (PredefinedCategory.Discounts, 1), (PredefinedCategory.Income, 1), (PredefinedCategory.Interest, 1), (0, 0)])
def test_usual_sign_of_a_category(prepare_db_ledger, category, sign):
    assert JalCategory(category).usual_sign() == sign


def test_usual_sign_comes_from_the_top_category(prepare_db_ledger):
    assert JalCategory(_new_category(_new_category(PredefinedCategory.Spending))).usual_sign() == -1
    assert JalCategory(_new_category(_new_category(PredefinedCategory.Income))).usual_sign() == 1
    assert JalCategory(_new_category(0)).usual_sign() == 0


# Money that comes back is green, money that goes out of an income or a discount is red
@pytest.mark.parametrize('category, amount, meaning', [
    (PredefinedCategory.Taxes, '100', Meaning.POSITIVE), (PredefinedCategory.Taxes, '-100', None),
    (PredefinedCategory.Discounts, '-3', Meaning.NEGATIVE), (PredefinedCategory.Discounts, '3', None),
    (PredefinedCategory.Interest, '-3', Meaning.NEGATIVE), (PredefinedCategory.Taxes, '0', None), (0, '5', None)])
def test_amount_against_its_category_is_colored(prepare_db_ledger, category, amount, meaning):
    widget = _widget()
    widget.createNew(account_id=1)
    model = widget.details_model
    model.setData(model.index(0, model.fieldIndex("category_id")), category)
    model.setData(model.index(0, model.fieldIndex("amount")), amount)
    index = model.index(0, model.fieldIndex("amount"))
    option = QStyleOptionViewItem()
    widget.float_delegate.initStyleOption(option, index)
    painted = option.backgroundBrush.color() if option.backgroundBrush.style() != Qt.NoBrush else None
    assert painted == (Theme.fill(meaning) if meaning else None)
    assert bool(index.data(Qt.ToolTipRole)) == bool(meaning)


@pytest.mark.parametrize('amounts, label', [(('-54.2', '3.1'), "Total: spending"), (('54.2', '3.1'), "Total: income"),
                                            (('-5', '5'), "Total")])
def test_total_names_its_direction(prepare_db_ledger, amounts, label):
    widget = _widget()
    widget.createNew(account_id=1)
    _fill_line(widget, 0, amounts[0])
    _add_line(widget, amounts[1])
    assert widget.details_model.footerData(6) == label


# A save inside a transaction of its caller is a part of it, and goes away with it
def test_save_nests_in_an_open_transaction(prepare_db_ledger):
    before = _count()
    widget = _widget()
    widget.createNew(account_id=1)
    widget.model.setData(widget.model.index(0, widget.model.fieldIndex("peer_id")), 1)
    _fill_line(widget, 0, '-5.00')
    JalDB().start_transaction()
    widget.saveChanges()
    assert JalDB.in_transaction()
    assert _count() == before + 1
    widget.model.clear()   # an open query would hold the transaction
    widget.details_model.clear()
    JalDB().rollback_transaction()
    assert _count() == before
