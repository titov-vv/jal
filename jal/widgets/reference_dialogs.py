import logging
from PySide6.QtCore import Qt, Slot, Signal, Property, QDate, QModelIndex
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QDialog, QMessageBox
from jal.constants import CmDelegate, CmReference
from jal.db.common_models import PeerTreeModel, CategoryTreeModel, TagTreeModel, ResidenceListModel, \
    TokenBlacklistModel
from jal.db.db import JalDB
from jal.db.clock import today_finish, day_start
from jal.db.peer import JalPeer
from jal.db.category import JalCategory
from jal.db.tag import JalTag
from jal.widgets.selection_dialog import SelectReferenceDialog
from jal.ui.ui_reference_data_dlg import Ui_ReferenceDataDialog
from jal.widgets.delegates import BoolDelegate, FloatDelegate, GridLinesDelegate, TimestampDelegate, LookupSelectorDelegate, ConstantLookupDelegate, TimezoneDelegate, KbSafeRelationalDelegate, set_grids_metrics
from jal.widgets.icons import JalIcon
from jal.widgets.helpers import DateFormat
from jal.widgets.reference_view import ReferenceViewMixin
from jal.widgets.icon_picker import IconPickerDialog


# --------------------------------------------------------------------------------------------------------------
# Class to display and edit table with reference data (accounts, categories, tags...)
# Child classes are defined below
# --------------------------------------------------------------------------------------------------------------
class ReferenceDataDialog(ReferenceViewMixin, QDialog):
    selection_done = Signal(int)

    # tree_view - table will be displayed as hierarchical tree with help of 2 columns: 'id', 'pid' in SQL table
    def __init__(self, parent=None, window_title=''):
        super().__init__(parent)
        self.ui = Ui_ReferenceDataDialog()
        self.ui.setupUi(self)
        set_grids_metrics(self)
        self._parent = parent
        self.model = None
        self._view = None
        self._view_header = None
        self._previous_row = -1
        self.selected_id = 0
        self.dialog_window_name = window_title
        self.p_selected_name = ''
        self._filter_text = ''
        self.selection_enabled = False
        self.group_id = None
        self.group_field = None
        self.toggle_state = False
        self.toggle_field = None
        # The lowest value of 'toggle_field' the un-toggled list shows. The comparison is '>=' so that an ordinal
        # column (accounts.status) narrows the same way a boolean one does.
        self.toggle_threshold = 1
        self.search_field = None
        self.search_text = ""
        self.tree_view = False
        self.toolbar = None
        self.custom_context_menu = False
        self._delegates = []  # to keep references to delegates to avoid garbage collection

        self.ui.AddChildBtn.setVisible(False)
        self.ui.EditBtn.setVisible(False)
        self.ui.GroupLbl.setVisible(False)
        self.ui.GroupCombo.setVisible(False)
        self.ui.SearchFrame.setVisible(False)
        self.ui.RareFrame.setVisible(False)

        self.ui.AddBtn.setIcon(JalIcon[JalIcon.ADD])
        self.ui.AddChildBtn.setIcon(JalIcon[JalIcon.ADD_CHILD])
        self.ui.EditBtn.setIcon(JalIcon[JalIcon.EDIT])
        self.ui.RemoveBtn.setIcon(JalIcon[JalIcon.REMOVE])
        self.ui.CommitBtn.setIcon(JalIcon[JalIcon.OK])
        self.ui.RevertBtn.setIcon(JalIcon[JalIcon.CANCEL])

        self.ui.SearchString.textChanged.connect(self.OnSearchChange)
        self.ui.GroupCombo.currentIndexChanged.connect(self.OnGroupChange)
        self.ui.Toggle.stateChanged.connect(self.OnToggleChange)
        self.ui.AddBtn.clicked.connect(self.OnAdd)
        self.ui.AddChildBtn.clicked.connect(self.OnChildAdd)
        self.ui.EditBtn.clicked.connect(self.OnEdit)
        self.ui.RemoveBtn.clicked.connect(self.OnRemove)
        self.ui.CommitBtn.clicked.connect(self.OnCommit)
        self.ui.RevertBtn.clicked.connect(self.OnRevert)
        self.ui.DataView.doubleClicked.connect(self.OnDoubleClicked)
        self.ui.TreeView.doubleClicked.connect(self.OnDoubleClicked)
        self.ui.DialogButtonBox.accepted.connect(self.onDialogAccept)
        self.ui.DialogButtonBox.rejected.connect(self.onDialogReject)

    def setup_ui(self):
        self.ui.DataView.setVisible(not self.tree_view)
        self.ui.TreeView.setVisible(self.tree_view)
        if self.tree_view:
            self._view = self.ui.TreeView
            self._view_header = self._view.header()
        else:
            self._view = self.ui.DataView
            self._view_header = self._view.horizontalHeader()
        self._view.selectionModel().selectionChanged.connect(self.OnRowSelected)
        self._view.selectionModel().selectionChanged.connect(self._update_remove_button)
        self.model.modelReset.connect(self._update_remove_button)   # a reset clears the selection without a signal
        self._view.setContextMenuPolicy(Qt.CustomContextMenu)
        self._view.customContextMenuRequested.connect(self.onDataViewContextMenu)
        self._view_header.setContextMenuPolicy(Qt.CustomContextMenu)
        self._view_header.customContextMenuRequested.connect(self.onHeaderContextMenu)
        self.configureColumns()
        self.configureDelegates()
        self.model.dataChanged.connect(self.OnDataChanged)
        self.setFilter()
        self._update_remove_button()
        self.setWindowTitle(self.dialog_window_name)
        self.restore_layout()

    @Slot()
    def onDataViewContextMenu(self, pos):
        contextMenu = QMenu(self._view)
        index = self._view.indexAt(pos)
        self.addIconAction(contextMenu, index)
        if self.custom_context_menu:
            self.customizeContextMenu(contextMenu, index)
        contextMenu.popup(self._view.viewport().mapToGlobal(pos))

    # Every list whose model carries icons offers to set one, without a line of code in the dialog itself - which
    # is the same reason the display side asks the model rather than the dialog (see BaseReferenceModelMixin).
    def addIconAction(self, menu: QMenu, index) -> None:
        entity = self.model.icon_entity() if hasattr(self.model, 'icon_entity') else None
        if entity is None or not index.isValid():
            return
        item_id = self.model.getId(index)
        if not item_id:   # the hidden root of a tree ('tags' seeds one with id 0) is not an element to decorate
            return
        menu.addAction(self.tr("Icon..."), lambda: IconPickerDialog.pick(entity, item_id, self))
        menu.addSeparator()

    @Slot()
    def onHeaderContextMenu(self, pos):
        contextMenu = QMenu(self._view_header)
        contextMenu.addAction(QAction(self.tr("Reset columns"), self, triggered=self.configureColumns))
        contextMenu.popup(self._view.viewport().mapToGlobal(pos))

    @Slot()
    def updateItemType(self, index, new_type):
        self.model.updateItemType(index, new_type)
        self.ui.CommitBtn.setEnabled(True)
        self.ui.RevertBtn.setEnabled(True)

    @Slot()
    def closeEvent(self, event):
        if self.ui.CommitBtn.isEnabled():    # There are uncommitted changes in the table
            answer = QMessageBox().warning(self, self.tr("Confirmation"),
                                           self.tr("You have unsaved changes. Do you want to save them?"),
                                           QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                                           QMessageBox.Save)
            if answer == QMessageBox.Cancel:
                self.setResult(QDialog.Rejected)   # the exit was called off, so it must not report a selection
                event.ignore()
                return
            if answer == QMessageBox.Save:
                self.OnCommit()
                if self.ui.CommitBtn.isEnabled():   # submitAll() refused - the edits are still pending
                    self.setResult(QDialog.Rejected)
                    event.ignore()
                    return
            else:
                self.model.revertAll()
        super().closeEvent(event)

    def configureDelegates(self):
        specs = self.model.column_meta()
        for col, spec in enumerate(specs):
            if not spec.delegate_type:
                continue
            if spec.delegate_type == CmDelegate.BOOL:
                delegate = BoolDelegate(self._view)
            elif spec.delegate_type == CmDelegate.CONSTANT:
                delegate = ConstantLookupDelegate(spec.delegate_details, self._view)
            elif spec.delegate_type == CmDelegate.FLOAT:
                delegate = FloatDelegate(spec.delegate_details, parent=self._view)
            elif spec.delegate_type == CmDelegate.GRID:
                delegate = GridLinesDelegate(self._view)
            elif spec.delegate_type == CmDelegate.LOOKUP:
                delegate = KbSafeRelationalDelegate(self._view)
            elif spec.delegate_type == CmDelegate.REFERENCE:
                delegate = self.referenceDelegate(spec.delegate_details)
            elif spec.delegate_type == CmDelegate.TIMESTAMP:
                delegate = TimestampDelegate(parent=self._view)
            elif spec.delegate_type == CmDelegate.DATE:
                delegate = TimestampDelegate(date_only=True, parent=self._view)
            elif spec.delegate_type == CmDelegate.TIMEZONE:
                delegate = TimezoneDelegate(self._view)
            else:
                continue
            self._view.setItemDelegateForColumn(col, delegate)
            self._delegates.append(delegate)

    # Delegate for a column that picks a record from another list; a list that picks assets overrides it
    def referenceDelegate(self, reference: int):
        if reference == CmReference.TAG:
            return LookupSelectorDelegate(self._view, TagTreeModel, TagsListDialog, self)
        if reference == CmReference.PEER:
            return LookupSelectorDelegate(self._view, PeerTreeModel, PeerListDialog, self)
        raise NotImplementedError(f"Unsupported reference delegate type {reference}")

    def getSelectedName(self):
        if self.selected_id == 0:
            return self.tr("ANY")
        else:
            return self.p_selected_name

    def setSelectedName(self, selected_id):
        pass

    selected_name_changed = Signal()

    SelectedName = Property(str, getSelectedName, setSelectedName, notify=selected_name_changed)

    @Slot()
    def OnDataChanged(self):
        self.ui.CommitBtn.setEnabled(True)
        self.ui.RevertBtn.setEnabled(True)

    @Slot()
    def OnAdd(self):
        idx = self._view.selectionModel().selection().indexes()
        current_index = idx[0] if idx else self.model.index(0, 0)
        self.model.addElement(current_index, in_group=self.group_id)
        self.ui.CommitBtn.setEnabled(True)
        self.ui.RevertBtn.setEnabled(True)

    @Slot()
    def OnChildAdd(self):
        if self.tree_view:
            idx = self.ui.TreeView.selectionModel().selection().indexes()
            current_index = idx[0] if idx else self.model.index(0, 0)
            self.model.addChildElement(current_index)
            self.ui.TreeView.expand(current_index)
            self.ui.CommitBtn.setEnabled(True)
            self.ui.RevertBtn.setEnabled(True)

    # 'EditBtn' is hidden by default; child classes that edit records via a modal dialog make it visible and
    # override this slot. The base grid edits cells in-line, so there is nothing to do here.
    @Slot()
    def OnEdit(self):
        pass

    @Slot()
    def _update_remove_button(self):
        self.ui.RemoveBtn.setEnabled(self._view.selectionModel().hasSelection())

    @Slot()
    def OnRemove(self):
        idx = self._view.selectionModel().selection().indexes()
        if not idx:
            return
        if self.model.removeElement(idx[0]):
            self.ui.CommitBtn.setEnabled(True)
            self.ui.RevertBtn.setEnabled(True)

    @Slot()
    def OnCommit(self):
        if not self.model.submitAll():
            return
        self.model.invalidate_cache()
        self.ui.CommitBtn.setEnabled(False)
        self.ui.RevertBtn.setEnabled(False)

    @Slot()
    def OnRevert(self):
        self.model.revertAll()
        self.ui.CommitBtn.setEnabled(False)
        self.ui.RevertBtn.setEnabled(False)

    def setFilter(self):
        conditions = []
        if self.search_text and self.search_field is not None:
            search = self.search_field.split('-')
            if len(search) == 1:    # Simple search by given text field
                table = self.model.table()
                conditions.append(JalDB.contains_condition(f"{table}.id", table, "id", self.search_field,
                                                           self.search_text))
            elif len(search) == 4:  # Complex search by relation from another table
                # Here search[0] is a field in current table that binds with search[2] field in lookup table search[1]
                # search[3] is a name in lookup table which is used for searching.
                # I.e. self.search_field has format: f_key-lookup_table_name-lookup_id-lookup_field
                conditions.append(JalDB.contains_condition(search[0], search[1], search[2], search[3],
                                                           self.search_text))
            else:
                assert False, f"Unsupported format of search field: {self.search_field}"

        if self.group_id:
            conditions.append(f"{self.group_field}={self.group_id}")

        if self.toggle_field:
            if not self.toggle_state:
                conditions.append(f"{self.toggle_field}>={self.toggle_threshold}")

        conditions += self._extra_conditions()
        self._filter_text = ' AND '.join(conditions)
        self.model.setFilter(self._filter_text)

    # Conditions that a list adds to the common ones
    def _extra_conditions(self) -> list:
        return []

    @Slot()
    def OnSearchChange(self):
        self.search_text = self.ui.SearchString.text()
        self.setFilter()

    @Slot()
    def OnDoubleClicked(self, index):
        self.selected_id = self.model.getId(index)
        self.p_selected_name = self.model.getName(index)
        if self.selection_enabled:
            self.setResult(QDialog.Accepted)
            self.close()

    @Slot()
    def OnGroupChange(self, list_id):
        self.OnRevert()  # Discard all possible changes
        self.group_id = self.ui.GroupCombo.itemData(list_id)
        self.setFilter()

    @Slot()
    def OnToggleChange(self, state):
        if state == 0:
            self.toggle_state = False
        else:
            self.toggle_state = True
        self.setFilter()

    # Elements are replaced in the database directly, so what is typed into the list has to be saved or reverted before
    def _has_unsaved_changes(self) -> bool:
        if not self.ui.CommitBtn.isEnabled():
            return False
        QMessageBox().warning(self, self.tr("Unsaved changes"), self.tr("Save or revert the changes in the list first."),
                              QMessageBox.Ok)
        return True

    # Ids of the open groups, a parent always goes before its children
    def _open_groups(self) -> list:
        view = self.ui.TreeView
        opened = []
        rows = [self.model.index(x, 0, QModelIndex()) for x in range(min(2, self.model.rowCount(QModelIndex())))]
        index = next((x for x in rows if x.isValid()), QModelIndex())   # row 0 is the hidden root of the tree
        while index.isValid():
            if view.isExpanded(index):
                opened.append(self.model.getId(index))
            index = view.indexBelow(index)
        return opened

    # Re-reads the tree after elements were replaced, 'opened' is what _open_groups() returned before it
    def _reload_tree(self, opened: list):
        view = self.ui.TreeView
        position = view.verticalScrollBar().value()
        self.model.beginResetModel()
        self.model.endResetModel()
        self.setFilter()
        for item_id in opened:
            view.expand(self.model.locateItem(item_id))
        view.verticalScrollBar().setValue(position)

    # Reports read the ledger, which is incomplete after a replacement until it is rebuilt
    def _show_report(self, report_window: str, settings: dict):
        if JalDB.total_changes() != self._changes_at_open:
            self._parent.ledger.rebuild()
        self._parent.reports.show_report(report_window, settings, floating=False)

    # this method should fill given menu with actions for element at given index
    def customizeContextMenu(self, menu: QMenu, index):
        raise NotImplementedError(
            "Method customizeContextMenu() isn't implemented in a descendant of ReferenceDataDialog")


