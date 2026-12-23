from decimal import Decimal

import openpyxl
import pytest
from PySide6.QtCore import QModelIndex
from PySide6.QtWidgets import QFileDialog

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_ledger
from tests.helpers import d2t, create_actions, create_quotes
from jal.constants import PredefinedCategory
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.reports.category import CategoryReportWindow
from jal.reports.income_spending import IncomeSpendingReportWindow, WEEKLY
from jal.reports.portfolio_review import PortfolioReviewReportWindow
from jal.reports.reports import Reports


def _fees(prepare_db_ledger):
    create_actions([(d2t(210111), 1, 1, [(PredefinedCategory.Fees, Decimal('10'))]),
                    (d2t(210301), 1, 1, [(PredefinedCategory.Fees, Decimal('20'))])])
    Ledger().rebuild(from_timestamp=0)


# A double-click on a year folds that year's own periods: 52 weeks of 2021 (4 Jan - 31 Dec), never the TOTAL column
def test_folding_a_year_of_weeks(prepare_db_ledger):
    _fees(prepare_db_ledger)
    window = IncomeSpendingReportWindow(Reports(None, None), {'period': 1, 'begin_ts': d2t(210104),
                                                              'end_ts': d2t(211231), 'currency_id': 1})
    model, view = window.ui.ReportTreeView.model(), window.ui.ReportTreeView
    assert model._periodicity == WEEKLY
    total = model.columnCount() - 1
    model.toggeYearColumns(1)
    assert [c for c in range(model.columnCount()) if view.isColumnHidden(c)] == list(range(2, total))
    model.toggeYearColumns(1)
    assert not any(view.isColumnHidden(c) for c in range(model.columnCount()))


# The same in months, for a range inside one year: Jan-Mar fold, TOTAL stays
def test_folding_a_part_of_a_year(prepare_db_ledger):
    _fees(prepare_db_ledger)
    window = IncomeSpendingReportWindow(Reports(None, None), {'period': 0, 'begin_ts': d2t(210101),
                                                              'end_ts': d2t(210331), 'currency_id': 1})
    model, view = window.ui.ReportTreeView.model(), window.ui.ReportTreeView
    model.toggeYearColumns(1)
    assert [c for c in range(model.columnCount()) if view.isColumnHidden(c)] == [2, 3, 4]


def _save(monkeypatch, tmp_path, window) -> list:
    target = str(tmp_path / "report.xlsx")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (target, "Excel files (*.xlsx)"))
    window.ui.SaveButton.click()
    sheet = openpyxl.load_workbook(target).active
    return [[cell.value for cell in row] for row in sheet.iter_rows()]


def test_operations_report_saves(prepare_db_ledger, monkeypatch, tmp_path):
    _fees(prepare_db_ledger)
    window = CategoryReportWindow(Reports(None, None), {'begin_ts': 0, 'end_ts': d2t(211231),
                                                        'category_id': PredefinedCategory.Fees})
    rows = _save(monkeypatch, tmp_path, window)
    assert rows[0][:2] == ['Timestamp', 'Account']
    assert len(rows) == 3


# 'Show operations' lists what the cell sums: the whole subtree of its category, in the currency of the report
@pytest.mark.parametrize("currency", [1, 2])
def test_show_operations_explains_the_cell(prepare_db_ledger, currency):
    parent = JalDB._exec("INSERT INTO categories (pid, name) VALUES (0, 'Home')", commit=True).lastInsertId()
    child = JalDB._exec("INSERT INTO categories (pid, name) VALUES (:pid, 'Repair')", [(":pid", parent)],
                        commit=True).lastInsertId()
    leaf = JalDB._exec("INSERT INTO categories (pid, name) VALUES (:pid, 'Paint')", [(":pid", child)],
                       commit=True).lastInsertId()
    create_quotes(2, 1, [(d2t(210101), 70.0), (d2t(210301), 80.0)])
    create_quotes(1, 2, [(d2t(210101), 0.02), (d2t(210301), 0.01)])
    create_actions([(d2t(210111), 1, 1, [(parent, Decimal('-10')), (leaf, Decimal('-4'))]),
                    (d2t(210301), 1, 1, [(child, Decimal('-20'))]),
                    (d2t(210302), 1, 1, [(PredefinedCategory.Fees, Decimal('-7'))])])
    Ledger().rebuild(from_timestamp=0)
    reports = Reports(None, None)
    report = IncomeSpendingReportWindow(reports, {'period': 0, 'begin_ts': d2t(210101), 'end_ts': d2t(210331),
                                                  'currency_id': currency})
    opened = []
    reports.show_report = lambda window_class, settings: opened.append(CategoryReportWindow(reports, settings))
    model = report.income_spending_model
    total = model.index(0, 0, QModelIndex())
    home = [model.index(i, 0, total) for i in range(model.rowCount(total))]
    home = [x for x in home if model.data(x) == 'Home'][0]
    for row, listed in ((home, 3), (total, 4)):
        for column in range(1, model.columnCount()):
            report.current_index = model.index(row.row(), column, row.parent())
            report.showDetailsReport()
            assert opened[-1].category_model._total == model.data(report.current_index)
        assert opened[-1].category_model.rowCount() == listed   # the last column is the total of all dates
        assert model.data(report.current_index) != 0
    view = opened[-1].ui.ReportTableView
    assert not view.isColumnHidden(3)
    opened[-1].ui.SubcategoriesCheck.setChecked(False)
    assert view.isColumnHidden(3)
    assert opened[-1].category_model.rowCount() == 0


def test_portfolio_review_saves(prepare_db_ledger, monkeypatch, tmp_path):
    window = PortfolioReviewReportWindow(Reports(None, None))
    rows = _save(monkeypatch, tmp_path, window)
    assert rows[0][:2] == ['Date', 'Issue']
