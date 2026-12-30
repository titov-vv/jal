from decimal import Decimal
from PySide6.QtCore import Slot, QStringListModel, QByteArray
from jal.ui.widgets.ui_opening_balance_operation import Ui_OpeningBalanceOperation
from jal.widgets.abstract_operation_details import AbstractOperationDetails
from jal.widgets.helpers import set_visible_retaining_size
from jal.widgets.delegates import WidgetMapperDelegateBase
from jal.db.clock import local_reading
from jal.db.helpers import db_row2dict, day_begin, now_ts
from jal.db.operations import LedgerTransaction, OpeningBalance
from jal.models.common_models import AccountListModel
from jal.models.asset_models import SymbolsListModel
from jal.widgets.account_dialog import AccountListDialog
from jal.widgets.assets_dialogs import SymbolListDialog


# ----------------------------------------------------------------------------------------------------------------------
class OpeningBalanceWidgetDelegate(WidgetMapperDelegateBase):
    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.delegates = {'timestamp': self.timestamp_delegate,
                          'symbol_id': self.symbol_delegate,
                          'amount': self.decimal_long_delegate,   # may be a quantity of an asset
                          'price': self.decimal_long_delegate}


# ----------------------------------------------------------------------------------------------------------------------
class OpeningBalanceWidget(AbstractOperationDetails):
    def __init__(self, parent=None):
        super().__init__(parent=parent, ui_class=Ui_OpeningBalanceOperation)
        self.operation_type = LedgerTransaction.OpeningBalance
        self.ui.account_widget.setup_selector(AccountListModel, AccountListDialog, self)
        self.ui.symbol_widget.setup_selector(SymbolsListModel, SymbolListDialog, self)
        super()._init_db("opening_balances")
        names = OpeningBalance.subtype_names()
        self.combo_model = QStringListModel([names[x] for x in sorted(names)])   # index == OpeningBalance subtype
        self.ui.type.setModel(self.combo_model)
        self.typeChanged(OpeningBalance.NA)

        self._set_delegate(OpeningBalanceWidgetDelegate(self.mapper))

        self.ui.account_widget.changed.connect(self.mapper.submit)
        self.ui.symbol_widget.changed.connect(self.mapper.submit)
        self.ui.type.currentIndexChanged.connect(self.typeChanged)

        self.mapper.addMapping(self.ui.timestamp_editor, self.model.fieldIndex("timestamp"))
        self.mapper.addMapping(self.ui.type, self.model.fieldIndex("type"), QByteArray().setRawData("currentIndex", 12))
        self.mapper.addMapping(self.ui.account_widget, self.model.fieldIndex("account_id"))
        self.mapper.addMapping(self.ui.amount_currency, self.model.fieldIndex("account_id"))
        self.mapper.addMapping(self.ui.price_currency, self.model.fieldIndex("account_id"))
        self.mapper.addMapping(self.ui.symbol_widget, self.model.fieldIndex("symbol_id"))
        self.mapper.addMapping(self.ui.amount_edit, self.model.fieldIndex("amount"))
        self.mapper.addMapping(self.ui.price_edit, self.model.fieldIndex("price"))
        self.mapper.addMapping(self.ui.note, self.model.fieldIndex("note"))

        self.model.select()

    # The asset and its cost are asked for an asset only; their rows keep the place, so the form doesn't jump
    @Slot()
    def typeChanged(self, opening_type):
        is_asset = opening_type == OpeningBalance.Asset
        self.ui.date_label.setText(self.tr("&Acquired on") if is_asset else self.tr("B&alance on"))
        self.ui.amount_label.setText(self.tr("&Quantity") if is_asset else self.tr("&Balance"))
        self.ui.amount_currency.setVisible(not is_asset)
        for widget in (self.ui.symbol_label, self.ui.symbol_widget,
                       self.ui.price_label, self.ui.price_edit, self.ui.price_currency):
            set_visible_retaining_size(widget, is_asset)

    def _validated(self):
        fields = db_row2dict(self.model, 0)
        amount = Decimal(fields['amount']) if fields['amount'] else Decimal('0')
        if fields['type'] == OpeningBalance.Money:
            if not amount:
                return self._refuse(self.tr("Please set the balance the account had."), self.ui.amount_edit)
            for field in ('symbol_id', 'price'):   # may be left from the time it was an asset
                self.model.setData(self.model.index(0, self.model.fieldIndex(field)), None)
        elif fields['type'] == OpeningBalance.Asset:
            if not fields['symbol_id']:
                return self._refuse(self.tr("Please set the asset you owned."), self.ui.symbol_widget)
            if amount <= Decimal('0'):
                return self._refuse(self.tr("Please set the quantity you owned, it should be above zero."),
                                    self.ui.amount_edit)
            # A zero is a cost too, as of coins received for free, but it has to be stated
            if not fields['price'] or Decimal(fields['price']) < Decimal('0'):
                return self._refuse(self.tr("Please set the cost of one unit, zero if it was received for free."),
                                    self.ui.price_edit)
        else:
            return self._refuse(self.tr("Please set what you owned: money or an asset."), self.ui.type)
        return True

    def prepareNew(self, account_id):
        new_record = super().prepareNew(account_id)
        new_record.setValue("timestamp", day_begin(local_reading(now_ts())))
        new_record.setValue("type", OpeningBalance.NA)
        new_record.setValue("account_id", account_id)
        new_record.setNull("symbol_id")
        new_record.setValue("amount", '')
        new_record.setNull("price")
        new_record.setValue("note", None)
        return new_record

    # The date is kept: it is when the asset was acquired, and today is never the right one
    def copyToNew(self, row):
        new_record = self.model.record(row)
        new_record.setNull("oid")
        return new_record
