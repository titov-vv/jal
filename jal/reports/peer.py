from PySide6.QtCore import QObject
from jal.db.ledger import Ledger
from jal.db.peer import JalPeer
from jal.reports.reports import Reports
from jal.reports.operations_base import ReportOperationsModel, OperationsReportWindow
from jal.models.common_models import PeerTreeModel
from jal.ui.reports.ui_peer_report import Ui_PeerReportWidget
from jal.widgets.reference_dialogs import PeerListDialog

JAL_REPORT_CLASS = "PeerReport"


# ----------------------------------------------------------------------------------------------------------------------
class PeerOperationsModel(ReportOperationsModel):
    def __init__(self, parent_view):
        super().__init__(parent_view, hidden_column=2)

    def _operations(self) -> list:
        return Ledger.get_operations_by_peer(self._begin, self._end, self._item_id)

    def _total_title(self) -> str:
        return self.tr("Total with peer ") + f"'{JalPeer(self._item_id).name()}':"


# ----------------------------------------------------------------------------------------------------------------------
class PeerReport(QObject):
    def __init__(self):
        super().__init__()
        self.group = self.tr("&Operations")
        self.name = self.tr("by &peer")
        self.window_class = "PeerReportWindow"


# ----------------------------------------------------------------------------------------------------------------------
class PeerReportWindow(OperationsReportWindow):
    def __init__(self, parent: Reports, settings: dict = None):
        super().__init__(parent, Ui_PeerReportWidget(), PeerOperationsModel)
        self.name = self.tr("Operations by peer")
        self.show_operations(self.ui.ReportPeerEdit, PeerTreeModel, PeerListDialog, 'peer_id', settings)
