import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import re
import sqlite3
import tarfile
import types
from datetime import date, timedelta

import pytest
from PySide6.QtWidgets import QFileDialog, QMessageBox

from tests.fixtures import project_root, data_path, prepare_db
from jal.constants import Setup
from jal.db.backup_restore import JalBackup, AUTO_BACKUP_FOLDER_SETTING
from jal.db.db import JalDB, JalDBError
from jal.db.settings import JalSettings
from jal.widgets.main_window import MainWindow

TODAY = f"jal_auto_{date.today().isoformat()}.tgz"


@pytest.fixture
def folder(prepare_db, tmp_path):
    return tmp_path / Setup.BACKUP_FOLDER


@pytest.fixture
def warnings(monkeypatch):
    shown = []

    def warning(*args, **kwargs):
        shown.append(args[3])
        return QMessageBox.No
    monkeypatch.setattr(QMessageBox, 'warning', warning)
    return shown


@pytest.fixture
def questions(monkeypatch):
    asked = []
    asked_answer = types.SimpleNamespace(asked=asked, answer=QMessageBox.No)

    def question(*args, **kwargs):
        asked.append(args[-3])
        return asked_answer.answer
    monkeypatch.setattr(QMessageBox, 'question', question)
    return asked_answer


def _backups(folder):
    return sorted(x for x in os.listdir(folder) if x != JalBackup.owner_file)


def _probe(value):
    JalDB._exec("INSERT OR REPLACE INTO settings(name, value) VALUES('probe', :value)", [(":value", value)], commit=True)


def _session(action=None, crash=False):
    JalDB.connection().close()
    assert JalDB().init_db().code == JalDBError.NoError
    window = MainWindow(None)
    if action:
        action()
    if crash:
        window.ui.Logs.stopLogging()
    else:
        assert window.close()
    window.deleteLater()


def _probe_in(archive, tmp_path):
    with tarfile.open(archive) as tar:
        (tmp_path / "check.sqlite").write_bytes(tar.extractfile(Setup.DB_PATH).read())
    db = sqlite3.connect(tmp_path / "check.sqlite")
    value = db.execute("SELECT value FROM settings WHERE name='probe'").fetchone()[0]
    db.close()
    return value


def test_backup_is_made_only_after_a_change(folder, tmp_path):
    _session(lambda: _probe('one'))
    assert _backups(folder) == [TODAY]
    assert _probe_in(folder / TODAY, tmp_path) == 'one'
    (folder / TODAY).unlink()
    _session()                                 # nothing but the window layout is saved
    assert _backups(folder) == []
    _session(lambda: _probe('two'))
    _session(lambda: _probe('three'))          # the same day: one file, the last state
    assert _backups(folder) == [TODAY]
    assert _probe_in(folder / TODAY, tmp_path) == 'three'


def test_changes_of_a_crashed_session_are_saved_by_the_next_exit(folder, tmp_path):
    _session()
    (folder / TODAY).unlink()
    _session(lambda: _probe('crashed'), crash=True)
    assert _backups(folder) == []
    _session()
    assert _probe_in(folder / TODAY, tmp_path) == 'crashed'


def test_failure_is_shown_and_retried(folder, tmp_path, warnings):
    _session()
    good = (folder / TODAY).read_bytes()
    missing = tmp_path / "unmounted"
    _session(lambda: JalSettings().setValue(AUTO_BACKUP_FOLDER_SETTING, str(missing)))
    assert len(warnings) == 1 and str(missing) in warnings[0]
    assert not missing.exists()                          # not created, and no other folder is used instead
    assert (folder / TODAY).read_bytes() == good
    missing.mkdir()
    _session()                                           # no change here, but the failed backup is still due
    assert _backups(missing) == [TODAY] and len(warnings) == 1


# The picker is cancelled first, which brings the question back
def test_another_folder_is_chosen_after_a_failure(folder, tmp_path, monkeypatch):
    chosen = tmp_path / "chosen"
    chosen.mkdir()
    picks, asked = ['', str(chosen)], []

    def warning(*args, **kwargs):
        asked.append(args[3])
        return QMessageBox.Yes
    monkeypatch.setattr(QMessageBox, 'warning', warning)
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *args, **kwargs: picks.pop(0))
    _session(lambda: (_probe('mine'), JalSettings().setValue(AUTO_BACKUP_FOLDER_SETTING, "missing")))
    assert len(asked) == 2 and not picks
    assert "The folder doesn't exist: " + str(tmp_path / "missing") in asked[0] and "Errno" not in asked[0]
    assert _backups(chosen) == [TODAY] and _probe_in(chosen / TODAY, tmp_path) == 'mine'
    assert JalSettings().getStr(AUTO_BACKUP_FOLDER_SETTING) == "chosen"     # relative, as it is on the same disk
    _session(lambda: _probe('next'))
    assert len(asked) == 2 and _probe_in(chosen / TODAY, tmp_path) == 'next'


