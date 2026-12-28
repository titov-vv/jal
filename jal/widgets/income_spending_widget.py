import logging
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import Qt, Slot, QByteArray
from PySide6.QtWidgets import QHeaderView
from PySide6.QtSql import QSqlTableModel
from PySide6.QtGui import QBrush, QFont
from jal.ui.widgets.ui_income_spending_operation import Ui_IncomeSpendingOperation
from jal.widgets.abstract_operation_details import AbstractOperationDetails
from jal.constants import Setup
from jal.widgets.helpers import restore_columns
from jal.widgets.icons import JalIcon
from jal.widgets.theme import Theme, Meaning
from jal.db.category import JalCategory
from jal.db.db import JalDB
from jal.db.view_model import JalViewModel
from jal.db.helpers import localize_decimal, db_row2dict, now_ts
from jal.db.operations import LedgerTransaction
from jal.db.common_models import AccountListModel, PeerTreeModel, CategoryTreeModel, TagTreeModel
from jal.widgets.delegates import WidgetMapperDelegateBase, FloatDelegate, LookupSelectorDelegate
from jal.widgets.reference_dialogs import PeerListDialog, CategoryListDialog, TagsListDialog
from jal.widgets.account_dialog import AccountListDialog


# ----------------------------------------------------------------------------------------------------------------------
class IncomeSpendingWidgetDelegate(WidgetMapperDelegateBase):
    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.delegates = {'timestamp': self.timestamp_delegate}


