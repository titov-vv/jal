import logging
from decimal import Decimal, InvalidOperation
from PySide6.QtCore import Qt, Slot, QLocale, QDate, QDateTime, QTime, QTimeZone
from PySide6.QtWidgets import QDialog, QDataWidgetMapper, QComboBox, QLineEdit, QMessageBox, QHeaderView
from jal.ui.ui_account_edit_dlg import Ui_AccountDialog
from jal.constants import AccountData, IconOwner, PredefinedAccountType, AccountStatus, PredefinedAgents, AssetLocation, \
    ImportIdentity
from jal.db.db import JalDB
from jal.db.helpers import localize_decimal
from jal.db.clock import local_datetime
from jal.db.account import JalAccountCreator
from jal.db.asset import JalAsset
from jal.db.common_models import AccountRecordModel, AccountDataModel, PeerTreeModel
from jal.db.token_blacklist import normalize_address, is_valid_address
from jal.widgets.custom.db_lookup_combobox import DbLookupComboBox
from jal.widgets.delegates import DateTimeEditWithReset, KbSafeItemDelegate
from jal.widgets.reference_selector import ReferenceSelectorWidget
from jal.widgets.icons import JalIcon
from jal.widgets.helpers import set_grids_metrics, DateFormat, restore_dialog_layout, save_dialog_layout


# ----------------------------------------------------------------------------------------------------------------------
# Compound delegate for the account details grid (mirrors SymbolDialog's AssetAttributeDelegate): the 'datatype'
# column picks an AccountData attribute, the 'value' column shows an editor that depends on the picked attribute's
# type (str/int/float/date/country/chain/tag).
class AccountAttributeDelegate(KbSafeItemDelegate):
    def __init__(self, key_column, value_column, tag_model_class, tag_dialog_class, parent=None):
        super().__init__(parent=parent)
        self._key = key_column
        self._value = value_column
        self._types = AccountData()
        self._tag_model_class = tag_model_class
        self._tag_dialog_class = tag_dialog_class

    def _value_type(self, index):
        type_idx = index.model().data(index.sibling(index.row(), self._key), role=Qt.EditRole)
        return self._types.get_type(type_idx)

    # Returns the attribute type of the row the given index belongs to
    def _row_datatype(self, index):
        return index.model().data(index.sibling(index.row(), self._key), role=Qt.EditRole)

    def createEditor(self, aParent, option, index):
        # Attributes maintained by the application are shown but never edited by hand - returning no editor
        # makes both cells of such a row read-only.
        if AccountData.is_internal(self._row_datatype(index)):
            return None
        if index.column() == self._key:
            editor = QComboBox(aParent)
            self._types.load2combo(editor)
            return editor
        datatype_of = self._value_type(index)
        if datatype_of == "country":
            editor = DbLookupComboBox(aParent)
            editor.setKeyField("id")
            editor.setTable("countries_ext")
            editor.setField("name")
            return editor
        if datatype_of == "chain":
            editor = QComboBox(aParent)
            locations = AssetLocation()
            for location_id in AssetLocation.BLOCKCHAINS:   # Only blockchains, not the exchanges of the same list
                editor.addItem(locations.get_name(location_id), userData=location_id)
            return editor
        if datatype_of == "import_id":
            editor = QComboBox(aParent)
            ImportIdentity().load2combo(editor)
            return editor
        if datatype_of == "tag":
            editor = ReferenceSelectorWidget(aParent, validate=False)
            editor.setup_selector(self._tag_model_class, self._tag_dialog_class, aParent)
            return editor
        if datatype_of == "date":
            editor = DateTimeEditWithReset(aParent)
            # An attribute of type 'date' states a day, which is the same day on every clock - so it is edited and
            # stored on none (see is_day_marker), and AccountDataModel reads it back the same way.
            editor.setTimeZone(QTimeZone(QTimeZone.UTC))
            editor.setDisplayFormat(DateFormat.date(qt=True))
            return editor
        assert datatype_of in ("str", "int", "float"), f"Unknown account attribute type '{datatype_of}'"
        return QLineEdit(aParent)  # str / int / float share a plain line editor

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
        elif datatype_of == "country":
            try:
                editor.setKey(int(raw))
            except (TypeError, ValueError):
                editor.setKey(0)
        elif datatype_of in ("chain", "import_id"):
            try:
                editor.setCurrentIndex(editor.findData(int(raw)))
            except (TypeError, ValueError):
                editor.setCurrentIndex(0)
        elif datatype_of == "tag":
            try:
                editor.selected_id = int(raw)
            except (TypeError, ValueError):
                editor.selected_id = 0
        elif datatype_of == "date":
            try:
                editor.setDateTime(QDateTime.fromSecsSinceEpoch(int(raw), QTimeZone(QTimeZone.UTC)))
            except (TypeError, ValueError):   # A row that has just been given this type carries no date yet
                editor.setDateTime(QDateTime(QDate.currentDate(), QTime(0, 0), QTimeZone(QTimeZone.UTC)))
        else:
            assert False, f"Unknown account attribute type '{datatype_of}'"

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
        elif datatype_of == "country":
            model.setData(index, str(editor.getKey()))
        elif datatype_of in ("chain", "import_id"):
            model.setData(index, str(editor.currentData()))
        elif datatype_of == "tag":
            model.setData(index, str(editor.selected_id))
        elif datatype_of == "date":
            model.setData(index, str(editor.dateTime().toSecsSinceEpoch()))
        else:
            assert False, f"Unknown account attribute type '{datatype_of}'"


