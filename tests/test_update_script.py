import os
import sqlite3
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import sys
import types
from decimal import Decimal

import pytest
from PySide6.QtWidgets import QMessageBox

from tests.fixtures import project_root, data_path, prepare_db
from jal.constants import Setup
from jal.jal import upgrade_database
from jal.db.backup_restore import JalBackup
from jal.db.db import JalDB, JalDBError
from jal.db.helpers import format_decimal


# A companion is imported by name from the 'jal.updates' package. Tests put theirs into sys.modules instead of
# writing files into the package - importlib.import_module() returns a module that is already there.
@pytest.fixture
def companions():
    installed = []

    def install(delta: int, update):
        name = f"jal.updates.{Setup.UPDATE_PREFIX}{delta}"
        module = types.ModuleType(name)
        module.update = update
        sys.modules[name] = module
        installed.append(name)

    yield install

    for name in installed:
        sys.modules.pop(name, None)


def _declare(delta: int):
    JalDB._exec("INSERT OR REPLACE INTO settings(name, value) VALUES('RunUpdateScript', :delta)",
                [(":delta", delta)], commit=True)


def _declaration():
    return JalDB._read("SELECT value FROM settings WHERE name='RunUpdateScript'")


# The data a companion converts: values that are stored, but not in the canonical spelling of the database
def _make_amounts():
    JalDB._exec("CREATE TABLE test_amounts (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
    for value in ['3.0', '3800.0', '0.567']:
        JalDB._exec("INSERT INTO test_amounts(value) VALUES(:value)", [(":value", value)], commit=True)


def _amounts() -> list:
    return JalDB._read_to_list("SELECT value FROM test_amounts ORDER BY id")


# Rewrites one row per call, so a failure in the middle leaves the table half converted
def _canonicalize(fail_after=None):
    calls = []

    def update():
        calls.append(len(calls) + 1)
        for row_id, value in JalDB._read_to_list("SELECT id, value FROM test_amounts ORDER BY id"):
            if fail_after is not None and row_id > fail_after:
                raise RuntimeError("update script crashed")
            JalDB._exec("UPDATE test_amounts SET value=:value WHERE id=:id",
                        [(":value", format_decimal(Decimal(value))), (":id", row_id)], commit=True)

    return update, calls


# ----------------------------------------------------------------------------------------------------------------------
def test_companion_runs_once(prepare_db, companions):
    update, calls = _canonicalize()
    companions(99, update)
    _make_amounts()
    _declare(99)

    assert JalDB()._run_update_script().code == JalDBError.NoError
    assert calls == [1]
    assert _amounts() == ['3', '3.8E+3', '0.567']
    assert _declaration() is None

    # Nothing declared any longer - the script isn't run at the next start
    assert JalDB()._run_update_script().code == JalDBError.NoError
    assert calls == [1]


def test_companion_failure_keeps_declaration(prepare_db, companions):
    update, calls = _canonicalize(fail_after=1)
    companions(99, update)
    _make_amounts()
    _declare(99)

    error = JalDB()._run_update_script()
    assert error.code == JalDBError.UpdateScriptFailure
    assert f"{Setup.UPDATE_PREFIX}99" in error.details
    assert calls == [1]
    assert _amounts() == ['3', '3800.0', '0.567']   # the conversion stopped in the middle of the table
    assert _declaration() == '99'                   # ... so the next start has to run it again


def test_interrupted_companion_is_rerun(prepare_db, companions):
    crashing, _ = _canonicalize(fail_after=1)
    companions(99, crashing)
    _make_amounts()
    _declare(99)
    assert JalDB()._run_update_script().code == JalDBError.UpdateScriptFailure

    # The fixed script runs again over the half-converted table
    update, calls = _canonicalize()
    companions(99, update)
    assert JalDB()._run_update_script().code == JalDBError.NoError
    assert calls == [1]
    assert _amounts() == ['3', '3.8E+3', '0.567']
    assert _declaration() is None

    # And it is idempotent - a run over converted data changes nothing
    _declare(99)
    assert JalDB()._run_update_script().code == JalDBError.NoError
    assert calls == [1, 2]
    assert _amounts() == ['3', '3.8E+3', '0.567']


def test_leftover_declaration_is_drained_on_start(prepare_db, companions, tmp_path, project_root):
    update, calls = _canonicalize()
    companions(99, update)
    _make_amounts()
    _declare(99)   # an upgrade that died between the delta and its companion

    assert JalDB().init_db().code == JalDBError.NoError
    assert calls == [1]
    assert _amounts() == ['3', '3.8E+3', '0.567']
    assert _declaration() is None


# Records what every companion of 'deltas' saw when it ran, and writes a .sql for each of them that bumps the
# schema version and declares that companion - the shape of a delta that needs code.
def _fake_deltas(deltas, path, companions) -> list:
    path.mkdir()
    executed = []
    for delta in deltas:
        (path / f"{Setup.UPDATE_PREFIX}{delta}.sql").write_text(
            "BEGIN TRANSACTION;\n"
            f"UPDATE settings SET value={delta} WHERE name='SchemaVersion';\n"
            f"INSERT OR REPLACE INTO settings(name, value) VALUES('RunUpdateScript', {delta});\n"
            "COMMIT;\n")

        def update(delta=delta):
            # A companion runs with the schema of its own delta already in place
            executed.append((delta, JalDB._read("SELECT value FROM settings WHERE name='SchemaVersion'")))
        companions(delta, update)
    return executed


# Two deltas applied in one upgrade run: each companion has to run right after its own delta, because the
# declaration is a single settings row that the next delta overwrites.
def test_every_delta_of_an_upgrade_runs_its_own_companion(prepare_db, companions, tmp_path, monkeypatch):
    first, last = Setup.DB_REQUIRED_VERSION + 1, Setup.DB_REQUIRED_VERSION + 2
    executed = _fake_deltas([first, last], tmp_path / Setup.UPDATES_PATH, companions)

    monkeypatch.setattr(JalDB, 'get_app_path', staticmethod(lambda: str(tmp_path) + os.sep))
    monkeypatch.setattr(Setup, 'DB_REQUIRED_VERSION', last)

    assert JalDB().update_db_schema().code == JalDBError.NoError
    assert executed == [(first, str(first)), (last, str(last))]
    assert _declaration() is None


# A companion left pending by a crash is finished before the upgrade that follows applies its first delta -
# otherwise that delta's own declaration would overwrite the pending one and the script would be lost.
def test_leftover_companion_runs_before_the_next_delta(prepare_db, companions, tmp_path, monkeypatch):
    interrupted = Setup.DB_REQUIRED_VERSION
    first, last = interrupted + 1, interrupted + 2
    executed = _fake_deltas([interrupted, first, last], tmp_path / Setup.UPDATES_PATH, companions)
    _declare(interrupted)   # the crash: delta 'interrupted' is committed, its companion never ran

    monkeypatch.setattr(JalDB, 'get_app_path', staticmethod(lambda: str(tmp_path) + os.sep))
    monkeypatch.setattr(Setup, 'DB_REQUIRED_VERSION', last)

    assert JalDB().init_db().code == JalDBError.OutdatedDbSchema
    assert executed == [(interrupted, str(interrupted))]   # drained on start, before any new delta
    assert JalDB().update_db_schema().code == JalDBError.NoError
    assert executed == [(interrupted, str(interrupted)), (first, str(first)), (last, str(last))]
    assert _declaration() is None


# A step that fails stops the upgrade: neither the rest of its own delta's work nor any later delta runs
def test_failed_companion_stops_the_upgrade(prepare_db, companions, tmp_path, monkeypatch):
    first, last = Setup.DB_REQUIRED_VERSION + 1, Setup.DB_REQUIRED_VERSION + 2
    executed = _fake_deltas([last], tmp_path / Setup.UPDATES_PATH, companions)
    (tmp_path / Setup.UPDATES_PATH / f"{Setup.UPDATE_PREFIX}{first}.sql").write_text(
        "BEGIN TRANSACTION;\n"
        f"UPDATE settings SET value={first} WHERE name='SchemaVersion';\n"
        f"INSERT OR REPLACE INTO settings(name, value) VALUES('RunUpdateScript', {first});\n"
        "COMMIT;\n")

    def crash():
        raise RuntimeError("update script crashed")
    companions(first, crash)

    monkeypatch.setattr(JalDB, 'get_app_path', staticmethod(lambda: str(tmp_path) + os.sep))
    monkeypatch.setattr(Setup, 'DB_REQUIRED_VERSION', last)

    assert JalDB().update_db_schema().code == JalDBError.UpdateScriptFailure
    assert executed == []                                            # the delta after the failed step never ran
    assert JalDB._read("SELECT value FROM settings WHERE name='SchemaVersion'") == str(first)
    assert _declaration() == str(first)                              # ... and the failed step is still pending


def _upgrade(tmp_path, monkeypatch, companions, answers=None):
    first = Setup.DB_REQUIRED_VERSION + 1
    executed = _fake_deltas([first], tmp_path / Setup.UPDATES_PATH, companions)
    monkeypatch.setattr(JalDB, 'get_app_path', staticmethod(lambda: str(tmp_path) + os.sep))
    answers = iter(answers or [QMessageBox.Yes])
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: next(answers))
    monkeypatch.setattr(Setup, 'DB_REQUIRED_VERSION', first)
    return upgrade_database().code, executed


