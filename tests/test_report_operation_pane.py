from decimal import Decimal

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_ledger
from tests.helpers import d2t, create_actions
from jal.constants import PredefinedCategory
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.reports.category import CategoryReportWindow
from jal.reports.reports import Reports

T1, T2 = d2t(220101), d2t(220201)


def _ledger_end() -> int:
    return JalDB._read("SELECT ledger_frontier FROM frontier")


# An operation saved from a report's details pane cuts the ledger from its date (the database triggers do it);
# the pane's signal has to bring the rebuild that restores it, and the list has to follow with its selection kept.
def test_a_save_in_a_report_pane_rebuilds_the_ledger(prepare_db_ledger):
    create_actions([(T1, 1, 1, [(PredefinedCategory.Fees, Decimal('10'))]),
                    (T2, 1, 1, [(PredefinedCategory.Fees, Decimal('20'))])])
    ledger = Ledger()
    ledger.rebuild(from_timestamp=0)
    assert _ledger_end() == T2

    reports = Reports(None, None)
    window = CategoryReportWindow(reports, {'begin_ts': 0, 'end_ts': T2, 'category_id': PredefinedCategory.Fees})
    reports.dbUpdated.connect(ledger.rebuild)            # the main window makes this connection
    ledger.updated.connect(window.refresh)               # ... and this one, through updateWidgets()
    model = window.ui.ReportTableView.model()
    assert model.rowCount() == 2
    window.ui.ReportTableView.selectRow(1)
    oid = model.get_operation(1)[1]

    JalDB._exec("UPDATE action_details SET amount=25 WHERE pid=:oid", [(":oid", oid)])   # what a save writes
    assert _ledger_end() < T2
    window.ui.OperationDetails.dbUpdated.emit()

    assert _ledger_end() == T2
    assert model.rowCount() == 2
    selected = window.ui.ReportTableView.selectionModel().selectedRows()
    assert [model.get_operation(x.row())[1] for x in selected] == [oid]
    assert model.footerData(6) == '35.00'
