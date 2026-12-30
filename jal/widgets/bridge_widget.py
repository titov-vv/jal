from decimal import Decimal

from PySide6.QtCore import Slot, QByteArray
from jal.ui.widgets.ui_bridge_operation import Ui_BridgeOperation
from jal.widgets.abstract_operation_details import AbstractOperationDetails
from jal.widgets.delegates import WidgetMapperDelegateBase
from jal.widgets.account_dialog import AccountListDialog
from jal.widgets.assets_dialogs import SymbolListDialog
from jal.db.operations import LedgerTransaction, FeeKind
from jal.db.helpers import db_row2dict, now_ts, is_positive
from jal.db.symbol import JalSymbol
from jal.models.common_models import AccountListModel
from jal.models.asset_models import SymbolsListModel


# ----------------------------------------------------------------------------------------------------------------------
class BridgeWidgetDelegate(WidgetMapperDelegateBase):
    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.delegates = {'out_timestamp': self.timestamp_delegate,
                          'in_timestamp': self.timestamp_delegate,
                          'out_qty': self.decimal_long_delegate,
                          'in_qty': self.decimal_long_delegate}


# ----------------------------------------------------------------------------------------------------------------------
class BridgeWidget(AbstractOperationDetails):
    def __init__(self, parent=None):
        super().__init__(parent=parent, ui_class=Ui_BridgeOperation)
        self.name = self.tr("Bridge")
        self.operation_type = LedgerTransaction.Bridge
        self.ui.from_account_widget.setup_selector(AccountListModel, AccountListDialog, self)
        self.ui.to_account_widget.setup_selector(AccountListModel, AccountListDialog, self)
        self.ui.out_symbol_widget.setup_selector(SymbolsListModel, SymbolListDialog, self)
        self.ui.in_symbol_widget.setup_selector(SymbolsListModel, SymbolListDialog, self)

        # The arriving leg is empty while the bridge is a pending half, so neither of its selectors may demand a value
        self.ui.to_account_widget.setValidation(False)
        self.ui.in_symbol_widget.setValidation(False)

        self.ui.copy_date_btn.clicked.connect(self.onCopyDate)
        self.ui.copy_amount_btn.clicked.connect(self.onCopyAmount)

        super()._init_db("bridges")
        super()._init_fees([FeeKind.Gas], precision=2)   # on-chain gas, burned in a coin of the chain
        self._set_delegate(BridgeWidgetDelegate(self.mapper))

        self.ui.from_account_widget.changed.connect(self.mapper.submit)
        self.ui.from_account_widget.changed.connect(self.fee_account_changed)
        self.ui.to_account_widget.changed.connect(self.mapper.submit)
        self.ui.out_symbol_widget.changed.connect(self.mapper.submit)
        self.ui.in_symbol_widget.changed.connect(self.mapper.submit)

        self.mapper.addMapping(self.ui.out_timestamp, self.model.fieldIndex("out_timestamp"))
        self.mapper.addMapping(self.ui.from_account_widget, self.model.fieldIndex("out_account_id"))
        self.mapper.addMapping(self.ui.out_qty, self.model.fieldIndex("out_qty"))
        self.mapper.addMapping(self.ui.out_symbol_widget, self.model.fieldIndex("out_symbol_id"))
        self.mapper.addMapping(self.ui.in_timestamp, self.model.fieldIndex("in_timestamp"))
        self.mapper.addMapping(self.ui.to_account_widget, self.model.fieldIndex("in_account_id"), QByteArray("selected_id_str"))
        self.mapper.addMapping(self.ui.in_qty, self.model.fieldIndex("in_qty"))
        self.mapper.addMapping(self.ui.in_symbol_widget, self.model.fieldIndex("in_symbol_id"), QByteArray("selected_id_str"))
        self.mapper.addMapping(self.ui.out_tx_hash, self.model.fieldIndex("out_tx_hash"))
        self.mapper.addMapping(self.ui.in_tx_hash, self.model.fieldIndex("in_tx_hash"))
        self.mapper.addMapping(self.ui.note, self.model.fieldIndex("note"))

        self.model.select()

    # A field of the arriving leg is empty while the asset is still in transit (SQL NULL reads back as '')
    @staticmethod
    def _empty(value) -> bool:
        return value in (0, '0', '', None)

    # Gas is burned on the source chain, so the sending account pays it
    def _fee_payer(self) -> int:
        return self.ui.from_account_widget.selected_id

    @Slot()
    def fee_account_changed(self):
        self.fee_widget.set_fee_account(self._fee_payer())

    def _validated(self):
        fields = db_row2dict(self.model, 0)
        if self._empty(fields['out_account_id']):
            return self._refuse(self.tr("A sending account should be set for the bridge"), self.ui.from_account_widget)
        if self._empty(fields['out_symbol_id']):
            return self._refuse(self.tr("A sent symbol should be set for the bridge"), self.ui.out_symbol_widget)
        if not is_positive(fields['out_qty']):
            return self._refuse(self.tr("Bridge quantities should be positive"), self.ui.out_qty)
        # An empty arriving leg is a valid state: the bridge stays a pending half until the asset arrives on the other
        # chain and the user adopts the transfer it came as (see jal/db/bridge_matcher.py). Its fields are stored NULL.
        if self._empty(fields['in_account_id']) and self._empty(fields['in_symbol_id']) and self._empty(fields['in_qty']):
            for field in ("in_timestamp", "in_account_id", "in_symbol_id", "in_qty"):
                self.model.setData(self.model.index(0, self.model.fieldIndex(field)), None)
            self.model.setData(self.model.index(0, self.model.fieldIndex("in_tx_hash")), '')
            return True
        leg = {self.ui.to_account_widget: fields['in_account_id'], self.ui.in_symbol_widget: fields['in_symbol_id']}
        if empty := [widget for widget, value in leg.items() if self._empty(value)]:
            return self._refuse(self.tr("Both the account and the symbol should be set for a received asset (leave the whole leg empty if it hasn't arrived yet)"),
                                *empty)
        if fields['out_account_id'] == fields['in_account_id']:
            return self._refuse(self.tr("Bridge should move the asset between two different accounts"),
                                self.ui.to_account_widget, self.ui.from_account_widget)
        if JalSymbol(int(fields['out_symbol_id'])).asset().id() != JalSymbol(int(fields['in_symbol_id'])).asset().id():
            return self._refuse(self.tr("Bridge should move the same asset between accounts (use swap operation to exchange assets)"),
                                self.ui.in_symbol_widget, self.ui.out_symbol_widget)
        if int(fields['in_timestamp']) < int(fields['out_timestamp']):
            return self._refuse(self.tr("Bridge can't receive the asset before it was sent"), self.ui.in_timestamp)
        if not is_positive(fields['in_qty']):
            return self._refuse(self.tr("Bridge quantities should be positive"), self.ui.in_qty)
        if Decimal(fields['in_qty']) > Decimal(fields['out_qty']):
            return self._refuse(self.tr("Bridge can't receive more asset than was sent"), self.ui.in_qty)
        return True

    def prepareNew(self, account_id):
        new_record = super().prepareNew(account_id)
        new_record.setValue("out_timestamp", now_ts())
        new_record.setValue("out_account_id", account_id)
        new_record.setValue("out_symbol_id", 0)
        new_record.setValue("out_qty", '0')
        new_record.setNull("in_timestamp")      # the arriving leg stays empty until the asset is received
        new_record.setNull("in_account_id")
        new_record.setNull("in_symbol_id")
        new_record.setNull("in_qty")
        new_record.setValue("out_tx_hash", None)
        new_record.setValue("in_tx_hash", None)
        new_record.setValue("note", None)
        return new_record

    def copyToNew(self, row):
        new_record = self.model.record(row)
        new_record.setNull("oid")
        new_record.setValue("out_timestamp", now_ts())
        if not new_record.isNull("in_timestamp"):
            new_record.setValue("in_timestamp", now_ts())
        return new_record

    @Slot()
    def onCopyDate(self):
        self.ui.in_timestamp.setDateTime(self.ui.out_timestamp.dateTime())
        self.mapper.submit()

    @Slot()
    def onCopyAmount(self):
        self.ui.in_qty.setText(self.ui.out_qty.text())
        self.mapper.submit()

