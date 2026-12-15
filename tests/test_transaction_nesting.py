import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QWidget

from tests.fixtures import project_root, data_path, prepare_db
from jal.db.db import JalDB
from jal.db.settings import JalSettings
from jal.db.account import JalAccount
from jal.widgets.account_dialog import AccountDialog
from jal.widgets.reference_dialogs import TagsListDialog


def _probe(name):
    return JalSettings().getStr(name, 'none')


def _accounts():
    JalAccount.db_cache.clear_cache()
    return JalDB._read("SELECT COUNT(*) FROM accounts")


def _tags():
    return JalDB._read("SELECT COUNT(*) FROM tags")


def test_inner_rollback_keeps_the_outer_edits(prepare_db):
    db = JalDB()
    db.start_transaction()
    JalSettings().setValue('probe_outer', 'x')
    db.start_transaction()
    JalSettings().setValue('probe_inner', 'y')
    db.rollback_transaction()
    assert JalDB.in_transaction()
    assert _probe('probe_inner') == 'none'
    db.commit_transaction()
    assert not JalDB.in_transaction()
    assert _probe('probe_outer') == 'x'


def test_outer_rollback_undoes_a_committed_inner_level(prepare_db):
    db = JalDB()
    db.start_transaction()
    db.start_transaction()
    JalSettings().setValue('probe_inner', 'y')
    db.commit_transaction()
    assert JalDB.in_transaction()
    db.rollback_transaction()
    assert not JalDB.in_transaction()
    assert _probe('probe_inner') == 'none'


def test_three_levels_are_decided_one_by_one(prepare_db):
    db = JalDB()
    db.start_transaction()
    JalSettings().setValue('probe_1', 'a')
    db.start_transaction()
    JalSettings().setValue('probe_2', 'b')
    db.start_transaction()
    JalSettings().setValue('probe_3', 'c')
    db.rollback_transaction()
    db.commit_transaction()
    db.commit_transaction()
    assert not JalDB.in_transaction()
    assert [_probe(x) for x in ('probe_1', 'probe_2', 'probe_3')] == ['a', 'b', 'none']


# A decision with nothing open is reported and changes nothing
def test_decision_without_a_transaction_is_harmless(prepare_db, caplog):
    db = JalDB()
    db.commit_transaction()
    db.rollback_transaction()
    assert not JalDB.in_transaction()
    assert "no transaction open" in caplog.text


# A tree model's repeated edits open one level, and a revert with no edits of its own decides nothing
def test_tree_model_opens_one_level_per_session(prepare_db):
    owner = QWidget()
    db = JalDB()
    db.start_transaction()
    JalSettings().setValue('probe_outer', 'x')
    picker = TagsListDialog(owner)
    picker.model.revertAll()
    assert JalDB._transaction_depth == 1
    picker.model.addChildElement(picker.model.index(0, 0))
    picker.model.addChildElement(picker.model.index(0, 0))
    assert JalDB._transaction_depth == 2
    picker.model.revertAll()
    assert JalDB._transaction_depth == 1
    assert _probe('probe_outer') == 'x'
    db.rollback_transaction()


# A tag picker's Commit inside a new account's dialog no longer commits the account: Cancel removes both
def test_picker_commit_does_not_decide_the_account_dialog(prepare_db):
    owner = QWidget()
    tags_before = _tags()
    dialog = AccountDialog(owner)
    dialog.createNewRecord()
    picker = TagsListDialog(dialog)
    picker.model.addChildElement(picker.model.index(0, 0))
    picker.OnCommit()
    assert JalDB.in_transaction()
    dialog.reject()
    assert not JalDB.in_transaction()
    assert _accounts() == 0
    assert _tags() == tags_before


# A tag picker's Revert inside a new account's dialog drops only the tag: the account is still there to be saved
def test_picker_revert_keeps_the_new_account(prepare_db):
    owner = QWidget()
    tags_before = _tags()
    dialog = AccountDialog(owner)
    dialog.createNewRecord()
    dialog.ui.NameEdit.setText("Brokerage")
    picker = TagsListDialog(dialog)
    picker.model.addChildElement(picker.model.index(0, 0))
    picker.OnRevert()
    assert _tags() == tags_before
    assert _accounts() == 1
    dialog.accept()
    assert not JalDB.in_transaction()
    assert JalAccount(1).name() == "Brokerage"
