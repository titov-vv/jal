import re
from pathlib import Path

import pytest
from PySide6.QtWidgets import QFileDialog, QMessageBox

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_actions
from jal.db.account import JalAccountCreator
from jal.db.backup_restore import JalBackup
from jal.db.ledger import Ledger
from jal.db.settings import JalSettings
from jal.widgets.database_questions import create_backup, rebuild_is_confirmed, restore_backup


# The database package shows no windows, paints nothing and doesn't depend on the packages above it
def test_the_database_package_is_free_of_the_interface(project_root):
    forbidden = re.compile(r"^\s*(from|import) (PySide6\.QtGui|jal\.(widgets|models|reports|net|ui|data_import|data_export))\b"
                           r"|^\s*from PySide6\.QtWidgets import (?!QApplication$)", re.MULTILINE)
    found = {x.name for x in Path(project_root, 'jal', 'db').rglob('*.py') if forbidden.search(x.read_text(encoding='utf-8'))}
    assert found == {'db.py'}     # the message box of JalSqlError


@pytest.fixture
def long_rebuild(prepare_db, monkeypatch):
    monkeypatch.setattr(Ledger, 'SILENT_REBUILD_THRESHOLD', 0)
    monkeypatch.setattr(Ledger, '_confirm_rebuild', None)
    monkeypatch.setattr(Ledger, '_rebuild_since', lambda self, *args: rebuilt.append(args) or original(self, *args))
    JalAccountCreator(currency_id=2, number="", name="Wallet", organization=1).commit()
    create_actions([(d2t(210101), 1, 1, [(5, -100.0)])])
    return rebuilt


original, rebuilt = Ledger._rebuild_since, []


@pytest.fixture(autouse=True)
def nothing_rebuilt():
    rebuilt.clear()


@pytest.mark.parametrize("answer, done", [(QMessageBox.Yes, 1), (QMessageBox.No, 0)])
def test_a_long_rebuild_is_confirmed(long_rebuild, monkeypatch, answer, done):
    asked = []
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: asked.append(args[3]) or answer)
    Ledger.ask_before_rebuild(rebuild_is_confirmed)
    Ledger().rebuild()
    assert len(asked) == 1 and asked[0].startswith("1 operations require rebuild")
    assert len(long_rebuild) == done
    assert JalSettings().getInt('RebuildDB') == 1 - done     # a declined rebuild is offered again at the next start


def test_nothing_is_asked_without_an_interface(long_rebuild, monkeypatch):
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: pytest.fail("a question was asked"))
    Ledger().rebuild()
    assert len(long_rebuild) == 1


@pytest.mark.parametrize("typed, saved", [('mine', 'mine.tgz'), ('mine.tgz', 'mine.tgz'), ('', None)])
def test_a_backup_is_saved_where_asked(prepare_db, tmp_path, monkeypatch, typed, saved):
    monkeypatch.setattr(QFileDialog, 'getSaveFileName',
                        lambda *args, **kwargs: (str(tmp_path / typed) if typed else '', args[3]))
    create_backup(JalBackup())
    assert [x.name for x in tmp_path.glob('mine*')] == ([saved] if saved else [])


def test_a_wrong_backup_changes_nothing(prepare_db, tmp_path, monkeypatch):
    archive = tmp_path / 'wrong.tgz'
    archive.write_bytes(b'not an archive')
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *args, **kwargs: (str(archive), ''))
    backup = JalBackup()
    restore_backup(backup, None)      # it would fail on closing the window if anything was restored
    assert not backup.restored
    assert JalSettings().getInt('SchemaVersion') > 0
