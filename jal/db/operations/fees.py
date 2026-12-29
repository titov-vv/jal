from decimal import Decimal
from jal.constants import BookAccount
import jal.db.account
from jal.db.asset import JalAsset
from jal.db.symbol import JalSymbol
from jal.db.display_format import ts2dt
from jal.widgets.icons import JalIcon
from jal.db.operations.base import LedgerError, LedgerTransaction


# ----------------------------------------------------------------------------------------------------------------------
# What sort of charge a fee is - stored in 'fees.kind'.
class FeeKind:
    Commission = 0   # A charge in money, taken by the institution the operation runs through
    Gas = 1          # An on-chain charge, paid in an asset and consumed by the transaction
    Rent = 2         # Paid in an asset and LOCKED rather than consumed - it may come back


# ----------------------------------------------------------------------------------------------------------------------
# One fee borne by one operation: what was paid, in what, by whom and what sort of charge it was. amount() is a
# QUANTITY when symbol() names an asset and a SUM OF MONEY when it doesn't - the same split the fee columns of the
# operation tables live with today.
class OperationFee:
    def __init__(self, amount: Decimal, account, symbol=None, kind: int = FeeKind.Commission):
        self._amount = amount
        self._account = account
        self._symbol = symbol if symbol is not None and symbol.id() else None
        self._kind = kind

    def amount(self) -> Decimal:
        return self._amount

    def account(self):
        return self._account

    def account_id(self) -> int:
        return self._account.id()

    def symbol(self) -> JalSymbol:
        return self._symbol if self._symbol is not None else JalSymbol()

    def symbol_id(self) -> int:
        return self._symbol.id() if self._symbol is not None else 0

    def asset(self) -> JalAsset:
        return self._symbol.asset() if self._symbol is not None else JalAsset()

    def kind(self) -> int:
        return self._kind

    # True when the fee was paid in an asset (on-chain gas, a commission taken in a coin) and not in money
    def is_asset_fee(self) -> bool:
        return self._symbol is not None


