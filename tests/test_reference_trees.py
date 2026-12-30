import pytest
from PySide6.QtCore import QModelIndex
from PySide6.QtWidgets import QMessageBox, QWidget

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import create_actions, create_quotes, d2t
from jal.constants import AccountData, PredefinedCategory
from jal.db.db import JalDB
from jal.db.settings import JalSettings
from jal.models.common_models import CategoryTreeModel, PeerTreeModel, TagTreeModel
from jal.db.portfolio import JalPortfolio
from jal.db.tag import JalTag
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.operations import LedgerTransaction
from jal.widgets.reference_dialogs import CategoryListDialog, PeerListDialog, TagsListDialog
from jal.widgets.account_dialog import AccountListDialog
from jal.widgets.assets_dialogs import QuotesListDialog


def test_tree_item_rename(prepare_db):
    model = CategoryTreeModel()
    taxes = model.locateItem(6)
    assert model.data(taxes) == "Taxes"
    assert model.setData(taxes, "Duties")
    assert model.data(taxes) == "Duties"


# Names of a tree are unique across the whole tree - a name taken in a branch that isn't even visible must be
# reported as such and not as a database failure in the log
def test_tree_duplicate_name_is_refused(prepare_db, monkeypatch):
    reported = []
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: (reported.append(args[3]), QMessageBox.Ok)[1])

    model = CategoryTreeModel()
    income = model.locateItem(1)
    model.addChildElement(income)                    # a new category under 'Income'...
    new_id = model._read("SELECT MAX(id) FROM categories")
    new_category = model.locateItem(new_id)
    assert not model.setData(new_category, "Taxes")  # ... can't take the name of 'Taxes' that lives under 'Spending'
    assert len(reported) == 1
    assert "Spending / Taxes" in reported[0]
    assert model.data(new_category) == model.tr("New category")
    model.revertAll()


def test_tag_tree_duplicate_name_is_refused(prepare_db, monkeypatch):
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: QMessageBox.Ok)
    model = TagTreeModel()
    cash = model.locateItem(2)                       # 'Cash' - a tag is named by the 'tag' column, not by 'name'
    assert not model.setData(cash, model.getValue(3))   # the name of 'Bank account' is taken
    assert model.data(cash) == "Cash"
    model.revertAll()


# A discarded edit must leave the database as it was: saving the window state of the dialog commits, so it may
# not happen while the edit is still pending
def test_discarded_changes_are_not_stored(prepare_db, monkeypatch):
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: QMessageBox.Discard)
    parent = QWidget()
    dialog = CategoryListDialog(parent)
    dialog.onAdd()
    added_id = JalDB()._read("SELECT MAX(id) FROM categories")
    assert added_id > PredefinedCategory.Profit
    dialog.close()
    assert JalDB()._read("SELECT name FROM categories WHERE id=:id", [(":id", added_id)]) is None


def test_tree_item_cant_be_left_without_name(prepare_db, monkeypatch):
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: QMessageBox.Ok)
    model = CategoryTreeModel()
    taxes = model.locateItem(PredefinedCategory.Taxes)
    assert not model.setData(taxes, '')
    assert model.data(taxes) == "Taxes"


# An edit stays pending until the user commits or reverts it - a write that commits on its own (any settings
# write does) must not decide it on his behalf
def test_pending_edit_is_not_committed_by_others(prepare_db):
    model = CategoryTreeModel()
    model.addChildElement(model.locateItem(PredefinedCategory.Income))
    added_id = JalDB()._read("SELECT MAX(id) FROM categories")
    JalSettings().setValue('DlgGeometry_Categories', 'a window geometry')
    model.revertAll()
    assert JalDB()._read("SELECT name FROM categories WHERE id=:id", [(":id", added_id)]) is None


# A filtered tree is a flat list: a picker reopened with its search text still set must highlight the item asked for
def test_filtered_tree_locates_item_in_flat_list(prepare_db):
    db = JalDB()
    db._exec("INSERT INTO tags (pid, tag) VALUES (0, 'Parent')", commit=True)
    parent_id = db._read("SELECT id FROM tags WHERE tag='Parent'")
    db._exec("INSERT INTO tags (pid, tag) VALUES (:pid, 'Another child')", [(":pid", parent_id)], commit=True)
    db._exec("INSERT INTO tags (pid, tag) VALUES (:pid, 'Zz child')", [(":pid", parent_id)], commit=True)
    db._exec("INSERT INTO tags (pid, tag) VALUES (0, 'Zz other')", commit=True)
    child_id = db._read("SELECT id FROM tags WHERE tag='Zz child'")

    dialog = TagsListDialog(QWidget())
    dialog.ui.SearchString.setText("Zz")
    index = dialog.model.locateItem(child_id)
    assert index.row() == 0                          # 'Zz child' heads the flat list, while in the tree it is second
    assert not dialog.model.parent(index).isValid()
    dialog.ui.TreeView.setCurrentIndex(index)
    assert dialog.selected_id == child_id


