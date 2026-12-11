import logging
from decimal import Decimal, InvalidOperation
from PySide6.QtCore import Qt, Slot, QDateTime, QTimeZone, QLocale
from PySide6.QtSql import QSqlRelation
from PySide6.QtWidgets import QDialog, QDataWidgetMapper, QStyledItemDelegate, QComboBox, QLineEdit, QMessageBox, QHeaderView
from jal.ui.ui_symbol_edit_dlg import Ui_SymbolDialog
from jal.constants import PredefinedAsset, AssetData, IconOwner, SymbolId, AssetLocation, YesNo
from jal.db.db import JalDB
from jal.db.asset import JalAsset
from jal.db.symbol import JalSymbol
from jal.db.ledger import Ledger
from jal.db.helpers import localize_decimal
from jal.db.lending_interest import stored_welded_interest, book_welded_interest
from jal.db.asset_models import AssetRecordModel, AssetSymbolsModel, SymbolIdentifiersModel, AssetDataModel
from jal.db.common_models import TagTreeModel
from jal.widgets.delegates import (DateTimeEditWithReset, BoolDelegate, ConstantLookupDelegate, KbSafeItemDelegate,
                                   KbSafeRelationalDelegate)
from jal.widgets.icons import JalIcon
from jal.widgets.reference_selector import ReferenceSelectorWidget
from jal.widgets.reference_dialogs import TagsListDialog
from jal.widgets.helpers import set_grids_metrics, DateFormat, restore_dialog_layout, save_dialog_layout


# ----------------------------------------------------------------------------------------------------------------------
# Compound delegate for the 'asset_data' grid: column 'datatype' picks an AssetData attribute, column 'value' shows
# an editor that depends on the type registered for the currently selected attribute (see AssetData).
class AssetAttributeDelegate(KbSafeItemDelegate):
    def __init__(self, key_column, value_column, tag_model_class, tag_dialog_class, parent=None):
        super().__init__(parent=parent)
        self._key = key_column
        self._value = value_column
        self._types = AssetData()
        self._tag_model_class = tag_model_class
        self._tag_dialog_class = tag_dialog_class

    def _value_type(self, index):
        type_idx = index.model().data(index.sibling(index.row(), self._key), role=Qt.EditRole)
        return self._types.get_type(type_idx)

    def createEditor(self, aParent, option, index):
        if index.column() == self._key:
            editor = QComboBox(aParent)
            self._types.load2combo(editor)
            return editor
        assert index.column() == self._value, "AssetAttributeDelegate is bound to an unexpected column"
        datatype_of = self._value_type(index)
        if datatype_of in ("str", "int", "float"):
            return QLineEdit(aParent)
        elif datatype_of == "date":
            editor = DateTimeEditWithReset(aParent)
            editor.setTimeSpec(Qt.UTC)   # an attribute of type 'date' states a day, which is the same day on every clock
            editor.setDisplayFormat(DateFormat.date(qt=True))
            return editor
        elif datatype_of == "tag":
            editor = ReferenceSelectorWidget(aParent, validate=False)
            editor.setup_selector(self._tag_model_class, self._tag_dialog_class, aParent)
            return editor
        elif datatype_of == "bool":
            editor = QComboBox(aParent)
            YesNo().load2combo(editor)
            return editor
        elif datatype_of == "currency":
            editor = QComboBox(aParent)
            for currency_id, symbol in sorted([(x.id(), x.symbol()) for x in JalAsset.get_currencies()], key=lambda x: x[1]):
                editor.addItem(symbol, userData=currency_id)
            return editor
        else:
            assert False, f"Unknown asset attribute type '{datatype_of}'"

    def setEditorData(self, editor, index):
        if index.column() == self._key:
            editor.setCurrentIndex(editor.findData(index.model().data(index, Qt.EditRole)))
            return
        datatype_of = self._value_type(index)
        raw = index.model().data(index, Qt.EditRole)
        if datatype_of == "str":
            editor.setText(raw if raw else '')
        elif datatype_of == "int":
            try:
                editor.setText(str(int(raw)))
            except (TypeError, ValueError):
                editor.setText('0')
        elif datatype_of == "float":
            try:
                amount = Decimal(raw)
            except (InvalidOperation, TypeError):
                amount = Decimal('0')
            editor.setText(localize_decimal(amount))
        elif datatype_of == "date":
            try:
                editor.setDateTime(QDateTime.fromSecsSinceEpoch(int(raw), QTimeZone(0)))
            except (TypeError, ValueError):
                QStyledItemDelegate.setEditorData(self, editor, index)
        elif datatype_of == "tag":
            try:
                editor.selected_id = int(raw)
            except (TypeError, ValueError):
                editor.selected_id = 0
        elif datatype_of == "bool":
            try:
                editor.setCurrentIndex(max(editor.findData(int(raw)), 0))
            except (TypeError, ValueError):
                editor.setCurrentIndex(editor.findData(YesNo.No))
        elif datatype_of == "currency":
            try:
                editor.setCurrentIndex(max(editor.findData(int(raw)), 0))
            except (TypeError, ValueError):
                editor.setCurrentIndex(0)
        else:
            assert False, f"Unknown asset attribute type '{datatype_of}'"

    def setModelData(self, editor, model, index):
        if index.column() == self._key:
            datatype = editor.currentData()
            # An attribute type may be present only once, so a type another row already has is refused here: left
            # to the database it would only surface as a failed submit, when the dialog is being closed by 'OK'.
            if model.is_type_used(datatype, skip_row=index.row()):
                QMessageBox().warning(None, self.tr("Attribute not changed"),
                                      self.tr("This attribute is already present: ") + self._types.get_name(datatype),
                                      QMessageBox.Ok)
                return
            model.setData(index, datatype)
            model.setData(index.sibling(index.row(), self._value), model.initial_value(datatype))
            return
        datatype_of = self._value_type(index)
        if datatype_of == "str":
            model.setData(index, editor.text())
        elif datatype_of == "int":
            model.setData(index, str(QLocale().toInt(editor.text())[0]))
        elif datatype_of == "float":
            model.setData(index, str(QLocale().toDouble(editor.text())[0]))
        elif datatype_of == "date":
            model.setData(index, str(editor.dateTime().toSecsSinceEpoch()))
        elif datatype_of == "tag":
            model.setData(index, str(editor.selected_id))
        elif datatype_of in ("bool", "currency"):
            model.setData(index, str(editor.currentData()))
        else:
            assert False, f"Unknown asset attribute type '{datatype_of}'"


