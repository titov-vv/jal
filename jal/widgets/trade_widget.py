from decimal import Decimal, InvalidOperation
from PySide6.QtCore import Slot, QEvent
from PySide6.QtGui import QPalette
from jal.ui.widgets.ui_trade_operation import Ui_TradeOperation
from jal.widgets.abstract_operation_details import AbstractOperationDetails
from jal.widgets.delegates import WidgetMapperDelegateBase, FloatDelegate
from jal.widgets.theme import Theme, Meaning
from jal.widgets.account_dialog import AccountListDialog
from jal.widgets.assets_dialogs import SymbolListDialog
from jal.db.operations import LedgerTransaction, FeeKind
from jal.db.common_models import AccountListModel
from jal.db.asset_models import SymbolsListModel
from jal.db.account import JalAccount
from jal.db.helpers import db_row2dict, now_ts, delocalize_decimal, derived_price, format_decimal, localize_decimal, \
    reads_as_decimal


# ----------------------------------------------------------------------------------------------------------------------
# Shows the quantity without its sign, which is_sale() tells when the quantity is stored
class TradeQtyDelegate(FloatDelegate):
    def __init__(self, is_sale):
        super().__init__(2, allow_tail=True)
        self._is_sale = is_sale

    def setEditorData(self, editor, index):
        super().setEditorData(editor, index)
        editor.setText(editor.text().removeprefix('-'))

    def setModelData(self, editor, model, index):
        if not reads_as_decimal(editor.text()):
            return
        qty = abs(delocalize_decimal(editor.text()))
        model.setData(index, format_decimal(-qty if qty and self._is_sale() else qty))


# ----------------------------------------------------------------------------------------------------------------------
class TradeWidgetDelegate(WidgetMapperDelegateBase):
    def __init__(self, is_sale, parent=None):
        super().__init__(parent=parent)
        self.delegates = {'timestamp': self.timestamp_delegate,
                          'settlement': self.timestamp_delegate,
                          'symbol_id': self.symbol_delegate,
                          'qty': TradeQtyDelegate(is_sale),
                          'price': self.decimal_long_delegate}


