from decimal import Decimal
from jal.constants import BookAccount
from jal.db.helpers import remove_exponent, is_day_marker
import jal.db.account
from jal.db.asset import JalAsset
from jal.db.symbol import JalSymbol
from jal.widgets.icons import JalIcon
from jal.db.operations.base import LedgerError, TaxStatus, LedgerTransaction


        # ... and the event itself posts nothing at all: there was no value leg to post


# ----------------------------------------------------------------------------------------------------------------------
# What was already owned when the records began: a sum of money, or one lot of an asset with its cost. It has a single
# date - the day of the balance, or the day the asset was acquired, which is where the lot's holding period starts.
class OpeningBalance(LedgerTransaction):
    Money = 1
    Asset = 2
    _db_table = "opening_balances"
    _otype = LedgerTransaction.OpeningBalance
    LedgerRank = 0    # Before anything else of the same moment, as the rest may spend it
    _db_fields = {
        "timestamp": {"type": int, "mandatory": True, "validation": True},
        "type": {"type": int, "mandatory": True, "validation": True},
        "account_id": {"type": int, "mandatory": True, "validation": True},
        "symbol_id": {"type": int, "mandatory": False, "validation": True, "default": None},
        "amount": {"type": Decimal, "mandatory": True, "validation": True},
        "price": {"type": Decimal, "mandatory": False, "validation": True, "default": None},
        "note": {"type": str, "mandatory": False, "validation": False}
    }

    @classmethod
    def subtype_names(cls) -> dict:
        return {
            OpeningBalance.NA: LedgerTransaction.tr("UNDEFINED"),
            OpeningBalance.Money: LedgerTransaction.tr("Money"),
            OpeningBalance.Asset: LedgerTransaction.tr("Asset")
        }

    def __init__(self, oid=None, opart=None):
        super().__init__(oid)
        self._data = self._read("SELECT type, timestamp, account_id, symbol_id, amount, price, note "
                                "FROM opening_balances WHERE oid=:oid", [(":oid", self._oid)], named=True)
        if self._data is None:
            raise IndexError(LedgerTransaction.NoOpException)
        self._subtype = self._data['type']
        self._timestamp = self._data['timestamp']
        self._timestamp_day_only = is_day_marker(self._timestamp)   # false for one that was converted from an income
        self._account = jal.db.account.JalAccount(self._data['account_id'])
        self._account_name = self._account.name()
        self._account_currency = JalAsset(self._account.currency()).symbol()
        self._symbol = JalSymbol(self._data['symbol_id']) if self._data['symbol_id'] else JalSymbol()
        self._asset = self._symbol.asset()
        self._amount = Decimal(self._data['amount'])
        self._price = Decimal(self._data['price']) if self._data['price'] else Decimal('0')
        self._note = self._data['note'] if self._data['note'] else ''
        self._peer_id = self._account.organization()
        self._view_rows = 2 if self.is_asset() else 1
        self._icon = JalIcon[JalIcon.OPENING_BALANCE]
        self._oname = LedgerTransaction.tr("Opening balance")
        self._reconciled = self._account.reconciled_at() >= self._timestamp

    def is_asset(self) -> bool:
        return self._subtype == OpeningBalance.Asset

    def settlement(self) -> int:
        return self._timestamp

    def qty(self) -> Decimal:
        return self._amount if self.is_asset() else Decimal('0')

    def amount(self) -> Decimal:
        return self._amount

    def price(self) -> Decimal:
        return self._price

    # Not recorded: the cost of a bond is stated without the interest that was paid with it
    def accrued_interest(self) -> Decimal:
        return Decimal('0')

    def note(self) -> str:
        return self._note

    # Owning something is not an event to be taxed; its cost and date are read from the lot when it is sold
    def taxable(self) -> int:
        return TaxStatus.NotTaxable

    # Only an asset opens a lot that a portfolio may hold
    def assign_tag(self, tag_id: int):
        if self.is_asset():
            super().assign_tag(tag_id)

    def description(self, part_only=False) -> str:
        if not self.is_asset():
            return self._note
        return f"{remove_exponent(self._amount)} @ {remove_exponent(self._price)} {self._account_currency}\n{self._note}"

    def value_change(self, part_only=False) -> list:
        return [self._amount]

    def value_currency(self) -> str:
        return self._symbol.symbol() if self.is_asset() else self._account_currency

    def value_currency_icons(self) -> list:
        return [self._symbol.id() if self.is_asset() else JalAsset(self._account.currency()).listing_id()]

    def value_total(self) -> list:
        if self.is_asset():
            return [self._asset_total(self._account.id(), self._asset.id())]
        return [self._money_total(self._account.id())]

    def process_lots(self, engine, parked=None):
        if self.is_asset():
            engine.acquire(self._account, self._asset, self, self._price, self._amount)

    def processLedger(self, ledger):
        if self.is_asset():
            self._open_asset(ledger)
        else:
            self._open_money(ledger)

    def _open_money(self, ledger):
        if self._amount < Decimal('0'):
            credit_taken = ledger.takeCredit(self, self._account.id(), -self._amount)
            ledger.appendTransaction(self, BookAccount.Money, self._amount + credit_taken)
        else:
            credit_returned = ledger.returnCredit(self, self._account.id(), self._amount)
            ledger.appendTransaction(self, BookAccount.Money, self._amount - credit_returned)
        ledger.appendTransaction(self, BookAccount.Opening, -self._amount)

    def _open_asset(self, ledger):
        if self._amount <= Decimal('0') or ledger.getAmount(BookAccount.Assets, self._account.id(), self._asset.id()) < Decimal('0'):
            raise LedgerError(LedgerTransaction.tr("Not supported action: opening balance of a short position.") +
                              f" Operation: {self.dump()}")
        self.process_lots(ledger.lots)
        value = self._amount * self._price
        ledger.appendTransaction(self, BookAccount.Assets, self._amount, asset_id=self._asset.id(), value=value)
        ledger.appendTransaction(self, BookAccount.Opening, -value)