# The new folder is checked for another owner as well
def test_chosen_folder_of_another_database_is_left_alone(folder, tmp_path, monkeypatch, questions):
    shared = _shared_folder(tmp_path, "../other/jal.sqlite\n")
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: QMessageBox.Yes)
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *args, **kwargs: str(shared))
    _session(lambda: JalSettings().setValue(AUTO_BACKUP_FOLDER_SETTING, "missing"))
    assert len(questions.asked) == 1 and (shared / TODAY).read_text() == "theirs"
    assert _backups(folder) == [TODAY]


@pytest.mark.parametrize("fault, message", [("damaged copy", "malformed|Tree|page"), ("failed write", "disk is full")])
def test_failure_keeps_the_earlier_file(folder, monkeypatch, fault, message):
    folder.mkdir()
    (folder / TODAY).write_text("earlier")
    JalSettings().setValue(AUTO_BACKUP_FOLDER_SETTING, str(folder))
    backup = JalBackup(None)
    if fault == "damaged copy":     # the header stays valid, only the check can tell
        with open(backup.file, 'rb') as db:
            data = bytearray(db.read())
        data[4096 * 5:4096 * 20] = b'\xff' * (4096 * 15)
        backup.file = str(folder / "damaged.sqlite")
        (folder / "damaged.sqlite").write_bytes(data)
    else:
        def fail(*args):
            raise OSError("disk is full")
        monkeypatch.setattr(os, 'fsync', fail)
    assert re.search(message, backup.save_automatic())
    assert (folder / TODAY).read_text() == "earlier"
    assert not list(folder.glob("*.tmp"))


def test_missing_database_is_not_replaced_by_an_empty_one(folder, tmp_path):
    backup = JalBackup(None)
    backup.file = str(tmp_path / "gone.sqlite")
    assert backup.save_automatic()
    assert not (tmp_path / "gone.sqlite").exists()


def test_no_backup_after_delete_all(folder):
    _session()
    (folder / TODAY).unlink()
    _session(lambda: JalSettings().setValue("CleanDB", "yes"))
    assert _backups(folder) == []


def test_automatic_backup_can_be_restored(folder, monkeypatch, warnings):
    _session(lambda: _probe('saved'))
    archive = folder / TODAY
    content = archive.read_bytes()
    window = MainWindow(None)
    _probe('lost')
    monkeypatch.setattr(window.backup, 'get_filename', lambda save: setattr(window.backup, 'backup_name', str(archive)))
    monkeypatch.setattr(QMessageBox, 'information', lambda *args, **kwargs: QMessageBox.Ok)
    window.show()
    window.backup.restore()
    window.deleteLater()
    assert archive.read_bytes() == content and not warnings    # closing after a restore writes no backup
    assert JalDB().init_db().code == JalDBError.NoError
    assert JalDB._read("SELECT value FROM settings WHERE name='probe'") == 'saved'


def test_days_to_keep():
    start = date(2019, 3, 10)
    days = [start + timedelta(days=x) for x in range((date(2026, 12, 25) - start).days + 1)]
    expected = {date(2026, 12, x) for x in range(19, 26)}
    expected |= {date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31), date(2026, 4, 30), date(2026, 5, 31),
                 date(2026, 6, 30), date(2026, 7, 31), date(2026, 8, 31), date(2026, 9, 30), date(2026, 10, 31),
                 date(2026, 11, 30)}
    expected |= {date(2022, 12, 31), date(2023, 12, 31), date(2024, 12, 31), date(2025, 12, 31)}
    assert JalBackup.days_to_keep(days) == expected


# Periods without a backup aren't counted, so a long break deletes nothing
def test_days_to_keep_with_gaps():
    days = [date(2015, 5, 1), date(2018, 1, 1), date(2018, 1, 2), date(2024, 7, 7), date(2026, 12, 25)]
    assert JalBackup.days_to_keep(days) == set(days)


