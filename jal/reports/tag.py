from PySide6.QtCore import QObject
from jal.db.ledger import Ledger
from jal.db.tag import JalTag
from jal.reports.reports import Reports
from jal.reports.operations_base import ReportOperationsModel, OperationsReportWindow
from jal.models.common_models import TagTreeModel
from jal.ui.reports.ui_tag_report import Ui_TagReportWidget
from jal.widgets.reference_dialogs import TagsListDialog

JAL_REPORT_CLASS = "TagReport"


# ----------------------------------------------------------------------------------------------------------------------
class TagOperationsModel(ReportOperationsModel):
    def __init__(self, parent_view):
        super().__init__(parent_view, hidden_column=4)

    def _operations(self) -> list:
        return Ledger.get_operations_by_tag(self._begin, self._end, self._item_id)

    def _total_title(self) -> str:
        return self.tr("Total with tag ") + f"'{JalTag(self._item_id).name()}':"


# ----------------------------------------------------------------------------------------------------------------------
class TagReport(QObject):
    def __init__(self):
        super().__init__()
        self.group = self.tr("&Operations")
        self.name = self.tr("by &tag")
        self.window_class = "TagReportWindow"


# ----------------------------------------------------------------------------------------------------------------------
class TagReportWindow(OperationsReportWindow):
    def __init__(self, parent: Reports, settings: dict = None):
        super().__init__(parent, Ui_TagReportWidget(), TagOperationsModel)
        self.name = self.tr("Operations by tag")
        self.show_operations(self.ui.ReportTagEdit, TagTreeModel, TagsListDialog, 'tag_id', settings)
