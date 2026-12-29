from decimal import Decimal
from jal.constants import BookAccount, PredefinedCategory, SwapTreatment
from jal.db.helpers import remove_exponent
import jal.db.account
import jal.db.basis_policy
from jal.db.asset import JalAsset
from jal.db.symbol import JalSymbol
from jal.db.display_format import ts2dt
from jal.db.operations.base import LedgerError, LedgerAssetShortage, TaxStatus, LedgerTransaction, exchange_value
from jal.db.operations.fees import FeeCarrier


# ----------------------------------------------------------------------------------------------------------------------
# On-chain exchange of one asset for another (a DeFi swap), booked by its treatment (SwapTreatment, see treatment()):
#   * a SALE is a genuine disposal: the out asset is FIFO-closed at its market value, the profit/loss is realized, and
#     the in asset is opened as a brand new lot at that same market value;
#   * a CONVERSION carries the investment over, as a wrapping (Conversion) does: the out lots close at their own basis,
#     with no result, and re-open on the in asset keeping their opening operation, cost and acquisition date.
# The swap-closed deals are kept out of tax reports until crypto tax treatment is designed
# (see JalAccount.closed_trades_list(close_otypes=...)).
#
# A CROSS-CHAIN swap (an asset-changing exchange through a bridge/aggregator: A on chain X becomes B on chain Y) is the
# same disposal spread over two accounts and two moments in time, so it processes as two parts:
#   * Swap.Outgoing - disposes the out asset on the source account at its market value, realizes the profit/loss and
#     parks the proceeds in the Transfers book (they are in transit while the exchange is in flight); gas rides here.
#   * Swap.Incoming - drains those proceeds on the destination account (converted with the FX rate of the arrival date
#     if the two accounts differ in currency, as for a bridge) and opens the acquired asset as a new lot at that value.
# So nothing is gained or lost between sending and receiving: the whole result of the exchange is realized at the
# moment of disposal, exactly as in the same-chain case. A conversion parks the basis instead, and the receiving leg
# re-opens the lots the sending one closed. A same-chain swap keeps a single part (Swap.Whole) and is
# processed by the simpler code path below - no value travels through the Transfers book.
class Swap(FeeCarrier, LedgerTransaction):
    Whole = 0       # A same-chain swap: disposal and acquisition happen at once, on one account
    Outgoing = -1   # Cross-chain: the disposal leg (source account, source chain)
    Incoming = 1    # Cross-chain: the acquisition leg (destination account, destination chain)
    Fee = 2         # The gas paid for the swap - a row of its own, as it is for a transfer and for a bridge
    Profit = 3      # The result of a sale: a posting part only, never in the sequence

    # One part when both sides are on one account, two when the asset arrives on another one: the same swap is
    # either a single instant or a crossing, and which of the two it is, is what the account columns say.
    @classmethod
    def sequence_parts(cls) -> str:
        _CROSS_CHAIN = "NOT in_account_id IS NULL AND in_account_id<>account_id"
        return (f"SELECT oid AS oid, {cls.Whole} AS opart, timestamp AS timestamp, account_id AS account_id "
                "FROM swaps WHERE in_account_id IS NULL OR in_account_id=account_id "
                f"UNION ALL SELECT oid, {cls.Outgoing}, timestamp, account_id FROM swaps WHERE {_CROSS_CHAIN} "
                f"UNION ALL SELECT oid, {cls.Incoming}, COALESCE(in_timestamp, timestamp), in_account_id "
                f"FROM swaps WHERE {_CROSS_CHAIN} "
                "UNION ALL " + cls.fee_parts("timestamp"))
    _db_table = "swaps"
    _otype = LedgerTransaction.Swap
    LedgerRank = 7
    _db_fields = {
        "timestamp": {"type": int, "mandatory": True, "validation": True},
        "tx_hash": {"type": str, "mandatory": False, "validation": True, "default": ''},
        "account_id": {"type": int, "mandatory": True, "validation": True},
        "out_symbol_id": {"type": int, "mandatory": True, "validation": True},
        "out_qty": {"type": Decimal, "mandatory": True, "validation": True},
        "in_timestamp": {"type": int, "mandatory": False, "validation": True, "default": None},
        "in_account_id": {"type": int, "mandatory": False, "validation": True, "default": None},
        "in_symbol_id": {"type": int, "mandatory": True, "validation": True},
        "in_qty": {"type": Decimal, "mandatory": True, "validation": True},
        "in_tx_hash": {"type": str, "mandatory": False, "validation": True, "default": ''},
        "note": {"type": str, "mandatory": False, "validation": False},
        # a choice, not identity
        "treatment": {"type": int, "mandatory": False, "validation": False, "default": SwapTreatment.Auto},
        **FeeCarrier.FEE_CHILD
    }
    PART_PROFIT = Profit    # Apart from the legs: reports rebuild an operation from its posting part
    PART_FEE = Fee          # The fee posts into the part it is drawn as - see FeeCarrier.Fee
    FeeFields = {'fee_qty': 'amount', 'fee_symbol_id': 'symbol_id'}
    FeeAccountFields = ('account_id',)
    AssetFeeOnly = True     # A swap is charged in gas, so a fee that names no asset is a data error

    def __init__(self, operation_data=None, opart=None):
        super().__init__(operation_data)
        self._data = self._read("SELECT s.timestamp, s.tx_hash, s.account_id, s.out_symbol_id, s.out_qty, "
                                "s.in_timestamp, s.in_account_id, s.in_symbol_id, s.in_qty, s.in_tx_hash, "
                                "s.note, s.treatment FROM swaps AS s "
                                "WHERE s.oid=:oid", [(":oid", self._oid)], named=True)
        if self._data is None:
            raise IndexError(LedgerTransaction.NoOpException)
        present = lambda v: v is not None and v != ''   # _read() returns '' (not None) for a SQL NULL
        self._account = jal.db.account.JalAccount(self._data['account_id'])
        self._out_symbol = JalSymbol(self._data['out_symbol_id'])
        self._out_asset = self._out_symbol.asset()
        self._out_qty = Decimal(self._data['out_qty'])
        self._in_symbol = JalSymbol(self._data['in_symbol_id'])
        self._in_asset = self._in_symbol.asset()
        self._in_qty = Decimal(self._data['in_qty'])
        # The acquiring leg defaults to the disposing one - that is what makes an ordinary same-chain swap
        self._in_account = jal.db.account.JalAccount(self._data['in_account_id']) \
            if present(self._data['in_account_id']) else self._account
        self._in_timestamp = int(self._data['in_timestamp']) if present(self._data['in_timestamp']) \
            else int(self._data['timestamp'])
        self._cross_chain = self._in_account.id() != self._account.id()
        try:
            self._stored_treatment = int(self._data['treatment'])
        except (ValueError, TypeError):
            self._stored_treatment = SwapTreatment.Auto
        if opart == Swap.Fee or opart == Swap.Profit:   # Both are booked where the swap starts, on the source chain
            self._opart = opart
        elif not self._cross_chain:
            self._opart = Swap.Whole
        else:   # A leg must be named for a cross-chain swap; default to the one that starts it
            self._opart = Swap.Outgoing if opart is None or opart == Swap.Whole else opart
        assert self._opart in [Swap.Whole, Swap.Outgoing, Swap.Incoming, Swap.Fee, Swap.Profit], "Unknown swap part"
        self._fees = self._read_fees()
        symbols = {Swap.Whole: self._out_symbol, Swap.Outgoing: self._out_symbol, Swap.Profit: self._out_symbol,
                   Swap.Incoming: self._in_symbol, Swap.Fee: self._part_fee().symbol()}
        self._symbol = symbols[self._opart]
        # Operation's main asset is the one its part deals in (FIFO closing of the disposal works with the out asset,
        # and the fee part disposes of the gas coin instead - see Transfer.__init__ where a fee part does the same)
        self._asset = self._symbol.asset()
        if self.treatment() == SwapTreatment.Conversion:
            names = {Swap.Whole: LedgerTransaction.tr("Swap (conversion)"),
                     Swap.Outgoing: LedgerTransaction.tr("Outgoing swap (conversion)"),
                     Swap.Incoming: LedgerTransaction.tr("Incoming swap (conversion)")}
        else:
            names = {Swap.Whole: LedgerTransaction.tr("Swap"), Swap.Outgoing: LedgerTransaction.tr("Outgoing swap"),
                     Swap.Incoming: LedgerTransaction.tr("Incoming swap")}
        names[Swap.Fee] = LedgerTransaction.tr("Swap fee")
        names[Swap.Profit] = names[Swap.Outgoing] if self._cross_chain else names[Swap.Whole]
        self._oname = names[self._opart]
        # Each leg of a cross-chain swap is a transaction of its own chain, so the part decides time, account and hash
        self._timestamp = self._in_timestamp if self._opart == Swap.Incoming else int(self._data['timestamp'])
        self._number = self._data['in_tx_hash'] if self._opart == Swap.Incoming else self._data['tx_hash']
        self._account_name = self.account_name()
        self._account_currency = JalAsset(self._leg_account().currency()).symbol()
        self._reconciled = self._leg_account().reconciled_at() >= self._timestamp
        self._note = self._data['note']
        self._peer_id = self._leg_account().organization()
        self._view_rows = 1 if self._opart in [Swap.Fee, Swap.Profit] else 2   # Gas and result draw one row each
        self._value = None   # Cached disposal value of the swap in the source account currency

    # Stored fields of the swaps after 'from_oid' that name the transaction they were made in, in order of oid
    @classmethod
    def with_transaction(cls, from_oid: int = 0) -> list:
        return cls._read_to_list("SELECT oid, tx_hash, account_id, in_account_id, in_symbol_id, in_qty, out_symbol_id, "
                                 "out_qty FROM swaps WHERE oid>:oid AND tx_hash<>'' ORDER BY oid",
                                 [(":oid", from_oid)], named=True)

    def is_cross_chain(self) -> bool:
        return self._cross_chain

    # The account the current part is booked on (the destination account only for the acquiring leg)
    def _leg_account(self):
        return self._in_account if self._opart == Swap.Incoming else self._account

    def stored_treatment(self) -> int:
        return self._stored_treatment

    # Sale or conversion; Auto makes a sale of a swap with a pegged asset on either side
    @staticmethod
    def resolve_treatment(stored: int, out_asset, in_asset) -> int:
        if stored in [SwapTreatment.Sale, SwapTreatment.Conversion]:
            return stored
        if out_asset.pegged_to() or in_asset.pegged_to():
            return SwapTreatment.Sale
        return SwapTreatment.Conversion

    def treatment(self) -> int:
        return Swap.resolve_treatment(self._stored_treatment, self._out_asset, self._in_asset)

    def is_sale_swap(self) -> bool:
        return self.treatment() == SwapTreatment.Sale

    # The result the sale booked, read back from the ledger (in the source account currency)
    def _profit(self) -> Decimal:
        profit = self._read("SELECT amount FROM ledger WHERE otype=:otype AND oid=:oid AND opart=:opart "
                            "AND book_account=:book", [(":otype", self._otype), (":oid", self._oid),
                                                       (":opart", Swap.Profit), (":book", BookAccount.Incomes)])
        try:
            return -Decimal(profit)
        except (ValueError, TypeError, ArithmeticError):
            return Decimal('NaN')

    # A same-chain swap happens immediately; a cross-chain one is finished when the acquired asset arrives
    def settlement(self) -> int:
        return self._in_timestamp

    def qty(self) -> Decimal:
        if self._opart == Swap.Fee:
            return self._part_fee().amount()
        return self._in_qty if self._opart == Swap.Incoming else self._out_qty

    def account_name(self):
        if not self._cross_chain:
            return self._account.name()
        if self._opart == Swap.Incoming:
            return f"{self._in_account.name()} <- {self._account.name()}"
        return f"{self._account.name()} -> {self._in_account.name()}"

    def account_id(self):
        return self._leg_account().id()

    # Market value of the swap in the SOURCE account currency: value of the disposed asset with a fallback to the
    # value of the acquired asset if the disposed one has no quotes at all (quoted when it arrives, which is the
    # same moment for a same-chain swap).
    def value(self) -> Decimal:
        if self._value is None:
            self._value = exchange_value(self._out_asset, self._out_qty, int(self._data['timestamp']), self._in_asset,
                                         self._in_qty, self._in_timestamp, self._account.currency())
            if self._value is None:
                raise LedgerError(LedgerTransaction.tr("There are no quotes to value the swap. Date: ")
                                  + f"{ts2dt(self._timestamp)}, Operation: {self.dump()}")
        return self._value

    # Unit price of the disposed asset - it is the closing price of the FIFO deals created by the swap. None for a
    # conversion, which closes the lots at their own basis (see Conversion.price())
    def price(self):
        if self.treatment() == SwapTreatment.Conversion:
            return None
        return self.value() / self._out_qty

    def note(self) -> str:
        return self._note

    def description(self, part_only=False) -> str:
        if self._opart == Swap.Fee:
            note = f" ({self._note})" if self._note else ''
            return LedgerTransaction.tr("Swap fee") + note
        text = f"{remove_exponent(self._out_qty)} {self._out_symbol.symbol()} -> " \
               f"{remove_exponent(self._in_qty)} {self._in_symbol.symbol()}"
        return text + "\n" + self._note

    def value_change(self, part_only=False) -> list:
        if self._opart == Swap.Fee:
            return [-self._part_fee().amount()]
        if self._opart == Swap.Profit:
            return [self._profit()]
        if self._opart == Swap.Incoming:
            return [self._in_qty]
        return [-self._out_qty] if self._cross_chain else [-self._out_qty, self._in_qty]

    def value_currency(self) -> str:
        if self._opart == Swap.Fee:
            return f"{self._part_fee().symbol().symbol()}"
        if self._opart == Swap.Profit:
            return f"{self._account_currency}"
        if self._opart == Swap.Incoming:
            return f"{self._in_symbol.symbol()}"
        return f"{self._out_symbol.symbol()}" if self._cross_chain \
            else f"{self._out_symbol.symbol()}\n{self._in_symbol.symbol()}"

    def value_currency_icons(self) -> list:
        if self._opart == Swap.Fee:
            return [self._part_fee().symbol_id()]
        if self._opart == Swap.Profit:
            return [JalAsset(self._account.currency()).listing_id()]
        if self._opart == Swap.Incoming:
            return [self._in_symbol.id()]
        return [self._out_symbol.id()] if self._cross_chain else [self._out_symbol.id(), self._in_symbol.id()]

    def value_total(self) -> list:
        if self._opart == Swap.Fee:
            return [self._asset_total(self._account.id(), self._part_fee().asset().id())]
        if self._opart == Swap.Profit:
            return [self._money_total(self._account.id())]
        if self._opart == Swap.Incoming:
            return [self._asset_total(self._in_account.id(), self._in_asset.id())]
        balance = [self._asset_total(self._account.id(), self._out_asset.id())]
        if not self._cross_chain:
            balance.append(self._asset_total(self._account.id(), self._in_asset.id()))
        return balance

    # A disposal for tax whatever JAL's own treatment of it; each jurisdiction decides what it makes of it
    def taxable(self) -> int:
        return TaxStatus.Taxable

    # The asset this operation acquires
    def in_asset(self) -> JalAsset:
        return self._in_asset

    def processLedger(self, ledger):
        # Only the disposing leg books a profit/loss and fees, so only it needs a peer to book them against
        if self._opart != Swap.Incoming and not self._peer_id:
            raise LedgerError(LedgerTransaction.tr("Can't process swap as organization isn't set for account: ") + self.account_name())
        if self._out_asset.id() == 0 or self._in_asset.id() == 0:
            raise LedgerError(LedgerTransaction.tr("Swap assets aren't set. Operation: ") + self.dump())
        if self._out_asset.id() == self._in_asset.id():
            raise LedgerError(LedgerTransaction.tr("Can't process swap of an asset into itself. Operation: ") + self.dump())
        if self._out_qty <= Decimal('0') or self._in_qty <= Decimal('0'):
            raise LedgerError(LedgerTransaction.tr("Swap quantities must be positive. Operation: ") + self.dump())
        if self._in_timestamp < int(self._data['timestamp']):
            raise LedgerError(LedgerTransaction.tr("Swap can't receive an asset before it was exchanged. Operation: ") + self.dump())
        assert self._opart != Swap.Profit, "Swap result isn't a part of the sequence"
        if self._opart == Swap.Fee:
            self.processFee(ledger)
            return
        if self._opart == Swap.Incoming:
            self.processIncoming(ledger)
            return
        self.processOutgoing(ledger)

    # Sale: disposes the out asset at its market value and realizes the profit/loss of the disposal. Conversion: closes
    # the out lots at their basis with no result. A same-chain swap opens the acquired asset right here; a cross-chain
    # one parks the proceeds as money, or the out asset at its basis, in the Transfers book for its receiving leg.
    def processOutgoing(self, ledger):
        available = ledger.getAmount(BookAccount.Assets, self._account.id(), self._out_asset.id())
        if available < self._out_qty:   # in fields too: a sold rebasing token may realize its accrual here
            raise LedgerAssetShortage(LedgerTransaction.tr("Asset amount is not enough for swap processing. Date: ")
                                      + f"{ts2dt(self._timestamp)}, Asset amount: {available}, "
                                      + f"Required: {self._out_qty}, Operation: {self.dump()}",
                                      self, self._account.id(), self._out_symbol.id(), available, self._out_qty)
        conversion = ledger.lots.policy.treatment(self).basis == jal.db.basis_policy.Basis.CARRY
        processed_qty, basis, value = self.process_lots(ledger.lots)
        if self._cross_chain and conversion:   # sale proceeds stay unrounded: the arriving lot is opened from them
            basis = self._transit_value(basis, self._account, self._in_account)
        elif not conversion:   # a sale is rounded once, so the profit is exactly what the other postings leave
            basis, value = round(basis, self._account.precision()), round(value, self._account.precision())
        # Withdraw the disposed asset at its cost basis and realize the profit/loss of the disposal
        rounding_error = ledger.appendTransaction(self, BookAccount.Assets, -self._out_qty,
                                                  asset_id=self._out_asset.id(), value=-basis)
        if conversion:   # As Conversion does, the lots carry 'basis' and the rounding crumb moves on with the asset
            if self._cross_chain:   # the asset itself travels, as a Bridge carries it; its quantity is never zero
                ledger.appendTransaction(self, BookAccount.Transfers, self._out_qty, asset_id=self._out_asset.id(),
                                         value=basis - rounding_error)
            else:
                ledger.appendTransaction(self, BookAccount.Assets, self._in_qty, asset_id=self._in_asset.id(),
                                         value=basis - rounding_error)
            return
        ledger.appendTransaction(self, BookAccount.Incomes, -(value - basis + rounding_error), part=self.PART_PROFIT,
                                 category=PredefinedCategory.Profit, peer=self._peer_id)
        if self._cross_chain:
            # The proceeds travel to the destination chain as money in transit, drained by the receiving leg
            ledger.appendTransaction(self, BookAccount.Transfers, value)
        else:
            # Deposit the acquired asset as a new open position at the swap-implied cost
            ledger.appendTransaction(self, BookAccount.Assets, self._in_qty, asset_id=self._in_asset.id(), value=value)

    # Opens the acquired asset on the destination account, valued at what the disposing leg parked in transit
    # (converted into the destination account currency if the two accounts are kept in different currencies).
    def processIncoming(self, ledger):
        conversion = ledger.lots.policy.treatment(self).basis == jal.db.basis_policy.Basis.CARRY
        column = "value" if conversion else "amount"    # the basis of the asset in transit, or the money proceeds
        value = self._read(f"SELECT {column} FROM ledger WHERE book_account=:book_transfers AND otype=:otype AND oid=:id",
                           [(":book_transfers", BookAccount.Transfers), (":otype", self._otype), (":id", self._oid)],
                           check_unique=True)
        if value is None or value == '':
            raise LedgerError(LedgerTransaction.tr("Asset disposal not found for swap.") + f" Operation:  {self.dump()}")
        in_value = self.process_lots(ledger.lots, parked=Decimal(value))
        if conversion:
            ledger.appendTransaction(self, BookAccount.Transfers, -self._out_qty, asset_id=self._out_asset.id(),
                                     value=-in_value)
        else:
            ledger.appendTransaction(self, BookAccount.Transfers, -in_value)
        ledger.appendTransaction(self, BookAccount.Assets, self._in_qty, asset_id=self._in_asset.id(), value=in_value)

    # The disposing leg closes the out lots and, same-chain, opens the in asset: (qty, basis, sale value or None).
    # The arriving leg opens the in asset from 'parked' and returns its value there.
    def process_lots(self, engine, parked=None):
        if self.is_fee_row():
            return super().process_lots(engine)
        treatment = engine.policy.treatment(self)
        conversion = treatment.basis == jal.db.basis_policy.Basis.CARRY
        if self._opart == Swap.Incoming:
            if self._account.currency() == self._in_account.currency():
                rate = Decimal('1')
            else:   # Proceeds are converted into the destination account currency with the FX rate at the arrival time
                rate = JalAsset(self._account.currency()).quote(self._in_timestamp, self._in_account.currency())[1]
                if rate == Decimal('0'):
                    raise LedgerError(LedgerTransaction.tr("There is no FX rate to convert swap proceeds. Date: ")
                                      + f"{ts2dt(self._in_timestamp)}, Operation: {self.dump()}")
            parked = engine.parked(self) if parked is None else parked
            in_value = rate * parked
            if conversion:
                self._reopen_lots(engine, self._in_account, rate, treatment.clock)
            else:
                engine.acquire(self._in_account, self._in_asset, self, in_value / self._in_qty, self._in_qty)
            return in_value
        value = None if conversion else (self.value() if treatment.value is None else treatment.value)
        if conversion:
            processed_qty, basis = engine.carry_out(self._account, self._out_asset, self, self._out_qty)
        else:
            processed_qty, basis = engine.dispose(self._account, self._out_asset, self, self._out_qty,
                                                  value / self._out_qty)
        if processed_qty < self._out_qty:
            raise LedgerError(LedgerTransaction.tr("Processed asset amount is less than swap amount. Date: ")
                              + f"{ts2dt(self._timestamp)}, Processed amount: {processed_qty}, "
                              + f"Required: {self._out_qty}, Operation: {self.dump()}")
        if self._cross_chain:   # the asset at its basis, or the proceeds, travel to the receiving leg
            engine.park(self, basis if conversion else value)
        elif conversion:
            self._reopen_lots(engine, self._account, Decimal('1'), treatment.clock)
        else:
            engine.acquire(self._account, self._in_asset, self, value / self._in_qty, self._in_qty)
        return processed_qty, basis, value

    # Re-opens the out lots this swap closed on 'account' as the in asset - each keeping its opening operation and cost,
    # re-scaled to the acquired quantity and converted by 'rate'; 'clock' keeps or restarts the acquisition date
    def _reopen_lots(self, engine, account, rate: Decimal, clock) -> None:
        deals = engine.carried(self, self._account, self._out_asset)
        acquired = self.timestamp() if clock == jal.db.basis_policy.Clock.RESTART else None
        engine.carry_in(deals, account, self._in_asset, self, qty=self._in_qty,
                        price_factor=self._out_qty / self._in_qty, fx_factor=rate, acquired=acquired)