def _version_in(file) -> str:
    db = sqlite3.connect(file)
    try:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == 'ok'
        return str(db.execute("SELECT value FROM settings WHERE name='SchemaVersion'").fetchone()[0])
    finally:
        db.close()


# The copy holds the database as it was before the first delta
def test_upgrade_saves_a_copy_first(prepare_db, companions, tmp_path, monkeypatch):
    before = Setup.DB_REQUIRED_VERSION
    assert _upgrade(tmp_path, monkeypatch, companions)[0] == JalDBError.NoError
    backup = tmp_path / Setup.BACKUP_FOLDER
    assert os.listdir(backup) == [f"jal_v{before}.sqlite"]
    assert _version_in(backup / f"jal_v{before}.sqlite") == str(before)
    assert JalDB._read("SELECT value FROM settings WHERE name='SchemaVersion'") == str(before + 1)


# A file in place of the folder makes the copy impossible; the user decides whether to go on
@pytest.mark.parametrize("answer, code", [(QMessageBox.No, JalDBError.OutdatedDbSchema), (QMessageBox.Yes, JalDBError.NoError)])
def test_upgrade_without_a_copy_is_asked_about(prepare_db, companions, tmp_path, monkeypatch, answer, code):
    (tmp_path / Setup.BACKUP_FOLDER).write_text("not a folder")
    result, executed = _upgrade(tmp_path, monkeypatch, companions, [QMessageBox.Yes, answer])
    assert result == code
    assert len(executed) == (1 if answer == QMessageBox.Yes else 0)


