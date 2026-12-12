from PySide6.QtCore import QModelIndex
from PySide6.QtWidgets import QMessageBox, QWidget

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import create_quotes, d2t
from jal.constants import PredefinedCategory
from jal.db.db import JalDB
from jal.db.settings import JalSettings
from jal.db.common_models import CategoryTreeModel, TagTreeModel
from jal.db.account import JalAccountCreator
from jal.widgets.reference_dialogs import CategoryListDialog, TagsListDialog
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
    dialog.OnAdd()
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
