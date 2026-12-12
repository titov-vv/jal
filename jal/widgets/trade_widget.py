from decimal import Decimal, InvalidOperation
from PySide6.QtCore import Slot
from jal.ui.widgets.ui_trade_operation import Ui_TradeOperation
from jal.widgets.abstract_operation_details import AbstractOperationDetails
from jal.widgets.delegates import WidgetMapperDelegateBase
from jal.widgets.reference_dialogs import AccountListDialog
from jal.widgets.assets_dialogs import SymbolListDialog
from jal.db.operations import LedgerTransaction, FeeKind
from jal.db.common_models import AccountListModel
from jal.db.asset_models import SymbolsListModel
from jal.db.helpers import db_row2dict, now_ts


# ----------------------------------------------------------------------------------------------------------------------
class TradeWidgetDelegate(WidgetMapperDelegateBase):
    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.delegates = {'timestamp': self.timestamp_delegate,
                          'settlement': self.timestamp_delegate,
                          'symbol_id': self.symbol_delegate,
                          'qty': self.decimal_long_delegate,
                          'price': self.decimal_long_delegate}


# ----------------------------------------------------------------------------------------------------------------------
class TradeWidget(AbstractOperationDetails):
    def __init__(self, parent=None):
        super().__init__(parent=parent, ui_class=Ui_TradeOperation)
        self.operation_type = LedgerTransaction.Trade
        self.ui.account_widget.setup_selector(AccountListModel, AccountListDialog, self)
        self.ui.symbol_widget.setup_selector(SymbolsListModel, SymbolListDialog, self)
        super()._init_db("trades")
        super()._init_fees([FeeKind.Commission], precision=2)   # a trade is charged in the money of its account

        self._set_delegate(TradeWidgetDelegate(self.mapper))

        self.ui.account_widget.changed.connect(self.mapper.submit)
        self.ui.account_widget.changed.connect(self.fee_account_changed)
        self.ui.symbol_widget.changed.connect(self.mapper.submit)

        self.mapper.addMapping(self.ui.timestamp_editor, self.model.fieldIndex("timestamp"))
        self.mapper.addMapping(self.ui.settlement_editor, self.model.fieldIndex("settlement"))
        self.mapper.addMapping(self.ui.account_widget, self.model.fieldIndex("account_id"))
        self.mapper.addMapping(self.ui.currency_price, self.model.fieldIndex("account_id"))
        self.mapper.addMapping(self.ui.symbol_widget, self.model.fieldIndex("symbol_id"))
        self.mapper.addMapping(self.ui.number, self.model.fieldIndex("number"))
        self.mapper.addMapping(self.ui.qty_edit, self.model.fieldIndex("qty"))
        self.mapper.addMapping(self.ui.price_edit, self.model.fieldIndex("price"))
        self.mapper.addMapping(self.ui.note, self.model.fieldIndex("note"))

        self.model.select()

    # A trade's fee is borne by the account the trade happens on
    def _fee_payer(self) -> int:
        return self.ui.account_widget.selected_id

    @Slot()
    def fee_account_changed(self):
        self.fee_widget.set_fee_account(self._fee_payer())

    # A zero price is valid - shares may come for nothing
    def _validated(self):
        fields = db_row2dict(self.model, 0)
        if fields['account_id'] in (0, '0', '', None):
            return self._refuse(self.tr("An account isn't chosen for the trade"), self.ui.account_widget)
        if fields['symbol_id'] in (0, '0', '', None):
            return self._refuse(self.tr("A symbol isn't chosen for the trade"), self.ui.symbol_widget)
        try:
            zero_qty = Decimal(fields['qty']) == Decimal('0')
        except (InvalidOperation, TypeError):
            zero_qty = True
        if zero_qty:
            return self._refuse(self.tr("Trade quantity can't be zero"), self.ui.qty_edit)
        return True

    def prepareNew(self, account_id):
        new_record = super().prepareNew(account_id)
        new_record.setValue("timestamp", now_ts())
        new_record.setValue("settlement", now_ts())
        new_record.setValue("number", '')
        new_record.setValue("account_id", account_id)
        new_record.setValue("symbol_id", 0)
        new_record.setValue("qty", '0')
        new_record.setValue("price", '0')
        new_record.setValue("note", '')   # trades.note is NOT NULL
        return new_record

    def copyToNew(self, row):
        new_record = self.model.record(row)
        new_record.setNull("oid")
        new_record.setValue("timestamp", now_ts())
        new_record.setValue("settlement", now_ts())
        new_record.setValue("number", '')
        return new_record