import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import subprocess
import sys
import types

import pytest
from PySide6.QtWidgets import QMessageBox

from tests.fixtures import project_root
from jal.constants import Setup
from jal.db.db import JalDB
from jal.widgets.ledger_lock import LedgerLock

HOLDER = "import sys, time; from PySide6.QtCore import QLockFile; lock = QLockFile(sys.argv[1]); " \
         "print(lock.tryLock(0), flush=True); time.sleep(60)"


@pytest.fixture
def ledger(project_root, tmp_path, monkeypatch):
    monkeypatch.setattr(JalDB, 'get_db_path', staticmethod(lambda: str(tmp_path / Setup.DB_PATH)))
    return tmp_path / Setup.DB_PATH


@pytest.fixture
def messages(monkeypatch):
    box = types.SimpleNamespace(shown=[], answer=QMessageBox.No)
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args: box.shown.append(args[2]) or box.answer)
    return box


@pytest.fixture
def other_jal(ledger):
    process = subprocess.Popen([sys.executable, "-c", HOLDER, str(ledger) + LedgerLock.SUFFIX], stdout=subprocess.PIPE)
    assert process.stdout.readline().strip() == b"True"
    yield process
    process.kill()
    process.wait()
    process.stdout.close()


def _lock_of_another_computer(ledger):
    lock = ledger.with_name(ledger.name + LedgerLock.SUFFIX)
    lock.write_text("4242\npython\nold-laptop\nabc\ndef\n")
    os.utime(lock, (1, 1))     # its age tells nothing: JAL may be open for days
    return lock


def test_lock_lives_as_long_as_the_session(ledger, messages):
    lock = LedgerLock()
    assert lock.acquire()
    assert os.path.exists(str(ledger) + LedgerLock.SUFFIX)
    lock.release()
    assert os.listdir(ledger.parent) == [] and not messages.shown


def test_second_window_is_refused(ledger, messages, other_jal):
    assert not LedgerLock().acquire()
    assert len(messages.shown) == 1
    assert str(ledger) in messages.shown[0] and str(other_jal.pid) in messages.shown[0]


def test_link_to_the_same_ledger_is_refused(ledger, messages, other_jal, tmp_path, monkeypatch):
    ledger.touch()
    (tmp_path / "linked").mkdir()
    try:
        os.symlink(ledger, tmp_path / "linked" / Setup.DB_PATH)
    except OSError:
        pytest.skip("Links aren't allowed here")
    monkeypatch.setattr(JalDB, 'get_db_path', staticmethod(lambda: str(tmp_path / "linked" / Setup.DB_PATH)))
    assert not LedgerLock().acquire()


def test_other_ledgers_are_not_affected(ledger, messages, other_jal, tmp_path, monkeypatch):
    (tmp_path / "other").mkdir()
    monkeypatch.setattr(JalDB, 'get_db_path', staticmethod(lambda: str(tmp_path / "other" / Setup.DB_PATH)))
    assert LedgerLock().acquire() and not messages.shown


def test_lock_of_a_crashed_session_is_replaced(ledger, messages, other_jal):
    other_jal.kill()
    other_jal.wait()
    assert os.path.exists(str(ledger) + LedgerLock.SUFFIX)
    assert LedgerLock().acquire() and not messages.shown


@pytest.mark.parametrize("answer", [QMessageBox.No, QMessageBox.Yes])
def test_another_computer_is_asked_about(ledger, messages, answer):
    lock_file = _lock_of_another_computer(ledger)
    messages.answer = answer
    lock = LedgerLock()
    assert lock.acquire() == (answer == QMessageBox.Yes)
    assert len(messages.shown) == 1 and "old-laptop" in messages.shown[0]
    assert ("old-laptop" in lock_file.read_text()) == (answer == QMessageBox.No)
    lock.release()


# The place is wrong, which init_db() reports; there is no second JAL to blame
def test_missing_folder_is_not_a_lock(ledger, messages, monkeypatch, tmp_path):
    monkeypatch.setattr(JalDB, 'get_db_path', staticmethod(lambda: str(tmp_path / "gone" / Setup.DB_PATH)))
    assert LedgerLock().acquire() and not messages.shown