# ----------------------------------------------------------------------------------------------------------------------
# Dialog to create/edit a single account together with its flexible attributes (account_data). Called from
# AccountListDialog for 'Add' and 'Edit' actions.
#
# The whole edit session runs inside a single database transaction (mirrors SymbolDialog): the account row is
# written to the database as soon as it is created, so its attribute rows always know their real account_id.
# 'OK' commits the transaction, 'Cancel' (or closing the dialog) rolls it all back.
class AccountDialog(QDialog):
    def __init__(self, parent=None, tag_model_class=None, tag_dialog_class=None):
        super().__init__(parent)
        self._tag_model_class = tag_model_class
        self._tag_dialog_class = tag_dialog_class
        self.ui = Ui_AccountDialog()
        self.ui.setupUi(self)
        set_grids_metrics(self)
        self._account_id = 0
        self._container_mode = False

        self.ui.CurrencyCombo.setKeyField("id")
        self.ui.CurrencyCombo.setField("symbol")
        self.ui.CurrencyCombo.setTable("currencies")
        # Deferred import to break a circular import: reference_dialogs.py builds this dialog for its account list.
        from jal.widgets.reference_dialogs import PeerListDialog
        self.ui.OrganizationWidget.setup_selector(PeerTreeModel, PeerListDialog, self)
        self.ui.OrganizationWidget.changed.connect(self.onOrganizationChanged)

        self._model = AccountRecordModel(self)
        self._mapper = QDataWidgetMapper(self._model)
        self._mapper.setModel(self._model)
        self._mapper.setSubmitPolicy(QDataWidgetMapper.AutoSubmit)
        self._mapper.addMapping(self.ui.NameEdit, self._model.fieldIndex("name"))
        self._mapper.addMapping(self.ui.CurrencyCombo, self._model.fieldIndex("currency_id"))
        self._mapper.addMapping(self.ui.TypeCombo, self._model.fieldIndex("account_type"))
        self._mapper.addMapping(self.ui.OrganizationWidget, self._model.fieldIndex("organization_id"))
        self._mapper.addMapping(self.ui.StatusCombo, self._model.fieldIndex("status"))
        self._mapper.addMapping(self.ui.InvestingCheck, self._model.fieldIndex("investing"))
        # 'reconciled_on' is set by JAL operations, not edited here - it's shown read-only via _load_reconciled().
        self._model.select()

        self._data_model = AccountDataModel(self)
        self.ui.DataTable.setModel(self._data_model)
        self._data_model.select()
        self._configure_data_view()

        # Registry of the dialog's grid sub-models (all OnManualSubmit): accept() submits them, reject() reverts.
        self._grid_models = ((self.tr("Account data"), self._data_model),)

        self.ui.AddDataButton.setIcon(JalIcon[JalIcon.ADD])
        self.ui.RemoveDataButton.setIcon(JalIcon[JalIcon.REMOVE])

        self.ui.AddDataButton.clicked.connect(self.onAddData)
        self.ui.RemoveDataButton.clicked.connect(self.onRemoveData)
        restore_dialog_layout(self, type(self).__name__)

    def _configure_data_view(self):
        model = self._data_model
        view = self.ui.DataTable
        view.setColumnHidden(model.fieldIndex("id"), True)
        view.setColumnHidden(model.fieldIndex("account_id"), True)
        view.horizontalHeader().setSectionResizeMode(model.fieldIndex("value"), QHeaderView.Stretch)
        self._attribute_delegate = AccountAttributeDelegate(model.fieldIndex("datatype"), model.fieldIndex("value"),
                                                            self._tag_model_class, self._tag_dialog_class, view)
        view.setItemDelegateForColumn(model.fieldIndex("datatype"), self._attribute_delegate)
        view.setItemDelegateForColumn(model.fieldIndex("value"), self._attribute_delegate)

    def getSelectedId(self):
        return self._account_id

    # Cuts the dialog down to the two things an account of a HIDDEN type may show of itself - its name and its icon -
    # and gives it a title of its own, because such an account is not called an account anywhere the user sees it
    # (a staked position, a term deposit). Everything else is hidden and not merely disabled: the type, the currency
    # and the bank say nothing about a container, and the fields behind them must not change - the currency and the
    # precision of a box are what every amount in its ledger was booked with (see JalStakingBox.create). The details
    # grid goes with them: it is where the precision is edited, so it is shown by the full dialog only - unless
    # 'attributes' names the AccountData types the grid may show and offer here, which keeps it limited to those.
    def edit_container(self, title: str, attributes=()) -> None:
        self._container_mode = True     # the cut-down form must not overwrite the stored size of the full one
        self.setWindowTitle(title)
        for widget in (self.ui.CurrencyLbl, self.ui.CurrencyCombo, self.ui.TypeLbl, self.ui.TypeCombo,
                       self.ui.OrganizationLbl, self.ui.OrganizationWidget, self.ui.StatusLbl,
                       self.ui.StatusCombo, self.ui.InvestingCheck, self.ui.ReconciledValue):
            widget.setVisible(False)
        if attributes:
            limited = AccountData().limited(attributes)
            self._data_model._types = limited
            self._attribute_delegate._types = limited
            types = ','.join(str(int(x)) for x in attributes)
            self._data_model.setFilter(f"account_data.account_id = {self._account_id} "
                                       f"AND account_data.datatype IN ({types})")
        else:
            self.ui.DetailsFrame.setVisible(False)
        # Only the height is given back: the width is the one the form was drawn at, and a name field squeezed to
        # its own minimum would show a dozen characters of a name that is a sentence long.
        self.resize(self.width(), self.sizeHint().height())

    # Shows the currently loaded account's reconciliation timestamp (set by JAL operations, not edited here) as a
    # read-only label. An empty label means the account has never been reconciled.
    def _load_reconciled(self):
        raw = self._model.data(self._model.index(0, self._model.fieldIndex("reconciled_on")), Qt.EditRole)
        try:
            timestamp = int(raw)
        except (TypeError, ValueError):
            timestamp = 0
        text = self.tr("Reconciled @") + local_datetime(timestamp).toString(DateFormat.datetime(qt=True)) if timestamp else ''
        self.ui.ReconciledValue.setText(text)

    # Opens the dialog to edit an existing account. Starts a database transaction committed on OK / rolled back on
    # Cancel (see class docstring for why the whole session is transactional).
    def setSelectedId(self, account_id):
        JalDB().start_transaction()
        self._account_id = account_id
        self._model.setFilter(f"id={self._account_id}")
        self._mapper.toFirst()
        self._load_reconciled()
        self._data_model.filterBy("account_id", self._account_id)
        self.ui.IconButton.setElement(IconOwner.Account, self._account_id)

    # Creates a new account. The row is written to the database immediately (inside a fresh transaction) so that
    # attributes added below already have a real account_id to refer to.
    def createNewRecord(self):
        JalDB().start_transaction()
        new_record = self._model.record()
        new_record.setNull("id")
        new_record.setValue("name", '')
        new_record.setValue("currency_id", JalAsset.get_base_currency())
        new_record.setValue("status", AccountStatus.Active)
        new_record.setValue("investing", 0)
        new_record.setValue("reconciled_on", 0)
        new_record.setValue("organization_id", PredefinedAgents.Empty)
        new_record.setValue("account_type", PredefinedAccountType.Cash)
        assert self._model.insertRows(0, 1)
        self._model.setRecord(0, new_record)
        if not self._model.submitAll():
            logging.fatal(self.tr("Failed to create new account: ") + self._model.lastError().text())
            JalDB().rollback_transaction()
            return
        self._account_id = self._model.last_insert_id()
        self._model.setFilter(f"id={self._account_id}")
        self._mapper.toFirst()
        self._load_reconciled()
        self._data_model.filterBy("account_id", self._account_id)
        self.ui.IconButton.setElement(IconOwner.Account, self._account_id)

    # 'accounts.organization_id' is NOT NULL DEFAULT (1), so a cleared selector is stored as the predefined
    # 'None' peer instead of an empty one (same rule as NewDepositDialog uses for a deposit's bank).
    @Slot()
    def onOrganizationChanged(self):
        if not self.ui.OrganizationWidget.selected_id:
            self.ui.OrganizationWidget.selected_id = PredefinedAgents.Empty
            self._mapper.submit()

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

    # Returns {datatype: (value, row)} of the attributes currently present in the details grid
    def _attributes(self) -> dict:
        model = self._data_model
        type_column, value_column = model.fieldIndex("datatype"), model.fieldIndex("value")
        attributes = {}
        for row in range(model.rowCount()):
            datatype = model.data(model.index(row, type_column), Qt.EditRole)
            try:
                attributes[int(datatype)] = (model.data(model.index(row, value_column), Qt.EditRole), row)
            except (TypeError, ValueError):
                continue
        return attributes

    def _warn(self, message: str) -> bool:
        QMessageBox().warning(self, self.tr("Incomplete data"), message, QMessageBox.Ok)
        return False

    # A wallet account is useless without the address and the chain it tracks, so the per-type mandatory set is
    # enforced here as well as in JalAccountCreator - imports bypass this dialog and the dialog bypasses the creator.
    def _validated_wallet(self) -> bool:
        attributes = self._attributes()
        for datatype in JalAccountCreator._MANDATORY_ATTRIBUTES.get(PredefinedAccountType.Wallet, []):
            if datatype not in attributes or not attributes[datatype][0]:
                return self._warn(self.tr("A wallet account requires attribute: ") + AccountData().get_name(datatype))
        try:
            chain = int(attributes[AccountData.Chain][0])
        except (TypeError, ValueError):
            return self._warn(self.tr("A wallet account requires a valid blockchain"))
        address, row = attributes[AccountData.Address]
        # The address is stored in the canonical form of its chain, so the entered value is normalized here and
        # written back into the grid before it is checked and submitted.
        address = normalize_address(chain, address.strip())
        self._data_model.setData(self._data_model.index(row, self._data_model.fieldIndex("value")), address)
        if not is_valid_address(chain, address):
            return self._warn(self.tr("This is not a valid address of the selected blockchain: ") + address)
        return True

    def validated(self):
        name = self._model.data(self._model.index(0, self._model.fieldIndex("name")), Qt.EditRole)
        if not name:
            return self._warn(self.tr("Account name can't be empty"))
        empty = [] if self.ui.DetailsFrame.isHidden() else self._data_model.empty_attributes()
        if empty:
            return self._warn(self.tr("Fill in or remove the attributes without a value: ") + ", ".join(empty))
        account_type = self._model.data(self._model.index(0, self._model.fieldIndex("account_type")), Qt.EditRole)
        try:
            account_type = int(account_type)
        except (TypeError, ValueError):
            account_type = PredefinedAccountType.Cash
        if account_type == PredefinedAccountType.Wallet:
            return self._validated_wallet()
        return True

    def accept(self) -> None:
        self._mapper.submit()  # AutoSubmit normally fires on focus-out; force it in case OK was reached otherwise
        if not self.validated():
            return
        # Grid models are OnManualSubmit - pending cell edits must be written out explicitly here. On failure the
        # dialog stays open with the transaction alive, so the user may correct the data or cancel (rolls back).
        for name, model in self._grid_models:
            if not model.submitAll():
                logging.fatal(name + self.tr(" submit failed: ") + model.lastError().text())
                return
        if not self._model.submitAll():
            logging.fatal(self.tr("Account submit failed: ") + self._model.lastError().text())
            return
        JalDB().commit_transaction()
        self._model.invalidate_cache()
        super().accept()

    def reject(self) -> None:
        JalDB().rollback_transaction()
        for _, model in reversed(self._grid_models):
            model.revertAll()
        self._model.revertAll()
        super().reject()

    def done(self, result) -> None:
        if not self._container_mode:
            save_dialog_layout(self, type(self).__name__)
        super().done(result)
