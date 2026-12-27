import io
import os
import tarfile
import pytest
from shutil import copyfile
from configparser import Error as ConfigError
import sqlite3
from decimal import Decimal
from datetime import datetime, timezone

from PySide6.QtCore import QLocale

from tests.fixtures import project_root
from jal.constants import Setup, JalGlobals
from jal.db.db import JalDB, JalDBError
from jal.db.settings import JalSettings
from jal.db.asset import JalAsset
from jal.widgets.delegates import FloatDelegate
from jal.db.helpers import localize_decimal, localize_amount, localize_compact_amount, round_half_up
from jal.widgets.helpers import is_english
from jal.db.backup_restore import JalBackup
from tests.helpers import pop2minor_digits, d2t, d2dt, dt2t


# ----------------------------------------------------------------------------------------------------------------------
# localize_decimal() formats according to the system locale, and the expectations below - a comma decimal point and
# a non-breaking space between thousands - are the Russian conventions. Without pinning the locale this test asserts
# the machine it happens to run on: it passes for a developer with a Russian locale and fails under C/English ones,
# where the separators are '.' and ','. The locale is set explicitly so the test states what it actually verifies.
@pytest.fixture
def russian_locale():
    saved = QLocale()
    QLocale.setDefault(QLocale(QLocale.Russian, QLocale.Russia))
    JalGlobals.init_values()
    yield
    QLocale.setDefault(saved)
    JalGlobals.init_values()


def test_number_formatting(russian_locale):
    assert localize_decimal(Decimal('123.123')) == '123,123'
    assert localize_decimal(Decimal('123.123'), percent=True) == '12\xa0312,3'
    assert localize_decimal(Decimal('1234567890.123456789'), precision=5) == '1\xa0234\xa0567\xa0890,12346'
    assert localize_decimal(Decimal('1234567890.12345678900')) == '1\xa0234\xa0567\xa0890,123456789'
    assert localize_decimal(Decimal('1.234567'), precision=3) == '1,235'
    assert localize_decimal(Decimal('123.1234567'), precision=5) == '123,12346'
    assert localize_decimal(Decimal('1234.123'), precision=5) == '1\xa0234,12300'
    assert localize_decimal(Decimal('120')) == '120'
    assert localize_decimal(Decimal('13000')) == '13\xa0000'
    assert localize_decimal(Decimal('-1.23E-8')) == '-0,0000000123'
    assert localize_decimal(Decimal('9.76E-8'), sign=True) == '+0,0000000976'
    assert localize_decimal(Decimal('-321.0')) == '-321'
    assert localize_decimal(Decimal('3.285'), precision=2) == '3,29'      # a half rounds up, as in tax reports
    assert localize_decimal(Decimal('-0.025'), precision=2) == '-0,03'
    assert localize_decimal(Decimal('123.5'), precision=0) == '124'
    assert localize_decimal(Decimal('1234.4'), precision=0) == '1\xa0234'


# An amount whose kind isn't fixed by the account it belongs to keeps the digits it really has: at least the two of
# a money sum, at most Setup.MAX_AMOUNT_PRECISION - and in full when rounding to that maximum would show a non-zero
# amount as zero.
def test_amount_formatting(russian_locale):
    assert localize_amount(Decimal('1000')) == '1\xa0000,00'          # a round sum still looks like money
    assert localize_amount(Decimal('1234.5')) == '1\xa0234,50'
    assert localize_amount(Decimal('0.00043')) == '0,00043'           # ... and a small quantity is not '0,00'
    assert localize_amount(Decimal('0.15468900016691433')) == '0,15468900'    # capped, not spelled out to 18 digits
    assert localize_amount(Decimal('-2.5')) == '-2,50'
    assert localize_amount(Decimal('0')) == '0,00'
    # Below the cap: showing it as zero would state something false, so the whole number is spelled out
    assert localize_amount(Decimal('1E-18')) == '0,000000000000000001'
    assert localize_amount(Decimal('0.000000004')) == '0,000000004'
    # The bounds are arguments, so a caller that knows the precision it wants can say so
    assert localize_amount(Decimal('1.23456'), minimum=0, maximum=2) == '1,23'
    assert localize_amount(Decimal('7'), minimum=0, maximum=2) == '7'
    assert localize_amount(None) == '' and localize_amount(Decimal('NaN')) == Setup.NULL_VALUE


