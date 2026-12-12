import logging
from decimal import Decimal

from PySide6.QtCore import Qt, Slot, QStringListModel, QByteArray, QPersistentModelIndex
from PySide6.QtWidgets import QHeaderView
from PySide6.QtSql import QSqlTableModel
from PySide6.QtGui import QFont
from jal.ui.widgets.ui_corporate_action_operation import Ui_CorporateActionOperation
from jal.widgets.abstract_operation_details import AbstractOperationDetails
from jal.constants import Setup
from jal.widgets.helpers import restore_columns
from jal.widgets.icons import JalIcon
from jal.widgets.delegates import WidgetMapperDelegateBase, LookupSelectorDelegate, FloatDelegate, BoolDelegate
from jal.db.db import JalDB
from jal.db.view_model import JalViewModel
from jal.db.helpers import localize_decimal, db_row2dict, now_ts
from jal.db.operations import LedgerTransaction, CorporateAction
from jal.db.symbol import JalSymbol
from jal.db.common_models import AccountListModel
from jal.db.asset_models import SymbolsListModel
from jal.widgets.reference_dialogs import AccountListDialog
from jal.widgets.assets_dialogs import SymbolListDialog


# ----------------------------------------------------------------------------------------------------------------------
class CorporateActionWidgetDelegate(WidgetMapperDelegateBase):
    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.delegates = {'timestamp': self.timestamp_delegate,
                          'symbol_id': self.symbol_delegate,
                          'qty': self.decimal_delegate}


