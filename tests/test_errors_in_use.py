import logging
from decimal import Decimal

import pytest
from PySide6.QtWidgets import QMessageBox

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from tests.helpers import create_stocks, create_trades, d2t
from jal.models.asset_models import SymbolsListModel
from jal.models.common_models import PeerTreeModel
from jal.db.db import JalDB, JalQueryError
from jal.db.ledger import Ledger
from jal.db.operations import LedgerError, Trade
from jal.db.settings import JalSettings
from jal.widgets.database_questions import rebuild_is_confirmed

SHARE = 4
FIRST, SECOND = d2t(220101), d2t(220102)


# Errors are handled as they are for a user; 'shown' collects the texts of message boxes
@pytest.fixture
def shown(monkeypatch):
    texts = []
    monkeypatch.setattr(JalDB, 'raise_errors', False)
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args: texts.append(args[-2]) or QMessageBox.Ok)
    return texts


# Two trades with a complete ledger; the second one fails with 'error' from now on
@pytest.fixture
def failing_trade(prepare_db_fifo, monkeypatch):
    create_stocks([('A', 'Asset A')], currency_id=2)
    create_trades(1, [(FIRST, FIRST, SHARE, Decimal('10'), Decimal('100'), Decimal('0')),
                      (SECOND, SECOND, SHARE, Decimal('-4'), Decimal('120'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)
    process = Trade.processLedger

    def fail_with(error):
        def failing(self, ledger):
            if self.timestamp() == SECOND:
                raise error
            process(self, ledger)
        monkeypatch.setattr(Trade, 'processLedger', failing)
    return fail_with


def _dump() -> list:
    return [JalDB._read_to_list(f"SELECT * FROM {x} ORDER BY id") for x in ("ledger", "ledger_totals", "trades_closed")]


# The ledger ends before the operation it can't process and says why
def test_a_stopped_rebuild_is_reported(failing_trade, shown, caplog):
    failing_trade(LedgerError("no quote"))
    ledger = Ledger()
    updates = []
    ledger.updated.connect(lambda: updates.append(1))
    ledger.rebuild(from_timestamp=0)
    assert str(ledger.stopped_by) == "no quote" and updates == [1]
    assert not JalDB.in_transaction()
    for table in ("ledger", "ledger_totals"):
        assert JalDB._read(f"SELECT MAX(timestamp) FROM {table}") == FIRST
    assert JalDB._read("SELECT COUNT(*) FROM trades_closed") == 0
    reports = [x for x in caplog.records if "no quote" in x.getMessage()]
    assert [x.levelno for x in reports] == [logging.WARNING] and "02/01/2022" in reports[0].getMessage()


# A bug leaves the ledger as it was and its traceback in the log
def test_a_crashed_rebuild_is_reported(failing_trade, shown, caplog):
    before = _dump()
    JalSettings().setValue('RebuildDB', 1)
    failing_trade(RuntimeError("a bug"))
    ledger = Ledger()
    ledger.rebuild(from_timestamp=0)
    assert ledger.stopped_by is None and not JalDB.in_transaction()
    assert _dump() == before and all(before)
    assert JalSettings().getInt('RebuildDB') == 1
    assert "Traceback" in caplog.text and "a bug" in caplog.text and "left as it was" in caplog.text


# ... and so does a write that the database refuses in the middle of it
def test_a_refused_write_rolls_the_rebuild_back(failing_trade, shown, caplog):
    before = _dump()
    JalDB._exec("CREATE TEMP TRIGGER refuse BEFORE INSERT ON trades_closed BEGIN SELECT RAISE(ABORT, 'refused'); END")
    Ledger().rebuild(from_timestamp=0)
    assert _dump() == before and all(before) and not JalDB.in_transaction()
    assert "refused" in caplog.text


# A rebuild the user cancels keeps what it has done, and the next one goes on from there
def test_a_cancelled_rebuild_can_be_finished_later(failing_trade, shown, caplog):
    before = _dump()
    ledger = Ledger()
    updates, progress = [], []
    ledger.updated.connect(lambda: updates.append(1))
    ledger.show_progress.connect(progress.append)

    def cancel_after_first_trade(_percent):
        if ledger.getCurrentFrontier() == FIRST:
            ledger.on_cancel()
    ledger.update_progress.connect(cancel_after_first_trade)
    ledger.rebuild(from_timestamp=0)
    assert ledger.stopped_by is None and updates == [1] and progress == [True, False]
    assert not JalDB.in_transaction()
    for table in ("ledger", "ledger_totals"):
        assert JalDB._read(f"SELECT MAX(timestamp) FROM {table}") == FIRST
    assert "rebuild was cancelled at 01/01/2022" in caplog.text and "Exception" not in caplog.text
    Ledger().rebuild()
    assert [len(x) for x in _dump()] == [len(x) for x in before]
    assert JalDB._read("SELECT MAX(timestamp) FROM ledger") == SECOND


# A long rebuild is asked about; a refusal changes nothing and is remembered for the next start
def test_a_declined_rebuild_is_remembered(failing_trade, shown, monkeypatch):
    before = _dump()
    monkeypatch.setattr(Ledger, 'SILENT_REBUILD_THRESHOLD', 0)
    monkeypatch.setattr(Ledger, '_confirm_rebuild', staticmethod(rebuild_is_confirmed))
    asked = []
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args: asked.append(args[-3]) or QMessageBox.No)
    create_trades(1, [(SECOND + 60, SECOND + 60, SHARE, Decimal('1'), Decimal('100'), Decimal('0'))])
    JalSettings().setValue('RebuildDB', 0)
    ledger = Ledger()
    signals = []
    ledger.updated.connect(lambda: signals.append("updated"))
    ledger.show_progress.connect(signals.append)
    ledger.rebuild()
    assert len(asked) == 1 and asked[0].startswith("2 operations require rebuild")
    assert _dump() == before and signals == [] and JalSettings().getInt('RebuildDB') == 1
    ledger.rebuild(from_timestamp=0)     # asked for by the user, so not questioned
    assert len(asked) == 1 and signals == [True, False, "updated"] and JalSettings().getInt('RebuildDB') == 0


# Without a processing order nothing is deleted
def test_an_order_that_cant_be_built_leaves_the_ledger(failing_trade, shown, monkeypatch, caplog):
    before = _dump()
    monkeypatch.setattr(Ledger, 'refresh_sequence', classmethod(lambda cls: False))
    ledger = Ledger()
    updates = []
    ledger.updated.connect(lambda: updates.append(1))
    ledger.rebuild(from_timestamp=0)
    assert _dump() == before and updates == [] and "left untouched" in caplog.text


# A failure after the last operation is rolled back too, and is raised
def test_a_failure_to_store_totals_rolls_the_rebuild_back(failing_trade, shown):
    before = _dump()
    JalDB._exec("CREATE TEMP TRIGGER refuse BEFORE INSERT ON ledger_totals BEGIN SELECT RAISE(ABORT, 'refused'); END")
    ledger = Ledger()
    progress = []
    ledger.show_progress.connect(progress.append)
    with pytest.raises(JalQueryError):
        ledger.rebuild(from_timestamp=0)
    assert _dump() == before and all(before) and progress == [True, False] and not JalDB.in_transaction()


# The user is told once why a referenced row stays
def test_a_referenced_row_is_explained(failing_trade, shown):
    with pytest.raises(JalQueryError):
        JalDB._exec("DELETE FROM assets WHERE id=2")
    assert len(shown) == 1 and "referenced" in shown[0]
    with pytest.raises(JalQueryError):   # what a new row names is missing, so the explanation doesn't fit
        JalDB._exec("INSERT INTO asset_symbol (asset_id, symbol, currency_id, location_id) VALUES (999999, 'X', 2, 1)")
    assert len(shown) == 1


def test_a_refused_removal_returns_false(failing_trade, shown):
    symbol = JalDB._read("SELECT id FROM asset_symbol WHERE asset_id=2")   # the currency of the account
    assert SymbolsListModel(None).remove_symbol(symbol) is False
    assert len(shown) == 1
    assert JalDB._read("SELECT COUNT(*) FROM asset_symbol WHERE id=:id", [(":id", symbol)]) == 1
    assert not JalDB.in_transaction()


def test_a_peer_of_an_account_stays_in_the_list(failing_trade, shown):
    peer = JalDB._read("SELECT organization_id FROM accounts WHERE id=1")
    model = PeerTreeModel()
    index = model.locateItem(peer)
    before = JalDB._read("SELECT COUNT(*) FROM agents")
    removed = model.removeRows(index.row(), 1, index.parent())
    model.revertAll()
    assert JalDB._read("SELECT COUNT(*) FROM agents") == before
    assert removed is False and len(shown) == 1


def test_the_place_of_the_database(tmp_path, monkeypatch):
    assert JalDB.get_db_path() == str(tmp_path / "jal.sqlite")
    monkeypatch.setattr(JalDB, 'db_folder', '')
    monkeypatch.setattr(JalDB, '_find_db_path', staticmethod(lambda: "found"))
    assert JalDB.get_db_path() == "found"
