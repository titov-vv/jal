from decimal import Decimal
from jal.constants import Setup, BookAccount
from jal.db.helpers import remove_exponent
import jal.db.account
from jal.db.asset import JalAsset
from jal.db.symbol import JalSymbol
from jal.db.display_format import ts2dt
from jal.widgets.icons import JalIcon
from jal.db.operations.base import LedgerError, TaxStatus, LedgerTransaction
from jal.db.operations.fees import FeeCarrier


# ----------------------------------------------------------------------------------------------------------------------
# A cross-chain move of ONE asset between two accounts (its per-chain listing differs, its cost basis is carried).
# A bridge is seen on-chain as two independent transactions - a send on the source chain and a receive on the
# destination chain - which JAL imports in separate runs. Only the send is recognizable as part of a bridge (it is the
# wallet's own transaction into a known bridge/aggregator); the arrival looks like any other receipt and is imported
# as a plain transfer, which the user later adopts into this operation (jal/db/bridge_matcher.py). A Bridge therefore
# always knows its sending leg, and only the receiving one may be missing:
#   * both legs present -> a complete bridge: the send parks the disposed value in the Transfers book, the receive
#     drains it and re-opens the lots on the destination (cost basis carried, FX-adjusted when the accounts differ in
#     currency). An in-kind fee (in_qty < out_qty) is disposed to Costs at basis.
#   * send only (in_* NULL) -> a "pending half-bridge": the value is parked in the Transfers book and stays in transit
#     until the arrival is matched in.
# Gas and in-kind fees are disposed at cost basis (like the Swap gas fee) - realizing market P&L on them is a
# crypto-tax refinement deferred until crypto tax treatment is designed. Same-account bridges are forbidden.
class Bridge(FeeCarrier, LedgerTransaction):
    Fee = 0
    Outgoing = -1
    Incoming = 1
    # The bridge kept part of what it was given (in_qty < out_qty). It is a fee of the arrival and it is POSTED only:
    # nothing stores it - it is what the two quantities say - so sequence_parts() emits no row for it and it is
    # never drawn in the operations table. It still has to be a part the class understands, because the ledger keeps
    # the posting part and an operation is rebuilt from it (reports/operations_base.py).
    InKindFee = 2

    # The arriving leg exists only once the crossing has been matched - a pending half contributes the send alone.
    @classmethod
    def sequence_parts(cls) -> str:
        return (f"SELECT oid AS oid, {cls.Outgoing} AS opart, out_timestamp AS timestamp, "
                "out_account_id AS account_id FROM bridges "
                f"UNION ALL SELECT oid, {cls.Incoming}, in_timestamp, in_account_id FROM bridges "
                "WHERE NOT in_account_id IS NULL "
                "UNION ALL " + cls.fee_parts("out_timestamp"))

    _db_table = "bridges"
    _otype = LedgerTransaction.Bridge
    LedgerRank = 8
    _db_fields = {
        "out_timestamp": {"type": int, "mandatory": True, "validation": True},
        "out_account_id": {"type": int, "mandatory": True, "validation": True},
        "out_symbol_id": {"type": int, "mandatory": True, "validation": True},
        "out_qty": {"type": Decimal, "mandatory": True, "validation": True},
        "out_tx_hash": {"type": str, "mandatory": False, "validation": True, "default": ''},
        "in_timestamp": {"type": int, "mandatory": False, "validation": True, "default": None},
        "in_account_id": {"type": int, "mandatory": False, "validation": True, "default": None},
        "in_symbol_id": {"type": int, "mandatory": False, "validation": True, "default": None},
        "in_qty": {"type": Decimal, "mandatory": False, "validation": True, "default": None},
        "in_tx_hash": {"type": str, "mandatory": False, "validation": True, "default": ''},
        "note": {"type": str, "mandatory": False, "validation": False},
        **FeeCarrier.FEE_CHILD
    }
    PART_FEE = Fee          # The fee posts into the part it is drawn as - see FeeCarrier.PART_FEE
    FeeFields = {'fee_qty': 'amount', 'fee_symbol_id': 'symbol_id'}
    FeeAccountFields = ('out_account_id',)
    AssetFeeOnly = True     # A bridge is charged in gas, so a fee that names no asset is a data error

    def __init__(self, operation_data=None, opart=Outgoing):
        assert opart in [Bridge.Outgoing, Bridge.Incoming, Bridge.Fee, Bridge.InKindFee], "Unknown bridge part"
        # Both legs wear the bridge itself - the asset-transfer arrows made a crossing look like any other
        # transfer. The leg is named by a corner dot, the same marker JalIcon.TRANSFER_ASSET_* use.
        icons = {Bridge.Outgoing: JalIcon.BRIDGE_OUT,
                 Bridge.Incoming: JalIcon.BRIDGE_IN}
        self.names = {Bridge.Outgoing: LedgerTransaction.tr("Outgoing bridge"),
                      Bridge.Incoming: LedgerTransaction.tr("Incoming bridge"),
                      Bridge.Fee: LedgerTransaction.tr("Bridge fee"),
                      Bridge.InKindFee: LedgerTransaction.tr("Bridge in-kind fee")}
        super().__init__(operation_data)
        self._opart = opart
        self._data = self._read("SELECT out_timestamp, out_account_id, out_symbol_id, out_qty, out_tx_hash, "
                                "in_timestamp, in_account_id, in_symbol_id, in_qty, in_tx_hash, note "
                                "FROM bridges WHERE oid=:oid",
                                [(":oid", self._oid)], named=True)
        if self._data is None:
            raise IndexError(LedgerTransaction.NoOpException)
        present = lambda v: v is not None and v != ''   # _read() returns '' (not None) for a SQL NULL - an absent leg
        self._has_in = present(self._data['in_account_id'])   # the sending leg is always there; only the arrival waits
        self._out_timestamp = int(self._data['out_timestamp'])
        self._in_timestamp = int(self._data['in_timestamp']) if present(self._data['in_timestamp']) else None
        self._out_account = jal.db.account.JalAccount(self._data['out_account_id'])
        self._in_account = jal.db.account.JalAccount(self._data['in_account_id']) if self._has_in else None
        self._out_symbol = JalSymbol(self._data['out_symbol_id'])
        self._in_symbol = JalSymbol(self._data['in_symbol_id']) if self._has_in else None
        self._out_qty = Decimal(self._data['out_qty'])
        self._in_qty = Decimal(self._data['in_qty']) if present(self._data['in_qty']) else None
        self._fees = self._read_fees()
        # The bridged asset - both legs carry the same one, so the sending leg (always present) names it
        self._symbol = self._out_symbol
        self._asset = self._symbol.asset()
        self._account = self._out_account
        self._out_tx_hash = self._data['out_tx_hash']
        self._in_tx_hash = self._data['in_tx_hash']
        # Each leg is a transaction of its own chain, so the part decides which hash and timestamp represents it
        self._number = self._in_tx_hash if self._on_arrival() else self._out_tx_hash
        self._note = self._data['note']
        self._timestamp = self._in_timestamp if self._on_arrival() else self._out_timestamp
        self._icon = JalIcon[icons.get(opart, self.fee_icon())]
        self._oname = self.names[opart]
        if self._on_arrival():
            self._reconciled = self._has_in and self._in_account.reconciled_at() >= self._in_timestamp
        else:
            self._reconciled = self._out_account.reconciled_at() >= self._out_timestamp
        # A leg names its own transaction and the asset it moves on a second line, as a trade and a swap do; the fee
        # names neither (see is_fee_row) and is the one-line row of the family.
        self._view_rows = 2 if opart in (Bridge.Outgoing, Bridge.Incoming) else 1

    # True for the parts that happened on the destination chain: the arriving leg and the fee the bridge kept out of
    # what it delivered. Gas, by contrast, is burned where the crossing starts.
    def _on_arrival(self) -> bool:
        return self._opart in (Bridge.Incoming, Bridge.InKindFee)

    # Both fees of a bridge are fee rows - the gas it cost to send, and the part of the delivery it kept
    def is_fee_row(self) -> bool:
        return self._opart in (Bridge.Fee, Bridge.InKindFee) or self._opart > self.ExtraFee

    # Gas is burned on the source chain, so the fee rides the leg that starts the crossing
    def _fee_payer(self):
        return self._out_account

    # A bridge is pending while its arriving leg is unknown (the sent value is still in transit)
    def is_pending(self) -> bool:
        return not self._has_in

    # True if the send 'data' describes is stored already, as a bridge or as the cross-chain swap its half was turned
    # into. Matching the arrival re-stamps the half and fills its other side (BridgeMatcher._adopt), so the send is
    # known by its transaction, account, asset and quantity only; a send without a hash is never matched here.
    @classmethod
    def departure_is_stored(cls, data: dict) -> bool:
        if not data.get('out_tx_hash'):
            return False
        params = [(":hash", data['out_tx_hash']), (":account_id", data['out_account_id']),
                  (":symbol_id", data['out_symbol_id']), (":qty", data['out_qty'])]
        return bool(cls._read("SELECT oid FROM bridges WHERE out_tx_hash=:hash AND out_account_id=:account_id "
                              "AND out_symbol_id=:symbol_id AND out_qty=:qty "
                              "UNION ALL SELECT oid FROM swaps WHERE tx_hash=:hash AND account_id=:account_id "
                              "AND out_symbol_id=:symbol_id AND out_qty=:qty LIMIT 1", params))

    # Every cross-chain send whose arrival is still awaited, as of 'timestamp' - the bridge counterpart of
    # Transfer.pending_legs(), in the same shape, so one worklist can list both.
    #
    # They are the same thing economically: the asset has left an account and reached none, so it belongs to no
    # account and is invisible in every per-account balance. What differs is only how it was recorded - a send the
    # fetcher recognized as going into a known bridge became this, and one it didn't became a pending transfer leg -
    # which is an accident of the protocol registry rather than anything about the movement.
    @classmethod
    def pending_halves(cls, timestamp: int = None) -> list:
        timestamp = Setup.MAX_TIMESTAMP if timestamp is None else timestamp
        halves = []
        query = cls._exec("SELECT oid, out_timestamp, out_account_id, out_symbol_id, out_qty, out_tx_hash, note "
                          "FROM bridges WHERE in_account_id IS NULL AND out_timestamp<=:timestamp "
                          "ORDER BY out_timestamp, oid", [(":timestamp", timestamp)])
        while query.next():
            half = cls._read_record(query, named=True)
            symbol = JalSymbol(half['out_symbol_id'])
            halves.append({
                'oid': int(half['oid']),
                'opart': Bridge.Outgoing,      # a half is a send by definition - nothing has arrived for it
                'timestamp': int(half['out_timestamp']),
                'account': jal.db.account.JalAccount(half['out_account_id']),
                'symbol': symbol,
                'asset': symbol.asset(),
                'qty': Decimal(half['out_qty']),
                'number': half['out_tx_hash'],
                'note': half['note']
            })
        return halves

    # Finish time of the bridge (required for FIFO compatibility); a pending half only knows when it was sent
    def settlement(self) -> int:
        return self._in_timestamp if self._has_in else self._out_timestamp

    def account_name(self):
        out = self._out_account.name()
        inp = self._in_account.name() if self._has_in else LedgerTransaction.tr("(pending)")
        if self._on_arrival():
            return f"{inp} <- {out}"
        else:   # Outgoing part and fee are booked on the source account
            return f"{out} -> {inp}"

    def account_id(self):
        if self._on_arrival():
            return self._in_account.id()
        else:
            return self._out_account.id()

    def qty(self) -> Decimal:
        return self._out_qty

    # Price is undefined for a bridge as it keeps cost basis (this makes FIFO processing create zero profit/loss deals)
    def price(self):
        return None

    def note(self) -> str:
        return self._note

    def description(self, part_only=False) -> str:
        if self.is_fee_row():
            note = f" ({self._note})" if self._note else ''
            return self._oname + note
        out_s = self._out_symbol.symbol()
        in_s = self._in_symbol.symbol() if self._has_in else "?"
        if self.is_pending():
            text = LedgerTransaction.tr("Bridge (awaiting matching):") + f" {out_s} -> {in_s}"
        else:
            text = f"{out_s} -> {in_s}"
            if self._in_qty != self._out_qty:
                text += " [" + LedgerTransaction.tr("In-kind fee:") + f" {remove_exponent(self._out_qty - self._in_qty)} {in_s}]"
        return text + "\n" + self._note

    def value_change(self, part_only=False) -> list:
        if self._opart == Bridge.Outgoing:
            return [-self._out_qty]
        elif self._opart == Bridge.Incoming:
            return [self._in_qty]
        elif self._opart == Bridge.Fee:
            return [-self._part_fee().amount()]
        elif self._opart == Bridge.InKindFee:
            return [-(self._out_qty - self._in_qty)]
        else:
            assert False, "Unknown bridge part"

    def value_currency(self) -> str:
        if self._opart == Bridge.Fee:
            return self._part_fee().symbol().symbol()
        elif self._on_arrival():
            return self._in_symbol.symbol()
        else:
            return self._out_symbol.symbol()

    def value_currency_icons(self) -> list:
        if self._opart == Bridge.Fee:
            return [self._part_fee().symbol_id()]
        elif self._on_arrival():
            return [self._in_symbol.id()]
        else:
            return [self._out_symbol.id()]

    def value_total(self) -> list:
        if self._opart == Bridge.Fee:
            amount = self._asset_total(self._out_account.id(), self._part_fee().asset().id())
        elif self._on_arrival():
            amount = self._asset_total(self._in_account.id(), self._asset.id())
        else:
            amount = self._asset_total(self._out_account.id(), self._asset.id())
        return [amount]

    def taxable(self) -> int:
        return TaxStatus.NotTaxable

    def processLedger(self, ledger):
        if self._has_in:   # Coherence checks that only apply to a complete, matched bridge
            if self._asset.id() == 0 or self._asset.id() != self._in_symbol.asset().id():
                raise LedgerError(LedgerTransaction.tr("Bridge must move the same asset between accounts. Operation: ") + self.dump())
            if self._out_account.id() == self._in_account.id():
                # Moving lots back into the same account would shadow the remainder of a partially bridged position
                raise LedgerError(LedgerTransaction.tr("Bridge between the same account isn't supported. Operation: ") + self.dump())
            if self._in_qty > self._out_qty:
                raise LedgerError(LedgerTransaction.tr("Bridge can't receive more asset than was sent. Operation: ") + self.dump())
            if self._out_timestamp > self._in_timestamp:
                raise LedgerError(LedgerTransaction.tr("Bridge receive can't precede its send. Operation: ") + self.dump())
        if self._opart == Bridge.Outgoing:
            self.processOutgoing(ledger)
        elif self._opart == Bridge.Fee:
            self.processFee(ledger)
        elif self._opart == Bridge.Incoming:
            self.processIncoming(ledger)
        else:
            assert False, "Unknown bridge part"

    # Withdraw the sent asset at its cost basis and park the value in the Transfers book (a pending half stops here -
    # the value simply stays in transit until the arriving leg is matched in and drains it)
    def processOutgoing(self, ledger):
        available = ledger.getAmount(BookAccount.Assets, self._out_account.id(), self._asset.id())
        if available < self._out_qty:
            raise LedgerError(LedgerTransaction.tr("Asset amount is not enough for bridge processing. Date: ")
                              + f"{ts2dt(self._out_timestamp)}, Asset amount: {available}, "
                              + f"Required: {self._out_qty}, Operation: {self.dump()}")
        processed_qty, processed_value = self.process_lots(ledger.lots)
        processed_value = self._transit_value(processed_value, self._out_account, self._in_account)
        crumb = ledger.appendTransaction(self, BookAccount.Assets, -processed_qty, asset_id=self._asset.id(),
                                         value=-processed_value)
        ledger.appendTransaction(self, BookAccount.Transfers, self._out_qty, asset_id=self._asset.id(),
                                 value=processed_value - crumb)

    # The arriving leg only ever runs for a complete bridge (a pending half has no such part in the sequence):
    # re-open the lots the outgoing leg closed, then drain the value it parked in the Transfers book.
    def processIncoming(self, ledger):
        value = self._read("SELECT value FROM ledger WHERE book_account=:book_transfers AND otype=:otype AND oid=:id",
                           [(":book_transfers", BookAccount.Transfers), (":otype", self._otype), (":id", self._oid)],
                           check_unique=True)
        if not value:
            raise LedgerError(LedgerTransaction.tr("Asset withdrawal not found for bridge.") + f" Operation:  {self.dump()}")
        transfer_value = self._arrive_lots(ledger.lots, Decimal(value))
        ledger.appendTransaction(self, BookAccount.Transfers, -self._out_qty, asset_id=self._asset.id(), value=-transfer_value)
        ledger.appendTransaction(self, BookAccount.Assets, self._out_qty, asset_id=self._asset.id(), value=transfer_value)
        if self._in_qty < self._out_qty:
            # An in-kind bridge fee: the bridge kept part of what it was given, so the difference is disposed from
            # the destination at basis. It is not one of fees() - nothing stores it, it is what the two quantities
            # say - and it is borne by the arriving account rather than by the sending one.
            self._dispose_at_basis(ledger, self._out_qty - self._in_qty, self._asset, self._in_account,
                                   self.InKindFee, self._in_account.organization())

    # The lot half of a bridge. The sending leg closes the lots at basis and returns (quantity, basis); the arriving
    # leg re-opens them on the destination, converted into its currency, and takes the in-kind fee out of them.
    def process_lots(self, engine, parked=None):
        if self.is_fee_row():
            return super().process_lots(engine)
        if self._opart == Bridge.Outgoing:
            processed_qty, processed_value = engine.carry_out(self._out_account, self._asset, self, self._out_qty)
            if processed_qty < self._out_qty:
                raise LedgerError(LedgerTransaction.tr("Processed asset amount is less than bridge amount. Date: ")
                                  + f"{ts2dt(self._out_timestamp)}, Processed amount: {processed_qty}, "
                                  + f"Required: {self._out_qty}, Operation: {self.dump()}")
            engine.park(self, processed_value)
            return processed_qty, processed_value
        parked = engine.parked(self) if parked is None else parked
        transfer_value = self._arrive_lots(engine, parked)
        if self._in_qty < self._out_qty:
            self._consume_lots(engine, self._out_qty - self._in_qty, self._asset, self._in_account)
        return transfer_value

    # The deals closed by the sending leg (created strictly before the fee leg's, and summing to out_qty) re-opened on
    # the destination; returns the value they arrive at, 'parked' being what the sending leg left in transit
    def _arrive_lots(self, engine, parked: Decimal) -> Decimal:
        transfer_trades = []
        bridged_qty = Decimal('0')
        for trade in engine.carried(self, self._out_account, self._asset):
            if bridged_qty >= self._out_qty:
                break
            transfer_trades.append(trade)
            bridged_qty += trade.qty()
        if self._out_account.currency() == self._in_account.currency():
            rate = Decimal('1')
        else:   # Cost basis is converted into the destination account currency with the FX rate at the deposit time
            rate = JalAsset(self._out_account.currency()).quote(self._in_timestamp, self._in_account.currency())[1]
            if rate == Decimal('0'):
                raise LedgerError(LedgerTransaction.tr("There is no FX rate to convert bridge cost basis. Date: ")
                                  + f"{ts2dt(self._in_timestamp)}, Operation: {self.dump()}")
        # Move open trades from source to destination (adjust cost basis by FX rate)
        engine.carry_in(transfer_trades, self._in_account, self._asset, self, fx_factor=rate)
        return rate * parked
