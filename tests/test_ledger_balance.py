import logging

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_assets, create_actions, create_trades, create_bridges
from jal.constants import BookAccount, PredefinedAsset, PredefinedCategory, PredefinedAccountType
from jal.db.account import JalAccountCreator
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.db.operations import LedgerTransaction

ACC1, ACC2, USD, A = 1, 2, 2, 4
T_BUY, T_OUT, T_IN = d2t(220101), d2t(220201), d2t(220301)
WARNING = "balance in the ledger"


@pytest.fixture
def ledger(prepare_db):
    for name in ('Acc1', 'Acc2'):
        JalAccountCreator(currency_id=USD, number='', name=name, investing=1, organization=1,
                          account_type=PredefinedAccountType.Broker).commit()
    create_assets([('A', 'Asset A', '', USD, PredefinedAsset.Crypto, 0)])   # id = 4
    create_actions([(d2t(211201), ACC1, 1, [(PredefinedCategory.StartingBalance, 1000.0)])])
    create_trades(ACC1, [(T_BUY, T_BUY, A, 2.0, 1.005, 0.0)])
    create_bridges([{'out_ts': T_OUT, 'out_acc': ACC1, 'out_qty': 2.0, 'in_ts': T_IN, 'in_acc': ACC2,
                     'in_qty': 2.0, 'asset': A}])
    Ledger().rebuild(from_timestamp=0)
    yield Ledger()


def _warnings(caplog) -> list:
    return [x.getMessage() for x in caplog.records if x.levelno == logging.WARNING and WARNING in x.getMessage()]


def test_balanced_ledger_reports_nothing(ledger, caplog):
    with caplog.at_level(logging.WARNING):
        ledger.report_unbalanced_operations(0)
    assert _warnings(caplog) == []


# A frontier between the two legs still sums the whole operation, the leg before it included
def test_operation_crossing_the_frontier_is_checked_whole(ledger, caplog):
    with caplog.at_level(logging.WARNING):
        ledger.report_unbalanced_operations(T_IN)
    assert _warnings(caplog) == []
    JalDB._exec("UPDATE ledger SET value='-2' WHERE otype=:otype AND book_account=:assets AND timestamp=:out",
                [(":otype", LedgerTransaction.Bridge), (":assets", BookAccount.Assets), (":out", T_OUT)])
    with caplog.at_level(logging.WARNING):
        ledger.report_unbalanced_operations(T_IN)
    warnings = _warnings(caplog)
    assert len(warnings) == 1 and "0.01 USD" in warnings[0]


def test_unbalanced_operation_is_named(ledger, caplog):
    JalDB._exec("UPDATE ledger SET value='2.02' WHERE otype=:otype AND book_account=:assets",
                [(":otype", LedgerTransaction.Trade), (":assets", BookAccount.Assets)])
    with caplog.at_level(logging.WARNING):
        ledger.report_unbalanced_operations(0)
    warnings = _warnings(caplog)
    assert len(warnings) == 1
    oid = JalDB._read("SELECT oid FROM ledger WHERE otype=:otype LIMIT 1", [(":otype", LedgerTransaction.Trade)])
    assert f"#{oid}, 0.01 USD" in warnings[0]


def test_long_list_is_cut_with_a_count(ledger, caplog):
    create_trades(ACC1, [(T_IN + i, T_IN + i, A, 1.0, 1.0, 0.0) for i in range(1, 13)])
    ledger.rebuild(from_timestamp=0)
    JalDB._exec("UPDATE ledger SET amount='0' WHERE otype=:otype AND book_account=:money",
                [(":otype", LedgerTransaction.Trade), (":money", BookAccount.Money)])
    with caplog.at_level(logging.WARNING):
        ledger.report_unbalanced_operations(0)
    warnings = _warnings(caplog)
    assert len(warnings) == Ledger.MAX_UNBALANCED_LISTED + 1
    assert warnings[-1].endswith(": 3")     # 13 trades, 10 named


# The check runs on its own after a rebuild that completes
def test_rebuild_runs_the_check(ledger, caplog, monkeypatch):
    called = []
    monkeypatch.setattr(Ledger, "report_unbalanced_operations", lambda self, frontier: called.append(frontier))
    Ledger().rebuild(from_timestamp=T_OUT)
    assert called == [T_OUT]


# An unbalanced operation leaves a dump beside the database: versions, the operation, its postings and the position
# each posting found; a balanced ledger leaves none
def test_unbalanced_operation_is_dumped_for_a_report(ledger, caplog, tmp_path):
    ledger.report_unbalanced_operations(0)
    assert list(tmp_path.glob('ledger_balance_log_*.txt')) == []
    JalDB._exec("UPDATE ledger SET value='-2' WHERE otype=:otype AND book_account=:assets AND timestamp=:out",
                [(":otype", LedgerTransaction.Bridge), (":assets", BookAccount.Assets), (":out", T_OUT)])
    with caplog.at_level(logging.WARNING):
        ledger.report_unbalanced_operations(0)

    dumps = list(tmp_path.glob('ledger_balance_log_*.txt'))
    assert len(dumps) == 1
    assert str(dumps[0]) in caplog.text                                # its path ends the warnings
    text = dumps[0].read_text(encoding='utf-8')
    assert text.startswith("JAL ledger balance dump") and ", schema " in text
    assert "0.01 USD" in text                                        # the unbalanced line
    assert "'out_qty': '2'" in text                                   # the operation itself
    assert "Assets 'Acc1' (precision 2) A: amount -2, value -2," in text   # its corrupted posting
    before = text[text.index("Before:"):]
    assert "Assets 'Acc1' (precision 2) A: amount 2, value 2.01, amount_acc 2, value_acc 2.01" in before