# An amount that two decimals show as zero is written with the count of its zeros, so that a gas fee of
# 0.00000021 ETH is neither '0,00' nor a wall of zeros in a column of money sums.
def test_compact_amount_formatting(russian_locale):
    assert localize_compact_amount(Decimal('0.00000021')) == '0,0₆21'
    assert localize_compact_amount(Decimal('-0.0000123456')) == '-0,0₄12'
    assert localize_compact_amount(Decimal('0.004')) == '0,0₂40'   # both digits kept, so the width is fixed
    assert localize_compact_amount(Decimal('9.99E-7')) == '0,0₅10'  # rounding up carries into fewer zeros
    assert localize_compact_amount(Decimal('1E-18')) == '0,0₁₇10'   # a count of two digits
    assert localize_compact_amount(Decimal('0.00000021'), sign=True) == '+0,0₆21'
    assert localize_compact_amount(Decimal('0.0000004'), digits=3) == '0,0₆400'
    # An amount that two decimals do show is formatted exactly as it was before
    assert localize_compact_amount(Decimal('1234.5678')) == '1\xa0234,57'
    assert localize_compact_amount(Decimal('-2.5'), sign=True) == '-2,50'
    assert localize_compact_amount(Decimal('0')) == '0,00'
    assert localize_compact_amount(Decimal('0.0051')) == '0,01'  # it rounds to a visible amount, so it stays plain
    assert localize_compact_amount(None) == '' and localize_compact_amount(Decimal('NaN')) == Setup.NULL_VALUE


# Quantity columns: the fixed-decimals one rounds what it can show, the one with a tail never loses a digit
def test_compact_quantity_columns(russian_locale):
    fixed = FloatDelegate(6, allow_tail=False, empty_zero=True, compact=True)
    tail = FloatDelegate(0, allow_tail=True, compact=True)
    for value, fixed_text, tail_text in (('1E-18', '0,0₁₇10', '0,0₁₇1'), ('-1.2345E-10', '-0,0₉12', '-0,0₉12345'),
                                         ('0.00000001', '0,0₇10', '0,00000001'), ('0.0000006', '0,000001', '0,0000006'),
                                         ('1.5', '1,500000', '1,5'), ('0', '', '0')):
        assert fixed.displayText(value, None) == fixed_text
        assert tail.displayText(value, None) == tail_text
    assert FloatDelegate(2, allow_tail=False).displayText('1E-18', None) == '0,00'   # money columns keep their look


def test_round_half_up():
    assert round_half_up(Decimal('3.285')) == Decimal('3.29')      # round() would give 3.28
    assert round_half_up(Decimal('0.025')) == Decimal('0.03')
    assert round_half_up(Decimal('-3.285')) == Decimal('-3.29')    # a half goes away from zero
    assert round_half_up(Decimal('3.28499')) == Decimal('3.28')
    assert round_half_up(Decimal('1.5'), 0) == Decimal('2')


def test_helpers():
    assert pop2minor_digits(12345) == (45, 123)
    assert d2t(230107) == 1673049600
    assert d2dt(240501) == datetime(2024, 5, 1, tzinfo=timezone.utc)
    assert dt2t(1806212020) == 1529612400
    assert is_english("asdfAF12!@#") == True
    assert is_english("asdfБF12!@#") == False
    assert is_english("asгfAF12!@#") == False


# ----------------------------------------------------------------------------------------------------------------------
def test_db_creation(tmp_path, project_root):
    # Prepare environment
    os.environ['JAL_TEST_PATH'] = str(tmp_path)
    src_path = project_root + os.sep + 'jal' + os.sep + Setup.INIT_SCRIPT_PATH
    target_path = str(tmp_path) + os.sep + Setup.INIT_SCRIPT_PATH
    copyfile(src_path, target_path)

    error = JalDB().init_db()

    # Check that sqlite db file was created
    result_path = str(tmp_path) + os.sep + Setup.DB_PATH
    assert os.path.exists(result_path)
    assert os.path.getsize(result_path) > 0
    assert error.code == JalDBError.NoError
    # Verify db encoding
    assert JalAsset(1).name() == 'Российский Рубль'

    # Clean up db
    JalDB.connection().close()
    os.remove(target_path)  # Clean db init script
    os.remove(JalSettings.path(JalSettings.PATH_DB_FILE))  # Clean db file


def test_ini_file(tmp_path, monkeypatch):
    ini_file = str(tmp_path / Setup.INI_FILE)
    with open(ini_file, 'w') as ini:
        ini.write("[main]\ndatabase_path = /some/folder\n")
    assert JalDB._ini_database_path(ini_file) == "/some/folder"

    for content in ["[main]\n", "[other]\ndatabase_path = /some/folder\n", "database_path = /some/folder\n"]:
        with open(ini_file, 'w') as ini:
            ini.write(content)
        with pytest.raises(ConfigError) as failure:
            JalDB._ini_database_path(ini_file)
        assert ini_file in str(failure.value)

    # A broken jal.ini aborts the start-up with an error instead of an exception
    monkeypatch.setattr(JalDB, 'get_db_path', staticmethod(lambda: JalDB._ini_database_path(ini_file)))
    error = JalDB().init_db()
    assert error.code == JalDBError.DbInitFailure
    assert ini_file in error.details


def test_invalid_backup(tmp_path, project_root):
    # Prepare environment
    os.environ['JAL_TEST_PATH'] = str(tmp_path)
    src_path = project_root + os.sep + 'jal' + os.sep + Setup.INIT_SCRIPT_PATH
    target_path = str(tmp_path) + os.sep + Setup.INIT_SCRIPT_PATH
    copyfile(src_path, target_path)
    JalDB().init_db()

    invalid_backup = JalBackup(None)
    invalid_backup.backup_name = project_root + os.sep + "tests" + os.sep + "test_data" + os.sep + "invalid_backup.tgz"
    assert not invalid_backup.validate_backup()

    # Clean up db
    JalDB.connection().close()
    os.remove(target_path)  # Clean db init script
    os.remove(JalSettings.path(JalSettings.PATH_DB_FILE))  # Clean db file