# ----------------------------------------------------------------------------------------------------------------------
class PeerListDialog(ReferenceDataDialog):
    def __init__(self, parent=None):
        super().__init__(parent=parent, window_title=self.tr("Peers"))
        self.model = PeerTreeModel(self)
        self.ui.TreeView.setModel(self.model)
        self.setup_ui()
        self._menu_peer_id = 0
        self._menu_peer_name = ''
        self.actionShowUsage = QAction(text=self.tr("Show operations with Peer"), parent=self)
        self.actionReplace = QAction(text=self.tr("Replace with..."), parent=self)
        self.actionShowUsage.triggered.connect(self.showUsageReport)
        self.actionReplace.triggered.connect(self.replacePeer)
        self.actionMerge = QAction(text=self.tr("Merge into group..."), parent=self)
        self.actionMerge.triggered.connect(self.mergeIntoGroups)
        self.ui.RareSince.setDisplayFormat(DateFormat.date(qt=True))
        self.ui.RareSince.setDate(QDate.currentDate().addYears(-2))
        self.ui.RareCheck.toggled.connect(self._on_rare_filter)
        self.ui.RareCount.valueChanged.connect(self._on_rare_filter)
        self.ui.RareSince.dateChanged.connect(self._on_rare_filter)

    def setup_ui(self):
        self.search_field = "name"
        self.tree_view = True
        self.ui.AddChildBtn.setVisible(True)
        self.ui.SearchFrame.setVisible(True)
        self.ui.Toggle.setVisible(False)
        if hasattr(self._parent, "reports"):  # Activate menu only if dialog is called from main window menu
            self.custom_context_menu = True
            self.ui.RareFrame.setVisible(True)
        super().setup_ui()

    def customizeContextMenu(self, menu: QMenu, index):
        self._menu_peer_id = self.model.getId(index)
        self._menu_peer_name = self.model.getName(index)
        self.actionReplace.setEnabled(not JalPeer(self._menu_peer_id).is_predefined())   # it deletes the replaced one
        self.actionMerge.setEnabled(any(JalPeer(x).group_to_merge_into() for x in self._selected_peers()))
        menu.addAction(self.actionShowUsage)
        menu.addAction(self.actionReplace)
        menu.addAction(self.actionMerge)

    def exec(self, enable_selection=False, selected=0):
        self.model.forget_usage()
        return super().exec(enable_selection=enable_selection, selected=selected)

    # A layout saved before the 'Group' column existed gives it a default width and shows it
    def restore_layout(self):
        super().restore_layout()
        column = self.model.fieldIndex("group")
        self._view.setColumnHidden(column, False)
        self._view.setColumnWidth(column, max(self._view.columnWidth(column), self.model.column_meta()[column].width))
        self._view.setColumnHidden(column, not self._filter_text)

    # The filter shows a flat list, so the group of a peer is seen in a column of its own only then
    def setFilter(self):
        super().setFilter()
        self._view.setColumnHidden(self.model.fieldIndex("group"), not self._filter_text)

    def _extra_conditions(self) -> list:
        rare = self.ui.RareCheck.isChecked()
        self.model.set_sort_by_group(rare)
        if not rare:
            return []
        peers = JalPeer.rarely_used(self.ui.RareCount.value(), day_start(self.ui.RareSince.date()))
        return [f"agents.id IN ({','.join(str(x) for x in peers)})"]

    @Slot()
    def _on_rare_filter(self):
        self.setFilter()

    def _selected_peers(self) -> list:
        return [self.model.getId(x) for x in self._view.selectionModel().selectedRows()]

    @Slot()
    def mergeIntoGroups(self):
        if self._has_unsaved_changes():
            return
        selected = self._selected_peers()
        groups = {x: group for x in selected if (group := JalPeer(x).group_to_merge_into())}
        if not groups:
            return
        text = self.tr("Peers to merge into their groups: {}, their operations: {}.\n"
                       "The old names are kept in the notes of the operations. The merged peers are deleted "
                       "together with their locations, and this can't be undone.").format(
            len(groups), sum(JalPeer(x).operations_count() for x in groups))
        if len(groups) < len(selected):
            text += "\n\n" + self.tr("Peers that stay as they are: {} (groups, banks of accounts and peers "
                                     "without a group).").format(len(selected) - len(groups))
        text += "\n\n" + self.tr("Continue?")
        if QMessageBox().warning(self, self.tr("Confirmation"), text, QMessageBox.Yes, QMessageBox.No) != QMessageBox.Yes:
            return
        opened = self._open_groups()
        self.model.usage()   # is read from the ledger, which the merge clears
        JalPeer.merge_into_groups(groups)
        for peer_id, group_id in groups.items():
            self.model.move_usage(peer_id, group_id)
        logging.info(self.tr("Peers merged into their groups: ") + f"{len(groups)}")
        self._reload_tree(opened)

    @Slot()
    def showUsageReport(self):
        settings = {'begin_ts': 0, 'end_ts': today_finish(),
                    'peer_id': self._menu_peer_id}
        self._show_report("PeerReportWindow", settings)

    @Slot()
    def replacePeer(self):
        if self._has_unsaved_changes():
            return
        dialog = SelectReferenceDialog(self, self.tr("Please select peer"),
                                       self.tr("Replace peer '") + self._menu_peer_name + self.tr("' with: "),
                                       PeerTreeModel, PeerListDialog)
        if dialog.exec() != QDialog.Accepted:
            return
        opened = self._open_groups()
        self.model.usage()   # is read from the ledger, which the replacement clears
        reply = QMessageBox().warning(self, '', self.tr("Keep old name in notes?"), QMessageBox.Yes, QMessageBox.No)
        if reply == QMessageBox.Yes:
            JalPeer(self._menu_peer_id).replace_with(dialog.selected_id, old_name=self._menu_peer_name)
        else:
            JalPeer(self._menu_peer_id).replace_with(dialog.selected_id)
        if JalPeer(self._menu_peer_id).name() is None:   # a peer isn't replaced with itself
            self.model.move_usage(self._menu_peer_id, dialog.selected_id)
        logging.info(self.tr("Peer '") + self._menu_peer_name + self.tr("' was successfully replaced"))
        self._reload_tree(opened)


