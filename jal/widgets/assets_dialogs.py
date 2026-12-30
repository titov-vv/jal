import logging
from PySide6.QtCore import Qt, Signal, Slot, QPoint
from PySide6.QtWidgets import QAbstractItemView, QDialog, QMenu, QMessageBox
from jal.ui.ui_asset_list_dlg import Ui_AssetsListDialog
from jal.db.asset import JalAsset
from jal.models.asset_models import SymbolsListModel
from jal.models.common_models import QuotesListModel
from jal.db.ledger import Ledger
from jal.db.symbol import JalSymbol
from jal.constants import IconOwner, PredefinedAsset, AssetLocation, CmReference
from jal.widgets.delegates import ConstantLookupDelegate, AssetSelectorDelegate, set_grids_metrics
from jal.widgets.icons import JalIcon
from jal.widgets.reference_view import ReferenceViewMixin
from jal.widgets.icon_picker import IconPickerDialog
from jal.widgets.reference_dialogs import ReferenceDataDialog
from jal.widgets.symbol_dialog import SymbolDialog


# ----------------------------------------------------------------------------------------------------------------------
class SymbolListDialog(ReferenceViewMixin, QDialog):
    selection_done = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ui = Ui_AssetsListDialog()
        self.ui.setupUi(self)
        set_grids_metrics(self)
        self._parent = parent
        self._type_id = None
        self._currency_id = None
        self._location_id = None
        self._search_text = ''
        self.selection_enabled = False
        self.selected_id = 0
        self.p_selected_name = ''
        self.model = SymbolsListModel(self)
        self._view = self.ui.DataView
        self._view_header = self.ui.DataView.horizontalHeader()
        self.setup_ui()
        self.restore_layout()

        self.ui.AddBtn.setIcon(JalIcon[JalIcon.ADD])
        self.ui.EditBtn.setIcon(JalIcon[JalIcon.EDIT])
        self.ui.RemoveBtn.setIcon(JalIcon[JalIcon.REMOVE])

        self.ui.AssetTypeCombo.currentIndexChanged.connect(self.subset_changed)
        self.ui.CurrencyCombo.currentIndexChanged.connect(self.subset_changed)
        self.ui.LocationCombo.currentIndexChanged.connect(self.subset_changed)
        self.ui.SearchString.textChanged.connect(self.search_changed)
        self.ui.DataView.doubleClicked.connect(self.onDoubleClicked)
        self.ui.DataView.selectionModel().selectionChanged.connect(self.onRowSelected)
        self.ui.DialogButtonBox.accepted.connect(self.onDialogAccept)
        self.ui.DialogButtonBox.rejected.connect(self.onDialogReject)
        self.ui.AddBtn.clicked.connect(self.onAdd)
        self.ui.EditBtn.clicked.connect(self.onEdit)
        self.ui.RemoveBtn.clicked.connect(self.onRemove)
        self.ui.DataView.setContextMenuPolicy(Qt.CustomContextMenu)
        self.ui.DataView.customContextMenuRequested.connect(self.onContextMenu)

    def setup_ui(self):
        self.ui.DataView.setModel(self.model)
        self.ui.DataView.setEditTriggers(QAbstractItemView.NoEditTriggers)
        PredefinedAsset().load2combo(self.ui.AssetTypeCombo)
        self.configureColumns()

        PredefinedAsset().load2combo(self.ui.AssetTypeCombo, with_empty=True)
        self.ui.CurrencyCombo.clear()
        self.ui.CurrencyCombo.addItem('', userData=None)
        for currency_id, symbol in sorted([(x.id(), x.symbol()) for x in JalAsset.get_currencies()], key=lambda x: x[1]):
            self.ui.CurrencyCombo.addItem(symbol, currency_id)
        AssetLocation().load2combo(self.ui.LocationCombo, with_empty=True)
        self._location_delegate = ConstantLookupDelegate(AssetLocation, self.ui.DataView)
        self.ui.DataView.setItemDelegateForColumn(self.model.fieldIndex("location_id"), self._location_delegate)

    @Slot()
    def onAdd(self):
        dialog = SymbolDialog(self)
        dialog.createNewRecord()
        if dialog.exec() == QDialog.Accepted:
            self.setFilter()

    @Slot()
    def onEdit(self):
        idx = self.ui.DataView.currentIndex()
        if not idx.isValid():
            return
        asset_id = self.model.record(idx.row()).value('asset_id')
        dialog = SymbolDialog(self)
        dialog.setSelectedId(asset_id)
        if dialog.exec() == QDialog.Accepted:
            self.setFilter()

    @Slot()
    def onRemove(self):
        idx = self.ui.DataView.currentIndex()
        if not idx.isValid():
            return
        symbol_id = self.model.getId(idx)
        symbol = self.model.getName(idx)
        if self.model.is_last_symbol(symbol_id):
            asset_name = self.model.getValueDetails(symbol_id)
            question = self.tr("'{}' is the last symbol of asset '{}'. Removing it will also remove the asset "
                               "itself together with its full transaction history. Continue?").format(symbol, asset_name)
        else:
            question = self.tr("Remove symbol '{}'?").format(symbol)
        losses = SymbolDialog.removal_losses(symbol_id, self.model.is_last_symbol(symbol_id))
        if losses:
            question += "\n\n" + losses
        if QMessageBox().warning(self, self.tr("Confirmation"), question, QMessageBox.Yes, QMessageBox.No) != QMessageBox.Yes:
            return
        if self.model.remove_symbol(symbol_id):
            self.setFilter()

    @Slot(QPoint)
    def onContextMenu(self, position):
        index = self.ui.DataView.indexAt(position)
        if not index.isValid() or self.selection_enabled:
            return   # while the dialog is being used to PICK a symbol, acting on one is not what a click means
        self.ui.DataView.setCurrentIndex(index)
        menu = QMenu(self.ui.DataView)
        # The icon belongs to the LISTING this row is, not to the asset behind it: a coin deployed on two chains
        # is two listings, and each wears its own logo (see JalAsset.listing_id).
        symbol_id = self.model.getId(index)
        menu.addAction(self.tr("Icon..."), lambda: IconPickerDialog.pick(IconOwner.Symbol, symbol_id, self))
        menu.addSeparator()
        menu.addAction(self.tr("Merge asset into..."), self.onMergeAsset)
        menu.popup(self.ui.DataView.viewport().mapToGlobal(position))

    # Declares that the asset behind the chosen listing and the asset behind another one are one and the same thing,
    # and folds the first into the second.
    #
    # It is offered on a LISTING because that is what this dialog lists, and it is a listing that shows the problem:
    # a coin whose ticker was changed on one chain is fetched as an asset of its own (see
    # Statement._resolve_cross_chain_token), so what the user sees is two rows that they know are one coin. Nothing
    # can tell that from the data - the two contract addresses are genuinely different tokens as far as any chain is
    # concerned - so it stays an assertion the user makes, like naming the account at a transfer's missing end.
    @Slot()
    def onMergeAsset(self):
        index = self.ui.DataView.currentIndex()
        if not index.isValid():
            return
        merged = JalSymbol(self.model.getId(index)).asset()
        selector = SymbolListDialog(self)
        if selector.exec(enable_selection=True) != QDialog.Accepted:
            return
        survivor = JalSymbol(selector.selected_id).asset()
        refusal = merged.refusal_to_replace(survivor.id())
        if refusal:
            QMessageBox().warning(self, self.tr("Assets are not merged"), refusal)
            return
        # Everything the merged asset was is renamed rather than deleted, but the ledger is dropped and has to be
        # recalculated - so the user is told what it costs before it happens rather than after
        question = self.tr("'{}' will become part of '{}': its symbols, quotes and whole history move over and the "
                           "asset itself is removed. The ledger will be rebuilt. Continue?").format(merged.name(),
                                                                                                    survivor.name())
        if QMessageBox().warning(self, self.tr("Confirmation"), question,
                                 QMessageBox.Yes, QMessageBox.No) != QMessageBox.Yes:
            return
        merged_name = merged.name()
        refusal = merged.replace_with(survivor.id())
        if refusal:
            QMessageBox().warning(self, self.tr("Assets are not merged"), refusal)
            return
        logging.info(self.tr("Asset '") + merged_name + self.tr("' was merged into '") + survivor.name() + "'")
        # Rebuilt here and now rather than left for the next start: replace_with() drops the ledger, and until it is
        # recalculated every report is empty - which looks like the merge destroyed the history it in fact moved.
        # From scratch and without asking again, because the whole ledger is what is gone and the cost was the
        # question already answered above.
        Ledger().rebuild(from_timestamp=0)
        self.setFilter()

    @Slot()
    def onDoubleClicked(self, index):
        self.selected_id = self.model.getId(index)
        self.p_selected_name = self.model.getName(index)
        if self.selection_enabled:
            self.setResult(QDialog.Accepted)
            self.close()

    # Parameters a ReferenceSelector passes with its request; exec() re-reads the list after them
    def set_parameters(self, params: dict):
        self._currency_id = params.get('currency_id', None)
        if self._currency_id:
            idx = self.ui.CurrencyCombo.findData(self._currency_id)
            if idx >= 0:
                self.ui.CurrencyCombo.setCurrentIndex(idx)

    @Slot()
    def subset_changed(self):
        self._type_id = self.ui.AssetTypeCombo.currentData()
        self._currency_id = self.ui.CurrencyCombo.currentData()
        self._location_id = self.ui.LocationCombo.currentData()
        self.setFilter()

    @Slot()
    def search_changed(self):
        self._search_text = self.ui.SearchString.text()
        self.setFilter()

    def setFilter(self):
        self.model.setFilter(asset_type=self._type_id, currency_id=self._currency_id, location_id=self._location_id, text=self._search_text)


# ----------------------------------------------------------------------------------------------------------------------
class QuotesListDialog(ReferenceDataDialog):
    def __init__(self, parent=None):
        super().__init__(parent, window_title=self.tr("Quotes"))
        self.model = QuotesListModel(self)
        self.ui.DataView.setModel(self.model)
        self.setup_ui()

    def setup_ui(self):
        self.search_field = "asset_id-asset_symbol-asset_id-symbol"
        self.ui.SearchFrame.setVisible(True)
        self.ui.Toggle.setVisible(False)
        super().setup_ui()

    def referenceDelegate(self, reference: int):
        if reference == CmReference.ASSET_VIA_SYMBOL:
            return AssetSelectorDelegate(self._view, SymbolsListModel, SymbolListDialog, self)
        return super().referenceDelegate(reference)
