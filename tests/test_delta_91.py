import sqlparse

from tests.fixtures import project_root, data_path, prepare_db
from jal.constants import AccountData, ImportIdentity
from jal.db.account import JalAccountCreator
from jal.db.db import JalDB

_MIGRATION_FROM = "-- IMPORT IDENTITY:"
_MIGRATION_TO = "-- Set new DB schema version"


def _run_migration(project_root):
    with open(project_root + "/jal/updates/jal_delta_91.sql", encoding='utf-8') as delta:
        text = delta.read()
    for statement in sqlparse.split(text[text.index(_MIGRATION_FROM):text.index(_MIGRATION_TO)]):
        if not sqlparse.format(statement, strip_comments=True).strip():
            continue
        assert JalDB._exec(statement.strip(), commit=True) is not None, f"Migration statement failed: {statement}"


def _import_ids() -> list:
    return JalDB._read_to_list("SELECT account_id, value FROM account_data WHERE datatype=:import_id ORDER BY account_id",
                               [(":import_id", AccountData.ImportId)])


def _setting(name: str, value) -> None:
    JalDB._exec("INSERT OR REPLACE INTO settings (name, value) VALUES (:name, :value)",
                [(":name", name), (":value", value)], commit=True)


# Each of the three settings becomes the identity of the account it names; the settings are gone afterwards
def test_delta_91_moves_settings(prepare_db, project_root):
    current = JalAccountCreator(1, "R1", name="Revolut").id()
    savings = JalAccountCreator(1, "R2", name="Revolut savings").id()
    broker = JalAccountCreator(1, "T1", name="Trading 212").id()
    _setting('RevolutCurrentAccount', current)
    _setting('RevolutDepositAccount', savings)
    _setting('Trading212Account', broker)

    _run_migration(project_root)

    assert _import_ids() == [[current, str(ImportIdentity.RevolutCurrent)],
                             [savings, str(ImportIdentity.RevolutDeposit)],
                             [broker, str(ImportIdentity.Trading212)]]
    assert JalDB._read("SELECT COUNT(*) FROM settings WHERE name IN "
                       "('RevolutCurrentAccount', 'RevolutDepositAccount', 'Trading212Account')") == 0


# A setting left at 0 or naming a deleted account writes nothing
def test_delta_91_skips_unset_and_missing(prepare_db, project_root):
    _setting('RevolutCurrentAccount', 0)
    _setting('Trading212Account', 99999)

    _run_migration(project_root)

    assert _import_ids() == []
    assert JalDB._read("SELECT COUNT(*) FROM settings WHERE name IN ('RevolutCurrentAccount', 'Trading212Account')") == 0