# ----------------------------------------------------------------------------------------------------------------------
# The one fee API of the application. An operation that may bear a fee mixes this in and states its fees in fees();
# every accessor, the ledger routine and the row predicate are written once, here. Storage stays in each operation's
# own table for now, so fees() is the single place a fee is read from it.
#
# THE SCALAR RULE. A deal absorbs ONE fee total, in the deal's own currency, summed BEFORE the deal is split - one
# closing operation may close many deals, and JalClosedTrade.profit() subtracts the fee as a single Decimal, so many
# fees in one denomination are harmless and a fee in another denomination has no scalar to join. A fee that is not in
# the deal's own currency is therefore not a component of the deal at all: it is an expense taken at its own cost
# basis, exactly as gas is. That is what fee() returns and what processAssetFee() books. It is a rule about the DEAL
# MATHS and not about where a fee is stored.
class FeeCarrier:
    Fee = None             # The part the FIRST fee of this operation is drawn as (None - the class draws no fee row)
    # Where a second and further fee lands. The first one keeps the class's own 'Fee', so that every ledger built
    # before this block stays identical - a transfer charged on both legs is the case that needs more, and none is
    # stored yet. Well above any leg part, so an extra fee never sorts between the legs it belongs to.
    ExtraFee = 1000
    PART_FEE = 0           # The part a fee of this operation is POSTED into ('ledger.opart' - the default of
                           # Ledger.appendTransaction() is the same 0)
    AssetFeeOnly = False   # True when the operation can only be charged in an asset (gas)
    _fees = []             # Until the constructor has read them - a part may be built before it asks for the list

    # The fee as a child of its operation, spliced into each carrier's _db_fields so that one shape is declared once.
    # The validation set is what says WHICH fee it is, and 'idx' is not part of it: it says where a fee sits  and
    # the writer assigns it. 'amount' is matched as text, so every writer spells it canonically.
    FEE_CHILD = {
        "fees": {
            "mandatory": False, "validation": False, "children": True, "append_on_duplicate": True,
            "child_table": "fees", "child_pid": "operation_id", "child_index": "idx",
            "child_fields": {
                "operation_id": {"type": int, "mandatory": True, "validation": True},
                "idx": {"type": int, "mandatory": False, "validation": False},
                "account_id": {"type": int, "mandatory": True, "validation": True},
                "symbol_id": {"type": int, "mandatory": False, "validation": True, "default": None},
                "amount": {"type": Decimal, "mandatory": True, "validation": True},
                "kind": {"type": int, "mandatory": False, "validation": True, "default": FeeKind.Commission}
            }
        }
    }

    # Where the account that bore a fee comes from when the operation doesn't name one for it - the same fallback
    # the migration of delta 73 froze into the rows it created.
    FeeAccountFields = ()

    # The flat fields a fee still ARRIVES in, as {field: the column of 'fees' it fills}. One statement format,
    # twenty importers and every fetcher describe a fee as fields of the operation, so it keeps arriving that way
    # long after the columns that held it are gone.
    FeeFields = {}

    # Where the flat fee becomes the child row it is stored as, so that nothing upstream has to learn that a fee is
    # a table of its own.
    def __init__(self, operation_data=None, duplicate_before=None):
        if type(operation_data) == dict:
            self._normalise_fee(operation_data)
        super().__init__(operation_data, duplicate_before=duplicate_before)

    @classmethod
    def _normalise_fee(cls, data: dict) -> None:
        fee = {}
        for field, column in cls.FeeFields.items():
            if field in data:
                fee[column] = data.pop(field)
        if not fee.get('amount') or Decimal(fee['amount']) == Decimal('0'):
            return
        if not fee.get('account_id'):
            fee['account_id'] = next((data[x] for x in cls.FeeAccountFields if data.get(x)), None)
        if 'kind' not in fee:
            fee['kind'] = FeeKind.Gas if fee.get('symbol_id') else FeeKind.Commission
        data.setdefault('fees', []).append(fee)

    # Every fee this operation bears, in a stable order. A class fills it in its constructor with _read_fees(),
    # because a part may name the fee's asset or account before anything asks for the list.
    def fees(self) -> list:
        return self._fees

    # The fees stored for this operation, in the order 'idx' fixes - the ONE place a fee is read from storage.
    def _read_fees(self) -> list:
        fees = []
        query = self._exec("SELECT account_id, symbol_id, amount, kind FROM fees WHERE operation_id=:oid ORDER BY idx",
                           [(":oid", self._oid)])
        while query.next():
            row = self._read_record(query, named=True)
            symbol = JalSymbol(int(row['symbol_id'])) if row['symbol_id'] else None
            fees.append(OperationFee(Decimal(row['amount']), jal.db.account.JalAccount(int(row['account_id'])),
                                     symbol, int(row['kind'])))
        return fees

    # The deal-maths scalar of the rule above: the fees paid in money, in the currency of the account bearing them.
    def fee(self) -> Decimal:
        return sum([x.amount() for x in self.fees() if not x.is_asset_fee()], Decimal('0'))

    def fee_symbol_id(self) -> int:
        return self._part_fee().symbol_id()

    def fee_account_id(self) -> int:
        return self._part_fee().account_id()

    def is_fee_row(self) -> bool:
        if self.Fee is None or self._opart is None:
            return False
        return self._opart == self.Fee or self._opart > self.ExtraFee

    # The glyph a fee row wears - gas gets its own, every other kind shares the plain fee icon.
    def fee_icon(self):
        return JalIcon.GAS_FEE if self._part_fee().kind() == FeeKind.Gas else JalIcon.FEE

    # The parts the fees of this operation contribute, read from 'fees'. 'moment' is the column of the operation's
    # own table the fee is charged at - a transfer's fee rides its withdrawal, a bridge's gas the leg that starts
    # the crossing - and not 'operations.timestamp', which is the EARLIER of two legs and so not always the same.
    @classmethod
    def fee_parts(cls, moment: str) -> str:
        return (f"SELECT f.operation_id AS oid, CASE WHEN f.idx=0 THEN {cls.Fee} ELSE {cls.ExtraFee}+f.idx END "
                f"AS opart, t.{moment} AS timestamp, f.account_id AS account_id "
                f"FROM fees AS f JOIN {cls._db_table} AS t ON t.oid=f.operation_id")

    # The account that bears a fee of this operation when the operation itself doesn't say (it has none stored yet)
    def _fee_payer(self):
        return self._account

    # The fee the operation's fee part draws and books. There is one today - the sequence gives an operation a single
    # fee part - so it is the first one; a part may be asked about before its columns are filled (a leg being edited,
    # a pending transfer), and an empty fee then hands out the same zero the fee columns used to.
    def _part_fee(self) -> OperationFee:
        fees = self.fees()
        return fees[0] if fees else OperationFee(Decimal('0'), self._fee_payer())

    # Books every fee the operation bears. A fee paid in an asset is disposed at its cost basis; a fee paid in money
    # leaves the account the way any other payment does.
    def processFee(self, ledger) -> None:
        for fee in self.fees():
            if self.AssetFeeOnly and (not fee.asset().id() or fee.amount() <= Decimal('0')):
                raise LedgerError(LedgerTransaction.tr("Fee asset isn't set. Operation: ") + self.dump())
            if not fee.account().organization():
                raise LedgerError(LedgerTransaction.tr("Can't collect fee from the account '{}' ({}) as organization isn't set for it. Date: {}").format(
                    fee.account().name(), fee.account().number(), ts2dt(self.timestamp())))
            if fee.is_asset_fee():
                self.processAssetFee(ledger, fee)
            else:
                self._process_money_fee(ledger, fee)

    # The lot half of a fee part: every fee paid in an asset leaves its lots at basis, as processFee() takes it
    def process_lots(self, engine, parked=None):
        if self.is_fee_row():
            for fee in self.fees():
                if fee.is_asset_fee():
                    self._consume_lots(engine, fee.amount(), fee.asset(), fee.account())

    # A fee paid in an asset - on-chain gas, burned in the native coin of the chain, or a commission taken in a coin.
    # That coin may or may not be the asset the operation itself deals in, so it is disposed from its own position.
    def processAssetFee(self, ledger, fee: OperationFee) -> None:
        self._dispose_at_basis(ledger, fee.amount(), fee.asset(), fee.account(),
                               self.PART_FEE, fee.account().organization())

    # A fee paid in money leaves the account the way any other payment does - against the credit line first, if the
    # account is in debt, then in cash.
    def _process_money_fee(self, ledger, fee: OperationFee) -> None:
        credit_taken = ledger.takeCredit(self, fee.account_id(), fee.amount())
        ledger.appendTransaction(self, BookAccount.Money, -(fee.amount() - credit_taken))
        self._post_fee_cost(ledger, fee.amount(), self.PART_FEE, fee.account().organization())
