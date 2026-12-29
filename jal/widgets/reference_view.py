import base64
from PySide6.QtWidgets import QAbstractItemView, QDialog, QDialogButtonBox, QHeaderView
from jal.constants import CmWidth
from jal.db.db import JalDB
from jal.db.settings import JalSettings
from jal.widgets.helpers import date_column_width


# ----------------------------------------------------------------------------------------------------------------------
# Common part of the dialogs that list a reference model and may pick one of its rows (ReferenceDataDialog,
# SymbolListDialog). Goes before QDialog in the bases; the dialog sets self.model, self._view, self._view_header,
# self.ui.DialogButtonBox, self.selection_enabled, self.selected_id and self.p_selected_name, and has setFilter().
class ReferenceViewMixin:
    tree_view = False
    data_changed = False   # True if anything was written to the database while the dialog was open
    _changes_at_open = 0

    def restore_layout(self):
        self.restoreGeometry(base64.decodebytes(JalSettings().getStr('DlgGeometry_' + self.windowTitle()).encode('utf-8')))
        self._view_header.restoreState(base64.decodebytes(JalSettings().getStr('DlgViewState_' + self.windowTitle()).encode('utf-8')))

    def save_layout(self):
        JalSettings().setValue('DlgGeometry_' + self.windowTitle(), base64.encodebytes(self.saveGeometry().data()).decode('utf-8'))
        JalSettings().setValue('DlgViewState_' + self.windowTitle(), base64.encodebytes(self._view_header.saveState().data()).decode('utf-8'))

    def configureColumns(self):
        specs = self.model.column_meta()
        for col, spec in enumerate(specs):
            if spec.hide:
                self._view.setColumnHidden(col, True)
            if spec.width:
                if spec.width == CmWidth.WIDTH_STRETCH:
                    self._view_header.setSectionResizeMode(col, QHeaderView.Stretch)
                elif spec.width == CmWidth.WIDTH_DATETIME:
                    self._view.setColumnWidth(col, date_column_width(self._view))
                elif spec.width == CmWidth.WIDTH_DATE:
                    self._view.setColumnWidth(col, date_column_width(self._view, time=False))
                else:
                    self._view.setColumnWidth(col, spec.width)

    # Scrolling to the selection works better here than in exec()
    def showEvent(self, event):
        super().showEvent(event)
        if self.selection_enabled:
            current_index = self._view.currentIndex()
            visible = [x for x in range(self.model.columnCount()) if not self._view.isColumnHidden(x)]
            if current_index.isValid() and visible:
                self._view.scrollTo(current_index.siblingAtColumn(visible[0]), QAbstractItemView.PositionAtCenter)

    # Editing the list ends with Close, picking a row for someone else with OK/Cancel
    def _setup_dialog_buttons(self):
        if self.selection_enabled:
            self.ui.DialogButtonBox.setStandardButtons(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        else:
            self.ui.DialogButtonBox.setStandardButtons(QDialogButtonBox.Close)
        self._update_accept_button()

    # OK stays unavailable until a row is picked
    def _update_accept_button(self):
        accept_button = self.ui.DialogButtonBox.button(QDialogButtonBox.Ok)
        if accept_button is not None:
            accept_button.setEnabled(self._view is not None and self._view.currentIndex().isValid())

    def OnRowSelected(self, selected, _deselected):
        idx = selected.indexes()
        if idx:
            self.selected_id = self.model.getId(idx[0])
            self.p_selected_name = self.model.getName(idx[0])
        self._update_accept_button()

    # Both exits go through close(): closeEvent() saves the layout, QDialog.accept() would hide without one
    def onDialogAccept(self):
        self.setResult(QDialog.Accepted)
        self.close()

    def onDialogReject(self):
        self.setResult(QDialog.Rejected)
        self.close()

    # Esc calls reject() directly, which hides the dialog without a closeEvent()
    def reject(self):
        self.onDialogReject()

    def closeEvent(self, event):
        self.data_changed = JalDB.total_changes() != self._changes_at_open   # before the layout is saved: it is a write too
        self.save_layout()
        event.accept()

    # Extra parameters a ReferenceSelector passes with its request
    def set_parameters(self, params: dict):
        pass

    def dialog_requested(self, selected_id: int, position, params: dict):
        self.setGeometry(position.x(), position.y(), self.width(), self.height())
        self.set_parameters(params)
        self.exec(enable_selection=True, selected=selected_id)

    def exec(self, enable_selection=False, selected=0):
        self._changes_at_open = JalDB.total_changes()
        self.selection_enabled = enable_selection
        self._setup_dialog_buttons()
        self.setFilter()             # re-reads the list, which may have changed since the last open
        if self.selection_enabled:
            item_index = self.model.locateItem(selected)
            if self.tree_view and item_index.isValid():
                self.expand_parent_items(item_index)
            self._view.setCurrentIndex(item_index)
        res = super().exec()
        if res:
            self.selection_done.emit(self.selected_id)
        return res

    # expand all parent tree items so that item at given index becomes visible in self._view
    def expand_parent_items(self, index):
        parent = index.parent()
        if parent.isValid():
            self.expand_parent_items(parent)
        self._view.expand(index)
