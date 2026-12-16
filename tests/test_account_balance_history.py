from decimal import Decimal

from PySide6.QtCore import QDate, QDateTime, QTime

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import create_actions
from jal.constants import PredefinedCategory
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.clock import day_start, day_finish, local_zone
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.db.residence import JalResidence
from jal.reports.account_balance import balance_points

ZONE = 'Asia/Tokyo'   # UTC+9 without DST: a local day ends at 14:59:59 UTC


def _resident_in(zone: str):
    JalDB._exec("UPDATE residence SET timezone=:zone", [(":zone", zone)])
    JalResidence.invalidate_cache()


def _local(date: QDate, hour: int) -> int:
    return QDateTime(date, QTime(hour, 0), local_zone()).toSecsSinceEpoch()


def _wallet() -> JalAccount:
    return JalAccountCreator(currency_id=1, number="", name="Wallet", investing=0).commit()


# ----------------------------------------------------------------------------------------------------------------------
def test_rows_at_one_timestamp_answer_with_the_last_of_them(prepare_db):
    wallet = _wallet()
    ts = day_start(QDate(2026, 1, 10)) + 3600
    create_actions([(ts, wallet.id(), 1, [(PredefinedCategory.StartingBalance, 100.0)]),
                    (ts, wallet.id(), 1, [(PredefinedCategory.Fees, -30.0)]),
                    (ts + 60, wallet.id(), 1, [(PredefinedCategory.Fees, -5.0)])])
    Ledger().rebuild(from_timestamp=0)
    assert wallet.get_asset_amount(ts - 1, 1) == Decimal('0')
    assert wallet.get_asset_amount(ts, 1) == Decimal('70')
    assert wallet.get_asset_amount(ts + 60, 1) == Decimal('65')
    assert wallet.balance(ts) == Decimal('70')


def test_points_end_each_local_day_and_include_the_last_one(prepare_db):
    _resident_in(ZONE)
    days = [QDate(2026, 1, 10), QDate(2026, 1, 11), QDate(2026, 1, 12)]
    points = balance_points(day_start(days[0]), day_finish(days[-1]), 1)
    assert points == [day_finish(x) for x in days]
    assert points[0] - day_start(days[0]) == 24 * 3600 - 1


def test_points_start_on_the_day_of_the_first_ledger_row(prepare_db):
    _resident_in(ZONE)
    first = _local(QDate(2026, 1, 11), 8)
    assert balance_points(0, day_finish(QDate(2026, 1, 12)), first) == \
           [day_finish(QDate(2026, 1, 11)), day_finish(QDate(2026, 1, 12))]
    assert balance_points(0, day_finish(QDate(2026, 1, 10)), first) == []


def test_an_operation_late_on_the_last_local_day_is_charted(prepare_db):
    _resident_in(ZONE)
    wallet = _wallet()
    last_day = QDate(2026, 1, 12)
    create_actions([(_local(QDate(2026, 1, 11), 8), wallet.id(), 1, [(PredefinedCategory.StartingBalance, 100.0)]),
                    (_local(last_day, 23), wallet.id(), 1, [(PredefinedCategory.Fees, -40.0)])])
    Ledger().rebuild(from_timestamp=0)
    points = balance_points(day_start(QDate(2026, 1, 1)), day_finish(last_day), wallet.ledger_start())
    assert [wallet.balance(x) for x in points] == [Decimal('100'), Decimal('60')]
