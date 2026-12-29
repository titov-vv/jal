from PySide6.QtCore import QCoreApplication

from jal.constants import PredefinedCategory
from jal.db.category import JalCategory
from jal.db.clock import local_time
from jal.db.db import JalDB
from jal.db.operations import LedgerTransaction, AssetIncome
from jal.db.display_format import ts2d


# ----------------------------------------------------------------------------------------------------------------------
# Interest and rewards that come by themselves, often every day. The operations list may fold them by month.
class Accruals(JalDB):
    REWARDS = (AssetIncome.StakingReward, AssetIncome.Reward, AssetIncome.RebaseAdjustment, AssetIncome.LendingInterest)

    # Returns {operation id: what it is folded by besides its account and month} for the given period.
    # An operation with a fee was made by hand, so it isn't there. Interest received and paid are kept apart.
    @classmethod
    def of_period(cls, begin: int, end: int) -> dict:
        period = [(":begin", begin), (":end", end)]
        rewards = cls._read_to_list(
            f"SELECT oid, type, symbol_id FROM asset_incomes WHERE type IN ({','.join(str(x) for x in cls.REWARDS)}) "
            "AND CAST(tax AS REAL)=0 AND timestamp>=:begin AND timestamp<=:end "
            "AND oid NOT IN (SELECT operation_id FROM fees)", period)
        interest = cls._read_to_list(
            "SELECT a.oid, SUM(CAST(d.amount AS REAL))>0 FROM actions a JOIN action_details d ON d.pid=a.oid "
            "WHERE a.timestamp>=:begin AND a.timestamp<=:end AND COALESCE(a.alt_currency_id, 0)=0 "
            "AND a.oid NOT IN (SELECT operation_id FROM fees) GROUP BY a.oid "
            f"HAVING SUM(d.category_id={PredefinedCategory.Interest})>0 "
            f"AND SUM(d.category_id NOT IN ({PredefinedCategory.Interest}, {PredefinedCategory.Taxes}))=0", period)
        found = {oid: (LedgerTransaction.AssetIncome, subtype, symbol_id) for oid, subtype, symbol_id in rewards}
        found.update({oid: (LedgerTransaction.IncomeSpending, received, 0) for oid, received in interest})
        return found

    # Takes the rows of the operations list and puts one row in place of the accruals of the same kind, account and
    # month, where the last of them was. The accruals of the groups in 'opened' follow their row.
    @classmethod
    def fold(cls, rows: list, begin: int, end: int, opened: set) -> list:
        kinds = cls.of_period(begin, end)
        groups, group_of = {}, {}
        for i, row in enumerate(rows):
            if row['oid'] in kinds:
                month = local_time(row['timestamp']).strftime("%Y-%m")
                group_of[i] = (row['account_id'], month, *kinds[row['oid']])
                groups.setdefault(group_of[i], []).append(row)
        folded = []
        for i, row in enumerate(rows):
            group = groups.get(group_of.get(i), [])
            if len(group) < 2:
                folded.append(row)
            elif row is group[-1]:
                # It isn't an operation: with no id nothing can be edited or deleted by it
                folded.append({'otype': LedgerTransaction.NA, 'oid': 0, 'opart': 0, 'timestamp': row['timestamp'],
                               'account_id': row['account_id'], 'group': group_of[i], 'accruals': group})
                if group_of[i] in opened:
                    folded += [{**x, 'inside': True} for x in group]
        return folded


# ----------------------------------------------------------------------------------------------------------------------
# What the operations list shows in the row of folded accruals: the sum of them, and the rest as the last of them has it
class FoldedAccruals:
    def __init__(self, rows: list, opened: bool):
        self._accruals = [LedgerTransaction.get_operation(x['otype'], x['oid'], x['opart']) for x in rows]
        self._last = self._accruals[-1]
        self._opened = opened
        for method in ('type', 'subtype', 'amount', 'timestamp', 'account_name', 'asset_name', 'view_rows',
                       'value_total', 'value_currency', 'value_currency_icons', 'reconciled'):
            setattr(self, method, getattr(self._last, method))

    # The arrow and the date of the last accrual
    def date_text(self) -> str:
        return ("▾ " if self._opened else "▸ ") + ts2d(self._last.timestamp(), self._last.timestamp_is_day())

    def name(self) -> str:
        if self._last.type() == LedgerTransaction.IncomeSpending:
            return JalCategory(PredefinedCategory.Interest).name()
        return self._last.name()

    def description(self) -> str:
        first = self._accruals[0]
        return QCoreApplication.translate("FoldedAccruals", "{} × {} since {}").format(
            len(self._accruals), self.name(), ts2d(first.timestamp(), first.timestamp_is_day()))

    # Every accrual has the same lines; the second one of a reward stands for its tax and is empty
    def value_change(self) -> list:
        lines = zip(*[x.value_change() for x in self._accruals])
        return [None if line[-1] is None else sum(line) for line in lines]

    def transaction(self) -> str:
        return ''

    def number(self) -> str:
        return ''

    def fee_value(self):
        return None

    def is_failed(self) -> bool:
        return False

    def is_fee_row(self) -> bool:
        return False
