import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QFileDialog, QMessageBox

from tests.fixtures import project_root
from jal.constants import Setup
from jal.db.db import JalDB, JalDBError, ConfigError
from jal.widgets.ledger_folder import LedgerFolder

CREATE, ANOTHER, EXIT = QMessageBox.AcceptRole, QMessageBox.ActionRole, QMessageBox.RejectRole


# An installed package, a user's data folder and a configuration folder, all of them empty
@pytest.fixture
def places(project_root, tmp_path, monkeypatch):
    package = tmp_path / "site-packages" / "jal"
    package.mkdir(parents=True)
    monkeypatch.setattr(JalDB, 'get_app_path', staticmethod(lambda: str(package) + os.sep))
    monkeypatch.setattr(JalDB, 'user_data_folder', staticmethod(lambda: str(tmp_path / "data" / "jal")))
    monkeypatch.setattr(JalDB, 'ini_file', staticmethod(lambda: str(tmp_path / "config" / "jal.ini")))
    monkeypatch.setattr(JalDB, 'get_db_path', staticmethod(JalDB._find_db_path))
    return tmp_path


@pytest.fixture
def user(monkeypatch):
    class User:
        answers, picks, shown, errors = [], [], [], []

    User.answers, User.picks, User.shown, User.errors = [], [], [], []
    monkeypatch.setattr(LedgerFolder, '_show', classmethod(lambda cls, x: User.shown.append(x) or User.answers.pop(0)))
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *args: User.picks.pop(0))
    monkeypatch.setattr(QMessageBox, 'critical', lambda *args: User.errors.append(args[-1]))
    return User


def test_order_of_places(places):
    package = places / "site-packages"
    assert JalDB.get_db_path() == str(places / "data" / "jal" / Setup.DB_PATH)
    (package / "setup.py").touch()                          # a source tree keeps its ledger inside
    assert JalDB.get_db_path() == str(package / "jal" / Setup.DB_PATH)
    (package / "setup.py").unlink()
    (package / "jal" / Setup.DB_PATH).touch()               # ... and so does a ledger of an earlier version
    (places / "data" / "jal").mkdir(parents=True)
    (places / "data" / "jal" / Setup.DB_PATH).touch()
    assert JalDB.get_db_path() == str(package / "jal" / Setup.DB_PATH)
    JalDB.set_ini_database_path("/some/folder")
    assert JalDB.get_db_path() == os.path.join("/some/folder", Setup.DB_PATH)


@pytest.mark.parametrize("folder", ["/home/Анна/Мои документы", "/data/100%/jal", "/data/%(x)s"])
def test_ini_keeps_any_path(places, folder):
    JalDB.set_ini_database_path("/old")
    JalDB.set_ini_database_path(folder)
    assert JalDB._ini_database_path(JalDB.ini_file()) == folder


def test_ini_with_a_byte_order_mark(places):
    os.makedirs(places / "config")
    (places / "config" / "jal.ini").write_text("[main]\ndatabase_path=/данные\n", encoding='utf-8-sig')
    assert JalDB._ini_database_path(JalDB.ini_file()) == "/данные"


def test_new_ledger_in_the_proposed_folder(places, project_root, user, monkeypatch):
    user.answers = [CREATE]
    assert LedgerFolder.confirm()
    assert user.shown == [str(places / "data" / "jal")] and not os.path.exists(JalDB.ini_file())
    assert (places / "data" / "jal").is_dir()
    monkeypatch.setattr(JalDB, 'get_app_path', staticmethod(lambda: os.path.join(project_root, "jal") + os.sep))
    assert JalDB().init_db(db_file=os.path.join(JalDB.user_data_folder(), Setup.DB_PATH)).code == JalDBError.NoError
    JalDB.connection().close()
    monkeypatch.undo()
    assert (places / "data" / "jal" / Setup.DB_PATH).stat().st_size > 0


def test_another_folder_is_remembered(places, user):
    first, second = places / "first", places / "second"
    first.mkdir()
    second.mkdir()
    user.answers, user.picks = [ANOTHER, ANOTHER, ANOTHER, CREATE], [str(first), "", str(second)]   # "" - cancelled
    assert LedgerFolder.confirm()
    assert user.shown[1:] == [str(first), str(first), str(second)]
    assert JalDB.get_db_path() == str(second / Setup.DB_PATH)
    (second / Setup.DB_PATH).touch()
    assert LedgerFolder.confirm() and len(user.shown) == 4     # not asked any more


def test_exit_changes_nothing(places, user):
    (places / "other").mkdir()
    user.answers, user.picks = [ANOTHER, EXIT], [str(places / "other")]
    assert not LedgerFolder.confirm()
    assert not os.path.exists(JalDB.ini_file()) and not (places / "data").exists()


def test_unusable_folder_is_not_remembered(places, user):
    user.answers, user.picks = [ANOTHER, CREATE, EXIT], [str(places / "gone")]
    assert not LedgerFolder.confirm()
    assert len(user.errors) == 1 and not os.path.exists(JalDB.ini_file())


def test_when_nothing_is_asked(places, user):
    package = places / "site-packages"
    (package / "setup.py").touch()
    assert LedgerFolder.confirm()                    # a source tree
    (package / "setup.py").unlink()
    (package / "jal" / Setup.DB_PATH).touch()
    assert LedgerFolder.confirm()                    # a ledger of an earlier version
    JalDB.set_ini_database_path(str(places / "unmounted"))
    assert LedgerFolder.confirm()                    # init_db() reports it
    (places / "config" / "jal.ini").write_text("broken")
    assert LedgerFolder.confirm()                    # the same
    assert user.shown == []


def test_folder_of_ini_without_a_ledger(places, user):
    (places / "empty").mkdir()
    JalDB.set_ini_database_path(str(places / "empty"))
    user.answers = [CREATE]
    assert LedgerFolder.confirm() and user.shown == [str(places / "empty")]


# The real window: which folder it names and what each button means
@pytest.mark.parametrize("exists", [False, True])
def test_window(places, monkeypatch, exists):
    if exists:
        (places / Setup.DB_PATH).touch()
    roles = []
    for number in range(3):
        def press(window):
            assert str(places) in window.informativeText()
            assert ("will be opened" in window.text()) == exists
            window.buttons()[[window.buttonRole(x) for x in window.buttons()].index((CREATE, ANOTHER, EXIT)[number])].click()
        monkeypatch.setattr(QMessageBox, 'exec', press)
        monkeypatch.setattr(QMessageBox, 'clickedButton', lambda window: window.buttons()[
            [window.buttonRole(x) for x in window.buttons()].index((CREATE, ANOTHER, EXIT)[number])])
        roles.append(LedgerFolder._show(str(places)))
    assert roles == [CREATE, ANOTHER, EXIT]