# ----------------------------------------------------------------------------------------------------------------------
class CategoryListDialog(ReferenceDataDialog):
    def __init__(self, parent=None):
        super().__init__(parent=parent, window_title=self.tr("Categories"))
        self.model = CategoryTreeModel(self)
        self.ui.TreeView.setModel(self.model)
        self.setup_ui()
        self._menu_category_id = 0
        self._menu_category_name = ''
        self.actionShowUsage = QAction(text=self.tr("Show operations with Category"), parent=self)
        self.actionReplace = QAction(text=self.tr("Replace with..."), parent=self)
        self.actionShowUsage.triggered.connect(self.showUsageReport)
        self.actionReplace.triggered.connect(self.replaceCategory)

    def setup_ui(self):
        self.search_field = "name"
        self.tree_view = True
        self.ui.AddChildBtn.setVisible(True)
        self.ui.SearchFrame.setVisible(True)
        self.ui.Toggle.setVisible(False)
        if hasattr(self._parent, "reports"):  # Activate menu only if dialog is called from main window menu
            self.custom_context_menu = True
        super().setup_ui()

    def customizeContextMenu(self, menu: QMenu, index):
        self._menu_category_id = self.model.getId(index)
        self._menu_category_name = self.model.getName(index)
        self.actionReplace.setEnabled(not JalCategory(self._menu_category_id).is_predefined())   # it deletes the replaced one
        menu.addAction(self.actionShowUsage)
        menu.addAction(self.actionReplace)

    @Slot()
    def showUsageReport(self):
        settings = {'begin_ts': 0, 'end_ts': today_finish(),
                    'category_id': self._menu_category_id}
        self._show_report("CategoryReportWindow", settings)

    @Slot()
    def replaceCategory(self):
        if self._has_unsaved_changes():
            return
        dialog = SelectReferenceDialog(self, self.tr("Please select category"),
                                       self.tr("Replace category '") + self._menu_category_name + self.tr("' with: "),
                                       CategoryTreeModel, CategoryListDialog)
        if dialog.exec() != QDialog.Accepted:
            return
        opened = self._open_groups()
        JalCategory(self._menu_category_id).replace_with(dialog.selected_id)
        logging.info(self.tr("Category '") + self._menu_category_name + self.tr("' was successfully replaced"))
        self._reload_tree(opened)


