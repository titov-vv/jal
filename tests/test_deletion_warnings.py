import pytest
from PySide6.QtWidgets import QMenu, QMessageBox, QWidget

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import create_actions, create_stocks, create_trades, create_transfers, d2t, symbol_id_for
from jal.constants import PredefinedCategory
from jal.db.account import JalAccount, JalAccountCreator
from jal.models.asset_models import SymbolsListModel
from jal.db.category import JalCategory
from jal.models.common_models import AccountListModel, CategoryTreeModel, PeerTreeModel
from jal.db.db import JalDB
from jal.db.peer import JalPeer
from jal.db.symbol import JalSymbol
from jal.db.tag import JalTag
from jal.widgets.assets_dialogs import SymbolListDialog
from jal.widgets.reference_dialogs import CategoryListDialog, PeerListDialog
from jal.widgets.symbol_dialog import SymbolDialog

USD, EUR = 2, 3


def _count(table) -> int:
    return JalDB._read(f"SELECT COUNT(*) FROM {table}")


def _add(table, field, name, pid=0) -> int:
    return JalDB._exec(f"INSERT INTO {table} (pid, {field}) VALUES (:pid, :name)",
                       [(":pid", pid), (":name", name)], commit=True).lastInsertId()


def _pid(table, item_id) -> int:
    return JalDB._read(f"SELECT pid FROM {table} WHERE id=:id", [(":id", item_id)])


@pytest.fixture
def answer(monkeypatch):
    asked = []

    def set_answer(reply):
        monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: (asked.append(args[3]), reply)[1])
        return asked
    return set_answer


@pytest.fixture
def accounts(prepare_db):
    return [JalAccountCreator(currency_id=USD, number=str(i), name=name, investing=1).commit().id()
            for i, name in enumerate(['First', 'Second', 'Third'])]


# Two listings of one asset, the first has a trade and is the fee of another one, the second isn't used
@pytest.fixture
def listings(accounts):
    create_stocks([('AAA', 'Asset A'), ('BBB', 'Asset B')], USD)
    used = JalDB._read("SELECT id FROM asset_symbol WHERE symbol='AAA'")
    other = JalDB._read("SELECT id FROM asset_symbol WHERE symbol='BBB'")
    asset_id = JalSymbol(used).asset().id()
    create_trades(accounts[0], [(d2t(260301), d2t(260301), asset_id, 10.0, 5.0, 0.0),
                                (d2t(260302), d2t(260302), JalSymbol(other).asset().id(), 10.0, 5.0, 0.0)])
    b_trade = JalDB._read("SELECT oid FROM trades WHERE symbol_id=:id", [(":id", other)])
    JalDB._exec("INSERT INTO fees (operation_id, account_id, symbol_id, amount) VALUES (:oid, :account, :symbol, '0.1')",
                [(":oid", b_trade), (":account", accounts[0]), (":symbol", used)], commit=True)
    unused = JalDB._exec("INSERT INTO asset_symbol (asset_id, symbol, currency_id, location_id, active) "
                         "VALUES (:asset, 'AAA.EU', :eur, 0, 1)", [(":asset", asset_id), (":eur", EUR)],
                         commit=True).lastInsertId()
    JalDB().invalidate_cache()
    return used, unused


# The numbers of the question are the rows that really disappear
def test_account_question_counts_what_others_lose(accounts, answer):
    first, second, third = accounts
    create_actions([(d2t(260301), first, 1, [(PredefinedCategory.Income, 100.0)]),
                    (d2t(260301), second, 1, [(PredefinedCategory.Income, 100.0)])])
    create_transfers([(d2t(260302), first, 10.0, second, 10.0, None), (d2t(260303), second, 5.0, third, 5.0, None)])
    foreign = JalDB._read("SELECT MAX(oid) FROM transfers")
    JalDB._exec("INSERT INTO fees (operation_id, account_id, amount) VALUES (:oid, :account, '1')",
                [(":oid", foreign), (":account", first)], commit=True)
    account = JalAccount(first)
    assert (account.operations_count(), account.shared_operations_count(), account.fees_for_others_count()) == (2, 1, 1)
    assert JalAccount(third).shared_operations_count() == 1 and JalAccount(third).fees_for_others_count() == 0

    model = AccountListModel()
    model.select()
    row = next(x for x in range(model.rowCount()) if model.getId(model.index(x, 0)) == first)
    asked = answer(QMessageBox.No)
    assert not model.removeElement(model.index(row, 0))
    assert "(total: 2)" in asked[0] and "lose too: 1" in asked[0] and "lose a fee: 1" in asked[0]
    before = _count("operations"), _count("fees")
    JalDB._exec("DELETE FROM accounts WHERE id=:id", [(":id", first)], commit=True)
    assert (before[0] - _count("operations"), before[1] - _count("fees")) == (2, 1)


