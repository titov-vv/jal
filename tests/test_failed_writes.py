import pytest

from tests.fixtures import project_root, data_path, prepare_db
from jal.constants import PredefinedAsset
from jal.db.asset import JalAsset, JalAssetCreator
from jal.models.asset_models import SymbolsListModel
from jal.db.category import JalCategory
from jal.models.common_models import TagTreeModel
from jal.db.db import JalDB, JalQueryError
from jal.db.ledger import Ledger
from jal.db.peer import JalPeer
from jal.db.tag import JalTag

USD = 2


# Makes the database refuse one kind of write
def _refuse(event: str, table: str) -> None:
    JalDB._exec(f"CREATE TEMP TRIGGER refuse_{table} BEFORE {event} ON {table} "
                "BEGIN SELECT RAISE(ABORT, 'refused by the test'); END")


def _dump(*tables) -> list:
    return [JalDB._read_to_list(f"SELECT * FROM {table} ORDER BY 1") for table in tables]


# One operation that names the peer, the category and the tag 102, each of which has a child
@pytest.fixture
def ledger(prepare_db):
    JalDB._exec("INSERT INTO agents (id, pid, name) VALUES (102, 0, 'Old'), (103, 0, 'New'), (104, 102, 'Child')")
    JalDB._exec("INSERT INTO categories (id, pid, name) VALUES (102, 0, 'Old'), (103, 0, 'New'), (104, 102, 'Child')")
    JalDB._exec("INSERT INTO tags (id, pid, tag) VALUES (102, 0, 'Old'), (103, 0, 'New'), (104, 102, 'Child')")
    JalDB._exec("INSERT INTO accounts (id, name, currency_id, organization_id, account_type) VALUES (1, 'A', 2, 102, 1)")
    JalDB._exec("INSERT INTO operations (id, otype, timestamp) VALUES (1, 1, 1600000000)")
    JalDB._exec("INSERT INTO actions (oid, timestamp, account_id, peer_id) VALUES (1, 1600000000, 1, 102)")
    JalDB._exec("INSERT INTO action_details (pid, category_id, tag_id, amount) VALUES (1, 102, 102, '10')", commit=True)
    return prepare_db


@pytest.mark.parametrize("item, event, table", [
    (JalPeer, "UPDATE", "actions"), (JalPeer, "UPDATE", "agents"), (JalPeer, "DELETE", "agents"),
    (JalCategory, "UPDATE", "action_details"), (JalCategory, "DELETE", "categories"),
    (JalTag, "UPDATE", "action_details"), (JalTag, "DELETE", "tags")])
def test_a_refused_replacement_changes_nothing(ledger, item, event, table):
    tables = ("agents", "categories", "tags", "accounts", "actions", "action_details")
    before = _dump(*tables)
    assert before[4] and before[5]
    _refuse(event, table)
    with pytest.raises(JalQueryError):
        item(102).replace_with(103)
    assert _dump(*tables) == before
    assert not JalDB.in_transaction()


@pytest.mark.parametrize("item, column, table", [
    (JalPeer, "peer_id", "actions"), (JalCategory, "category_id", "action_details"), (JalTag, "tag_id", "action_details")])
def test_a_replacement_moves_the_operations(ledger, item, column, table):
    item(102).replace_with(103)
    assert JalDB._read_to_list(f"SELECT {column} FROM {table}") == [103]


def test_a_refused_merge_of_assets_changes_nothing(prepare_db):
    old, new = [JalAssetCreator(PredefinedAsset.Stock, x) for x in ('Old', 'New')]
    old.add_symbol('OLD', USD, 1)
    new.add_symbol('NEW', USD, 1)
    before = _dump("assets", "asset_symbol")
    _refuse("UPDATE", "asset_symbol")
    with pytest.raises(JalQueryError):
        JalAsset(old.id()).replace_with(new.id())
    assert _dump("assets", "asset_symbol") == before


def test_failed_queries_raise_the_reason(prepare_db, caplog):
    with pytest.raises(JalQueryError, match="no such table"):
        JalDB._read("SELECT 1 FROM no_such_table")
    with pytest.raises(JalQueryError, match="no such table"):
        JalDB._read_to_list("SELECT 1 FROM no_such_table")
    assert "no_such_table" in caplog.text


def test_transaction_is_all_or_nothing(prepare_db):
    count = JalDB._read("SELECT COUNT(*) FROM tags")
    with pytest.raises(JalQueryError):
        with JalDB().transaction():
            JalDB._exec("INSERT INTO tags (pid, tag) VALUES (0, 'one')", commit=True)
            JalDB._exec("INSERT INTO tags (pid, tag) VALUES (0, NULL)", commit=True)
    assert not JalDB.in_transaction() and JalDB._read("SELECT COUNT(*) FROM tags") == count
    with JalDB().transaction():
        JalDB._exec("INSERT INTO tags (pid, tag) VALUES (0, 'one')")
    assert not JalDB.in_transaction() and JalDB._read("SELECT COUNT(*) FROM tags") == count + 1


# SQLite checks a deferred key at the commit, so that is where the refusal comes from
def test_a_refused_commit_is_rolled_back_and_raised(prepare_db):
    JalDB._exec("CREATE TABLE probe (id INTEGER REFERENCES tags (id) DEFERRABLE INITIALLY DEFERRED)")
    with pytest.raises(JalQueryError, match="commit"):
        with JalDB().transaction():
            JalDB._exec("INSERT INTO probe (id) VALUES (999999)")
    assert not JalDB.in_transaction() and JalDB._read("SELECT COUNT(*) FROM probe") == 0
    with JalDB().transaction():   # nothing is left open
        JalDB._exec("INSERT INTO probe (id) VALUES (NULL)")


# A refusal is an answer for those who ask for one
def test_expected_refusals_are_returned(ledger):
    listing = JalAssetCreator(PredefinedAsset.Stock, 'Stock').add_symbol('STK', USD, 1)
    _refuse("DELETE", "assets")
    assert not SymbolsListModel(None).remove_symbol(listing)
    assert JalDB._read("SELECT COUNT(*) FROM asset_symbol WHERE id=:id", [(":id", listing)]) == 1
    _refuse("INSERT", "ledger_sequence")
    assert not Ledger.refresh_sequence()
    model = TagTreeModel()
    index = model.locateItem(103)
    _refuse("UPDATE", "tags")
    assert not model.setData(index, 'Renamed')
    JalDB._exec("DROP TRIGGER refuse_tags")
    _refuse("DELETE", "tags")
    assert not model.removeRows(index.row(), 1, index.parent())
    model.revertAll()
    assert not JalDB.in_transaction()