# ----------------------------------------------------------------------------------------------------------------------
class CorporateActionWidget(AbstractOperationDetails):
    def __init__(self, parent=None):
        super().__init__(parent=parent, ui_class=Ui_CorporateActionOperation)
        self.operation_type = LedgerTransaction.CorporateAction
        self.ui.account_widget.setup_selector(AccountListModel, AccountListDialog, self)
        self.ui.symbol_widget.setup_selector(SymbolsListModel, SymbolListDialog, self)
        self.combo_model = None

        self.symbol_delegate = LookupSelectorDelegate(self, SymbolsListModel, SymbolListDialog, self)
        self.float_delegate = FloatDelegate(2)
        self.percent_delegate = FloatDelegate(2, percent=True)
        self.bool_delegate = BoolDelegate(self.ui.results_table)

        self.ui.add_button.setIcon(JalIcon[JalIcon.ADD])
        self.ui.del_button.setIcon(JalIcon[JalIcon.REMOVE])
        self.ui.arrow.setText(" 🡆 ")  # it crashes if added via Qt-Designer

        self.ui.add_button.clicked.connect(self.addResult)
        self.ui.del_button.clicked.connect(self.delResult)

        super()._init_db("asset_actions")
        self.combo_model = QStringListModel([self.tr("N/A"),
                                             self.tr("Merger"),
                                             self.tr("Spin-Off"),
                                             self.tr("Symbol change"),
                                             self.tr("Split"),
                                             self.tr("Delisting"),
                                             self.tr("Write-off")])
        self.ui.type.setModel(self.combo_model)

        self._set_delegate(CorporateActionWidgetDelegate(self.mapper))

        self.results_model = ResultsModel(self.ui.results_table, "asset_action_results", self._keeps_date)
        self.results_model.setEditStrategy(QSqlTableModel.OnManualSubmit)
        self.ui.results_table.setModel(self.results_model)

        self.results_model.dataChanged.connect(self.onDataChange)
        self.ui.account_widget.changed.connect(self.mapper.submit)
        self.ui.symbol_widget.changed.connect(self.mapper.submit)

        self.mapper.addMapping(self.ui.timestamp_editor, self.model.fieldIndex("timestamp"))
        self.mapper.addMapping(self.ui.account_widget, self.model.fieldIndex("account_id"))
        self.mapper.addMapping(self.ui.symbol_widget, self.model.fieldIndex("symbol_id"))
        self.mapper.addMapping(self.ui.number, self.model.fieldIndex("number"))
        self.mapper.addMapping(self.ui.qty_edit, self.model.fieldIndex("qty"))
        self.mapper.addMapping(self.ui.note, self.model.fieldIndex("note"))
        self.mapper.addMapping(self.ui.type, self.model.fieldIndex("type"), QByteArray().setRawData("currentIndex", 12))

        self.ui.results_table.setItemDelegateForColumn(2, self.symbol_delegate)
        self.ui.results_table.setItemDelegateForColumn(3, self.float_delegate)
        self.ui.results_table.setItemDelegateForColumn(4, self.percent_delegate)
        self.ui.results_table.setItemDelegateForColumn(5, self.bool_delegate)

        self.model.select()
        self.results_model.select()
        self.results_model.configureView()

    def set_id(self, oid):
        self.results_model.setFilter(f"asset_action_results.action_id = {oid}")  # First we need to select right children
        super().set_id(oid)

    @Slot()
    def addResult(self):
        new_record = self.results_model.record()
        new_record.setGenerated("id", False)   # left to the database, or a second new row repeats the first's id
        new_record.setValue("qty", 0)
        new_record.setValue("value_share", 0)
        new_record.setValue("keep_date", 0)
        if not self.results_model.insertRecord(-1, new_record):
            logging.fatal(self.tr("Failed to add new record: ") + self.results_model.lastError().text())
            return

    # The default of the 'Keeps date' flag for a result on the given symbol, by the action as it is edited now
    def _keeps_date(self, result_symbol_id) -> bool:
        fields = db_row2dict(self.model, 0)
        return CorporateAction.keeps_date(fields['type'], fields['symbol_id'], result_symbol_id)

    @Slot()
    def delResult(self):
        selection = self.ui.results_table.selectionModel().selection().indexes()
        for idx in selection:
            self.results_model.removeRow(idx.row())
            self.onDataChange(idx, idx, None)

    def _validated(self):
        constraints = {  # number of mandatory records in results_model for given action type
            CorporateAction.Delisting:    (0, self.tr("There can't be results of Delisting")),
            CorporateAction.WriteOff:     (0, self.tr("There can't be results of Write-off")),
            CorporateAction.SpinOff:      (2, self.tr("Spin-off should have exactly 2 result rows:\none for ParentCo and second for Subsidiary")),
            CorporateAction.Split:        (1, self.tr("Split should have only 1 result row")),
            CorporateAction.SymbolChange: (1, self.tr("Symbol change should have only 1 result row"))
        }
        fields = db_row2dict(self.model, 0)
        results = [db_row2dict(self.results_model, x) for x in range(self.results_model.rowCount()) if not self.results_model.row_is_deleted(x)]
        # Validate that number of result records is correct for a given action type
        rows = [x for x in range(self.results_model.rowCount()) if not self.results_model.row_is_deleted(x)]
        if len(results) == 0 and fields['type'] not in CorporateAction.NoResults:
            self.ui.results_table.setFocus()
            return self._refuse(self.tr("You can't have zero results unless it is Delisting or Write-off"),
                                title=self.tr("Wrong data"))
        if fields['type'] in constraints and constraints[fields['type']][0] != len(results):
            self.ui.results_table.setFocus()
            return self._refuse(constraints[fields['type']][1], title=self.tr("Wrong data"))
        # Split should have the same asset before and after the operation
        if fields['type'] == CorporateAction.Split and \
                JalSymbol(fields['symbol_id']).asset().id() != JalSymbol(results[0]['symbol_id']).asset().id():
            self._point_at(self.ui.results_table, rows[0], "symbol_id")
            return self._refuse(self.tr("You can't change asset during Split"), self.ui.symbol_widget,
                                title=self.tr("Wrong data"))
        # Everything after corporate action should add up to 100% of initial asset value
        total_share = sum([Decimal(x['value_share']) for x in results])
        if fields['type'] not in CorporateAction.NoResults and total_share != Decimal('1'):
            self._point_at(self.ui.results_table, rows[0], "value_share")
            return self._refuse(self.tr("Total results share doesn't sum up to 100%"))
        return True

    def _save(self):
        JalDB().start_transaction()
        try:
            if not self.model.submitAll():
                raise RuntimeError(self.tr("Operation submit failed: ") + self.model.lastError().text())
            oid = self.model.data(self.model.index(0, self.model.fieldIndex("oid")))
            if oid is None:  # we just have saved new action record and need last inserted id
                oid = self.model.last_insert_id()
            for row in range(self.results_model.rowCount()):
                self.results_model.setData(self.results_model.index(row, self.results_model.fieldIndex("action_id")), oid)
            if not self.results_model.submitAll():
                raise RuntimeError(self.tr("Operation details submit failed: ") + self.results_model.lastError().text())
        except Exception as e:
            JalDB().rollback_transaction()   # also empties the caches
            logging.fatal(e)
            return
        JalDB().commit_transaction()
        self.modified = False
        self.ui.commit_button.setEnabled(False)
        self.ui.revert_button.setEnabled(False)
        return True

    @Slot()
    def revertChanges(self):
        self.model.revertAll()
        self.results_model.revertAll()
        self.modified = False
        self.ui.commit_button.setEnabled(False)
        self.ui.revert_button.setEnabled(False)

    def createNew(self, account_id=0):
        super().createNew(account_id)
        self.results_model.setFilter(f"asset_action_results.action_id = 0")

    def prepareNew(self, account_id):
        new_record = super().prepareNew(account_id)
        new_record.setValue("timestamp", now_ts())
        new_record.setValue("timestamp_day_only", 0)
        new_record.setValue("number", '')
        new_record.setValue("account_id", account_id)
        new_record.setValue("type", 0)
        new_record.setValue("symbol_id", 0)
        new_record.setValue("qty", '0')
        new_record.setValue("note", None)
        return new_record

    def copyNew(self):
        super().copyNew()
        child_records = []
        for row in range(self.results_model.rowCount()):
            child_records.append(self.results_model.record(row))
        self.results_model.setFilter(f"asset_action_results.action_id = 0")
        for record in reversed(child_records):
            record.setGenerated("id", False)
            record.setNull("action_id")
            assert self.results_model.insertRows(0, 1)
            self.results_model.setRecord(0, record)

    def copyToNew(self, row):
        new_record = self.model.record(row)
        new_record.setNull("oid")
        new_record.setValue("timestamp", now_ts())
        new_record.setValue("number", '')
        return new_record