# Simulates daily use, as the cleanup sees only what its earlier runs left
def test_cleanup_day_by_day(folder):
    folder.mkdir()
    others = ["jal_v93.sqlite", "my_backup.tgz", "jal_auto_2026-13-45.tgz", "jal_auto_2001-01-01.tgz.old"]
    for name in others:
        (folder / name).write_text("x")
    backup = JalBackup(None)
    days = [date(2021, 1, 1) + timedelta(days=x) for x in range((date(2026, 12, 25) - date(2021, 1, 1)).days + 1)]
    for day in days:
        (folder / f"jal_auto_{day.isoformat()}.tgz").write_text("x")
        backup._remove_outdated(str(folder))
    expected = {f"jal_auto_{x.isoformat()}.tgz" for x in JalBackup.days_to_keep(days)}
    assert set(os.listdir(folder)) == expected | set(others)


@pytest.mark.parametrize("setting, linux, windows", [
    ("../backups", "/data/finance/backups", r"D:\finance\backups"),
    ("..\\backups", "/data/finance/backups", r"D:\finance\backups"),
    ("copies", "/data/finance/jal/copies", r"D:\finance\jal\copies"),
    ("/mnt/usb/jal", "/mnt/usb/jal", ""),
    (r"E:\jal", "", r"E:\jal"),
    ("E:/jal", "", r"E:\jal"),
    (r"\\nas\share\jal", "", r"\\nas\share\jal"),
])
def test_folder_on_every_system(setting, linux, windows):
    assert JalBackup.resolve_folder(setting, "/data/finance/jal", windows=False) == linux
    assert JalBackup.resolve_folder(setting, r"D:\finance\jal", windows=True) == windows


def test_path_of_another_system_is_kept_but_not_used(folder, warnings, caplog):
    foreign = "/mnt/usb/jal" if os.name == 'nt' else r"E:\jal"
    _session(lambda: JalSettings().setValue(AUTO_BACKUP_FOLDER_SETTING, foreign))
    assert _backups(folder) == [TODAY] and not warnings
    assert JalSettings().getStr(AUTO_BACKUP_FOLDER_SETTING) == foreign
    assert len([x for x in caplog.messages if "another operating system" in x]) == 1


def _shared_folder(tmp_path, owner):
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / TODAY).write_text("theirs")
    (shared / JalBackup.owner_file).write_text(owner)
    return shared


def test_folder_of_another_database_is_left_alone(folder, tmp_path, questions, warnings):
    shared = _shared_folder(tmp_path, "../other/jal.sqlite\n")
    _session(lambda: JalSettings().setValue(AUTO_BACKUP_FOLDER_SETTING, "shared"))
    assert len(questions.asked) == 1 and str(tmp_path / "other" / "jal.sqlite") in questions.asked[0]
    assert (shared / TODAY).read_text() == "theirs"
    assert _backups(folder) == [TODAY]
    _session(lambda: _probe('next'))        # asked once only
    assert len(questions.asked) == 1 and not warnings


def test_folder_can_be_taken_over(folder, tmp_path, questions):
    shared = _shared_folder(tmp_path, "../other/jal.sqlite\n")
    questions.answer = QMessageBox.Yes
    _session(lambda: (_probe('mine'), JalSettings().setValue(AUTO_BACKUP_FOLDER_SETTING, "shared")))
    assert _probe_in(shared / TODAY, tmp_path) == 'mine'
    assert (shared / JalBackup.owner_file).read_text() == "../jal.sqlite\n"
    _session(lambda: _probe('next'))
    assert len(questions.asked) == 1 and _probe_in(shared / TODAY, tmp_path) == 'next'


# The same disk under another mount point is the same database, a copy of the file elsewhere is not
def test_owner_is_told_by_the_relative_place(folder, tmp_path):
    for place in ["linux/jal", "windows/jal", "linux/test/jal"]:
        (tmp_path / place).mkdir(parents=True)
        (tmp_path / place / Setup.DB_PATH).write_text("x")
    owners = []
    for db, backups in [("linux/jal", "linux/backups"), ("windows/jal", "windows/backups"),
                        ("linux/test/jal", "linux/backups")]:
        backup = JalBackup(None)
        backup.file = str(tmp_path / db / Setup.DB_PATH)
        owners.append(backup._owner_id(str(tmp_path / backups)))
    assert owners == ["../jal/jal.sqlite", "../jal/jal.sqlite", "../test/jal/jal.sqlite"]
