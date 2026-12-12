from decimal import Decimal
from PySide6.QtWidgets import QWidget

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_ledger
from tests.helpers import d2t, create_actions
from jal.constants import PredefinedCategory
from jal.db.ledger import Ledger
from jal.reports.account_balance import AccountBalanceHistoryReportWindow
from jal.reports.deposits import DepositsReportWindow
from jal.reports.income_spending import IncomeSpendingReportWindow
from jal.reports.profit_loss import ProfitLossReportWindow
from jal.reports.reports import Reports

T1, T2, END = d2t(210111), d2t(210211), d2t(210331)


def _income(timestamp, amount):
    create_actions([(timestamp, 1, 1, [(PredefinedCategory.Income, Decimal(amount))])])
    Ledger().rebuild(from_timestamp=0)


def _income_total(window) -> Decimal:
    model = window.ui.ReportTreeView.model()
    return model._root.getChild(0).getAmount(0, 0)    # the visible TOTAL row over the whole range


# What the main window does after every rebuild: refresh() on each open window
def test_income_spending_follows_a_rebuild(prepare_db_ledger):
    _income(T1, '100')
    window = IncomeSpendingReportWindow(Reports(None, None), {'period': 0, 'begin_ts': T1, 'end_ts': END,
                                                              'currency_id': 1})
    window.show()
    assert _income_total(window) == Decimal('100')
    _income(T2, '50')
    window.refresh()
    assert _income_total(window) == Decimal('150')


# A window that isn't on view (a tab in the background) recomputes only when it is shown again
def test_a_hidden_report_refreshes_when_shown(prepare_db_ledger):
    _income(T1, '100')
    window = IncomeSpendingReportWindow(Reports(None, None), {'period': 0, 'begin_ts': T1, 'end_ts': END,
                                                              'currency_id': 1})
    window.show()
    window.hide()
    _income(T2, '50')
    window.refresh()
    assert _income_total(window) == Decimal('100')
    window.show()
    assert _income_total(window) == Decimal('150')


def test_pl_follows_a_rebuild(prepare_db_ledger):
    _income(T1, '100')
    window = ProfitLossReportWindow(Reports(None, None))
    window.ui.ReportRange.setRange(T1, END)
    window.ui.ReportAccountEdit.selection_done(1)
    window.show()
    assert window.pl_model._data[-1][1] == Decimal('100')      # 'Period end' row, Money
    _income(T2, '50')
    window.refresh()
    assert window.pl_model._data[-1][1] == Decimal('150')


def test_balance_history_follows_a_rebuild(prepare_db_ledger):
    _income(T1, '100')
    window = AccountBalanceHistoryReportWindow(Reports(None, None),
                                               {'begin_ts': T1, 'end_ts': END, 'account_id': 1})
    window.show()
    series = window.chart.balances_series
    assert series.at(series.count() - 1).y() == 100
    _income(T2, '50')
    window.refresh()
    series = window.chart.balances_series
    assert series.at(series.count() - 1).y() == 150


def test_deposits_follow_a_rebuild(prepare_db_ledger):
    holder = QWidget()   # a parentless window with a footer fails on its header at interpreter exit
    window = DepositsReportWindow(Reports(None, None))
    window.setParent(holder)
    holder.show()
    calls = []
    window.updateReport = lambda: calls.append(1)
    window.refresh()
    assert calls == [1]