def test_upgrade_is_refused_by_the_user(prepare_db, companions, tmp_path, monkeypatch):
    assert _upgrade(tmp_path, monkeypatch, companions, [QMessageBox.No]) == (JalDBError.OutdatedDbSchema, [])
    assert not (tmp_path / Setup.BACKUP_FOLDER).exists()


# A script that upgrades a database meets no question: without a copy the upgrade just doesn't start
@pytest.mark.parametrize("copy_possible, code", [(True, JalDBError.NoError), (False, JalDBError.OutdatedDbSchema)])
def test_upgrade_by_a_script_asks_nothing(prepare_db, companions, tmp_path, monkeypatch, copy_possible, code):
    first = Setup.DB_REQUIRED_VERSION + 1
    executed = _fake_deltas([first], tmp_path / Setup.UPDATES_PATH, companions)
    if not copy_possible:
        (tmp_path / Setup.BACKUP_FOLDER).write_text("not a folder")
    monkeypatch.setattr(JalDB, 'get_app_path', staticmethod(lambda: str(tmp_path) + os.sep))
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: pytest.fail("a question was asked"))
    monkeypatch.setattr(Setup, 'DB_REQUIRED_VERSION', first)
    assert JalDB().update_db_schema().code == code
    assert len(executed) == (1 if copy_possible else 0)


# Only the last copies are kept, each kind apart, and no other file of the folder is touched
def test_only_the_last_copies_are_kept(prepare_db, tmp_path):
    backup = tmp_path / Setup.BACKUP_FOLDER
    backup.mkdir()
    (backup / "my_own.sqlite").write_text("x")
    for i, version in enumerate([9, 10, 11]):
        (backup / f"jal_v{version}.sqlite").write_text("x")
        os.utime(backup / f"jal_v{version}.sqlite", (1000 + i, 1000 + i))
    assert JalDB().copy_before_change("before_restore_", "20261225_120000")
    assert len(os.listdir(backup)) == 5
    assert JalDB().copy_before_change("v", "12")
    assert sorted(os.listdir(backup)) == ["jal_before_restore_20261225_120000.sqlite", "jal_v10.sqlite", "jal_v11.sqlite",
                                          "jal_v12.sqlite", "my_own.sqlite"]
    assert JalDB().copy_before_change("v", "12")     # a repeated attempt replaces its own copy only
    assert len(os.listdir(backup)) == 5


def test_restore_saves_the_current_database(prepare_db, project_root, tmp_path, monkeypatch):
    JalDB._exec("INSERT INTO settings(name, value) VALUES('probe', 'mine')", commit=True)
    closed = []
    backup = JalBackup(types.SimpleNamespace(close=lambda: closed.append(True)))
    archive = os.path.join(project_root, "tests", "test_data", "deals_set.tgz")
    monkeypatch.setattr(backup, 'get_filename', lambda save: setattr(backup, 'backup_name', archive))
    monkeypatch.setattr(QMessageBox, 'information', lambda *args, **kwargs: QMessageBox.Ok)
    backup.restore()
    assert closed
    copies = list((tmp_path / Setup.BACKUP_FOLDER).glob("jal_before_restore_*.sqlite"))
    assert len(copies) == 1
    db = sqlite3.connect(copies[0])
    assert db.execute("SELECT value FROM settings WHERE name='probe'").fetchone()[0] == 'mine'
    db.close()