# ----------------------------------------------------------------------------------------------------------------------
# Dialog to create/edit a single asset together with its symbols (asset_symbol), per-symbol identifiers (asset_id)
# and asset-level attributes (asset_data). Called from SymbolListDialog for 'Add' and 'Edit' actions.
#
# Because identifiers are attached to a symbol (not to the asset), a new symbol has to receive a real database id
# before identifiers can be added to it. To keep this workable, the whole edit session runs inside a single database
# transaction: the asset row (and every subsequent symbol/identifier/attribute row) is written to the database as
# soon as it is created, so child rows always know their real parent id. 'OK' commits the transaction, 'Cancel'
# (or closing the dialog) rolls it all back - so nothing is persisted unless the user confirms.
class SymbolDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.ui = Ui_SymbolDialog()
        self.ui.setupUi(self)
        set_grids_metrics(self)
        self._asset_id = 0
        self._current_symbol_id = 0

        self._model = AssetRecordModel(self)
        self._mapper = QDataWidgetMapper(self._model)
        self._mapper.setModel(self._model)
        self._mapper.setSubmitPolicy(QDataWidgetMapper.AutoSubmit)
        self._mapper.addMapping(self.ui.NameEdit, self._model.fieldIndex("full_name"))
        self._mapper.addMapping(self.ui.TypeCombo, self._model.fieldIndex("type_id"))
        self._mapper.addMapping(self.ui.CountryCombo, self._model.fieldIndex("country_id"))
        self._model.select()

        self._symbols_model = AssetSymbolsModel(self)
        self.ui.SymbolsTable.setModel(self._symbols_model)
        self._symbols_model.select()
        self._configure_symbols_view()

        self._id_model = SymbolIdentifiersModel(self)
        self.ui.IdentifiersTable.setModel(self._id_model)
        self._id_model.select()
        self._configure_identifiers_view()

        self._data_model = AssetDataModel(self)
        self.ui.DataTable.setModel(self._data_model)
        self._data_model.select()
        self._configure_data_view()

        # Single registry of the dialog's grid sub-models (all OnManualSubmit): accept() submits
        # them in this order (symbols first as identifiers reference them), reject() reverts in reverse
        self._grid_models = ((self.tr("Symbols"), self._symbols_model),
                             (self.tr("Identifiers"), self._id_model),
                             (self.tr("Asset data"), self._data_model))

        self.ui.AddSymbolButton.setIcon(JalIcon[JalIcon.ADD])
        self.ui.RemoveSymbolButton.setIcon(JalIcon[JalIcon.REMOVE])
        self.ui.AddIdButton.setIcon(JalIcon[JalIcon.ADD])
        self.ui.RemoveIdButton.setIcon(JalIcon[JalIcon.REMOVE])
        self.ui.AddDataButton.setIcon(JalIcon[JalIcon.ADD])
        self.ui.RemoveDataButton.setIcon(JalIcon[JalIcon.REMOVE])

        self.ui.SymbolsTable.selectionModel().selectionChanged.connect(self.onSymbolSelected)
        self.ui.SymbolIconButton.changed.connect(self.ui.SymbolsTable.viewport().update)
        self.ui.AddSymbolButton.clicked.connect(self.onAddSymbol)
        self.ui.RemoveSymbolButton.clicked.connect(self.onRemoveSymbol)
        self.ui.AddIdButton.clicked.connect(self.onAddIdentifier)
        self.ui.RemoveIdButton.clicked.connect(self.onRemoveIdentifier)
        self.ui.AddDataButton.clicked.connect(self.onAddData)
        self.ui.RemoveDataButton.clicked.connect(self.onRemoveData)
        restore_dialog_layout(self, type(self).__name__)

    def _configure_symbols_view(self):
        model = self._symbols_model
        view = self.ui.SymbolsTable
        view.setColumnHidden(model.fieldIndex("id"), True)
        view.setColumnHidden(model.fieldIndex("asset_id"), True)
        view.horizontalHeader().setSectionResizeMode(model.fieldIndex("symbol"), QHeaderView.Stretch)
        model.setRelation(model.fieldIndex("currency_id"), QSqlRelation("currencies", "id", "symbol"))
        self._currency_delegate = KbSafeRelationalDelegate(view)
        view.setItemDelegateForColumn(model.fieldIndex("currency_id"), self._currency_delegate)
        self._location_delegate = ConstantLookupDelegate(AssetLocation, view)
        view.setItemDelegateForColumn(model.fieldIndex("location_id"), self._location_delegate)
        self._active_delegate = BoolDelegate(view)
        view.setItemDelegateForColumn(model.fieldIndex("active"), self._active_delegate)

    def _configure_identifiers_view(self):
        model = self._id_model
        view = self.ui.IdentifiersTable
        view.setColumnHidden(model.fieldIndex("id"), True)
        view.setColumnHidden(model.fieldIndex("symbol_id"), True)
        view.horizontalHeader().setSectionResizeMode(model.fieldIndex("id_value"), QHeaderView.Stretch)
        self._idtype_delegate = ConstantLookupDelegate(SymbolId, view)
        view.setItemDelegateForColumn(model.fieldIndex("id_type"), self._idtype_delegate)

    def _configure_data_view(self):
        model = self._data_model
        view = self.ui.DataTable
        view.setColumnHidden(model.fieldIndex("id"), True)
        view.setColumnHidden(model.fieldIndex("asset_id"), True)
        view.horizontalHeader().setSectionResizeMode(model.fieldIndex("value"), QHeaderView.Stretch)
        self._attribute_delegate = AssetAttributeDelegate(model.fieldIndex("datatype"), model.fieldIndex("value"),
                                                           TagTreeModel, TagsListDialog, view)
        view.setItemDelegateForColumn(model.fieldIndex("datatype"), self._attribute_delegate)
        view.setItemDelegateForColumn(model.fieldIndex("value"), self._attribute_delegate)

    def getSelectedId(self):
        return self._asset_id

    # Opens the dialog to edit an existing asset. Starts a database transaction that is committed on OK / rolled
    # back on Cancel (see class docstring for why this is needed for the asset -> symbol -> identifier hierarchy).
    def setSelectedId(self, asset_id):
        JalDB().start_transaction()
        self._asset_id = asset_id
        self._model.setFilter(f"id={self._asset_id}")
        self._mapper.toFirst()
        self._symbols_model.filterBy("asset_id", self._asset_id)
        self._data_model.filterBy("asset_id", self._asset_id)
        self._id_model.setFilter("1=0")
        self._current_symbol_id = 0
        if self._symbols_model.rowCount() > 0:
            self.ui.SymbolsTable.selectRow(0)

    # Creates a new asset. The row is written to the database immediately (inside a fresh transaction) so that
    # symbols added below already have a real asset_id to refer to.
    def createNewRecord(self):
        JalDB().start_transaction()
        new_record = self._model.record()
        new_record.setNull("id")
        new_record.setValue("type_id", PredefinedAsset.Stock)
        new_record.setValue("full_name", '')
        new_record.setValue("country_id", 0)
        assert self._model.insertRows(0, 1)
        self._model.setRecord(0, new_record)
        if not self._model.submitAll():
            logging.fatal(self.tr("Failed to create new asset: ") + self._model.lastError().text())
            JalDB().rollback_transaction()
            return
        self._asset_id = self._model.last_insert_id()
        self._model.setFilter(f"id={self._asset_id}")
        self._mapper.toFirst()
        self._symbols_model.filterBy("asset_id", self._asset_id)
        self._data_model.filterBy("asset_id", self._asset_id)
        self._id_model.setFilter("1=0")
        self._current_symbol_id = 0

    @Slot()
    def onSymbolSelected(self, selected, _deselected):
        idx = selected.indexes()
        if idx:
            self._select_symbol(self._symbols_model.getId(idx[0]))
        else:
            self._select_symbol(0)

    # Sets the symbol whose identifiers are shown in the Identifiers table. This is called both from the
    # SymbolsTable selection signal and directly after Add/Remove, since submitAll()/select() calls tend to
    # clear the view's selection (and with it, any pending selectionChanged signal) as a side effect.
    def _select_symbol(self, symbol_id):
        self._current_symbol_id = symbol_id if symbol_id else 0
        # The icon belongs to the listing, so the button follows the selected row - and it is what makes an icon
        # reachable for a listing of an asset that is being edited rather than looked up in the assets list.
        self.ui.SymbolIconButton.setElement(IconOwner.Symbol, self._current_symbol_id)
        if self._current_symbol_id:
            self._id_model.filterBy("symbol_id", self._current_symbol_id)
        else:
            self._id_model.setFilter("1=0")

    @Slot()
    def onAddSymbol(self):
        idx = self.ui.SymbolsTable.selectionModel().selection().indexes()
        current_index = idx[0] if idx else self._symbols_model.index(0, 0)
        self._symbols_model.addElement(current_index)
        if not self._symbols_model.submitAll():
            logging.fatal(self.tr("Failed to add symbol: ") + self._symbols_model.lastError().text())
            return
        self._symbols_model.select()  # re-fetch so the new row gets its real (server-assigned) id
        new_symbol_id = self._symbols_model.id_of_last_added()
        new_index = self._symbols_model.locateItem(new_symbol_id)  # table is sorted by symbol, not append order
        self.ui.SymbolsTable.setCurrentIndex(new_index)
        self.ui.SymbolsTable.selectRow(new_index.row())
        self._select_symbol(new_symbol_id)

    @Slot()
    def onRemoveSymbol(self):
        idx = self.ui.SymbolsTable.selectionModel().selection().indexes()
        if not idx:
            return
        if self._symbols_model.removeElement(idx[0]):
            self._symbols_model.submitAll()
            self._symbols_model.select()
            self._select_symbol(0)

    @Slot()
    def onAddIdentifier(self):
        if not self._current_symbol_id:
            QMessageBox().information(self, self.tr("No symbol selected"),
                                      self.tr("Please select a symbol to add an identifier to it"), QMessageBox.Ok)
            return
        idx = self.ui.IdentifiersTable.selectionModel().selection().indexes()
        current_index = idx[0] if idx else self._id_model.index(0, 0)
        self._id_model.addElement(current_index)
        if self._id_model.submitAll():
            self._id_model.select()

    @Slot()
    def onRemoveIdentifier(self):
        idx = self.ui.IdentifiersTable.selectionModel().selection().indexes()
        if not idx:
            return
        if self._id_model.removeElement(idx[0]):
            self._id_model.submitAll()
            self._id_model.select()

    @Slot()
    def onAddData(self):
        idx = self.ui.DataTable.selectionModel().selection().indexes()
        current_index = idx[0] if idx else self._data_model.index(0, 0)
        self._data_model.addElement(current_index)
        if self._data_model.submitAll():
            self._data_model.select()

    @Slot()
    def onRemoveData(self):
        idx = self.ui.DataTable.selectionModel().selection().indexes()
        if not idx:
            return
        if self._data_model.removeElement(idx[0]):
            self._data_model.submitAll()
            self._data_model.select()

    # Ticker of a second active symbol that repeats another one's ticker, currency and location ('' if none)
    def _active_twin(self) -> str:
        model = self._symbols_model
        seen = set()
        for row in range(model.rowCount()):
            if model.row_is_deleted(row):
                continue
            record = model.record(row)   # read by position: the currency column is renamed by its relation
            symbol, currency, location, active = [record.value(model.fieldIndex(x))
                                                  for x in ('symbol', 'currency_id', 'location_id', 'active')]
            if not active:
                continue
            if (symbol.upper(), currency, location) in seen:
                return symbol
            seen.add((symbol.upper(), currency, location))
        return ''

    def accept(self) -> None:
        self._mapper.submit()  # AutoSubmit normally fires on focus-out; force it in case OK was reached otherwise
        twin = self._active_twin()
        if twin:
            QMessageBox().warning(self, self.tr("Wrong data"),
                                  self.tr("Two active symbols can't share a ticker, currency and location: ") + twin,
                                  QMessageBox.Ok)
            return
        empty = self._data_model.empty_attributes()
        if empty:
            QMessageBox().warning(self, self.tr("Wrong data"),
                                  self.tr("Fill in or remove the attributes without a value: ") + ", ".join(empty),
                                  QMessageBox.Ok)
            return
        # Grid models are OnManualSubmit - pending cell edits must be written out explicitly here.
        # On failure the dialog stays open with the transaction alive, so the user may correct the
        # data or cancel (which rolls everything back).
        for name, model in self._grid_models:
            if not model.submitAll():
                logging.fatal(name + self.tr(" submit failed: ") + model.lastError().text())
                return
        if not self._model.submitAll():
            logging.fatal(self.tr("Asset submit failed: ") + self._model.lastError().text())
            return
        JalDB().commit_transaction()
        self._offer_interest_split()
        super().accept()

    # A rebasing mark set after the import leaves the interest inside the stored wrappings - offers to book it apart
    def _offer_interest_split(self):
        JalDB().invalidate_cache()   # the mark may have been changed in this dialog
        if not JalAsset(self._asset_id).rebasing():
            return
        found = stored_welded_interest(self._asset_id)
        if not found:
            return
        total = sum(interest['amount'] for _, interest in found)
        ticker = JalSymbol(found[0][1]['symbol_id']).symbol()
        question = self.tr("Wrappings with lending interest inside: ") + f"{len(found)}\n" + \
            self.tr("Interest in total: ") + f"{localize_decimal(total)} {ticker}\n" + \
            self.tr("Book it apart as 'Lending interest'?")
        if QMessageBox().question(self, self.tr("Lending interest"), question,
                                  QMessageBox.Yes, QMessageBox.No) == QMessageBox.Yes:
            book_welded_interest(found)
            Ledger().rebuild()

    def reject(self) -> None:
        JalDB().rollback_transaction()
        for _, model in reversed(self._grid_models):
            model.revertAll()
        self._model.revertAll()
        super().reject()

    def done(self, result) -> None:
        save_dialog_layout(self, type(self).__name__)
        super().done(result)