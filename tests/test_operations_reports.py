from decimal import Decimal

import pytest
from PySide6.QtCore import Qt

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_ledger
from tests.helpers import d2t, create_actions, create_quotes
from jal.constants import PredefinedCategory
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.db.operations import LedgerTransaction
from jal.reports.category import CategoryReportWindow
from jal.reports.peer import PeerReportWindow
from jal.reports.reports import Reports
from jal.reports.tag import TagReportWindow

DAYS = [d2t(210110), d2t(210120), d2t(210201)]
PERIOD = {'begin_ts': d2t(210101), 'end_ts': d2t(210131)}


# Two operations in January, of which one is with the 'Shop', the 'Food' tag and the Fees category; one more in February
@pytest.fixture
def operations(prepare_db_ledger):
    shop = JalDB._exec("INSERT INTO agents (pid, name) VALUES (0, 'Shop')", commit=True).lastInsertId()
    food = JalDB._exec("INSERT INTO tags (pid, tag) VALUES (0, 'Food')", commit=True).lastInsertId()
    create_quotes(2, 1, [(d2t(210101), 50.0)])
    create_quotes(1, 2, [(d2t(210101), 0.02)])
    for day, peer, tag, category, amount in ((DAYS[0], shop, food, PredefinedCategory.Fees, '-10'),
                                             (DAYS[1], 1, None, PredefinedCategory.Interest, '30'),
                                             (DAYS[2], shop, food, PredefinedCategory.Fees, '-5')):
        LedgerTransaction.create_new(LedgerTransaction.IncomeSpending, {
            'timestamp': day, 'account_id': 1, 'peer_id': peer,
            'lines': [{'category_id': category, 'tag_id': tag, 'amount': Decimal(amount), 'note': 'x'}]})
    Ledger().rebuild(from_timestamp=0)
    return {'peer_id': shop, 'tag_id': food, 'category_id': PredefinedCategory.Fees}


@pytest.mark.parametrize("window_class, item, selector, name, title, hidden", [
    (PeerReportWindow, 'peer_id', 'ReportPeerEdit', "Operations by peer", "Total with peer 'Shop':", 2),
    (TagReportWindow, 'tag_id', 'ReportTagEdit', "Operations by tag", "Total with tag 'Food':", 4),
    (CategoryReportWindow, 'category_id', 'ReportCategoryEdit', "Operations by category",
     "Total with category 'Fees':", 3)
], ids=["peer", "tag", "category"])
def test_operations_of_one_item_are_listed(operations, window_class, item, selector, name, title, hidden):
    reports = Reports(None, None)
    saved = []
    reports.save_report = lambda report_name, model: saved.append((report_name, model.rowCount()))
    window = window_class(reports, {**PERIOD, item: operations[item]})
    view = window.ui.ReportTableView
    model = view.model()
    assert window.name == name and getattr(window.ui, selector).selected_id == operations[item]
    assert [x for x in range(model.columnCount()) if view.isColumnHidden(x)] == [hidden]
    assert model.rowCount() == 1 and model.data(model.index(0, 6)) == [Decimal('-10')]
    assert (model.footerData(5), model.footerData(6)) == (title, '-10.00')
    assert model.footerData(5, Qt.FontRole).bold()

    window.ui.TotalCurrencyCombo.setIndex(2)                  # another currency, a longer period and another item
    window.updateReport()
    assert (model.footerData(6), model.footerData(7)) == ('-0.20', 'USD')
    window.ui.ReportRange.setRange(d2t(210101), d2t(210228))
    assert model.rowCount() == 2 and model.footerData(6) == '-0.30'
    view.selectRow(1)
    assert window.ui.OperationDetails.currentWidget().model.record(0).value("timestamp") == DAYS[2]
    window.ui.SaveButton.click()
    assert saved == [(name, 2)]
    getattr(window.ui, selector).selected_id = 0
    getattr(window.ui, selector).changed.emit()
    assert model.rowCount() == 0
    window.deleteLater()


# Opened from the menu there are no settings
@pytest.mark.parametrize("window_class", [PeerReportWindow, TagReportWindow, CategoryReportWindow])
def test_report_opens_without_settings(operations, window_class):
    window = window_class(Reports(None, None))
    assert window.ui.ReportTableView.model().rowCount() == 0
    window.refresh()
    window.deleteLater()
