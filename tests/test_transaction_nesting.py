import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from decimal import Decimal

import pytest
from PySide6.QtWidgets import QWidget

from tests.fixtures import project_root, data_path, prepare_db
from jal.db.db import JalDB
from jal.db.settings import JalSettings
from jal.db.account import JalAccount
from jal.db.asset import JalAsset
from jal.constants import AssetLocation, TokenListKind
from jal.net.token_lists import TokenListProvider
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
    picker.onCommit()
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
    picker.onRevert()
    assert _tags() == tags_before
    assert _accounts() == 1
    dialog.accept()
    assert not JalDB.in_transaction()
    assert JalAccount(1).name() == "Brokerage"


# 2 is FULL: a commit returns when the data has reached the disk
def test_commits_are_synced_to_disk(prepare_db):
    assert JalDB._read("PRAGMA synchronous") == 2


# Downloaded rows are stored in one transaction: a failure in the middle leaves none of them, nor an open transaction
def test_failed_quotes_update_leaves_nothing(prepare_db):
    before = JalDB._read("SELECT COUNT(*) FROM quotes")
    with pytest.raises(AttributeError):
        JalAsset(2).set_quotes([{'timestamp': 1000, 'quote': Decimal('1.5')}, {'timestamp': 2000, 'quote': 'bad'}], 1)
    assert not JalDB.in_transaction()
    assert JalDB._read("SELECT COUNT(*) FROM quotes") == before
    JalAsset(2).set_quotes([{'timestamp': 1000, 'quote': Decimal('1.5')}], 1)
    assert not JalDB.in_transaction()
    assert JalDB._read("SELECT COUNT(*) FROM quotes") == before + 1


def test_failed_token_list_update_keeps_the_old_list(prepare_db):
    chain, address = AssetLocation.ETH_BLOCKCHAIN, "0x" + "1" * 40
    provider = TokenListProvider()
    assert provider._store(1, TokenListKind.Allow, chain, [{'address': address}]) == 1
    with pytest.raises(KeyError):
        provider._store(1, TokenListKind.Allow, chain, [{'address': "0x" + "2" * 40}, {}])
    assert not JalDB.in_transaction()
    assert JalDB._read_to_list("SELECT address FROM token_list_cache") == [address]


# A quote without a value or a time is left out, the others are stored
def test_empty_quotes_are_skipped(prepare_db):
    before = JalDB._read("SELECT COUNT(*) FROM quotes")
    JalAsset(2).set_quotes([{'timestamp': 1000, 'quote': None}, {'timestamp': None, 'quote': Decimal('2')},
                            {'timestamp': 2000, 'quote': Decimal('1.5')}], 1)
    assert not JalDB.in_transaction()
    assert JalDB._read("SELECT COUNT(*) FROM quotes") == before + 1
