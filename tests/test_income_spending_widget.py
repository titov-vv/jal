import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from decimal import Decimal

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_ledger
from tests.helpers import d2t
from jal.constants import PredefinedCategory
from PySide6.QtCore import QItemSelectionModel
from PySide6.QtWidgets import QWidget
from jal.db.db import JalDB
from jal.db.operations import LedgerTransaction
from jal.widgets.income_spending_widget import IncomeSpendingWidget

NUMBER = "503340855:FS 0421/000317"


def _widget() -> IncomeSpendingWidget:
    parent = QWidget()
    widget = IncomeSpendingWidget(parent=parent)
    widget._test_parent = parent   # keeps the parent alive as long as the widget
    return widget


def _add_line(widget, amount):
    widget.add_child()
    model = widget.details_model
    row = model.rowCount() - 1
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
    _add_line(widget, '-5.00')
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
    for amount in ('-1', '-2', '-3', '-4', '-5'):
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
