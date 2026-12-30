from PySide6.QtCore import QObject
from jal.db.ledger import Ledger
from jal.db.category import JalCategory
from jal.reports.reports import Reports
from jal.reports.operations_base import ReportOperationsModel, OperationsReportWindow
from jal.models.common_models import CategoryTreeModel
from jal.ui.reports.ui_category_report import Ui_CategoryReportWidget
from jal.widgets.reference_dialogs import CategoryListDialog

JAL_REPORT_CLASS = "CategoryReport"


# ----------------------------------------------------------------------------------------------------------------------
class CategoryOperationsModel(ReportOperationsModel):
    def __init__(self, parent_view):
        self._subcategories = False
        super().__init__(parent_view, hidden_column=3)

    def _operations(self) -> list:
        return Ledger.get_operations_by_category(self._begin, self._end, self._item_id, self._subcategories)

    def _total_title(self) -> str:
        if not self._item_id:
            return self.tr("Total:")
        return self.tr("Total with category ") + f"'{JalCategory(self._item_id).name()}':"

    # The category column tells the rows apart only when subcategories are listed
    def configureView(self):
        super().configureView()
        self._view.setColumnHidden(self._hidden, not self._subcategories)   # restored column layout may differ

    def updateView(self, item_id: int, dates_range: tuple, total_currency_id: int, subcategories: bool = False):
        update = self._subcategories != subcategories
        self._subcategories = subcategories
        super().updateView(item_id, dates_range, total_currency_id, update)


# ----------------------------------------------------------------------------------------------------------------------
class CategoryReport(QObject):
    def __init__(self):
        super().__init__()
        self.group = self.tr("&Operations")
        self.name = self.tr("by &category")
        self.window_class = "CategoryReportWindow"


# ----------------------------------------------------------------------------------------------------------------------
class CategoryReportWindow(OperationsReportWindow):
    def __init__(self, parent: Reports, settings: dict = None):
        super().__init__(parent, Ui_CategoryReportWidget(), CategoryOperationsModel)
        self.name = self.tr("Operations by category")
        if settings is not None:
            self.ui.SubcategoriesCheck.setChecked(settings.get('subcategories', False))
        self.ui.SubcategoriesCheck.toggled.connect(self.updateReport)
        self.show_operations(self.ui.ReportCategoryEdit, CategoryTreeModel, CategoryListDialog, 'category_id', settings)

    def _parameters(self) -> dict:
        return {**super()._parameters(), 'subcategories': self.ui.SubcategoriesCheck.isChecked()}