# ----------------------------------------------------------------------------------------------------------------------
class TagsListDialog(ReferenceDataDialog):
    def __init__(self, parent=None):
        super().__init__(parent, window_title=self.tr("Tags"))
        self.model = TagTreeModel(parent=self)
        self.ui.TreeView.setModel(self.model)
        self.setup_ui()
        self._menu_tag_id = 0
        self._menu_tag_name = ''
        self.actionShowUsage = QAction(text=self.tr("Show operations with Tag"), parent=self)
        self.actionReplace = QAction(text=self.tr("Replace with..."), parent=self)
        self.actionShowUsage.triggered.connect(self.showUsageReport)
        self.actionReplace.triggered.connect(self.replaceTag)

    def setup_ui(self):
        self.search_field = "tag"
        self.tree_view = True
        self.ui.AddChildBtn.setVisible(True)
        self.ui.SearchFrame.setVisible(True)
        self.ui.Toggle.setVisible(False)
        if hasattr(self._parent, "reports"):  # Activate menu only if dialog is called from main window menu
            self.custom_context_menu = True
        super().setup_ui()

    def customizeContextMenu(self, menu: QMenu, index):
        self._menu_tag_id = self.model.getId(index)
        self._menu_tag_name = self.model.getName(index)
        menu.addAction(self.actionShowUsage)
        menu.addAction(self.actionReplace)

    @Slot()
    def showUsageReport(self):
        settings = {'begin_ts': 0, 'end_ts': today_finish(),
                    'tag_id': self._menu_tag_id}
        self._show_report("TagReportWindow", settings)

    @Slot()
    def replaceTag(self):
        if self._has_unsaved_changes():
            return
        dialog = SelectReferenceDialog(self, self.tr("Please select tag"),
                                       self.tr("Replace tag '") + self._menu_tag_name + self.tr("' with: "),
                                       TagTreeModel, TagsListDialog)
        if dialog.exec() != QDialog.Accepted:
            return
        opened = self._open_groups()
        JalTag(self._menu_tag_id).replace_with(dialog.selected_id)
        logging.info(self.tr("Tag '") + self._menu_tag_name + self.tr("' was successfully replaced"))
        self._reload_tree(opened)


# ----------------------------------------------------------------------------------------------------------------------
class ResidenceDialog(ReferenceDataDialog):
    def __init__(self, parent=None):
        super().__init__(parent, window_title=self.tr("Residence"))
        self.model = ResidenceListModel(self)
        self.ui.DataView.setModel(self.model)
        self.setup_ui()

    def setup_ui(self):
        self.ui.Toggle.setVisible(False)
        super().setup_ui()


# ----------------------------------------------------------------------------------------------------------------------
# Tokens that were found in a wallet but are never imported (unsolicited dust airdrops, scam tokens or tokens
# rejected by the user). Removing a record here un-blacklists the token and it will be imported by the next
# fetch from the blockchain.
class TokenBlacklistDialog(ReferenceDataDialog):
    def __init__(self, parent=None):
        super().__init__(parent, window_title=self.tr("Token blacklist"))
        self.model = TokenBlacklistModel(self)
        self.ui.DataView.setModel(self.model)
        self.setup_ui()

    def setup_ui(self):
        self.search_field = "address"
        self.ui.SearchFrame.setVisible(True)
        self.ui.Toggle.setVisible(False)
        super().setup_ui()