# ----------------------------------------------------------------------------------------------------------------------
# Colors an amount that goes against its category: green for money that comes in, red for money that goes out
class LineAmountDelegate(FloatDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if sign := index.model().unusual_sign(index.row()):
            option.backgroundBrush = QBrush(Theme.fill(Meaning.POSITIVE if sign > 0 else Meaning.NEGATIVE))


# ----------------------------------------------------------------------------------------------------------------------
class IncomeSpendingWidget(AbstractOperationDetails):
    def __init__(self, parent=None):
        super().__init__(parent=parent, ui_class=Ui_IncomeSpendingOperation)
        self.operation_type = LedgerTransaction.IncomeSpending
        self.ui.account_widget.setup_selector(AccountListModel, AccountListDialog, self)
        self.ui.peer_widget.setup_selector(PeerTreeModel, PeerListDialog, self)
        super()._init_db("actions")

        self.category_delegate = LookupSelectorDelegate(self, CategoryTreeModel, CategoryListDialog, self)
        self.tag_delegate = LookupSelectorDelegate(self, TagTreeModel, TagsListDialog, self)
        self.float_delegate = LineAmountDelegate(2)

        self.ui.a_currency.setText(self.tr("Paid in foreign currency:"))
        self.ui.add_button.setIcon(JalIcon[JalIcon.LINE_ADD])
        self.ui.del_button.setIcon(JalIcon[JalIcon.LINE_REMOVE])
        self.ui.copy_button.setIcon(JalIcon[JalIcon.LINE_COPY])

        self.ui.add_button.clicked.connect(self.add_child)
        self.ui.copy_button.clicked.connect(self.copy_child)
        self.ui.del_button.clicked.connect(self.delete_child)
        self.model.beforeInsert.connect(self.before_record_insert)
        self.model.beforeUpdate.connect(self.before_record_update)

        self._set_delegate(IncomeSpendingWidgetDelegate(self.mapper))

        self.details_model = DetailsModel(self.ui.details_table, "action_details")
        self.details_model.setEditStrategy(QSqlTableModel.OnManualSubmit)
        self.ui.details_table.setModel(self.details_model)
        self.details_model.dataChanged.connect(self.onDataChange)
        self.details_model.dataChanged.connect(self._repaint_lines)
        self.ui.details_table.selectionModel().selectionChanged.connect(self._update_copy_button)
        self.details_model.modelReset.connect(self._update_copy_button)   # a reset clears the selection without a signal
        self._update_copy_button()

        self.ui.account_widget.changed.connect(self.mapper.submit)
        self.ui.peer_widget.changed.connect(self.mapper.submit)
        self.ui.peer_widget.changed.connect(self._edit_first_category, Qt.ConnectionType.QueuedConnection)
        self.ui.a_currency.changed.connect(self.mapper.submit)
        self.ui.a_currency.name_updated.connect(self.details_model.set_alternative_currency)

        self.mapper.addMapping(self.ui.timestamp_editor, self.model.fieldIndex("timestamp"))
        self.mapper.addMapping(self.ui.account_widget, self.model.fieldIndex("account_id"))
        self.mapper.addMapping(self.ui.currency, self.model.fieldIndex("account_id"))
        self.mapper.addMapping(self.ui.peer_widget, self.model.fieldIndex("peer_id"))
        self.mapper.addMapping(self.ui.a_currency, self.model.fieldIndex("alt_currency_id"), QByteArray("currency_id_str"))
        self.mapper.addMapping(self.ui.note, self.model.fieldIndex("note"))
        self.mapper.addMapping(self.ui.number, self.model.fieldIndex("number"))

        self.ui.details_table.setItemDelegateForColumn(2, self.category_delegate)
        self.ui.details_table.setItemDelegateForColumn(3, self.tag_delegate)
        self.ui.details_table.setItemDelegateForColumn(4, self.float_delegate)
        self.ui.details_table.setItemDelegateForColumn(5, self.float_delegate)

        self.model.select()
        self.details_model.select()
        self.details_model.configure_view()

    def set_id(self, oid):
        self.details_model.setFilter(f"action_details.pid = {oid}")  # First we need to select right children
        super().set_id(oid)

    @Slot()
    def add_child(self):
        new_record = self.details_model.record()
        new_record.setNull("tag_id")
        new_record.setValue("amount", '0')
        new_record.setValue("amount_alt", '0')
        if not self.details_model.insertRecord(-1, new_record):
            logging.fatal(self.tr("Failed to add new record: ") + self.details_model.lastError().text())
            return

    # A change of one cell shows in others: a category colors its amount, an amount names the total
    @Slot()
    def _repaint_lines(self, *_args):
        self.ui.details_table.viewport().update()
        self.ui.details_table.footer().viewport().update()

    @Slot()
    def _update_copy_button(self):
        self.ui.copy_button.setEnabled(self.ui.details_table.selectionModel().hasSelection())

    @Slot()
    def copy_child(self):
        idx = self.ui.details_table.selectionModel().selection().indexes()
        if not idx:
            return
        src_record = self.details_model.record(idx[0].row())
        new_record = self.details_model.record()
        new_record.setValue("category_id", src_record.value("category_id"))
        if src_record.value("tag_id"):
            new_record.setValue("tag_id", src_record.value("tag_id"))
        else:
            new_record.setNull("tag_id")
        new_record.setValue("amount", src_record.value("amount"))
        new_record.setValue("amount_alt", src_record.value("amount_alt"))
        new_record.setValue("note", src_record.value("note"))
        if not self.details_model.insertRecord(-1, new_record):
            logging.fatal(self.tr("Failed to add new record: ") + self.details_model.lastError().text())
            return

    @Slot()
    def delete_child(self):
        self._remove_selected_rows(self.ui.details_table)

    def _validated(self):
        fields = db_row2dict(self.model, 0)
        selectors = {self.ui.account_widget: fields['account_id'], self.ui.peer_widget: fields['peer_id']}
        if empty := [widget for widget, value in selectors.items() if not value]:
            return self._refuse(self.tr("Please choose an account and a peer"), *empty)
        if not self.details_model.rowCount():
            self.ui.details_table.setFocus()
            return self._refuse(self.tr("Operation contains no details"))
        for row in range(self.details_model.rowCount()):
            fields = db_row2dict(self.details_model, row)
            if fields['category_id'] is None or fields['category_id'] == 0:
                self._point_at(self.ui.details_table, row, "category_id")
                return self._refuse(self.tr("Category isn't set for '{}' (Amount: {})").format(fields['note'], fields['amount']))
        return True

    def _save(self):
        self.model.database().transaction()
        try:
            if not self.model.submitAll():
                raise RuntimeError(self.tr("Operation submit failed: ") + self.model.lastError().text())
            pid = self.model.data(self.model.index(0, self.model.fieldIndex("oid")))
            if pid is None:  # we just have saved new action record and need last inserted id
                pid = self.model.last_insert_id()
            for row in range(self.details_model.rowCount()):   # Set PID for all child records
                self.details_model.setData(self.details_model.index(row, self.details_model.fieldIndex("pid")), pid)
            if not self.details_model.submitAll():
                raise RuntimeError(self.tr("Operation details submit failed: ") + self.details_model.lastError().text())
        except Exception as e:
            self.model.database().rollback()
            JalDB.invalidate_cache()   # a cache may hold rows that were rolled back
            logging.fatal(e)
            return
        self.model.database().commit()
        self.modified = False
        self.ui.commit_button.setEnabled(False)
        self.ui.revert_button.setEnabled(False)
        return True

    @Slot()
    def revertChanges(self):
        self._clear_marks()
        self.model.revertAll()
        if self.model.rowCount():   # an amount editor may hold text that never reached the model
            self.mapper.revert()
        self.details_model.revertAll()
        self.modified = False
        self.ui.commit_button.setEnabled(False)
        self.ui.revert_button.setEnabled(False)

    def createNew(self, account_id=0):
        super().createNew(account_id)
        self.details_model.setFilter(f"action_details.pid = 0")
        self.add_child()

    # A peer chosen for a new operation leads to its first line. The connection is queued, as the list of names still
    # holds the focus when the choice is made.
    @Slot()
    def _edit_first_category(self):
        if not self.ui.peer_widget.selected_id or not self._is_new() or not self.details_model.rowCount():
            return
        category = self.details_model.index(0, self.details_model.fieldIndex("category_id"))
        if not category.data(Qt.EditRole):
            self.ui.details_table.setFocus()
            self.ui.details_table.setCurrentIndex(category)
            self.ui.details_table.edit(category)

    # True if an operation that was never saved is on view
    def _is_new(self) -> bool:
        return self.model.rowCount() > 0 and not self.model.data(self.model.index(0, self.model.fieldIndex("oid")))

    def prepareNew(self, account_id):
        new_record = super().prepareNew(account_id)
        new_record.setValue("timestamp", now_ts())
        new_record.setValue("account_id", account_id)
        new_record.setValue("peer_id", 0)
        new_record.setValue("alt_currency_id", None)
        new_record.setValue("number", '')
        return new_record

    def copyNew(self):
        super().copyNew()
        child_records = []
        for row in range(self.details_model.rowCount()):
            child_records.append(self.details_model.record(row))
        self.details_model.setFilter(f"action_details.pid = 0")
        for record in reversed(child_records):
            record.setNull("id")
            record.setNull("pid")
            if not record.value("tag_id"):
                record.setNull("tag_id")
            assert self.details_model.insertRows(0, 1)
            self.details_model.setRecord(0, record)

    def copyToNew(self, row):
        new_record = self.model.record(row)
        new_record.setNull("oid")
        new_record.setValue("timestamp", now_ts())
        new_record.setValue("number", '')   # a receipt's fiscal id belongs to the original only
        return new_record

    def before_record_insert(self, record):
        if record.value("alt_currency_id") == 0 or record.value("alt_currency_id") == '':
            record.setNull("alt_currency_id")

    def before_record_update(self, _row, record):
        self.before_record_insert(record)   # processing is the same as before insert


# ----------------------------------------------------------------------------------------------------------------------
class DetailsModel(JalViewModel):
    def __init__(self, parent_view, table_name):
        super().__init__(parent_view, table_name)
        self._columns = ["id", "pid", self.tr("Category"), self.tr("Tag"),
                         self.tr("Amount"), self.tr("Amount"), self.tr("Note")]
        self.alt_currency_name = ''

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if section == 5 and orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self._columns[section] + ', ' + self.alt_currency_name
        else:
            return super().headerData(section, orientation, role)

    def _total(self, column) -> Decimal:
        return sum((self._amount(row, column) for row in range(self.rowCount())), Decimal('0'))

    def _amount(self, row, column) -> Decimal:
        try:
            return Decimal(self.index(row, column).data())
        except (InvalidOperation, TypeError):
            return Decimal('0')

    # The sign of the line's amount (1 or -1) if its category usually has the opposite one, 0 otherwise
    def unusual_sign(self, row) -> int:
        amount = self._amount(row, 4)
        category_id = self.index(row, 2).data(Qt.EditRole)
        if not amount or not category_id:
            return 0
        sign = 1 if amount > 0 else -1
        return sign if JalCategory(category_id).usual_sign() == -sign else 0

    def data(self, index, role=Qt.DisplayRole):
        if role == Qt.ToolTipRole and index.column() in (4, 5):
            if sign := self.unusual_sign(index.row()):
                return self.tr("Money comes in, though this category usually takes it out") if sign > 0 \
                    else self.tr("Money goes out, though this category usually brings it in")
        return super().data(index, role)

    def footerData(self, section, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            if section == 6:
                total = self._total(4)
                if total:
                    return self.tr("Total: income") if total > 0 else self.tr("Total: spending")
                return self.tr("Total")
            elif section == 4 or section == 5:
                return localize_decimal(self._total(section), precision=2)
        elif role == Qt.FontRole:
            font = QFont()
            font.setBold(True)
            return font
        elif role == Qt.TextAlignmentRole:
            if section == 6:
                return Qt.AlignLeft | Qt.AlignVCenter
            else:
                return Qt.AlignRight | Qt.AlignVCenter
        return None

    def configure_view(self):
        self._view.setColumnHidden(0, True)
        self._view.setColumnHidden(1, True)
        self._view.setColumnHidden(5, True)
        self._view.setColumnWidth(2, 200)
        self._view.setColumnWidth(3, 200)
        self._view.setColumnWidth(4, 100)
        self._view.setColumnWidth(5, 100)
        self._view.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        self._view.horizontalHeader().moveSection(6, 0)
        restore_columns(self._view, Setup.COLUMNS_STATE_PREFIX)

    def set_alternative_currency(self, currency_name):
        if currency_name:
            self._view.setColumnHidden(5, False)
            self.alt_currency_name = currency_name
            self.headerDataChanged.emit(Qt.Horizontal, 5, 5)
        else:
            for row in range(self.rowCount()):
                self.setData(self.index(row, self.fieldIndex("amount_alt")), '0')  # Reset all alternative amounts
            self._view.setColumnHidden(5, True)
