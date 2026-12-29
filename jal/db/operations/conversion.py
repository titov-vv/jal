from decimal import Decimal
from jal.constants import BookAccount
from jal.db.helpers import remove_exponent
import jal.db.account
import jal.db.basis_policy
from jal.db.asset import JalAsset
from jal.db.symbol import JalSymbol
from jal.db.display_format import ts2dt
from jal.widgets.icons import JalIcon
from jal.db.operations.base import LedgerError, LedgerAssetShortage, TaxStatus, LedgerTransaction, exchange_value
from jal.db.operations.fees import FeeCarrier


# ----------------------------------------------------------------------------------------------------------------------
# A same-account exchange of one asset into another that PRESERVES THE COST BASIS and recognizes no income.
# It covers wrapping (ETH -> WETH), supplying to and withdrawing from a lending protocol (USDG -> aEthUSDG) and
# liquid staking: the wallet keeps the same economic position, only in the shape of a receipt token, so - unlike a
# Swap - nothing is disposed of at market value and no profit or loss is realized.
#
# The quantity is free to change while the basis is not. A rebasing receipt token folds the yield accrued since the
# last interaction into the amount it mints or burns (Aave: supply 30.854731 USDG -> receive 37.110840 aEthUSDG),
# while a share-based one shows no such difference at all and carries the same yield in its redemption rate (Fluid's
# ERC-4626 fTokens). Booking that difference as income would therefore report income for one protocol and nothing for
# the other though they are economically identical, so a conversion recognizes nothing: the yield rides along as an
# unrealized gain in the position and realizes only when the underlying is finally disposed of. Rewards that arrive
# as a separate inflow with no counterpart (Merkl claims, staking payouts) are a different thing and stay
# StakingReward payments.
class Conversion(FeeCarrier, LedgerTransaction):
    Whole = 0   # The conversion itself: the position leaves one asset and enters another at the same instant
    Fee = 2     # The gas paid for it - a row of its own, as it is for a transfer, a swap and a bridge

    @classmethod
    def sequence_parts(cls) -> str:
        return (f"SELECT oid AS oid, {cls.Whole} AS opart, timestamp AS timestamp, account_id AS account_id "
                "FROM conversions "
                "UNION ALL " + cls.fee_parts("timestamp"))
    _db_table = "conversions"
    _otype = LedgerTransaction.Conversion
    LedgerRank = 6
    _db_fields = {
        "timestamp": {"type": int, "mandatory": True, "validation": True},
        "account_id": {"type": int, "mandatory": True, "validation": True},
        "tx_hash": {"type": str, "mandatory": False, "validation": True, "default": ''},
        "out_symbol_id": {"type": int, "mandatory": True, "validation": True},
        "out_qty": {"type": Decimal, "mandatory": True, "validation": True},
        "in_symbol_id": {"type": int, "mandatory": True, "validation": True},
        "in_qty": {"type": Decimal, "mandatory": True, "validation": True},
        "note": {"type": str, "mandatory": False, "validation": False},
        **FeeCarrier.FEE_CHILD
    }
    PART_FEE = Fee          # The fee posts into the part it is drawn as - see FeeCarrier.PART_FEE
    FeeFields = {'fee_qty': 'amount', 'fee_symbol_id': 'symbol_id'}
    FeeAccountFields = ('account_id',)
    AssetFeeOnly = True     # A conversion is charged in gas, so a fee that names no asset is a data error

    def __init__(self, operation_data=None, opart=Whole):
        super().__init__(operation_data)
        # Anything else means "the conversion itself". The 'ledger' book keeps the POSTING part in a field of the
        # same name and an operation is rebuilt from it (see reports/operations_base.py), so the two numbering
        # spaces have to agree - which is why PART_FEE above IS the fee part rather than a number of its own.
        self._opart = Conversion.Fee if opart == Conversion.Fee else Conversion.Whole
        self._data = self._read("SELECT c.timestamp, c.account_id, c.tx_hash, c.out_symbol_id, c.out_qty, "
                                "c.in_symbol_id, c.in_qty, c.note FROM conversions AS c "
                                "WHERE c.oid=:oid", [(":oid", self._oid)], named=True)
        if self._data is None:
            raise IndexError(LedgerTransaction.NoOpException)
        self._timestamp = int(self._data['timestamp'])
        self._account = jal.db.account.JalAccount(self._data['account_id'])
        self._account_name = self._account.name()
        self._account_currency = JalAsset(self._account.currency()).symbol()
        self._out_symbol = JalSymbol(self._data['out_symbol_id'])
        self._out_asset = self._out_symbol.asset()
        self._out_qty = Decimal(self._data['out_qty'])
        self._in_symbol = JalSymbol(self._data['in_symbol_id'])
        self._in_asset = self._in_symbol.asset()
        self._in_qty = Decimal(self._data['in_qty'])
        self._fees = self._read_fees()
        # The converted asset is the operation's own one - it is the position FIFO consumes. The fee part disposes
        # of the gas coin instead, so it names that one (see Transfer.__init__, where a fee part does the same).
        self._symbol = self._part_fee().symbol() if self._opart == Conversion.Fee else self._out_symbol
        self._asset = self._symbol.asset()
        self._number = self._data['tx_hash']
        self._note = self._data['note']
        is_fee = self._opart == Conversion.Fee
        self._icon = JalIcon[self.fee_icon() if is_fee else JalIcon.CONVERSION]
        self._oname = LedgerTransaction.tr("Wrapping fee") if is_fee else self._wrapping_name()
        self._peer_id = self._account.organization()
        self._reconciled = self._account.reconciled_at() >= self._timestamp
        self._view_rows = 1 if is_fee else 2   # The gas draws its own row, never a third line of the conversion

    # The venue this wrapping supplied to or withdrew from, taken from whichever side of the pair is marked as its
    # receipt token (AssetData.Protocol). The direction is the marked side and nothing else: the contract the
    # operation went through isn't stored, and a ticker prefix is a naming convention rather than a property.
    # An unmarked pair keeps the bare family name - a graceful fallback that claims nothing.
    def _wrapping_name(self) -> str:
        out_protocol = self._out_asset.protocol()
        in_protocol = self._in_asset.protocol()
        if out_protocol and in_protocol:
            return LedgerTransaction.tr("Move: ") + f"{out_protocol} -> {in_protocol}"
        if in_protocol:
            return LedgerTransaction.tr("Supply to ") + in_protocol
        if out_protocol:
            return LedgerTransaction.tr("Withdraw from ") + out_protocol
        return LedgerTransaction.tr("Wrapping")

    # A conversion happens immediately
    def settlement(self) -> int:
        return self._timestamp

    def qty(self) -> Decimal:
        return self._part_fee().amount() if self._opart == Conversion.Fee else self._out_qty

    # Price is undefined for a conversion as it keeps the cost basis (FIFO then creates zero profit/loss deals)
    def price(self):
        return None

    def note(self) -> str:
        return self._note

    def description(self, part_only=False) -> str:
        if self._opart == Conversion.Fee:
            note = f" ({self._note})" if self._note else ''
            return LedgerTransaction.tr("Wrapping fee") + note
        text = f"{remove_exponent(self._out_qty)} {self._out_symbol.symbol()} -> " \
               f"{remove_exponent(self._in_qty)} {self._in_symbol.symbol()}"
        return text + "\n" + self._note

    def value_change(self, part_only=False) -> list:
        if self._opart == Conversion.Fee:
            return [-self._part_fee().amount()]
        return [-self._out_qty, self._in_qty]

    def value_currency(self) -> str:
        if self._opart == Conversion.Fee:
            return f"{self._part_fee().symbol().symbol()}"
        return f"{self._out_symbol.symbol()}\n{self._in_symbol.symbol()}"

    def value_currency_icons(self) -> list:
        if self._opart == Conversion.Fee:
            return [self._part_fee().symbol_id()]
        return [self._out_symbol.id(), self._in_symbol.id()]

    def value_total(self) -> list:
        if self._opart == Conversion.Fee:
            return [self._asset_total(self._account.id(), self._part_fee().asset().id())]
        return [self._asset_total(self._account.id(), self._out_asset.id()),
                self._asset_total(self._account.id(), self._in_asset.id())]

    # A disposal for tax whatever JAL's own treatment of it; each jurisdiction decides what it makes of it
    def taxable(self) -> int:
        return TaxStatus.Taxable

    # The asset this operation acquires
    def in_asset(self) -> JalAsset:
        return self._in_asset

    # Market value of the conversion in the account currency, as a swap's (see exchange_value())
    def value(self) -> Decimal:
        value = exchange_value(self._out_asset, self._out_qty, self._timestamp, self._in_asset, self._in_qty,
                               self._timestamp, self._account.currency())
        if value is None:
            raise LedgerError(LedgerTransaction.tr("There are no quotes to value the wrapping. Date: ")
                              + f"{ts2dt(self._timestamp)}, Operation: {self.dump()}")
        return value

    # The lot half of a conversion; returns the quantity converted and its basis
    def process_lots(self, engine, parked=None):
        if self.is_fee_row():
            return super().process_lots(engine)
        # A carry closes the lots at basis and re-opens them on the acquired asset, re-scaled by in_qty/out_qty so
        # their value stays, the date kept or restarted; a disposal sells them at the value and buys the acquired asset
        treatment = engine.policy.treatment(self)
        if treatment.basis == jal.db.basis_policy.Basis.DISPOSAL:
            value = self.value() if treatment.value is None else treatment.value
            processed_qty, processed_value = engine.dispose(self._account, self._out_asset, self, self._out_qty,
                                                            value / self._out_qty)
        else:
            processed_qty, processed_value = engine.carry_out(self._account, self._out_asset, self, self._out_qty)
        if processed_qty < self._out_qty:
            raise LedgerError(LedgerTransaction.tr("Processed asset amount is less than wrapped amount. Date: ")
                              + f"{ts2dt(self._timestamp)}, Processed amount: {processed_qty}, "
                              + f"Required: {self._out_qty}, Operation: {self.dump()}")
        if treatment.basis == jal.db.basis_policy.Basis.DISPOSAL:
            engine.acquire(self._account, self._in_asset, self, value / self._in_qty, self._in_qty)
            return processed_qty, processed_value
        closed_trades = engine.carried(self, self._account, self._out_asset)
        acquired = self._timestamp if treatment.clock == jal.db.basis_policy.Clock.RESTART else None
        engine.carry_in(closed_trades, self._account, self._in_asset, self, qty=self._in_qty,
                        price_factor=self._out_qty / self._in_qty, acquired=acquired)
        return processed_qty, processed_value

    def processLedger(self, ledger):
        if self._out_asset.id() == 0 or self._in_asset.id() == 0:
            raise LedgerError(LedgerTransaction.tr("Wrapping assets aren't set. Operation: ") + self.dump())
        if self._out_asset.id() == self._in_asset.id():
            raise LedgerError(LedgerTransaction.tr("Can't wrap an asset into itself. Operation: ") + self.dump())
        if self._out_qty <= Decimal('0') or self._in_qty <= Decimal('0'):
            raise LedgerError(LedgerTransaction.tr("Wrapping quantities must be positive. Operation: ") + self.dump())
        if self._opart == Conversion.Fee:
            self.processFee(ledger)
            return
        available = ledger.getAmount(BookAccount.Assets, self._account.id(), self._out_asset.id())
        if available < self._out_qty:
            # Raised with the shortage in fields and not only in the message: the out leg of a conversion is where a
            # rebasing receipt token reveals the quantity it gained without announcing it (see
            # AssetIncome.RebaseAdjustment), and RebaseResidue.absorb() needs the numbers to decide whether this is
            # that crumb or a real gap in the data. It stops the ledger here exactly as any other LedgerError does.
            raise LedgerAssetShortage(LedgerTransaction.tr("Asset amount is not enough for wrapping processing. Date: ")
                                      + f"{ts2dt(self._timestamp)}, Asset amount: {available}, "
                                      + f"Required: {self._out_qty}, Operation: {self.dump()}",
                                      self, self._account.id(), self._out_symbol.id(), available, self._out_qty)
        processed_qty, processed_value = self.process_lots(ledger.lots)
        crumb = ledger.appendTransaction(self, BookAccount.Assets, -processed_qty,
                                         asset_id=self._out_asset.id(), value=-processed_value)
        ledger.appendTransaction(self, BookAccount.Assets, self._in_qty,
                                 asset_id=self._in_asset.id(), value=processed_value - crumb)
