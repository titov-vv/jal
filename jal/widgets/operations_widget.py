from functools import partial

from PySide6.QtCore import Qt, Slot, Signal, QMetaObject, QModelIndex, QTimer
from PySide6.QtGui import QAction, QActionGroup, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QDialog, QStyle
from jal.constants import Setup, AccountStatus
from jal.ui.ui_operations_widget import Ui_OperationsWidget
from jal.widgets.holdings_menu import HoldingsMenu
from jal.widgets.mdi import MdiWidget
from jal.widgets.custom.date_range_selector import day_bounds
from jal.widgets.selection_dialog import SelectReferenceDialog
from jal.widgets.reference_dialogs import TagsListDialog
from jal.widgets.account_dialog import AccountDialog, AccountListDialog
from jal.db.display_format import DateFormat, ts2dt
from jal.widgets.helpers import (ManipulateDate, TableSelectionRestorer, restore_splitters, save_splitters,
                                 assign_shortcut)
from jal.widgets.delegates import set_grids_metrics
from jal.widgets.icons import JalIcon
from jal.db.settings import JalSettings
from jal.db.account import JalAccount
from jal.db.clock import now_dt
from jal.db.ledger import Ledger
from jal.db.asset import JalAsset
from jal.models.balances_model import BalancesModel
from jal.models.holdings_model import AccountHoldingsModel
from jal.models.operations_model import OperationsModel, OperationsFilterModel
from jal.models.common_models import TagTreeModel
from jal.db.operations import LedgerTransaction
from jal.db.tax_override import JalTaxOverride
from jal.db.transfer_settlement import TransferSettlement
from jal.widgets.bridge_match_dialog import BridgeMatchDialog
from jal.widgets.bridge_convert_dialog import BridgeConvertDialog
from jal.widgets.refund_convert_dialog import RefundConvertDialog
from jal.widgets.swap_convert_dialog import SwapConvertDialog
from jal.widgets.transfer_assign_dialog import TransferAssignDialog
from jal.widgets.transfer_match_dialog import TransferMatchDialog
from jal.widgets.transfer_payment_dialog import TransferPaymentDialog
from jal.widgets.tax_override_dialog import TaxOverrideDialog, decision_lines