def test_used_peer_is_refused(accounts, answer):
    parent = _add("agents", "name", "Shops")
    child = _add("agents", "name", "Bakery", parent)
    create_actions([(d2t(260301), accounts[0], x, [(PredefinedCategory.Fees, -1.0), (PredefinedCategory.Taxes, -1.0)])
                    for x in (parent, child, 1)])
    model = PeerTreeModel()
    asked = answer(QMessageBox.Yes)
    assert not model.removeElement(model.locateItem(parent))
    assert "'Shops'" in asked[0] and "(operations: 2, accounts: 0)" in asked[0]
    assert _count("actions") == 3


# The bank of an account is in use even without operations, and the account follows its replacement
def test_bank_of_an_account_is_refused(accounts, answer):
    group = _add("agents", "name", "Banks")
    bank = _add("agents", "name", "Bank", group)
    other = _add("agents", "name", "Other bank")
    account = JalAccountCreator(currency_id=USD, number='9', name='Ninth', organization=bank).commit().id()
    assert JalAccount(account).organization() == bank
    model = PeerTreeModel()
    asked = answer(QMessageBox.Yes)
    assert not model.removeElement(model.locateItem(group))
    assert "(operations: 0, accounts: 1)" in asked[0]
    JalPeer(bank).replace_with(other)
    assert JalAccount(account).organization() == other
    assert model.removeElement(model.locateItem(group))
    model.submitAll()
    assert len(asked) == 1


# A built-in element may be moved below another one, which must not take it along
@pytest.mark.parametrize("model_class, table, built_in", [
    (CategoryTreeModel, "categories", PredefinedCategory.Fees), (PeerTreeModel, "agents", 1)])
def test_built_in_element_survives_its_parent(prepare_db, answer, model_class, table, built_in):
    top = _add(table, "name", "Top")
    middle = _add(table, "name", "Middle", top)
    JalDB._exec(f"UPDATE {table} SET pid=:pid WHERE id=:id", [(":pid", middle), (":id", built_in)], commit=True)
    model = model_class()
    asked = answer(QMessageBox.Yes)
    count = _count(table)
    assert not model.removeElement(model.locateItem(top))
    assert "'Top'" in asked[0] and f"'{model.getValue(built_in)}'" in asked[0]
    assert _count(table) == count


def test_built_in_element_is_not_replaced(prepare_db):
    own_category, own_peer = _add("categories", "name", "Own"), _add("agents", "name", "Own")
    JalCategory(PredefinedCategory.Fees).replace_with(own_category)
    JalPeer(1).replace_with(own_peer)
    assert JalCategory(PredefinedCategory.Fees).name() == "Fees" and JalPeer(1).name() == "None"


# Even 'Yes' to everything doesn't delete a used category, as its operations would lose lines
def test_used_category_is_refused(accounts, answer):
    food = _add("categories", "name", "Food", PredefinedCategory.Spending)
    cafe = _add("categories", "name", "Cafe", food)
    create_actions([(d2t(260301), accounts[0], 1, [(cafe, -1.0), (PredefinedCategory.Fees, -1.0)])])
    model = CategoryTreeModel()
    asked = answer(QMessageBox.Yes)
    for category in (food, cafe):
        assert not model.removeElement(model.locateItem(category))
    assert len(asked) == 2 and "'Food'" in asked[0] and "(total: 1)" in asked[0]
    assert _count("action_details") == 2

    JalCategory(cafe).replace_with(PredefinedCategory.Taxes)
    assert model.removeElement(model.locateItem(food))
    model.submitAll()
    assert len(asked) == 2 and _count("action_details") == 2