# Search ignores case in any script and takes its text literally - SQLite LIKE folds ASCII letters only
def test_category_search_ignores_case(prepare_db):
    JalDB()._exec("INSERT INTO categories (pid, name) VALUES (:pid, 'Продукты')",
                  [(":pid", PredefinedCategory.Spending)], commit=True)
    dialog = CategoryListDialog(QWidget())
    dialog.ui.SearchString.setText("продук")
    assert [dialog.model.getName(dialog.model.index(row, 0, QModelIndex()))
            for row in range(dialog.model.rowCount(QModelIndex()))] == ['Продукты']
    dialog.ui.SearchString.setText("nothing like it")
    assert dialog.model.rowCount(QModelIndex()) == 0


def test_account_search_takes_apostrophe_as_text(prepare_db):
    JalAccountCreator(currency_id=2, number='U1', name="O'Brien bank").commit()
    dialog = AccountListDialog(QWidget())
    dialog.ui.SearchString.setText("o'br")
    assert dialog.model.lastError().text() == ''
    assert [dialog.model.record(row).value('name') for row in range(dialog.model.rowCount())] == ["O'Brien bank"]


# The search by a field of another table, 'f_key-lookup_table-lookup_id-lookup_field'
def test_quotes_search_by_symbol_ignores_case(prepare_db):
    usd = JalDB()._read("SELECT asset_id FROM asset_symbol WHERE symbol='USD'")
    eur = JalDB()._read("SELECT asset_id FROM asset_symbol WHERE symbol='EUR'")
    create_quotes(usd, eur, [(d2t(250101), 0.95)])
    create_quotes(eur, usd, [(d2t(250101), 1.05)])
    dialog = QuotesListDialog(QWidget())
    dialog.ui.SearchString.setText("usd")
    assert dialog.model.lastError().text() == ''
    assert dialog.model.rowCount() == 1
    assert {dialog.model.record(row).value('asset_id') for row in range(dialog.model.rowCount())} == {usd}


def _warnings(monkeypatch, answer) -> list:
    asked = []
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: (asked.append(args[3]), answer)[1])
    return asked


def _account_names() -> list:
    return sorted(x.name() for x in JalAccount.get_all_accounts())


# Without a selection there is nothing to delete - it must not fall on the first record of the list
def test_nothing_is_removed_without_selection(prepare_db, monkeypatch):
    JalAccountCreator(currency_id=1, number='1', name='First').commit()
    asked = _warnings(monkeypatch, QMessageBox.Yes)
    parent = QWidget()
    accounts = AccountListDialog(parent)
    categories = CategoryListDialog(parent)
    tags = TagsListDialog(parent)
    tags_count = JalDB._read("SELECT COUNT(*) FROM tags")
    for dialog in (accounts, categories, tags):
        assert not dialog.ui.RemoveBtn.isEnabled()
        dialog.onRemove()
        assert not dialog.ui.CommitBtn.isEnabled()
    assert asked == []
    assert _account_names() == ['First']
    assert JalDB._read("SELECT COUNT(*) FROM tags") == tags_count


def test_remove_button_follows_the_selection(prepare_db):
    JalAccountCreator(currency_id=1, number='1', name='First').commit()
    parent = QWidget()
    accounts = AccountListDialog(parent)
    accounts.ui.DataView.selectRow(0)
    assert accounts.ui.RemoveBtn.isEnabled()
    accounts.ui.SearchString.setText('Fir')     # the list is read again, and the selection is gone with the old one
    assert not accounts.ui.DataView.selectionModel().hasSelection()
    assert not accounts.ui.RemoveBtn.isEnabled()
    tags = TagsListDialog(parent)
    tags.ui.TreeView.setCurrentIndex(tags.model.locateItem(2))
    assert tags.ui.RemoveBtn.isEnabled()
    tags.ui.TreeView.clearSelection()
    assert not tags.ui.RemoveBtn.isEnabled()