def test_backup_load(tmp_path, project_root):
    # Prepare environment
    os.environ['JAL_TEST_PATH'] = str(tmp_path)
    src_path = project_root + os.sep + 'jal' + os.sep + Setup.INIT_SCRIPT_PATH
    target_path = str(tmp_path) + os.sep + Setup.INIT_SCRIPT_PATH
    copyfile(src_path, target_path)
    JalDB().init_db()

    # Here backup is created without parent window - need to use with care of 'file' member variable
    db_file_name = str(tmp_path) + os.sep + Setup.DB_PATH
    backup = JalBackup(None)
    backup.backup_name = project_root + os.sep + "tests" + os.sep + "test_data" + os.sep + "deals_set.tgz"

    assert backup.validate_backup()
    # Check validation
    assert backup._backup_label_date == '2021/01/01 00:00:00+0300'

    JalDB.connection().close()    # as JalBackup.restore() does: Windows doesn't replace an open file
    assert backup.do_restore()

    # Check restoration
    db = sqlite3.connect(db_file_name)
    cursor = db.cursor()
    cursor.execute("SELECT COUNT(*) FROM settings")
    assert cursor.fetchone()[0] == 7
    db.close()

    # Clean up db
    JalDB.connection().close()
    os.remove(target_path)  # Clean db init script
    os.remove(JalSettings.path(JalSettings.PATH_DB_FILE))  # Clean db file


def _make_backup(path, members):
    with tarfile.open(path, "w:gz") as tar:
        for name, kind, value in members:
            info = tarfile.TarInfo(name)
            if kind == 'file':
                info.size = len(value)
                tar.addfile(info, io.BytesIO(value))
            else:
                info.type = {'symlink': tarfile.SYMTYPE, 'hardlink': tarfile.LNKTYPE, 'dir': tarfile.DIRTYPE}[kind]
                info.linkname = value
                tar.addfile(info)


_LABEL = ('label', 'file', b"JAL SQLITE backup. Created: 2026/11/25 10:00:00+0000")
_DB = (Setup.DB_PATH, 'file', b"SQLite format 3\x00" + b"\x00" * 84)


@pytest.mark.parametrize("bad_members", [
    [_LABEL, (Setup.DB_PATH, 'symlink', '{victim}'), (Setup.DB_PATH, 'file', b"PWNED")],
    [_LABEL, (Setup.DB_PATH, 'symlink', '{victim}')],
    [_LABEL, (Setup.DB_PATH, 'hardlink', '{victim}')],
    [_LABEL, (Setup.DB_PATH, 'dir', '')],
    [_LABEL, _DB, _DB],
    [_LABEL, _DB, ('extra', 'file', b"x")],
    [_LABEL, (Setup.DB_PATH, 'file', b"not a database")],
    [_LABEL],
], ids=["symlink+file", "symlink", "hardlink", "directory", "duplicate", "extra", "not-sqlite", "no-db"])
def test_malicious_backup(tmp_path, monkeypatch, bad_members):
    os.environ['JAL_TEST_PATH'] = str(tmp_path)
    # Emulate Python <= 3.13 where tarfile extracts links without any filter
    if hasattr(tarfile, 'fully_trusted_filter'):
        monkeypatch.setattr(tarfile.TarFile, 'extraction_filter', staticmethod(tarfile.fully_trusted_filter), raising=False)
    victim = tmp_path / "victim.txt"
    victim.write_text("original")
    ledger = tmp_path / "ledger.sqlite"
    ledger.write_bytes(b"ledger")
    members = [(n, k, v.format(victim=victim) if isinstance(v, str) else v) for n, k, v in bad_members]
    _make_backup(tmp_path / "bad.tgz", members)

    backup = JalBackup(None)
    backup.backup_name = str(tmp_path / "bad.tgz")
    backup.file = str(ledger)
    assert not backup.validate_backup()
    assert not backup.do_restore()
    assert victim.read_text() == "original"
    assert not ledger.is_symlink() and ledger.read_bytes() == b"ledger"
    assert sorted(os.listdir(tmp_path)) == ["bad.tgz", "ledger.sqlite", "victim.txt"]


def test_backup_restore_roundtrip(tmp_path):
    os.environ['JAL_TEST_PATH'] = str(tmp_path)
    _make_backup(tmp_path / "good.tgz", [_LABEL, _DB])
    backup = JalBackup(None)
    backup.backup_name = str(tmp_path / "good.tgz")
    backup.file = str(tmp_path / "ledger.sqlite")
    assert backup.validate_backup()
    assert backup.do_restore()
    assert (tmp_path / "ledger.sqlite").read_bytes() == _DB[2]
    assert sorted(os.listdir(tmp_path)) == ["good.tgz", "ledger.sqlite"]