# ----------------------------------------------------------------------------------------------------------------------
class ResultsModel(JalViewModel):
    def __init__(self, parent_view, table_name, keeps_date):
        super().__init__(parent_view, table_name)
        self._columns = ["id", "action_id", self.tr("Asset"), self.tr("Qty"), self.tr("Share, %"), self.tr("Keeps date")]
        self._keeps_date = keeps_date   # the rule's default for a result symbol
        self._set_by_hand = set()       # flags of new rows that the user has toggled
        self._inserting = False

    def insertRecord(self, row, record):
        self._inserting = True   # the fields of a new record are written through setData() too
        try:
            return super().insertRecord(row, record)
        finally:
            self._inserting = False

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.ToolTipRole and section == self.fieldIndex("keep_date"):
            return self.tr("Checked: the received asset keeps the original purchase date.\n"
                           "Unchecked: it is acquired on the date of this corporate action.")
        return super().headerData(section, orientation, role)

    # A new row takes the default of 'Keeps date' when its asset is chosen, unless the flag was set by hand
    def setData(self, index, value, role=Qt.EditRole):
        if not super().setData(index, value, role):
            return False
        if role == Qt.EditRole and not self.record(index.row()).value(self._key_field):
            flag = self.index(index.row(), self.fieldIndex("keep_date"))
            if index.column() == flag.column():
                if not self._inserting:
                    self._set_by_hand.add(QPersistentModelIndex(flag))
            elif index.column() == self.fieldIndex("symbol_id") and QPersistentModelIndex(flag) not in self._set_by_hand:
                super().setData(flag, int(self._keeps_date(value)))
        return True

    def footerData(self, section, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            if section == 2:
                return self.tr("Total")
            elif section == 4:
                total = Decimal('0')
                for row in range(self.rowCount()):
                    try:
                        value = Decimal(self.index(row, section).data())
                    except:
                        value = Decimal('0')
                    total += value
                return localize_decimal(total, precision=2, percent=True)
        elif role == Qt.FontRole:
            font = QFont()
            font.setBold(True)
            return font
        elif role == Qt.TextAlignmentRole:
            if section == 2:
                return Qt.AlignLeft | Qt.AlignVCenter
            else:
                return Qt.AlignRight | Qt.AlignVCenter
        return None

    def configureView(self):
        self._view.setColumnHidden(0, True)
        self._view.setColumnHidden(1, True)
        self._view.setColumnWidth(3, 80)
        self._view.setColumnWidth(4, 80)
        self._view.setColumnWidth(5, 80)
        self._view.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        restore_columns(self._view, Setup.COLUMNS_STATE_PREFIX)