# ----------------------------------------------------------------------------------------------------------------------
class OperationsWidget(MdiWidget):
    dbUpdated = Signal()
    BALANCES_WIDTH = 430      # of the Balances panel until the user moves the splitter
    SHOW_BOTH, SHOW_OPERATIONS, SHOW_POSITIONS = range(3)   # what the positions and operations panes show

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ui = Ui_OperationsWidget()
        self.ui.setupUi(self)
        set_grids_metrics(self)
        self.ui.BalanceOperationsSplitter.setSizes([self.BALANCES_WIDTH, 2 * self.BALANCES_WIDTH])   # the rest is stretched
        restore_splitters(self, Setup.SPLITTER_STATE_PREFIX)
        self._parent = parent  # Main window

        self.current_index = None  # this is used in onOperationContextMenu() to track item for menu
        self._account_dialog = None  # built on the first 'Choose account...'

        # Set icons
        self.ui.NewOperationBtn.setIcon(JalIcon[JalIcon.ADD])
        self.ui.CopyOperationBtn.setIcon(JalIcon[JalIcon.COPY])
        self.ui.DeleteOperationBtn.setIcon(JalIcon[JalIcon.REMOVE])
        self.ui.PositionsCollapseBtn.setIcon(self.style().standardIcon(QStyle.SP_ArrowUp))
        self.ui.OperationsCollapseBtn.setIcon(self.style().standardIcon(QStyle.SP_ArrowDown))
        self.ui.DetailsToggleBtn.setIcon(JalIcon[JalIcon.DETAILS_PANE])

        self.ui.FoldBtn.setChecked(JalSettings().getBool("FoldAccruals", False))

        self._panes = JalSettings().getInt("OperationPanes", self.SHOW_BOTH)
        self.ui.DetailsToggleBtn.setChecked(JalSettings().getBool("OperationDetailsVisible", True))

        # Both keys work with the editor closed, when their buttons are hidden, so they open it first
        for button, key, slot in ((self.ui.NewOperationBtn, QKeySequence.New, self.new_operation_by_key),
                                  (self.ui.CopyOperationBtn, QKeySequence("Ctrl+D"), self.copy_operation)):
            shortcut = assign_shortcut(button, key, self)
            shortcut.activated.disconnect()
            shortcut.activated.connect(slot)
        for key in (Qt.Key_Return, Qt.Key_Enter):
            shortcut = QShortcut(QKeySequence(key), self.ui.OperationsTableView)
            shortcut.setContext(Qt.WidgetShortcut)
            shortcut.activated.connect(self.open_current_row)
        assign_shortcut(self.ui.DeleteOperationBtn, QKeySequence.Delete, self.ui.OperationsTableView,
                        Qt.WidgetShortcut)

        # Customize UI configuration
        self.balances_model = BalancesModel(self.ui.BalancesTreeView)
        self.ui.BalancesTreeView.setModel(self.balances_model)
        self.balances_model.modelReset.connect(lambda: self.ui.BalancesNote.showGaps(self.balances_model.gaps()))
        self.ui.BalancesTreeView.setContextMenuPolicy(Qt.CustomContextMenu)

        self.operations_model = OperationsModel(self.ui.OperationsTableView)
        self.operations_filtered_model = OperationsFilterModel(self.ui.OperationsTableView)
        self.operations_filtered_model.setSourceModel(self.operations_model)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(300)
        self.ui.OperationsTableView.setModel(self.operations_filtered_model)
        self.operations_model.configureView()
        self.operations_model.setFolding(self.ui.FoldBtn.isChecked())
        self.ui.OperationsTableView.setContextMenuPolicy(Qt.CustomContextMenu)
        self._selection_restorer = TableSelectionRestorer(self.ui.OperationsTableView)

        self.positions_model = AccountHoldingsModel(self.ui.PositionsTreeView)
        self.ui.PositionsTreeView.setModel(self.positions_model)
        self.ui.PositionsTreeView.setContextMenuPolicy(Qt.CustomContextMenu)
        self.positions_menu = HoldingsMenu(self.ui.PositionsTreeView, self.ui.DateRange.lastDay, self._add_window)
        self._apply_panes()

        self.connect_signals_and_slots()

        self.NewOperationMenu = QMenu()
        self.NewOperationMenu.setToolTipsVisible(True)
        self.ui.OperationsTabs.dbUpdated.connect(self.dbUpdated)
        for key, name in self.ui.OperationsTabs.get_operations_list().items():
            action = self.NewOperationMenu.addAction(name, partial(self.create_operation, key))
            action.setToolTip(self.ui.OperationsTabs.operation_hint(key))
        self.ui.NewOperationBtn.setMenu(self.NewOperationMenu)
        self._statement_menu = parent.ui.menuStatement if parent is not None and hasattr(parent, 'ui') else None
        self.ui.ImportStatementBtn.setMenu(self._statement_menu)
        self.update_first_steps()

        # Setup balance and holdings parameters
        self.ui.CurrencyCombo.setIndex(JalAsset.get_base_currency())

        self.ui.OperationsTableView.selectRow(0)
        self.ui.DateRange.setCurrentIndex(0)

    # The main window saves every splitter it can still see when the application closes, but this window may be
    # closed on its own long before that - so it saves its own two splits on the way out.
    def closeEvent(self, event):
        save_splitters(self, Setup.SPLITTER_STATE_PREFIX)
        super().closeEvent(event)

    def connect_signals_and_slots(self):
        self.ui.CurrencyCombo.changed.connect(self.ui.BalancesTreeView.model().setCurrency)
        self.ui.CurrencyCombo.changed.connect(self.update_positions)
        self.ui.PositionsTreeView.customContextMenuRequested.connect(self.positions_context_menu)
        self.ui.PositionsCollapseBtn.clicked.connect(self.move_panes_up)
        self.ui.OperationsCollapseBtn.clicked.connect(self.move_panes_down)
        self.ui.DetailsToggleBtn.clicked.connect(self.toggle_details)
        self.ui.OperationsTableView.clicked.connect(self.operation_clicked)
        self.ui.OperationsTableView.doubleClicked.connect(self.operation_double_clicked)
        self.ui.BalancesTreeView.doubleClicked.connect(self.balance_double_click)
        self.ui.BalancesTreeView.customContextMenuRequested.connect(self.balances_context_menu)
        self.ui.BalancesTreeView.expanded.connect(partial(self.balances_model.setGroupExpanded, expanded=True))
        self.ui.BalancesTreeView.collapsed.connect(partial(self.balances_model.setGroupExpanded, expanded=False))
        self.ui.DateRange.changed.connect(self.period_changed)
        self.ui.ResetAccountBtn.clicked.connect(partial(self.set_account, 0))
        self.ui.FoldBtn.toggled.connect(self.fold_accruals)
        self.ui.SearchString.textChanged.connect(self.search_typed)
        self.ui.SearchString.returnPressed.connect(self.update_operations_filter)
        self._search_timer.timeout.connect(self.update_operations_filter)
        self.ui.OperationsTableView.selectionModel().selectionChanged.connect(self.operation_selection_change)
        self.operations_model.modelReset.connect(partial(self.operation_selection_change, None, None))  # Use the same slot with NULL-parameters to clean operation view
        self.ui.OperationsTableView.customContextMenuRequested.connect(self.operation_context_menu)
        self.ui.DeleteOperationBtn.clicked.connect(self.delete_operation)
        self.ui.CopyOperationBtn.clicked.connect(self.ui.OperationsTabs.copy_operation)
        self.ui.CreateAccountBtn.clicked.connect(self.create_first_account)
        self.ui.OpeningBalanceBtn.clicked.connect(self.enter_opening_balance)
        self.operations_filtered_model.modelReset.connect(self.update_search_offer)
        self.ui.SearchAllDatesBtn.clicked.connect(self.search_all_dates)

    # Shows operations and positions of the account, or operations of all accounts for 0
    def set_account(self, account_id):
        self.operations_model.setAccount(account_id)
        self.balances_model.setShownAccount(account_id)
        self.ui.ResetAccountBtn.setText(f"{JalAccount(account_id).name()} ✕" if account_id else "")
        self.ui.ResetAccountBtn.setVisible(bool(account_id))
        self.update_positions()

    # Reaches the accounts that the Balances panel doesn't list: those with nothing on them
    @Slot()
    def choose_account(self):
        if self._account_dialog is None:
            self._account_dialog = AccountListDialog(self)
        self._account_dialog.setFilter()
        if self._account_dialog.exec(enable_selection=True):
            self.set_account(self._account_dialog.selected_id)

    # Operations of the period; balances and positions at its last day
    @Slot()
    def period_changed(self, begin, end):
        self.operations_model.setDateRange(begin, end)
        day = self.ui.DateRange.lastDay()
        self.ui.BalanceBox.setTitle(self.tr("Balances on {}").format(day.toString(DateFormat.date(qt=True))))
        self.balances_model.setDate(day)
        self.update_positions()

    # What the shown account holds at the last day of the period and in the chosen currency
    def update_positions(self, *_args):
        currency_id = self.ui.CurrencyCombo.selected_id
        if not currency_id:
            return
        self.positions_model.showAccount(self.operations_model.getAccount(), currency_id, self.ui.DateRange.lastDay())
        self._apply_panes()

    def _add_window(self, *args, **kwargs):
        return self._parent.reports.mdi_area().addWindow(*args, **kwargs)

    @Slot()
    def positions_context_menu(self, pos):
        index = self.ui.PositionsTreeView.indexAt(pos)
        if not index.isValid():
            return
        menu = QMenu(self.ui.PositionsTreeView)
        self.positions_menu.add_actions(menu, index)
        if menu.actions():
            menu.popup(self.ui.PositionsTreeView.viewport().mapToGlobal(pos))

    # Shows the panes the current state asks for. Without positions to show only the operations are there to look at.
    def _apply_panes(self):
        panes = self._panes if self.positions_model.hasPositions() else None
        operations_on = panes != self.SHOW_POSITIONS
        self.ui.PositionsPane.setVisible(panes in (self.SHOW_BOTH, self.SHOW_POSITIONS))
        self.ui.OperationsPane.setVisible(operations_on)
        self.ui.OperationsCollapseBtn.setVisible(panes is not None)
        self.ui.PositionsCollapseBtn.setToolTip(self.tr("Show operations") if panes == self.SHOW_POSITIONS
                                                else self.tr("Hide positions"))
        self.ui.OperationsCollapseBtn.setToolTip(self.tr("Show positions") if panes == self.SHOW_OPERATIONS
                                                 else self.tr("Hide operations"))
        details_were_hidden = self.ui.OperationDetails.isHidden()
        self.ui.OperationDetails.setVisible(operations_on and self.ui.DetailsToggleBtn.isChecked())
        if details_were_hidden and not self.ui.OperationDetails.isHidden():
            self._load_selected_operation()

    # The editor isn't filled while it is closed, so it catches up with the selection when it opens
    def _load_selected_operation(self):
        otype, oid = LedgerTransaction.NA, 0
        rows = self.ui.OperationsTableView.selectionModel().selectedRows()
        if len(rows) == 1:
            otype, oid = self._operation_at(rows[0])
        self.ui.OperationsTabs.show_operation(otype, oid)

    # False if the editor has to stay because the user chose to keep its unsaved changes
    def _can_close_details(self) -> bool:
        return self.ui.OperationDetails.isHidden() or self.ui.OperationsTabs.show_operation(LedgerTransaction.NA, 0)

    def _set_panes(self, panes: int):
        if panes == self.SHOW_POSITIONS and not self._can_close_details():
            return
        self._panes = panes
        JalSettings().setValue("OperationPanes", panes)
        self._apply_panes()

    @Slot()
    def move_panes_up(self):
        self._set_panes(self.SHOW_BOTH if self._panes == self.SHOW_POSITIONS else self.SHOW_OPERATIONS)

    @Slot()
    def move_panes_down(self):
        self._set_panes(self.SHOW_BOTH if self._panes == self.SHOW_OPERATIONS else self.SHOW_POSITIONS)

    @Slot(bool)
    def toggle_details(self, checked: bool):
        if not checked and not self._can_close_details():
            self.ui.DetailsToggleBtn.setChecked(True)
            return
        JalSettings().setValue("OperationDetailsVisible", checked)
        self._apply_panes()

    # Accruals are folded unless something is searched for, as a search has to find every operation
    @Slot(bool)
    def fold_accruals(self, folded: bool):
        JalSettings().setValue("FoldAccruals", folded)
        self.operations_model.setFolding(folded and not self.operations_filtered_model.hasSearch())

    def _is_folded(self, index) -> bool:
        return index.isValid() and self.operations_model.is_folded(self.operations_filtered_model.mapToSource(index).row())

    # Opens or closes the row of folded accruals, which stays where it is on screen
    def _toggle_folded(self, index):
        view = self.ui.OperationsTableView
        position = view.verticalScrollBar().value()
        row = self.operations_model.toggle_folded(self.operations_filtered_model.mapToSource(index).row())
        view.setCurrentIndex(self.operations_filtered_model.mapFromSource(self.operations_model.index(row, index.column())))
        view.verticalScrollBar().setValue(position)

    # The arrow of folded accruals is in the first column
    @Slot(QModelIndex)
    def operation_clicked(self, index):
        if index.column() == 0 and self._is_folded(index) and QApplication.keyboardModifiers() == Qt.NoModifier:
            self._toggle_folded(index)

    @Slot(QModelIndex)
    def operation_double_clicked(self, index):
        if not self._is_folded(index):
            self.open_details()
        elif index.column() != 0:   # there the first click has done it
            self._toggle_folded(index)

    @Slot()
    def open_current_row(self):
        index = self.ui.OperationsTableView.currentIndex()
        if self._is_folded(index):
            self._toggle_folded(index)
        else:
            self.open_details()

    # Makes sure the operations and the editor are on screen
    @Slot()
    def open_details(self):
        if self._panes == self.SHOW_POSITIONS:
            self._panes = self.SHOW_BOTH
            JalSettings().setValue("OperationPanes", self._panes)
        self.ui.DetailsToggleBtn.setChecked(True)
        JalSettings().setValue("OperationDetailsVisible", True)
        self._apply_panes()

    # Delayed because the button's menu opens at the button, which gets its place only after the editor is laid out
    @Slot()
    def new_operation_by_key(self):
        self.open_details()
        QMetaObject.invokeMethod(self.ui.NewOperationBtn, "click", Qt.ConnectionType.QueuedConnection)

    @Slot()
    def copy_operation(self):
        self.open_details()
        self.ui.OperationsTabs.copy_operation()

    @Slot()
    def delete_operation(self):
        rows = []
        for index in self.ui.OperationsTableView.selectionModel().selectedRows():
            rows.append(self.operations_filtered_model.mapToSource(index).row())
        rows = [x for x in rows if not self.operations_model.is_folded(x)]
        if not rows:
            return
        count = len({self.operations_model.get_operation(row)[1] for row in rows})   # a fee row is of the same operation
        text = self.tr("Delete the selected operations (total: {})?").format(count)
        decisions = self._tax_decisions(rows)
        if decisions:
            text += "\n\n" + self.tr("These tax decisions will be deleted with them:") + "\n" + decisions
        if QMessageBox().warning(self, self.tr("Confirmation"), text,
                                 QMessageBox.Yes, QMessageBox.No) == QMessageBox.No:
            return
        self.operations_model.delete_rows(rows)
        self._emit_without_selection()

    # The tax decisions of the operations in the rows, as decision_lines() lists them
    def _tax_decisions(self, rows) -> str:
        found, seen = [], set()
        for row in rows:
            otype, oid = self.operations_model.get_operation(row)
            if oid in seen:   # a fee row of the same operation
                continue
            seen.add(oid)
            items = JalTaxOverride.for_operation(oid)
            if items:
                operation = LedgerTransaction.get_operation(otype, oid)
                found += [(operation, x) for x in items]
        return decision_lines(found)

    @Slot()
    def create_operation(self, operation_type):
        self.ui.OperationsTabs.new_operation(operation_type, self.operations_model.getAccount())

    # While the ledger has no operations, the place of their list is taken by the steps that lead to the first one
    def update_first_steps(self):
        empty, has_accounts = Ledger.is_empty(), JalAccount.any_exists()
        self.ui.FirstStepsFrame.setVisible(empty)
        self.update_search_offer()
        for widget in (self.ui.NoAccountsLbl, self.ui.CreateAccountBtn):
            widget.setVisible(not has_accounts)
        for widget in (self.ui.NoOperationsLbl, self.ui.OpeningBalanceBtn):
            widget.setVisible(has_accounts)
        self.ui.ImportStatementBtn.setVisible(self._statement_menu is not None and not self._statement_menu.isEmpty())

    # The new account becomes the shown one, so its opening balance is entered without a search for it
    @Slot()
    def create_first_account(self):
        dialog = AccountDialog(self)
        dialog.createNewRecord()
        if dialog.exec() == QDialog.Accepted:
            self.set_account(dialog.getSelectedId())
            self.update_first_steps()

    @Slot()
    def enter_opening_balance(self):
        self.open_details()
        self.create_operation(LedgerTransaction.OpeningBalance)

    @Slot(str)
    def search_typed(self, text):
        if not text.strip():     # clearing is cheap at any length
            self.update_operations_filter()
        else:
            self._search_timer.start()

    @Slot()
    def update_operations_filter(self):
        self._search_timer.stop()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            text = self.ui.SearchString.text()
            if text.strip():
                self.operations_model.setFolding(False)
            self.operations_filtered_model.setSearch(text)
            if not text.strip():
                self.operations_model.setFolding(self.ui.FoldBtn.isChecked())
            self.update_search_offer()
        finally:
            QApplication.restoreOverrideCursor()

    # A search that finds nothing in a part of the history gives the place of the list to an offer to search it all
    @Slot()
    def update_search_offer(self):
        first_steps = not self.ui.FirstStepsFrame.isHidden()
        offer = not first_steps and self.operations_filtered_model.hasSearch() \
            and not self.operations_filtered_model.rowCount() and not self.ui.DateRange.coversAllDates()
        self.ui.SearchOfferFrame.setVisible(offer)
        self.ui.OperationsTableView.setVisible(not offer and not first_steps)

    @Slot()
    def search_all_dates(self):
        self.ui.SearchString.setFocus()   # the button is about to be hidden
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.ui.DateRange.showAllDates()
        finally:
            QApplication.restoreOverrideCursor()

    @Slot()
    def balance_double_click(self, index):
        self.set_account(index.model().getAccountId(index))

    @Slot()
    def operation_selection_change(self, selected, deselected):
        if self._selection_restorer.busy() or self.ui.OperationDetails.isHidden():
            return
        otype = LedgerTransaction.NA
        oid = 0
        if len(self.ui.OperationsTableView.selectionModel().selectedRows()) == 1:
            idx = selected.indexes()
            if idx:
                selected_row = self.operations_filtered_model.mapToSource(idx[0]).row()
                otype, oid = self.operations_model.get_operation(selected_row)
        if not self.ui.OperationsTabs.show_operation(otype, oid):
            self._selection_restorer.restore(deselected)   # the user chose to stay with the unsaved operation

    @Slot()
    def operation_context_menu(self, pos):
        contextMenu = QMenu(self.ui.OperationsTableView)
        actionReconcile = QAction(JalIcon[JalIcon.OK], self.tr("Reconcile"), self)
        actionReconcile.triggered.connect(self.reconcile_at_current_operation)
        actionTag = QAction(JalIcon[JalIcon.TAG], self.tr("Assign tag"), self)
        actionTag.triggered.connect(self.assign_tag)
        actionTax = QAction(JalIcon[JalIcon.TAX], self.tr("Tax treatment…"), self)
        actionTax.triggered.connect(self.edit_tax_treatment)
        actionCopy = QAction(JalIcon[JalIcon.COPY], self.tr("Copy"), self)
        actionCopy.triggered.connect(self.copy_operation)
        actionDelete = QAction(JalIcon[JalIcon.REMOVE], self.tr("Delete"), self)
        actionDelete.triggered.connect(self.delete_operation)
        actionMatchBridge = QAction(JalIcon[JalIcon.TRANSFER_ASSET_IN], self.tr("Match cross-chain legs…"), self)
        actionMatchBridge.triggered.connect(self.match_bridge)
        contextMenu.addAction(actionReconcile)
        contextMenu.addSeparator()
        contextMenu.addAction(actionTag)
        contextMenu.addAction(actionTax)
        contextMenu.addSeparator()
        contextMenu.addAction(actionCopy)
        contextMenu.addAction(actionDelete)
        self.current_index = self.ui.OperationsTableView.indexAt(pos)
        single = len(self.ui.OperationsTableView.selectionModel().selectedRows()) == 1
        folded = any(self._is_folded(x) for x in self.ui.OperationsTableView.selectionModel().selectedRows())
        actionReconcile.setEnabled(single and not folded)
        actionCopy.setEnabled(single and not folded)
        actionTag.setEnabled(not folded)
        actionDelete.setEnabled(not folded)
        actionTax.setEnabled(single and self._operation_at(self.current_index)[1] != 0)
        # Matching is offered only on a pending half-bridge - a cross-chain leg still waiting for its
        # counterpart, which pairing turns into a complete bridge or into a cross-chain swap
        if single and self._is_pending_bridge(self.current_index):
            contextMenu.addSeparator()
            contextMenu.addAction(actionMatchBridge)
        # ... and the same for a transfer that knows only one of its ends. The worklist for those is the Unsettled
        # transfers report, which is where they are worked through in bulk; these are the same actions offered where
        # the user happens to be standing, for the leg they are already looking at.
        if single and self._is_pending_transfer(self.current_index):
            contextMenu.addSeparator()
            for action in self._pending_transfer_actions(self._operation_at(self.current_index)[1]):
                contextMenu.addAction(action)
        contextMenu.popup(self.ui.OperationsTableView.viewport().mapToGlobal(pos))

    # The settlements of a one-legged transfer, as menu actions. They are built here rather than kept as members
    # because each has to outlive the menu only as long as it is shown.
    # Recording the leg as a spending or an income is offered for the leg 'oid' when it is one of money.
    def _pending_transfer_actions(self, oid: int = 0) -> list:
        actions = []
        offered = [(JalIcon.TRANSFER_IN, self.tr("Assign an account…"), self.assign_transfer_end),
                   (JalIcon.TRANSFER_OUT, self.tr("Match with another leg…"), self.match_transfer_leg),
                   (JalIcon.TRANSFER_ASSET_OUT, self.tr("Convert into a swap…"), self.convert_leg_to_swap),
                   (JalIcon.TRANSFER_ASSET_IN, self.tr("Convert into a bridge…"), self.convert_leg_to_bridge),
                   (JalIcon.GAS_FEE, self.tr("Record as failed and refunded…"), self.convert_leg_to_refund)]
        if oid and not TransferSettlement().refusal_to_convert_to_income_spending(oid):
            offered.append((JalIcon.MINUS, self.tr("Record as a spending or an income…"), self.convert_leg_to_payment))
        for icon, name, slot in offered:
            action = QAction(JalIcon[icon], name, self)
            action.triggered.connect(slot)
            actions.append(action)
        return actions

    # (otype, oid) of the operation at a proxy-model index, or (NA, 0) if the index is invalid
    def _operation_at(self, index):
        if not index.isValid():
            return LedgerTransaction.NA, 0
        source_row = self.operations_filtered_model.mapToSource(index).row()
        return self.operations_model.get_operation(source_row)

    def _is_pending_bridge(self, index) -> bool:
        otype, oid = self._operation_at(index)
        if otype != LedgerTransaction.Bridge:
            return False
        return LedgerTransaction.get_operation(otype, oid).is_pending()

    # A transfer that knows only one of its ends - the shape every settlement below acts on
    def _is_pending_transfer(self, index) -> bool:
        otype, oid = self._operation_at(index)
        if otype != LedgerTransaction.Transfer:
            return False
        return LedgerTransaction.get_operation(otype, oid).is_pending()

    @Slot()
    def edit_tax_treatment(self):
        otype, oid = self._operation_at(self.current_index)
        if oid and TaxOverrideDialog(otype, oid, self).exec() == QDialog.Accepted:
            self.operations_model.refresh_tax_overrides()
            editor = self.ui.OperationsTabs.currentWidget()
            if hasattr(editor, "refresh_tax_decisions"):
                editor.refresh_tax_decisions()

    @Slot()
    def match_bridge(self):
        otype, oid = self._operation_at(self.current_index)
        if otype != LedgerTransaction.Bridge:
            return
        if BridgeMatchDialog(oid, self).exec() == QDialog.Accepted:
            self._emit_without_selection()

    @Slot()
    def assign_transfer_end(self):
        self._settle_pending_transfer(TransferAssignDialog)

    @Slot()
    def match_transfer_leg(self):
        self._settle_pending_transfer(TransferMatchDialog)

    @Slot()
    def convert_leg_to_swap(self):
        self._settle_pending_transfer(SwapConvertDialog)

    @Slot()
    def convert_leg_to_bridge(self):
        self._settle_pending_transfer(BridgeConvertDialog)

    @Slot()
    def convert_leg_to_refund(self):
        self._settle_pending_transfer(RefundConvertDialog)

    @Slot()
    def convert_leg_to_payment(self):
        self._settle_pending_transfer(TransferPaymentDialog)

    # Opens one of the settlement dialogs on the selected pending leg. They all take the leg's oid and report through
    # 'changed' whether they wrote anything, so what is left is to tell the main window to rebuild the ledger - every
    # one of them writes real operations.
    def _settle_pending_transfer(self, dialog_class) -> None:
        otype, oid = self._operation_at(self.current_index)
        if otype != LedgerTransaction.Transfer or not oid:
            return
        dialog = dialog_class(oid, parent=self)
        dialog.exec()
        if dialog.changed:
            self._emit_without_selection()

    @Slot()
    def balances_context_menu(self, pos):
        index = self.ui.BalancesTreeView.indexAt(pos)
        account_id = self.balances_model.data(index, BalancesModel.ACCOUNT_ROLE) if index.isValid() else 0
        contextMenu = QMenu(self.ui.BalancesTreeView)
        contextMenu.addAction(self.tr("Choose account..."), self.choose_account)
        contextMenu.addSeparator()
        # Which accounts the view reaches down to. The three views nest, so they are one exclusive choice and
        # not three independent switches: each shows a status and everything above it (see AccountStatus).
        shown_status = self.balances_model.minStatus()
        accounts_submenu = contextMenu.addMenu(self.tr("Show accounts"))
        status_group = QActionGroup(accounts_submenu)
        for min_status, name in AccountStatus().visibility_names().items():
            action = QAction(name, accounts_submenu)
            action.setCheckable(True)
            action.setChecked(min_status == shown_status)
            action.triggered.connect(partial(self.ui.BalancesTreeView.model().setMinStatus, min_status))
            status_group.addAction(action)
            accounts_submenu.addAction(action)
        # Create a menu item to show account balance with/without credit limit
        actionUseCreditLimit = QAction(self.tr("Use credit limits"), self)
        actionUseCreditLimit.setCheckable(True)
        actionUseCreditLimit.setChecked(JalSettings().getBool("UseAccountCreditLimit", True))
        actionUseCreditLimit.toggled.connect(self.ui.BalancesTreeView.model().useCreditLimits)
        contextMenu.addAction(actionUseCreditLimit)
        actionGroupByTag = QAction(self.tr("Group by tag"), self)
        actionGroupByTag.setCheckable(True)
        actionGroupByTag.setChecked(JalSettings().getBool("GroupBalancesByTag", False))
        actionGroupByTag.toggled.connect(self.ui.BalancesTreeView.model().groupByTag)
        contextMenu.addAction(actionGroupByTag)
        contextMenu.addSeparator()
        actionBalanceHistory = QAction(JalIcon[JalIcon.CHART], self.tr("Balance history chart"), self)
        actionBalanceHistory.triggered.connect(partial(self.show_balance_history_chart, account_id))
        if account_id:
            actionBalanceHistory.setEnabled(True)
        else:
            actionBalanceHistory.setEnabled(False)
        contextMenu.addAction(actionBalanceHistory)
        contextMenu.addSeparator()
        actionExpandAll = QAction(text=self.tr("Expand all"), parent=self)
        actionExpandAll.triggered.connect(self.ui.BalancesTreeView.expandAll)
        contextMenu.addAction(actionExpandAll)
        actionCollapseAll = QAction(text=self.tr("Collapse all"), parent=self)
        actionCollapseAll.triggered.connect(self.ui.BalancesTreeView.collapseAll)
        contextMenu.addAction(actionCollapseAll)
        contextMenu.popup(self.ui.BalancesTreeView.viewport().mapToGlobal(pos))

    @Slot()
    def reconcile_at_current_operation(self):
        if not self.current_index.isValid():   # the menu was opened below the last row
            return
        idx = self.operations_filtered_model.mapToSource(self.current_index)
        timestamp = self.operations_model.data(idx, Qt.UserRole, field="timestamp")
        account_id = self.operations_model.data(idx, Qt.UserRole, field="account_id")
        account = JalAccount(account_id)
        if timestamp < account.reconciled_at():
            question = self.tr("Account '{}' is already reconciled up to {}.\n"
                               "Do you want to move this date back to {}?")
            question = question.format(account.name(), ts2dt(account.reconciled_at()), ts2dt(timestamp))
            if QMessageBox().warning(self, self.tr("Confirmation"), question, QMessageBox.Yes | QMessageBox.No,
                                     QMessageBox.No) != QMessageBox.Yes:
                return
        account.reconcile(timestamp)
        self.operations_model.refresh()

    # Called by the main window after every ledger rebuild; the operations list is read from the rebuilt ledger
    def refresh(self):
        self.balances_model.update()
        self.update_positions()
        self.operations_model.refresh()
        self.update_first_steps()

    # Asks for the ledger rebuild with no row selected, so the reload after it doesn't select whatever took the row
    def _emit_without_selection(self):
        self.ui.OperationsTableView.clearSelection()
        self.dbUpdated.emit()

    @Slot()
    def assign_tag(self):
        rows = []
        for index in self.ui.OperationsTableView.selectionModel().selectedRows():
            rows.append(self.operations_filtered_model.mapToSource(index).row())
        dialog = SelectReferenceDialog(self, self.tr("Please select tag"),
                                       self.tr("Choose tag to be assigned to selected operations:"),
                                       TagTreeModel, TagsListDialog)
        if dialog.exec() != QDialog.Accepted:
            return
        self.operations_model.assign_tag_to_rows(rows, dialog.selected_id)
        self.dbUpdated.emit()

    @Slot()
    def show_balance_history_chart(self, account_id):
        begin, end = day_bounds(*ManipulateDate.previous_quarter(now_dt().date()))
        details = {'begin_ts': begin, 'end_ts': end, 'account_id': account_id}
        self._parent.reports.show_report("NetWorthReportWindow", details)