# The children of a replaced element and their operations stay, even if it is replaced with one of them
@pytest.mark.parametrize("to_child", [False, True])
def test_replacement_keeps_children(accounts, to_child):
    food = _add("categories", "name", "Food", PredefinedCategory.Spending)
    cafe = _add("categories", "name", "Cafe", food)
    shops = _add("agents", "name", "Shops")
    bakery = _add("agents", "name", "Bakery", shops)
    trips = _add("tags", "tag", "Trips")
    rome = _add("tags", "tag", "Rome", trips)
    create_actions([(d2t(260301), accounts[0], shops, [(food, -1.0)]), (d2t(260302), accounts[0], bakery, [(cafe, -2.0)])])
    JalDB._exec("UPDATE action_details SET tag_id=:tag WHERE category_id=:cafe", [(":tag", rome), (":cafe", cafe)], commit=True)
    JalCategory(food).replace_with(cafe if to_child else PredefinedCategory.Taxes)
    JalPeer(shops).replace_with(bakery if to_child else 1)
    JalTag(trips).replace_with(rome if to_child else 2)
    assert _count("actions") == 2 and _count("action_details") == 2
    assert _pid("categories", cafe) == PredefinedCategory.Spending
    assert _pid("agents", bakery) == 0 and _pid("tags", rome) == 0
    assert JalDB._read("SELECT COUNT(*) FROM action_details WHERE tag_id=:tag", [(":tag", rome)]) == 1
    assert JalCategory(food).name() is None and JalPeer(shops).name() is None


def test_replacement_with_itself_changes_nothing(accounts):
    food = _add("categories", "name", "Food", PredefinedCategory.Spending)
    shops = _add("agents", "name", "Shops")
    create_actions([(d2t(260301), accounts[0], shops, [(food, -1.0)])])
    JalCategory(food).replace_with(food)
    JalPeer(shops).replace_with(shops)
    JalTag(2).replace_with(2)
    assert _count("actions") == 1 and _count("action_details") == 1
    assert JalCategory(food).name() == "Food" and JalPeer(shops).name() == "Shops" and JalTag(2).name() == "Cash"


@pytest.mark.parametrize("dialog_class, table", [(CategoryListDialog, "categories"), (PeerListDialog, "agents")])
def test_predefined_element_cant_be_replaced(prepare_db, dialog_class, table):
    own = _add(table, "name", "Own")
    parent = QWidget()
    dialog = dialog_class(parent)
    for item_id, enabled in ((1, False), (own, True)):
        dialog.customizeContextMenu(QMenu(dialog), dialog.model.locateItem(item_id))
        assert dialog.actionReplace.isEnabled() == enabled


def test_symbol_losses(listings):
    used, unused = listings
    assert JalSymbol(used).removal_losses() == (1, 1)
    assert JalSymbol(unused).removal_losses() == (0, 0)
    assert SymbolDialog.removal_losses(unused) == ''
    # A currency takes the listings priced in it, both trades are in USD
    assert JalSymbol(symbol_id_for(USD)).removal_losses() == (0, 0)
    assert JalSymbol(symbol_id_for(USD)).removal_losses(with_asset=True) == (2, 0)
    operations, fees = _count("operations"), _count("fees")
    assert SymbolsListModel().remove_symbol(used)
    assert operations - _count("operations") == 1 and fees - _count("fees") == 1


def test_symbol_list_names_the_losses(listings, answer):
    used, unused = listings
    parent = QWidget()
    dialog = SymbolListDialog(parent)
    dialog.setFilter()
    asked = answer(QMessageBox.No)
    for symbol in (used, unused):
        dialog.ui.DataView.setCurrentIndex(dialog.model.locateItem(symbol))
        dialog.onRemove()
    assert "deleted too: 1" in asked[0] and "part of their result: 1" in asked[0]
    assert "deleted too" not in asked[1]
    assert _count("trades") == 2


# The window of an asset asks only if operations are lost
def test_symbol_dialog_asks_before_losses(listings, answer):
    used, unused = listings
    parent = QWidget()
    dialog = SymbolDialog(parent)
    dialog.selected_id = JalSymbol(used).id()

    def remove(symbol):
        dialog.ui.SymbolsTable.selectRow(dialog._symbols_model.locateItem(symbol).row())
        dialog.onRemoveSymbol()
    asked = answer(QMessageBox.No)
    remove(used)
    assert len(asked) == 1 and "'AAA'" in asked[0] and "deleted too: 1" in asked[0]
    assert _count("trades") == 2
    remove(unused)
    assert len(asked) == 1 and JalDB._read("SELECT id FROM asset_symbol WHERE id=:id", [(":id", unused)]) is None
    answer(QMessageBox.Yes)
    remove(used)
    assert _count("trades") == 1