# ----------------------------------------------------------------------------------------------------------------------
class TradeWidget(AbstractOperationDetails):
    def __init__(self, parent=None):
        super().__init__(parent=parent, ui_class=Ui_TradeOperation)
        self.operation_type = LedgerTransaction.Trade
        self._total_leads = False   # True if the total was typed after the price, so the price follows it
        self._own_price = '0'       # the price before the total was typed, it returns if the total is taken away
        self.ui.account_widget.setup_selector(AccountListModel, AccountListDialog, self)
        self.ui.symbol_widget.setup_selector(SymbolsListModel, SymbolListDialog, self)
        super()._init_db("trades")
        super()._init_fees([FeeKind.Commission], precision=2)   # a trade is charged in the money of its account

        self._set_delegate(TradeWidgetDelegate(self.ui.sell_button.isChecked, self.mapper))

        self.ui.account_widget.changed.connect(self.mapper.submit)
        self.ui.account_widget.changed.connect(self.fee_account_changed)
        self.ui.symbol_widget.changed.connect(self.mapper.submit)

        self.mapper.addMapping(self.ui.timestamp_editor, self.model.fieldIndex("timestamp"))
        self.mapper.addMapping(self.ui.settlement_editor, self.model.fieldIndex("settlement"))
        self.mapper.addMapping(self.ui.account_widget, self.model.fieldIndex("account_id"))
        self.mapper.addMapping(self.ui.currency_price, self.model.fieldIndex("account_id"))
        self.mapper.addMapping(self.ui.currency_total, self.model.fieldIndex("account_id"))
        self.mapper.addMapping(self.ui.currency_total_with_fee, self.model.fieldIndex("account_id"))
        self.mapper.addMapping(self.ui.symbol_widget, self.model.fieldIndex("symbol_id"))
        self.mapper.addMapping(self.ui.number, self.model.fieldIndex("number"))
        self.mapper.addMapping(self.ui.qty_edit, self.model.fieldIndex("qty"))
        self.mapper.addMapping(self.ui.price_edit, self.model.fieldIndex("price"))
        self.mapper.addMapping(self.ui.note, self.model.fieldIndex("note"))

        self.ui.buy_button.clicked.connect(self._direction_chosen)
        self.ui.sell_button.clicked.connect(self._direction_chosen)
        self._color_direction()
        self.ui.qty_edit.textEdited.connect(self._qty_edited)
        self.ui.price_edit.textEdited.connect(self._price_edited)
        self.ui.total_edit.textEdited.connect(self._total_edited)
        self.ui.total_edit.editingFinished.connect(self._total_finished)
        self.fee_widget.changed.connect(self._show_totals)
        self.model.dataChanged.connect(self._show_totals)

        self.model.select()

    # The direction isn't stored, it is the sign of the quantity: this shows the one of the trade on view
    def _show_direction(self):
        sale = False
        if self.model.rowCount():
            try:
                sale = Decimal(self.model.record(0).value("qty")) < Decimal('0')
            except (InvalidOperation, TypeError):
                pass
        self._set_direction(sale)

    def _set_direction(self, sale: bool):
        (self.ui.sell_button if sale else self.ui.buy_button).setChecked(True)
        self._color_direction()

    def _color_direction(self):
        for button, meaning in ((self.ui.buy_button, Meaning.POSITIVE), (self.ui.sell_button, Meaning.NEGATIVE)):
            palette = QPalette()   # empty: every role is inherited again
            font = button.font()
            font.setBold(button.isChecked())
            button.setFont(font)
            if button.isChecked():
                palette.setColor(QPalette.Button, Theme.fill(meaning))
            button.setPalette(palette)

    # A theme switch changes the color of the chosen direction
    def changeEvent(self, event):
        if event.type() == QEvent.ApplicationPaletteChange:
            self._color_direction()
        super().changeEvent(event)

    @Slot()
    def _direction_chosen(self):
        self._color_direction()
        qty = self._qty()
        if qty:
            self.model.setData(self.model.index(0, self.model.fieldIndex("qty")), format_decimal(qty))
        self._show_totals()

    # The typed quantity with the sign of the direction, None if the text isn't a number
    def _qty(self):
        qty = self._number(self.ui.qty_edit)
        if qty is None:
            return None
        return -abs(qty) if self.ui.sell_button.isChecked() else abs(qty)

    # The three fields qty, price and total are linked. The total isn't stored: it is calculated from the other two
    # until it is typed, and from then on the price is calculated from it. Only typing changes the price.
    @Slot()
    def _qty_edited(self):
        text = self.ui.qty_edit.text()
        if text.startswith('-'):   # a typed minus means a sale
            cursor = self.ui.qty_edit.cursorPosition()
            self.ui.qty_edit.setText(text[1:])
            self.ui.qty_edit.setCursorPosition(max(0, cursor - 1))
            self._set_direction(sale=True)
            self.onDataChange(None, None, None)
        self._calculate_price()
        self._show_totals()

    @Slot()
    def _price_edited(self):
        self._total_leads = False
        self._show_totals()

    @Slot()
    def _total_edited(self):
        if not self._total_leads:
            self._own_price = self.model.record(0).value("price")
            self._total_leads = True
        self.onDataChange(None, None, None)   # a total that waits for its quantity is an unsaved change too
        self._calculate_price()
        self._show_totals()

    # An emptied total isn't a zero one: the price from before it is back and gives the total
    @Slot()
    def _total_finished(self):
        if not self.ui.total_edit.text().strip():
            self._total_leads = False
        waits = self._total_leads and (not self._number(self.ui.qty_edit) or self._number(self.ui.total_edit) is None)
        self._show_totals(finished=not waits)

    # The number typed in the field, None if its text isn't one
    @staticmethod
    def _number(editor):
        return delocalize_decimal(editor.text()) if reads_as_decimal(editor.text()) else None

    def _calculate_price(self):
        if not self._total_leads:
            return
        qty, total = self._number(self.ui.qty_edit), self._number(self.ui.total_edit)
        if total is None or not self.ui.total_edit.text().strip():
            price = self._own_price
        elif qty:
            price = format_decimal(derived_price(total, qty))
        else:
            return   # the total waits for its quantity
        self.model.setData(self.model.index(0, self.model.fieldIndex("price")), price)
        self.ui.price_edit.setCursorPosition(0)   # a long price is shown from its first digit

    # A total being typed is left as it is until it is 'finished'
    @Slot()
    def _show_totals(self, *_args, finished=False):
        qty, price, fee = self._qty(), self._number(self.ui.price_edit), self.fee_widget.money_total()
        total = None if qty is None or price is None else price * qty
        if finished or not self._total_leads:
            self.ui.total_edit.setText(self._money_text(None if total is None else abs(total)))
        waits = self._total_leads and (not qty or self._number(self.ui.total_edit) is None)
        with_fee = None if total is None or fee is None or waits else abs(total) + (fee if qty >= 0 else -fee)
        self.ui.total_with_fee.setText(self._money_text(with_fee))

    # Rounds an amount as the ledger does, to the precision of the account; shows at least 2 decimals
    def _money_text(self, amount) -> str:
        if amount is None:
            return ''
        account_id = self.ui.account_widget.selected_id
        amount = round(amount, JalAccount(account_id).precision() if account_id else 2)
        return localize_decimal(amount, max(2, -amount.normalize().as_tuple().exponent))

    def _reset_totals(self):
        self._show_direction()
        self._total_leads = False
        self._show_totals()

    def set_id(self, oid):
        super().set_id(oid)
        self._reset_totals()

    def createNew(self, account_id=0):
        super().createNew(account_id)
        self._reset_totals()

    def copyNew(self):
        super().copyNew()
        self._reset_totals()

    @Slot()
    def revertChanges(self):
        super().revertChanges()
        self._reset_totals()

    def _save(self):
        saved = super()._save()
        if saved:
            self._total_leads = False
        return saved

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
        if self._total_leads and self._number(self.ui.total_edit) is None:
            return self._refuse(self.tr("The marked field should hold a number"), self.ui.total_edit)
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