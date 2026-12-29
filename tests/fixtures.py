import json
import pytest
import os
from shutil import copyfile
from PySide6.QtCore import Qt, QEvent
from PySide6.QtWidgets import QApplication
from PySide6.QtSql import QSqlDatabase

from jal.constants import Setup, PredefinedCategory, PredefinedAsset
from jal.db.db import JalDB, JalDBError
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.asset import JalAsset
from jal.db.symbol import JalSymbol
from jal.db.icon import JalIcons
from jal.db.settings import JalSettings
from jal.db.token_blacklist import JalTokenBlacklist
from jal.db.residence import JalResidence
from jal.widgets.helpers import DateFormat, forget_columns
import jal.net.moex
from jal.net.web_request import WebRequest
from tests.helpers import d2t, dt2t, create_assets, create_actions, create_dividends


@pytest.fixture
def project_root() -> str:
    # Application object should exist before QSqlDatabase otherwise it will end up with Segmentation fault
    if not QApplication.instance():
        app = QApplication([])
    else:
        app = QApplication.instance()
    yield os.path.dirname(os.path.abspath(os.path.dirname(__file__)))


@pytest.fixture
def data_path(project_root) -> str:
    yield project_root + os.sep + "tests" + os.sep + "test_data" + os.sep


# Serves recorded MOEX answers, keyed by url + sorted query, so lookups need no network and don't flap with live data.
# A request that isn't recorded in moex.json fails with KeyError.
@pytest.fixture
def moex_recorded(data_path, monkeypatch):
    with open(data_path + "moex.json", 'r', encoding='utf-8') as f:
        answers = json.load(f)

    class RecordedRequest:
        GET = 1
        wait_for = staticmethod(WebRequest.wait_for)   # the real wait and parsing, over this stand-in
        json = WebRequest.json

        def __init__(self, _operation, url, params=None):
            query = '&'.join(f"{k}={v}" for k, v in sorted(params.items())) if params else ''
            self._data = json.dumps(answers[url + ('?' + query if query else '')])

        def wait(self, _deadline=None):
            return True

        def data(self):
            return self._data

    monkeypatch.setattr(jal.net.moex, "WebRequest", RecordedRequest)


# Deletes the windows a test left behind. Otherwise Python's garbage collector does it at a random moment of a later
# test, in an order that Qt may crash on.
def delete_windows():
    for widget in QApplication.topLevelWidgets():
        if widget.parent() is None and widget.windowType() != Qt.Popup:   # a popup is deleted by what it belongs to
            widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.fixture
def prepare_db(project_root, tmp_path, data_path):
    # Prepare environment
    os.environ['JAL_TEST_PATH'] = str(tmp_path)
    src_path = project_root + os.sep + 'jal' + os.sep + Setup.INIT_SCRIPT_PATH
    target_path = str(tmp_path) + os.sep + Setup.INIT_SCRIPT_PATH
    copyfile(src_path, target_path)

    # Application object should exist before QSqlDatabase otherwise it will end up with Segmentation fault
    if not QApplication.instance():
        app = QApplication([])
    else:
        app = QApplication.instance()

    # Activate db connection
    forget_columns()          # the column widths of the tables that were open before
    error = JalDB().init_db()
    assert error.code == JalDBError.NoError
    db = QSqlDatabase.database(Setup.DB_CONNECTION)
    assert db.isValid()
    language = JalSettings().getLanguage()
    assert language == "en"

    yield

    delete_windows()
    del db
    QSqlDatabase.database(Setup.DB_CONNECTION, open=False).close()   # a test may have opened the database anew
    os.remove(target_path)  # Clean db init script
    os.remove(JalSettings.path(JalSettings.PATH_DB_FILE))  # Clean db file


@pytest.fixture
def prepare_db_ledger(prepare_db):
    account = JalAccountCreator(currency_id=1, number='N/A', name='Wallet', investing=0).commit()
    assert account.id() == 1


@pytest.fixture
def prepare_db_ibkr(prepare_db):
    account = JalAccountCreator(currency_id=2, number='U7654321', name='Inv. Account', investing=1,
                                organization=1, precision=10).commit()
    assert account.id() == 1
    test_assets = [
        ('VUG', 'Growth ETF', '', 2, PredefinedAsset.ETF, 0),  # ID = 4
        ('EDV', 'VANGUARD EXTENDED DUR TREAS', '', 2, PredefinedAsset.ETF, 0),  # ID = 5
        ('ZROZ', '', 'US72201R8824', 2, PredefinedAsset.ETF, 0)  # ID = 6
    ]
    create_assets(test_assets, data=[(5, 'cusip', "921910709")])
    dividends = [
        (dt2t(1806212020), 1, 5, 16.76, 1.68, "EDV (US9219107094) CASH DIVIDEND USD 0.8381 (Ordinary Dividend)"),
        (dt2t(1808072020), 1, 5, 20.35, 2.04, "EDV(US9219107094) CASH DIVIDEND 0.10175000 USD PER SHARE (Ordinary Dividend)")
    ]
    create_dividends(dividends)
    yield


@pytest.fixture
def prepare_db_fifo(prepare_db):
    account = JalAccountCreator(currency_id=2, number='U7654321', name='Inv. Account', investing=1,
                                organization=1).commit()
    assert account.id() == 1
    create_actions([(d2t(201101), 1, 1, [(PredefinedCategory.Income, 10000.0)])])  # starting balance


@pytest.fixture
def prepare_db_moex(prepare_db):   # Create assets in database to be updated from www.moex.com
    test_assets = [
        ('SBER', '', 'RU0009029540', 1, PredefinedAsset.Stock, 0),   # asset ID 4 - > 7
        ('SiZ1', 'Si-12.11 Контракт на курс доллар-рубль', '', 1, PredefinedAsset.Derivative, 0),
        ('SU26238RMFS4', '', 'RU000A1038V6', 1, PredefinedAsset.Bond, 0),
        ('МКБ 1P2', '', 'RU000A1014H6', 1, PredefinedAsset.Bond, 0),
        ('AFLT', 'АО Аэрофлот', 'RU0009062285', 1, PredefinedAsset.Stock, 0)
    ]
    create_assets(test_assets)
    yield

@pytest.fixture
def prepare_db_taxes(prepare_db):
    account = JalAccountCreator(currency_id=2, number='U7654321', name='Inv. Account', investing=1,
                                organization=1, country='us', precision=3).commit()
    assert account.id() == 1
    yield
