from decimal import Decimal, InvalidOperation
from jal.constants import BookAccount, PredefinedCategory
from jal.db.helpers import format_decimal
import jal.db.account
from jal.db.asset import JalAsset
from jal.db.symbol import JalSymbol
from jal.db.operations.base import LedgerError, TaxStatus, LedgerTransaction
from jal.db.operations.fees import FeeCarrier
from jal.db.operations.asset_payment import AssetPayment


# ----------------------------------------------------------------------------------------------------------------------
class Trade(FeeCarrier, LedgerTransaction):
    _db_table = "trades"
    _otype = LedgerTransaction.Trade
    LedgerRank = 4
    _dump_timestamps = ('settlement',)
    _db_fields = {
        "timestamp": {"type": int, "mandatory": True, "validation": True},
        "settlement": {"type": int, "mandatory": False, "validation": False},
        "number": {"type": str, "mandatory": False, "validation": True, "default": ''},
        "account_id": {"type": int, "mandatory": True, "validation": True},
        "symbol_id": {"type": int, "mandatory": True, "validation": True},
        "qty": {"type": Decimal, "mandatory": True, "validation": True},
        "price": {"type": Decimal, "mandatory": True, "validation": True},
        "note": {"type": str, "mandatory": False, "validation": False},
        **FeeCarrier.FEE_CHILD
    }
    FeeFields = {'fee': 'amount'}
    FeeAccountFields = ('account_id',)
    PART_PROFIT = 1
    PART_FEE = 2

    # operation_data is either an integer to select operation from database or a dict with operation data that is used
    # to create a new operation in database and then select it
    def __init__(self, operation_data=None, opart=None, duplicate_before=None):
        super().__init__(operation_data, duplicate_before=duplicate_before)
        self._opart = opart
        self._view_rows = 2
        self._data = self._read("SELECT t.timestamp, t.settlement, t.number, t.account_id, "
                                "t.symbol_id, t.qty, t.price, t.note FROM trades AS t "
                                "WHERE t.oid=:oid",
                                [(":oid", self._oid)], named=True)
        self._timestamp = int(self._data['timestamp'])
        self._settlement = int(self._data['settlement'])
        self._account = jal.db.account.JalAccount(self._data['account_id'])
        self._account_name = self._account.name()
        self._account_currency = JalAsset(self._account.currency()).symbol()
        self._reconciled = self._account.reconciled_at() >= self._timestamp
        self._symbol = JalSymbol(self._data['symbol_id'])
        self._asset = self._symbol.asset()
        self._number = self._data['number']
        self._qty = Decimal(self._data['qty'])
        self._price = Decimal(self._data['price'])
        self._fees = self._read_fees()
        self._note = self._data['note']
        self._peer_id = self._broker = self._account.organization()
        if self._qty < Decimal('0'):
            self._oname = LedgerTransaction.tr("Sell")
        else:
            self._oname = LedgerTransaction.tr("Buy")
        if self._opart is not None and self._opart == self.PART_PROFIT:
            profit = self._read("SELECT amount FROM ledger WHERE otype=:otype AND oid=:oid AND opart=:opart AND book_account=:book",
                                [(":otype", self._otype), (":oid", self._oid), (":opart", self._opart), (":book", BookAccount.Incomes)])
            try:
                self._profit = -Decimal(profit)
            except (TypeError, InvalidOperation):   # there is no such ledger record yet
                self._profit = Decimal('NaN')
        else:
            self._profit = Decimal('NaN')

    # Numbers of the account's trades in the asset at begin <= time < end
    @classmethod
    def numbers(cls, account_id: int, asset_id: int, begin: int, end: int) -> list:
        return cls._read_to_list("SELECT t.number FROM trades AS t JOIN asset_symbol AS s ON s.id=t.symbol_id "
                                 "WHERE t.account_id=:account AND s.asset_id=:asset "
                                 "AND t.timestamp>=:begin AND t.timestamp<:end",
                                 [(":account", account_id), (":asset", asset_id), (":begin", begin), (":end", end)])

    def settlement(self) -> int:
        return self._settlement

    def price(self) -> Decimal:
        return self._price

    def update_price(self, price: Decimal) -> None:
        self._exec("UPDATE trades SET price=:price WHERE oid=:oid", [(":oid", self._oid), (":price", format_decimal(price))])

    def qty(self) -> Decimal:
        return self._qty

    def update_qty(self, qty: Decimal) -> None:
        self._exec("UPDATE trades SET qty=:qty WHERE oid=:oid", [(":oid", self._oid), (":qty", format_decimal(qty))])

    def amount(self) -> Decimal:
        return self._price * self._qty

    def description(self, part_only=False) -> str:
        deal_text = f"{self._qty:+.2f} {self._symbol.symbol()} @ {self._price:.4f}"
        fee_text = f"({self.fee():.2f})"
        text = deal_text + " " + fee_text if self.fee() != Decimal('0') else deal_text
        if part_only and self._opart is not None:
            return text
        return text + "\n" + self._note

    def value_change(self, part_only=False) -> list:
        if part_only and self._opart is not None:
            if self._opart == self.PART_FEE:
                return [-self.fee()]
            elif self._opart == self.PART_PROFIT:
                return [self._profit]
            else:
                return [Decimal('NaN')]
        return [-(self._price * self._qty), self._qty]

    def value_currency(self) -> str:
        if self._opart:
            return f"{self._account_currency}"
        else:
            return f"{self._account_currency}\n{self._symbol.symbol()}"

    def value_currency_icons(self) -> list:
        icons = [JalAsset(self._account.currency()).listing_id()]
        if not self._opart:
            icons.append(self._symbol.id())
        return icons

    def value_total(self) -> list:
        amount = self._money_total(self._account.id())
        qty = self._asset_total(self._account.id(), self._asset.id())
        if amount is None or qty is None:
            return [Decimal('NaN'), Decimal('NaN')]
        else:
            return [amount, qty]

    # Searches for dividend with type BondInterest that matches trade by timestamp, account, asset and number
    # The bond interest payment that carries this trade's accrued interest, None if there is none
    def accrued_interest_payment(self):
        oid = self._read("SELECT p.oid FROM asset_payments AS p LEFT JOIN asset_symbol AS s ON p.symbol_id=s.id "
                         "WHERE p.timestamp=:timestamp AND p.account_id=:account "
                         "AND s.asset_id=:asset AND p.number=:number AND p.type=:interest",
                         [(":timestamp", self._timestamp), (":account", self._account.id()), (":number", self._number),
                          (":asset", self._asset.id()), (":interest", AssetPayment.BondInterest)])
        return AssetPayment(oid) if oid else None

    # Accrued interest of this trade, 0 if there is none
    def accrued_interest(self, currency_id: int = 0) -> Decimal:
        payment = self.accrued_interest_payment()
        value = payment.amount() if payment is not None else Decimal('0')
        if currency_id and currency_id != self._account.currency():
            return value * JalAsset(self._account.currency()).quote(self.timestamp(), currency_id)[1]
        else:
            return value

    # A trade is a tax event when it closes a lot - a sell, or a buy covering a short; it needs a built ledger
    def taxable(self) -> int:
        closed = self._read("SELECT COUNT(*) FROM trades_closed WHERE close_otype=:otype AND close_oid=:oid",
                            [(":otype", self._otype), (":oid", self._oid)])
        return TaxStatus.Taxable if closed else TaxStatus.NotTaxable

    # Closes the lots of the opposite side the position holds, FIFO at the trade's price; the remainder opens a lot.
    # Returns the quantity closed and its basis.
    def process_lots(self, engine, parked=None):
        deal_sign = Decimal('1.0').copy_sign(self._qty)  # 1 is buy and -1 is sell operation
        qty = abs(self._qty)
        processed_qty = processed_value = Decimal('0')
        if (-deal_sign) * engine.position(self._account, self._asset) > Decimal('0'):
            processed_qty, processed_value = engine.dispose(self._account, self._asset, self, -deal_sign * qty,
                                                            self.price())
        if processed_qty < qty:
            engine.acquire(self._account, self._asset, self, self._price, qty - processed_qty)
        return processed_qty, processed_value

    def processLedger(self, ledger):
        if not self._broker:
            raise LedgerError(LedgerTransaction.tr("Can't process trade as bank isn't set for investment account: ") + self._account_name)
        deal_sign = Decimal('1.0').copy_sign(self._qty)  # 1 is buy and -1 is sell operation
        qty = abs(self._qty)
        precision = self._account.precision()
        # Postings are rounded once, here; the last of them (Profit, else the opened asset) takes the rounding crumb
        trade_value = round(self._price * qty + deal_sign * self.fee(), precision)
        fee_value = sum([round(x.amount(), precision) for x in self.fees() if not x.is_asset_fee()], Decimal('0'))
        balance = fee_value - deal_sign * trade_value   # the sum of postings so far, as they land in the ledger
        processed_qty, processed_value = self.process_lots(ledger.lots)
        if deal_sign > 0:
            credit_value = ledger.takeCredit(self, self._account.id(), trade_value)
        else:
            credit_value = ledger.returnCredit(self, self._account.id(), trade_value)
        if credit_value < trade_value:
            ledger.appendTransaction(self, BookAccount.Money, (-deal_sign) * (trade_value - credit_value))
        open_value = deal_sign * round((qty - processed_qty) * self._price, precision)
        if processed_qty > 0:  # Add result of closed deals
            # decrease (sell operation) or increase (buy operation) amount of assets in ledger
            close_value = deal_sign * round(processed_value, precision)
            rounding_error = ledger.appendTransaction(self, BookAccount.Assets, deal_sign * processed_qty,
                                                      asset_id=self._asset.id(), value=close_value)
            balance += close_value + rounding_error + open_value
            ledger.appendTransaction(self, BookAccount.Incomes, -balance,
                                     part=self.PART_PROFIT, category=PredefinedCategory.Profit, peer=self._broker)
        else:
            open_value = -balance
        if processed_qty < qty:  # We have a reminder that opens a new position
            ledger.appendTransaction(self, BookAccount.Assets, deal_sign * (qty - processed_qty),
                                     asset_id=self._asset.id(), value=open_value)
        # The money side of a trade's fee is not a payment of its own - it is already inside 'trade_value' above,
        # which is what the deal cost the account - so only the expense is booked here. The money side is also all
        # of it: a charge in another denomination is not part of the deal at all (the scalar rule on FeeCarrier).
        for fee in self.fees():
            if not fee.is_asset_fee():
                self._post_fee_cost(ledger, fee.amount(), self.PART_FEE, self._broker)