# The question names the account and counts what goes with it - a transfer goes with either of its ends
def test_account_removal_names_the_account(prepare_db, monkeypatch):
    first = JalAccountCreator(currency_id=1, number='1', name='First').commit().id()
    second = JalAccountCreator(currency_id=1, number='2', name='Second').commit().id()
    create_actions([(d2t(260301), first, 1, [(PredefinedCategory.Fees, -1.0)]),
                    (d2t(260302), second, 1, [(PredefinedCategory.Fees, -2.0)])])
    LedgerTransaction.create_new(LedgerTransaction.Transfer, {
        'withdrawal_timestamp': d2t(260303), 'withdrawal_account': first, 'withdrawal': 5.0,
        'deposit_timestamp': d2t(260303), 'deposit_account': second, 'deposit': 5.0})
    parent = QWidget()
    dialog = AccountListDialog(parent)
    dialog.ui.DataView.setCurrentIndex(dialog.model.locateItem(second))
    asked = _warnings(monkeypatch, QMessageBox.No)
    dialog.onRemove()
    assert "'Second'" in asked[0] and "(total: 2)" in asked[0]
    assert _account_names() == ['First', 'Second']
    before = JalDB._read("SELECT COUNT(*) FROM operations")
    _warnings(monkeypatch, QMessageBox.Yes)
    dialog.onRemove()
    assert _account_names() == ['First']
    assert before - JalDB._read("SELECT COUNT(*) FROM operations") == 2


def _ids(table) -> set:
    query = JalDB._exec(f"SELECT id FROM {table}")
    ids = set()
    while query.next():
        ids.add(query.value(0))
    return ids


# A search shows a flat list, whose rows aren't the rows of the tree: the first row of the tree is its hidden root,
# and everything else hangs on that one
@pytest.mark.parametrize("dialog_class, table, name", [
    (CategoryListDialog, "categories", "name"), (PeerListDialog, "agents", "name"), (TagsListDialog, "tags", "tag")])
def test_only_the_found_element_is_removed(prepare_db, dialog_class, table, name):
    added = JalDB._exec(f"INSERT INTO {table} (pid, {name}) VALUES (1, 'Zebra')", commit=True).lastInsertId()
    before = _ids(table)
    parent = QWidget()
    dialog = dialog_class(parent)
    dialog.ui.SearchString.setText('Zebra')
    dialog.ui.TreeView.setCurrentIndex(dialog.model.locateItem(added))
    dialog.onRemove()
    assert before - _ids(table) == {added}
    dialog.onRevert()


@pytest.mark.parametrize("model_class, table", [
    (CategoryTreeModel, "categories"), (PeerTreeModel, "agents"), (TagTreeModel, "tags")])
def test_hidden_root_is_never_removed(prepare_db, model_class, table):
    before = _ids(table)
    model = model_class()
    assert not model.removeRows(0, 1, QModelIndex())
    assert _ids(table) == before


# Everything that carries the tag or a child of it is counted, and the answer decides
def test_removal_of_a_used_tag_is_asked(prepare_db, monkeypatch):
    account = JalAccountCreator(currency_id=1, number='1', name='First').commit()
    parent_tag = JalDB._exec("INSERT INTO tags (pid, tag) VALUES (0, 'Trips')", commit=True).lastInsertId()
    child_tag = JalDB._exec("INSERT INTO tags (pid, tag) VALUES (:pid, 'Rome')", [(":pid", parent_tag)],
                            commit=True).lastInsertId()
    create_actions([(d2t(260301), account.id(), 1, [(PredefinedCategory.Fees, -1.0), (PredefinedCategory.Fees, -2.0)])])
    JalDB._exec("UPDATE action_details SET tag_id=:tag", [(":tag", child_tag)], commit=True)
    account.set_data(AccountData.Tag, parent_tag)
    JalPortfolio.assign(JalDB._read("SELECT oid FROM actions"), child_tag)
    JalDB._exec("INSERT INTO receipt_items (peer_id, printed, category_id, tag_id) VALUES (1, 'MILK', 5, :tag)",
                [(":tag", child_tag)], commit=True)
    assert JalTag(parent_tag).usage() == (2, 1, 1, 1)
    assert JalTag(child_tag).usage() == (2, 0, 1, 1)

    model = TagTreeModel()
    asked = _warnings(monkeypatch, QMessageBox.No)
    assert not model.removeElement(model.locateItem(parent_tag))
    assert len(asked) == 1 and "'Trips'" in asked[0]
    assert {parent_tag, child_tag} <= _ids("tags")

    _warnings(monkeypatch, QMessageBox.Yes)
    assert model.removeElement(model.locateItem(parent_tag))
    assert not {parent_tag, child_tag} & _ids("tags")
    model.revertAll()


def test_unused_tag_is_removed_without_a_question(prepare_db, monkeypatch):
    asked = _warnings(monkeypatch, QMessageBox.No)
    model = TagTreeModel()
    assert JalTag(2).usage() == (0, 0, 0, 0)
    assert model.removeElement(model.locateItem(2))
    assert asked == []
    model.revertAll()
