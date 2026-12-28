import logging
from decimal import Decimal
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon
from jal.constants import Setup, BookAccount, PredefinedCategory, PredefinedAsset, PredefinedAccountType, \
    CorporateActionType, TransferMark, SwapTreatment
from jal.db.helpers import format_decimal, remove_exponent, is_day_marker
from jal.db.db import JalDB
import jal.db.account
import jal.db.basis_policy
import jal.db.portfolio
from jal.db.asset import JalAsset
from jal.db.symbol import JalSymbol
from jal.widgets.helpers import ts2d, ts2dt
from jal.widgets.icons import JalIcon


# ----------------------------------------------------------------------------------------------------------------------
# Class to define and handle custom ledger errors
class LedgerError(Exception):
    pass


# A LedgerError raised because an account holds less of an asset than the operation disposes of. It carries what the
# message says in fields as well, so a caller that knows how to make the shortage good may act on it instead of only
# reporting it (RebaseResidue.absorb() does exactly that). The ledger stops at the operation either way.
class LedgerAssetShortage(LedgerError):
    def __init__(self, message: str, operation, account_id: int, symbol_id: int, available: Decimal,
                 required: Decimal):
        super().__init__(message)
        self.operation = operation      # the LedgerTransaction that couldn't be processed
        self.account_id = account_id
        self.symbol_id = symbol_id      # the listing the operation names, which is what an operation is written with
        self.available = available
        self.required = required

    def shortage(self) -> Decimal:
        return self.required - self.available


# ----------------------------------------------------------------------------------------------------------------------
# Whether an operation is a tax event: it closes a lot or brings income, or it is a cost that can lower the tax base
class TaxStatus:
    NotTaxable = 0
    Taxable = 1
    BaseImpacting = 2


# ----------------------------------------------------------------------------------------------------------------------
class LedgerTransaction(JalDB):
    NoOpException = 'NoLedgerOperation'
    NA = 0                  # Transaction types
    IncomeSpending = 1
    AssetPayment = 2
    Trade = 3
    Transfer = 4
    CorporateAction = 5
    Conversion = 6
    Swap = 7
    Bridge = 8
    AssetIncome = 9
    ChainAction = 10
    OpeningBalance = 11
    PortfolioTypes = (Trade, Transfer, CorporateAction, Conversion, Swap, Bridge, AssetIncome,   # move or open lots
                      OpeningBalance)
    _db_table = ''   # Table where operation is stored in DB
    _otype = NA      # Operation type - a class attribute, because it identifies the operation before there is one:
                     # create_operation() below allocates the id from 'operations' and has to name the type there
    # Where this kind of operation sorts among others of the same second. NOT '_otype': a corporate action is
    # processed BEFORE a trade and before a transfer of the same second, so that a split resizes the lots before
    # a sale consumes them. Ordering by type instead moves lot consumption wherever those meet.
    LedgerRank = 0
    _db_fields = {}

    def __init__(self, operation_data=None, duplicate_before=None):
        super().__init__()
        if type(operation_data) == dict:
            oid = self.create_operation(self._db_table, self._db_fields, operation_data, duplicate_before,
                                        otype=self._otype)
        else:
            oid = operation_data
        self._oid = oid
        self._oname = ''
        self._subtype = 0
        self._data = None
        self._view_rows = 1    # How many rows it will require operation in QTableView
        self._icon = JalIcon[JalIcon.NONE]
        self._timestamp = 0
        self._timestamp_day_only = False
        self._account = None
        self._account_name = ''
        self._account_currency = ''
        self._symbol = None
        self._asset = None
        self._peer_id = 0
        self._number = ''
        self._reconciled = False

    @classmethod
    def tr(cls, text):
        return QApplication.translate("LedgerTransaction", text)

    # Columns that dump() can't recognize by name - a timestamp not named 'timestamp', an asset id not named 'symbol_id'
    _dump_timestamps = ()
    _dump_assets = ()

    def dump(self):
        data = dict(self._data)   # Rendered into a copy, so that a second dump() doesn't re-convert its own output
        for key, value in data.items():
            # An operation may hold optional fields that are absent or a zero id/timestamp. Skipping it matters
            # because dump() is what builds the text of every LedgerError - it must never raise itself.
            if not value:
                continue
            if key.endswith('timestamp') or key in self._dump_timestamps:
                data[key] = ts2dt(value)
            elif 'account' in key:
                data[key] = jal.db.account.JalAccount(value).name()
            elif key.endswith('symbol_id'):
                data[key] = JalSymbol(value).symbol()
            elif key in self._dump_assets:
                data[key] = JalAsset(value).symbol()
            elif key == 'type':   # Operation subtype, already resolved into _oname
                data[key] = self._oname
        return str(data)

    # An operation that cannot be charged a fee has none to take out of the data it arrives in
    @classmethod
    def _normalise_fee(cls, data: dict) -> None:
        pass

    # Every operation class, for the code that has to treat them as a set rather than dispatch on one of them
    @staticmethod
    def operation_classes() -> list:
        return [IncomeSpending, AssetPayment, AssetIncome, Trade, Transfer, CorporateAction, Conversion, Swap,
                Bridge, ChainAction, OpeningBalance]

    # The parts this kind of operation contributes to the ledger sequence, as SQL over its own table: one row per
    # PART, as (operation id, part, that part's own moment, the account it is on). The column names are what the
    # population selects by, so every branch spells them out. The default is one part for the whole operation - a
    # class with legs or with a fee overrides it and builds its branches from its own part constants, which is what
    # keeps the numbering in one place instead of in a view that has to agree with it.
    @classmethod
    def sequence_parts(cls) -> str:
        return f"SELECT oid AS oid, 0 AS opart, timestamp AS timestamp, account_id AS account_id FROM {cls._db_table}"

    # Tax status of the operation (see TaxStatus), answered by each kind of operation from its own logic
    def taxable(self) -> int:
        raise NotImplementedError

    # Looks the subtype up in the class's 'TaxStatusBySubtype'; an entry may be a callable that decides per operation
    def _subtype_tax_status(self) -> int:
        try:
            status = self.TaxStatusBySubtype[self._subtype]
        except KeyError:
            raise ValueError(f"No tax status is defined for {type(self).__name__} subtype {self._subtype}")
        return status(self) if callable(status) else status

    @staticmethod
    def get_operation(operation_type, oid, opart=0):
        if operation_type == LedgerTransaction.IncomeSpending:
            return IncomeSpending(oid, opart=opart)
        elif operation_type == LedgerTransaction.AssetPayment:
            return AssetPayment(oid, opart=opart)
        elif operation_type == LedgerTransaction.AssetIncome:
            return AssetIncome(oid, opart=opart)
        elif operation_type == LedgerTransaction.Trade:
            return Trade(oid, opart=opart)
        elif operation_type == LedgerTransaction.Transfer:
            return Transfer(oid, opart)
        elif operation_type == LedgerTransaction.CorporateAction:
            return CorporateAction(oid)
        elif operation_type == LedgerTransaction.Conversion:
            return Conversion(oid, opart=opart)
        elif operation_type == LedgerTransaction.Swap:
            return Swap(oid, opart=opart)
        elif operation_type == LedgerTransaction.Bridge:
            return Bridge(oid, opart=opart)
        elif operation_type == LedgerTransaction.ChainAction:
            return ChainAction(oid, opart=opart)
        elif operation_type == LedgerTransaction.OpeningBalance:
            return OpeningBalance(oid, opart=opart)
        else:
            raise ValueError(f"An attempt to select unknown operation type: {operation_type}")

    # 'duplicate_before' bounds the "is this operation stored already" check to operations stored earlier than it -
    # see JalDB.locate_operation(). A trade and a transfer take it, because their importers compute the boundary of
    # the running import; another operation type adopts it by threading the same parameter through its constructor.
    @staticmethod
    def create_new(operation_type, operation_data, duplicate_before=None):
        assert duplicate_before is None or operation_type in (LedgerTransaction.Trade, LedgerTransaction.Transfer), \
            "Bounded duplicate check is implemented for trades and transfers only"
        if operation_type == LedgerTransaction.IncomeSpending:
            return IncomeSpending(operation_data)
        elif operation_type == LedgerTransaction.AssetPayment:
            return AssetPayment(operation_data)
        elif operation_type == LedgerTransaction.Trade:
            return Trade(operation_data, duplicate_before=duplicate_before)
        elif operation_type == LedgerTransaction.Transfer:
            return Transfer(operation_data, Transfer.Outgoing, duplicate_before=duplicate_before)
        elif operation_type == LedgerTransaction.CorporateAction:
            return CorporateAction(operation_data)
        elif operation_type == LedgerTransaction.Conversion:
            return Conversion(operation_data)
        elif operation_type == LedgerTransaction.Swap:
            return Swap(operation_data)
        elif operation_type == LedgerTransaction.Bridge:
            return Bridge(operation_data, Bridge.Outgoing)
        elif operation_type == LedgerTransaction.AssetIncome:
            return AssetIncome(operation_data)
        elif operation_type == LedgerTransaction.ChainAction:
            return ChainAction(operation_data)
        elif operation_type == LedgerTransaction.OpeningBalance:
            return OpeningBalance(operation_data)
        else:
            raise ValueError(f"An attempt to create unknown operation type: {operation_type}")

    # The highest id in the table of this operation type, i.e. the last operation of the kind that was stored
    # (0 when there is none). An importer takes it before it writes anything to bound the duplicate check of
    # create_operation() to what the database held before the import started - see JalDB.locate_operation().
    @classmethod
    def last_oid(cls) -> int:
        oid = cls._read(f"SELECT MAX(oid) FROM {cls._db_table}")
        return int(oid) if oid else 0

    # Deletes operation from database
    def delete(self) -> None:
        _ = self._exec(f"DELETE FROM {self._db_table} WHERE oid={self._oid}")
        self._oid = 0
        self._otype = 0
        self._data = None

    # Returns operation id if operation found by operation data, else 0
    def find_operation(self, operation_type: int, operation_data: dict) -> int:
        operation_class = next((x for x in self.operation_classes() if x._otype == operation_type), None)
        if operation_class is None:
            raise ValueError(f"An attempt to find unknown operation type: {operation_type}")
        operation_class._normalise_fee(operation_data)
        self.validate_operation_data(operation_class._db_table, operation_class._db_fields, operation_data)
        return self.locate_operation(operation_class._db_table, operation_class._db_fields, operation_data)

    # Returns how many rows is required to display operation in QTableView
    def view_rows(self) -> int:
        return self._view_rows

    def _money_total(self, account_id) -> Decimal:
        money = self._read("SELECT amount_acc FROM ledger_totals WHERE otype=:otype AND oid=:oid AND "
                           "account_id = :account_id AND book_account=:book",
                           [(":otype", self._otype), (":oid", self._oid),
                            (":account_id", account_id), (":book", BookAccount.Money)])
        debt = self._read("SELECT amount_acc FROM ledger_totals WHERE otype=:otype AND oid=:oid AND "
                          "account_id = :account_id AND book_account=:book",
                          [(":otype", self._otype), (":oid", self._oid),
                           (":account_id", account_id), (":book", BookAccount.Liabilities)])
        if money is None and debt is None:
            return Decimal('NaN')
        money = Decimal('0') if money is None else Decimal(money)
        debt = Decimal('0') if debt is None else Decimal(debt)
        return money + debt

    def _asset_total(self, account_id, asset_id) -> Decimal:
        amount = self._read("SELECT amount_acc FROM ledger_totals WHERE otype=:otype AND oid=:oid AND "
                            "account_id=:account_id AND asset_id=:asset_id AND book_account=:book",
                            [(":otype", self._otype), (":oid", self._oid), (":account_id", account_id),
                             (":asset_id", asset_id), (":book", BookAccount.Assets)])
        amount = Decimal('NaN') if amount is None else Decimal(amount)
        return amount

    # The single line any fee of any operation reaches the Costs book through. 'part' is the part of the operation
    # that bears it, 'peer' the organization that took it.
    def _post_fee_cost(self, ledger, value, part, peer) -> None:
        ledger.appendTransaction(self, BookAccount.Costs, value, part=part,
                                 category=PredefinedCategory.Fees, peer=peer)

    # Takes 'qty' of 'asset' out of 'account' at the cost basis the account holds it at and expenses it to Costs/Fees.
    # The quantity is consumed from the open positions in FIFO order, so the value leaving the position equals the
    # value arriving in Costs: no profit or loss is realized and no deal is recorded.
    #
    # KNOWN SIMPLIFICATION - several jurisdictions treat *any* disposal of a crypto asset, including spending it on
    # transaction fees, as a realization event that crystallizes capital gain or loss against the asset's cost basis.
    # Among those known at the time of writing: the United States (crypto is property, so every disposition is a
    # taxable event), the United Kingdom, Canada, Australia, Germany (private sale transactions, subject to its
    # one-year holding exemption) and Portugal (gains on holdings held under 365 days). Booking a charge at cost
    # basis as done here therefore understates realized gains wherever that treatment applies. This is a deliberate
    # choice to keep gas out of the cost-basis result until crypto tax treatment is designed as its own task; it must
    # be revisited together with the country tax reports, and nothing here should be taken as tax advice.
    def _dispose_at_basis(self, ledger, qty, asset, account, part, peer) -> None:
        available = ledger.getAmount(BookAccount.Assets, account.id(), asset.id())
        if available < qty:
            raise LedgerError(self.tr("Asset amount is not enough to pay: ") + f"{self._oname}. "
                              + f"Date: {ts2dt(self.timestamp())}, Asset amount: {available}, "
                              + f"Required: {qty}, Operation: {self.dump()}")
        processed_qty, processed_value = self._consume_lots(ledger.lots, qty, asset, account)
        crumb = ledger.appendTransaction(self, BookAccount.Assets, -processed_qty, asset_id=asset.id(),
                                         value=-processed_value)
        self._post_fee_cost(ledger, processed_value - crumb, part, peer)

    # The lot half of _dispose_at_basis(): 'qty' of 'asset' taken out of the lots of 'account' at basis
    def _consume_lots(self, engine, qty, asset, account) -> (Decimal, Decimal):
        processed_qty, processed_value = engine.consume(account, asset, self, qty)
        if processed_qty < qty:
            raise LedgerError(self.tr("Processed asset amount is less than: ") + f"{self._oname}. "
                              + f"Date: {ts2dt(self.timestamp())}, Processed amount: {processed_qty}, "
                              + f"Required: {qty}, Operation: {self.dump()}")
        return processed_qty, processed_value

    def id(self):
        return self._oid

    def type(self):
        return self._otype

    def subtype(self):
        return self._subtype

    def oid(self):
        return self._oid

    def icon(self) -> QIcon:
        return self._icon

    def name(self):
        return self._oname

    def timestamp(self):
        return self._timestamp

    # True when the timestamp above states the DAY this operation belongs to and no time within it.
    def timestamp_is_day(self) -> bool:
        return self._timestamp_day_only

    def account(self):
        return self._account

    def peer(self) -> int:   # Return peer_id of current operation
        return self._peer_id

    def account_name(self):
        if self._account is None:
            return ''
        else:
            return self._account.name()

    def account_id(self):
        return self._account.id()

    # Returns the listing the operation was recorded under (an empty JalSymbol if it has none)
    def symbol(self) -> JalSymbol:
        return self._symbol if self._symbol is not None else JalSymbol()

    # Returns asset object related to the operation
    def asset(self) -> JalAsset:
        return self._asset

    def asset_name(self):
        if self._asset is None:
            return ''
        else:
            return self._asset.name()

    # True when this row is the fee of an operation rather than the operation itself. It reads the SEQUENCE part
    # (the thing that decides which row is drawn), not PART_FEE, which is the posting part written into the ledger.
    def is_fee_row(self) -> bool:
        return False

    # True when what the operation set out to do never happened. Its description is struck through and its amounts
    # are not: the intent failed, the cost did not.
    def is_failed(self) -> bool:
        return False

    # True for a swap booked as a sale
    def is_sale_swap(self) -> bool:
        return False

    # A hash or a statement number identifies the TRANSACTION, and the fee is one of the things that transaction did,
    # not a transaction of its own. The operation it belongs to prints the number on its own row right above.
    def number(self):
        return '' if self.is_fee_row() else self._number

    # The transaction this row belongs to, on a fee row as well - what the operations table groups rows by
    def transaction(self) -> str:
        return self._number.strip() if self._number else ''

    def amount(self):
        return 0

    def description(self, part_only=False) -> str:
        return ''

    def value_change(self, part_only=False) -> list:
        return []

    def value_total(self) -> list:
        return []

    def value_currency(self) -> str:
        return ''

    # The listings the lines of value_currency() name, in the same order - one asset_symbol id per line, 0 for a
    # line that names nothing an icon can belong to. It has to stay in step with the text above it, so the two are
    # written as one thought: whoever changes the lines changes both.
    def value_currency_icons(self) -> list:
        return []

    # Market value of a fee row's asset in its account's currency as (value, currency symbol); None for a fee in that
    # currency or without a quote of the operation's own day.
    def fee_value(self):
        if not self.is_fee_row() or self._account is None:
            return None
        amounts = self.value_change()
        listings = self.value_currency_icons()
        if len(amounts) != 1 or len(listings) != 1 or amounts[0] is None or not amounts[0].is_finite() \
                or not amounts[0] or not listings[0]:
            return None
        asset = JalSymbol(listings[0]).asset()
        currency = JalAsset(self._account.currency())
        if asset.id() == currency.id():
            return None
        moment, rate = asset.quote(self.timestamp(), currency.id(), report_missing=False)
        if not rate or ts2d(moment) != ts2d(self.timestamp(), self.timestamp_is_day()):
            return None
        return -amounts[0] * rate, currency.symbol()

    def reconciled(self) -> bool:
        return self._reconciled

    # If possible assigns given tag to the operation (or all its components); a lot operation takes it as its portfolio
    def assign_tag(self, tag_id: int):
        if self._otype in self.PortfolioTypes:
            jal.db.portfolio.JalPortfolio.assign(self._oid, tag_id)

    def processLedger(self, ledger):
        raise NotImplementedError(f"processLedger() method is not defined in {type(self).__name__} class")

    # The lot half of this part, which reads no ledger; returns what the postings need. 'parked' is the value in
    # transit for an arriving leg; None takes what the sending leg parked in this engine.
    def process_lots(self, engine, parked=None):
        return None

    # A value sent into transit, rounded to the coarser of the two legs' precisions so both legs post the same figure;
    # left as is when the arriving account is unknown or keeps another currency
    @staticmethod
    def _transit_value(value: Decimal, source, destination) -> Decimal:
        if destination is None or source.currency() != destination.currency():
            return value
        return round(value, min(source.precision(), destination.precision()))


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


# ----------------------------------------------------------------------------------------------------------------------
class IncomeSpending(LedgerTransaction):
    _db_table = "actions"
    _otype = LedgerTransaction.IncomeSpending
    LedgerRank = 1
    _dump_assets = ('currency',)   # 'alt_currency_id' is selected as 'currency'
    _db_fields = {
        "timestamp": {"type": int, "mandatory": True, "validation": False},
        "account_id": {"type": int, "mandatory": True, "validation": False},
        "peer_id": {"type": int, "mandatory": True, "validation": False},
        "alt_currency_id": {"type": int, "mandatory": False, "validation": False},
        "note": {"type": str, "mandatory": False, "validation": False},
        "number": {"type": str, "mandatory": False, "validation": False},
        "lines": {
            "mandatory": True, "validation": False, "children": True, "non_empty": True,
            "child_table": "action_details", "child_pid": "pid",
            "child_fields": {
                "pid": {"type": int, "mandatory": True, "validation": False},
                "category_id": {"type": int, "mandatory": True, "validation": False},
                "tag_id": {"type": int, "mandatory": False, "validation": False},
                "amount": {"type": Decimal, "mandatory": True, "validation": False},
                "amount_alt": {"type": Decimal, "mandatory": False, "validation": False},
                "note": {"type": str, "mandatory": False, "validation": False}
            }
        }
    }

    def __init__(self, oid=None, opart=None):
        super().__init__(oid)
        self._opart = opart
        self._data = self._read("SELECT a.timestamp, a.account_id, a.peer_id, p.name AS peer, "
                                "a.alt_currency_id AS currency, a.number FROM actions AS a "
                                "LEFT JOIN agents AS p ON a.peer_id = p.id WHERE a.oid=:oid",
                                [(":oid", self._oid)], named=True)
        if self._data is None:
            raise IndexError(LedgerTransaction.NoOpException)
        self._timestamp = self._data['timestamp']
        self._number = self._data['number']
        self._account = jal.db.account.JalAccount(self._data['account_id'])
        self._account_name = self._account.name()
        self._account_currency = JalAsset(self._account.currency()).symbol()
        self._reconciled = self._account.reconciled_at() >= self._timestamp
        self._peer_id = self._data['peer_id']
        self._peer = self._data['peer']
        self._currency = self._data['currency']
        details_query = self._exec("SELECT d.id, d.category_id, c.name AS category, d.tag_id, t.tag, "
                                   "d.amount, d.amount_alt, d.note FROM action_details AS d "
                                   "LEFT JOIN categories AS c ON c.id=d.category_id "
                                   "LEFT JOIN tags AS t ON t.id=d.tag_id "
                                   "WHERE d.pid= :pid", [(":pid", self._oid)])
        self._details = []
        while details_query.next():
            self._details.append(self._read_record(details_query, named=True))
        self._amount = sum(Decimal(line['amount']) for line in self._details) if self._details else Decimal('0')
        if self._amount < 0:
            self._icon = JalIcon[JalIcon.MINUS]
            self._oname = LedgerTransaction.tr("Spending")
        else:
            self._icon = JalIcon[JalIcon.PLUS]
            self._oname = LedgerTransaction.tr("Income")
        if self._currency:
            self._view_rows = 2
            self._currency_name = JalAsset(self._currency).symbol()
        self._amount_alt = sum(Decimal(line['amount_alt']) for line in self._details) if self._details else Decimal('0')

    def update_timestamp(self, timestamp: int) -> None:
        self._exec("UPDATE actions SET timestamp=:timestamp WHERE oid=:oid",
                   [(":oid", self._oid), (":timestamp", timestamp)])

    def description(self, part_only=False) -> str:
        if part_only and self._opart is not None:
            return n[0] if (n := [x['note'] for x in self._details if x['id'] == self._opart]) else ''
        description = self._peer
        if self._currency:
            if self._amount_alt == Decimal('0'):
                return description
            try:
                rate = self._amount_alt / self._amount
            except ZeroDivisionError:
                return description
            description += "\n" + LedgerTransaction.tr("Rate: ")
            if rate >= 1:
                description += f"{rate:.4f} {self._currency_name}/{self._account_currency}"
            else:
                description += f"{1/rate:.4f} {self._account_currency}/{self._currency_name}"
        return description

    def value_change(self, part_only=False) -> list:
        if part_only and self._opart is not None:
            return [Decimal(x['amount']) for x in self._details if x['id'] == self._opart]
        if self._currency:
            return [self._amount, self._amount_alt]
        else:
            return [self._amount]

    def value_currency(self) -> str:
        if self._currency and not self._opart:
            return f"{self._account_currency}\n{self._currency_name}"
        else:
            return f"{self._account_currency}"

    def value_currency_icons(self) -> list:
        icons = [JalAsset(self._account.currency()).listing_id()]
        if self._currency and not self._opart:
            icons.append(JalAsset(self._currency).listing_id())
        return icons

    def value_total(self) -> list:
        total = [self._money_total(self._account.id())]
        if self._currency:
            total.append(None)
        return total

    # Returns a list of income/spending lines in form of
    # {"category_id", "category", "tag_id", "tag", "amount", "amount_alt", "note"}
    def lines(self) -> list:
        return self._details

    def amount(self) -> Decimal:
        return self._amount

    # Returns the operation that carries this fiscal document id, 0 if there is none or the id is empty
    @classmethod
    def find_by_number(cls, number: str) -> int:
        if not number:
            return 0
        oid = cls._read("SELECT oid FROM actions WHERE number=:number", [(":number", number)])
        return int(oid) if oid else 0

    # it assigns tag to all operation details
    def assign_tag(self, tag_id: int):
        self._exec("UPDATE action_details SET tag_id=:tag_id WHERE pid=:pid",
                   [(":tag_id", tag_id), (":pid", self._oid)])

    # Interest and fees are the only lines an investment tax report reads
    def taxable(self) -> int:
        if any(x['category_id'] in (PredefinedCategory.Interest, PredefinedCategory.Fees) for x in self._details):
            return TaxStatus.Taxable
        return TaxStatus.NotTaxable

    def processLedger(self, ledger):
        if len(self._details) == 0:
            logging.warning(LedgerTransaction.tr("Income/Spending transaction has no details: ") + f" {self.dump()}")
            return
        if self._amount < Decimal('0'):
            credit_taken = ledger.takeCredit(self, self._account.id(), -self._amount)
            ledger.appendTransaction(self, BookAccount.Money, -(-self._amount - credit_taken))
        else:
            credit_returned = ledger.returnCredit(self, self._account.id(), self._amount)
            if credit_returned < self._amount:
                ledger.appendTransaction(self, BookAccount.Money, self._amount - credit_returned)
        for detail in self._details:
            book = BookAccount.Costs if Decimal(detail['amount']) < Decimal('0') else BookAccount.Incomes
            ledger.appendTransaction(self, book, -Decimal(detail['amount']), part=detail['id'],
                                     category=detail['category_id'], peer=self._peer_id, tag=detail['tag_id'])


# ----------------------------------------------------------------------------------------------------------------------
# What the two halves of an asset payment share. Both are recorded on one account, about one asset, at one moment,
# with a tax that may have been withheld and a fee that may have been charged. They differ in what the amount is
# DENOMINATED in and in what the ledger then does with it, which is the axis the class was split along: money paid on
# account of an asset is an AssetPayment, and the asset itself arriving is an AssetIncome. Never instantiated itself.
class AssetPaymentBase(FeeCarrier, LedgerTransaction):
    LedgerRank = 2   # The rank the whole family shares - one place in the processing order for all of its tables
    _dump_timestamps = ('ex_date',)
    _extra_columns = ()   # Columns only one of the halves stores
    PART_VALUE = 1
    PART_TAX = 2
    # The part the fee is drawn and posted as. 1 and 2 are the value and the tax, which are both drawn and posted
    # under those numbers, so 3 is the next free one.
    Fee = 3
    PART_FEE = Fee
    # The fee arrives in the same three fields a transfer's does, and may be borne by another account: the gas of a
    # claim is not always paid by the wallet that receives it.
    FeeFields = {'fee': 'amount', 'fee_symbol_id': 'symbol_id', 'fee_account': 'account_id'}
    FeeAccountFields = ('account_id',)

    @classmethod
    def sequence_parts(cls) -> str:
        return ("SELECT oid AS oid, 0 AS opart, timestamp AS timestamp, account_id AS account_id "
                f"FROM {cls._db_table} "
                "UNION ALL " + cls.fee_parts("timestamp"))

    # The translated name of every subtype, and the glyph each of them wears. The editor's type selector is built
    # from the first of the two, which is why it is a classmethod and not a dict filled in the constructor.
    @classmethod
    def subtype_names(cls) -> dict:
        raise NotImplementedError

    @classmethod
    def subtype_icons(cls) -> dict:
        raise NotImplementedError

    def __init__(self, oid=None, opart=None):
        self.names = self.subtype_names()
        super().__init__(oid)
        self._opart = opart
        self._view_rows = 2
        columns = ("p.type, p.timestamp, p.timestamp_day_only, p.ex_date, p.number, p.account_id, p.symbol_id, "
                   "p.amount, p.tax, p.note AS note, l.amount_acc AS t_qty")
        columns += ''.join(f", p.{column}" for column in self._extra_columns)
        self._data = self._read(f"SELECT {columns} FROM {self._db_table} AS p "
                                "LEFT JOIN ledger_totals AS l ON l.otype=p.otype AND l.oid=p.oid "
                                "AND l.book_account = :book_assets WHERE p.oid=:oid",
                                [(":book_assets", BookAccount.Assets), (":oid", self._oid)], named=True)
        if self._data is None:
            raise IndexError(LedgerTransaction.NoOpException)
        self._subtype = self._data['type']
        self._oname = self.names[self._subtype]
        try:
            self._icon = JalIcon[self.subtype_icons()[self._subtype]]
        except KeyError:
            assert False, f"Unknown subtype of {type(self).__name__}"
        self._timestamp = self._data['timestamp']
        self._timestamp_day_only = bool(self._data['timestamp_day_only'])
        self._ex_date = self._data['ex_date'] if self._data['ex_date'] else 0
        self._account = jal.db.account.JalAccount(self._data['account_id'])
        self._account_name = self._account.name()
        self._account_currency = JalAsset(self._account.currency()).symbol()
        self._reconciled = self._account.reconciled_at() >= self._timestamp
        self._symbol = JalSymbol(self._data['symbol_id'])
        self._asset = self._symbol.asset()
        self._number = self._data['number']
        self._amount = Decimal(self._data['amount'])
        self._tax = Decimal(self._data['tax'])
        self._note = self._data['note']
        self._peer_id = self._account.organization()
        self._fees = self._read_fees()
        if self.is_fee_row():   # The fee is charged in its own asset, on its own account - it names both
            self._symbol = self._part_fee().symbol()
            self._asset = self._symbol.asset()
            self._account = self._part_fee().account()
            self._account_name = self._account.name()
            self._account_currency = JalAsset(self._account.currency()).symbol()
            self._icon = JalIcon[self.fee_icon()]
            self._oname = LedgerTransaction.tr("Payment fee")
            self._view_rows = 1

    # Returns a list of operations of this kind for given asset, account and subtype
    # if asset_id is 0 - return for all assets, if subtype is 0 - return all types
    # skip_accrued=True - don't include accrued interest in resulting list
    @classmethod
    def get_list(cls, account_id: int, asset_id: int = 0, subtype: int = 0, skip_accrued: bool = False) -> list:
        payments = []
        if skip_accrued:  # Paired trade is matched via asset, not symbol (consistent with Trade.accrued_interest())
            query = f"SELECT p.oid FROM {cls._db_table} p LEFT JOIN asset_symbol ps ON p.symbol_id=ps.id "\
                    "LEFT JOIN trades t ON p.account_id=t.account_id "\
                    "AND t.symbol_id IN (SELECT id FROM asset_symbol WHERE asset_id=ps.asset_id) "\
                    "AND p.number=t.number AND t.number!='' "\
                    "WHERE p.account_id=:account AND t.oid IS NULL"
        else:
            query = f"SELECT p.oid FROM {cls._db_table} p WHERE p.account_id=:account"
        params = [(":account", account_id)]
        if asset_id:
            query += " AND p.symbol_id IN (SELECT id FROM asset_symbol WHERE asset_id=:asset)"
            params += [(":asset", asset_id)]
        if subtype:
            query += " AND p.type=:type"
            params += [(":type", subtype)]
        query = cls._exec(query, params)
        while query.next():
            payments.append(cls(cls._read_record(query, cast=[int])))
        return payments

    # Settlement returns timestamp - it is required for stock dividend/vesting
    def settlement(self) -> int:
        return self._timestamp

    # What the ledger booked for the payment, in the currency of the account
    def booked_value(self) -> Decimal:
        return self.amount(currency_id=self._account.currency())

    # Returns ex-dividend date if it is present
    def ex_date(self) -> int:
        return self._ex_date

    def qty(self) -> Decimal:
        return self._part_fee().amount() if self.is_fee_row() else self.amount()

    # Returns tax of the operation:
    # if currency_id = 0 - return unadjusted value of tax assigned to it
    # if currency is given - then converts the tax into given currency
    def tax(self, currency_id: int = 0) -> Decimal:
        if currency_id and currency_id != self._account.currency():
            return self._tax * JalAsset(self._account.currency()).quote(self._timestamp, currency_id)[1]
        else:
            return self._tax

    def note(self) -> str:
        return self._note

    def update_amount(self, amount: Decimal) -> None:
        self._exec(f"UPDATE {self._db_table} SET amount=:amount WHERE oid=:oid",
                   [(":oid", self._oid), (":amount", format_decimal(amount))])

    # A payment stored without a number takes the given one (the corporate action a tax correction was placed by)
    def update_tax(self, new_tax: Decimal, number: str = '') -> None:
        _ = self._exec(f"UPDATE {self._db_table} SET tax=:tax, number=CASE WHEN number='' THEN :number ELSE number END "
                       f"WHERE oid=:oid", [(":oid", self._oid), (":tax", self.typed_value(Decimal, new_tax)),
                                           (":number", number)], commit=True)

    # The value part and the tax part are drawn and posted under their own numbers, so each of them answers for
    # itself; the fee is a row of its own, named by the subclass-independent block above.
    def description(self, part_only=False) -> str:
        if self.is_fee_row():
            note = f" ({self._note})" if self._note else ''
            return LedgerTransaction.tr("Payment fee") + note
        text = self._note if self._note else self._subject_text()
        tax_text = LedgerTransaction.tr("Tax: ") + self._asset.country_name()
        if part_only and self._opart is not None:
            if self._opart == self.PART_VALUE:
                return text
            elif self._opart == self.PART_TAX:
                return f"{tax_text} [{text}]"
            else:
                return ''
        text = f"{text}\n{tax_text}" if self._tax else f"{text}\n"
        return text

    # What the operation is about, when it says nothing of its own
    def _subject_text(self) -> str:
        return f"{self._symbol.symbol()} ({self._asset.name()})"

    def value_change(self, part_only=False) -> list:
        if self.is_fee_row():
            return [-self._part_fee().amount()]
        if part_only and self._opart is not None:
            if self._opart == self.PART_VALUE:
                return [self._amount]
            elif self._opart == self.PART_TAX:
                return [-self._tax]
            else:
                return [Decimal('NaN')]
        if self._tax:
            return [self._amount, -self._tax]
        else:
            return [self._amount, None]

    def value_currency(self) -> str:
        if self.is_fee_row():
            fee = self._part_fee()
            return fee.symbol().symbol() if fee.is_asset_fee() else self._account_currency
        return f"{self._account_currency}"

    def value_currency_icons(self) -> list:
        if self.is_fee_row():
            fee = self._part_fee()
            return [fee.symbol_id() if fee.is_asset_fee() else JalAsset(self._account.currency()).listing_id()]
        return [JalAsset(self._account.currency()).listing_id()]

    def value_total(self) -> list:
        if self.is_fee_row():
            fee = self._part_fee()
            if fee.is_asset_fee():
                return [self._asset_total(self._account.id(), fee.asset().id())]
            return [self._money_total(self._account.id())]
        return [self._money_total(self._account.id()), None]


# ----------------------------------------------------------------------------------------------------------------------
# Money paid on account of an asset, and money charged on account of one: a dividend, a bond coupon, an ADR fee. The
# amount is a sum in the account's own currency and it moves the Money book - which is the whole of what separates it
# from an AssetIncome, where the asset itself arrives and a lot is opened.
class AssetPayment(AssetPaymentBase):
    Dividend = 1
    BondInterest = 2
    AssetFee = 3   # A charge or a tax that belongs to the asset itself and has no kind of its own below
    DepositaryFee = 4       # A depositary's charge for holding a receipt - an ADR fee
    PositionFinancing = 5   # The cost of keeping a position open - a CFD borrow fee
    TransactionTax = 6      # A tax on a trade that the broker charged apart from it, with no link to that trade
    _db_table = "asset_payments"
    _otype = LedgerTransaction.AssetPayment
    _db_fields = {
        "timestamp": {"type": int, "mandatory": True, "validation": True},
        "timestamp_day_only": {"type": bool, "mandatory": False, "validation": False},
        "ex_date": {"type": int, "mandatory": False, "validation": False},
        # Payments stored before 2026 have an empty one, so the re-import check treats an empty stored value as the same payment rather than as a different one.
        "number": {"type": str, "mandatory": False, "validation": True, "default": '', "matches_empty": True},
        "type": {"type": int, "mandatory": True, "validation": True},
        "account_id": {"type": int, "mandatory": True, "validation": True},
        "symbol_id": {"type": int, "mandatory": True, "validation": True},
        "amount": {"type": Decimal, "mandatory": True, "validation": True},
        "tax": {"type": Decimal, "mandatory": False, "validation": False},
        "note": {"type": str, "mandatory": False, "validation": True},
        **FeeCarrier.FEE_CHILD
    }

    @classmethod
    def subtype_names(cls) -> dict:
        return {
            AssetPayment.NA: LedgerTransaction.tr("UNDEFINED"),
            AssetPayment.Dividend: LedgerTransaction.tr("Dividend"),
            AssetPayment.BondInterest: LedgerTransaction.tr("Bond Interest"),
            AssetPayment.AssetFee: LedgerTransaction.tr("Asset fee/tax"),
            AssetPayment.DepositaryFee: LedgerTransaction.tr("Depositary fee"),
            AssetPayment.PositionFinancing: LedgerTransaction.tr("Position financing"),
            AssetPayment.TransactionTax: LedgerTransaction.tr("Transaction tax")
        }

    @classmethod
    def subtype_icons(cls) -> dict:
        return {
            AssetPayment.Dividend: JalIcon.DIVIDEND,
            AssetPayment.BondInterest: JalIcon.BOND_INTEREST,
            AssetPayment.AssetFee: JalIcon.FEE,
            AssetPayment.DepositaryFee: JalIcon.FEE,
            AssetPayment.PositionFinancing: JalIcon.FEE,
            AssetPayment.TransactionTax: JalIcon.FEE
        }

    def _subject_text(self) -> str:
        return LedgerTransaction.tr("Dividend payment for:") + f" {self._symbol.symbol()} ({self._asset.name()})"

    # Returns the amount paid:
    # if currency_id = 0 - return the sum as it is stored
    # if currency is given - then converts it into that currency
    def amount(self, currency_id: int = 0) -> Decimal:
        if not currency_id or currency_id == self._account.currency():
            return self._amount
        return self._amount * JalAsset(self._account.currency()).quote(self._timestamp, currency_id)[1]

    # A negative payment is paid out: accrued interest with a purchase, a dividend withheld for a short
    def _income_or_cost(self) -> int:
        return TaxStatus.Taxable if self._amount > Decimal('0') else TaxStatus.BaseImpacting

    TaxStatusBySubtype = {
        Dividend: _income_or_cost,
        BondInterest: _income_or_cost,
        AssetFee: TaxStatus.BaseImpacting,
        DepositaryFee: TaxStatus.BaseImpacting,
        PositionFinancing: TaxStatus.BaseImpacting,
        TransactionTax: TaxStatus.BaseImpacting
    }

    def taxable(self) -> int:
        return self._subtype_tax_status()

    def processLedger(self, ledger):
        if self.is_fee_row():
            self.processFee(ledger)
            return
        if not self._peer_id:
            raise LedgerError(LedgerTransaction.tr("Can't process dividend as bank isn't set for investment account: ") + self._account_name)
        # Any other subtype is refused by __init__ already
        category = {AssetPayment.Dividend: PredefinedCategory.Dividends,
                    AssetPayment.BondInterest: PredefinedCategory.Interest,
                    AssetPayment.AssetFee: PredefinedCategory.Fees,
                    AssetPayment.DepositaryFee: PredefinedCategory.Fees,
                    AssetPayment.PositionFinancing: PredefinedCategory.Fees,
                    AssetPayment.TransactionTax: PredefinedCategory.Fees}[self._subtype]
        operation_value = (self._amount - self._tax)
        if operation_value > Decimal('0'):
            credit_returned = ledger.returnCredit(self, self._account.id(), operation_value)
            if credit_returned < operation_value:
                ledger.appendTransaction(self, BookAccount.Money, operation_value - credit_returned)
        else:   # This branch is valid for accrued bond interest payments for bond buying trades
            credit_taken = ledger.takeCredit(self, self._account.id(), -operation_value)
            if credit_taken < -operation_value:
                ledger.appendTransaction(self, BookAccount.Money, operation_value + credit_taken)
        if self._amount > Decimal('0'):
            ledger.appendTransaction(self, BookAccount.Incomes, -self._amount, part=self.PART_VALUE, category=category, peer=self._peer_id)
        else:   # This branch is valid for accrued bond interest payments for bond buying trades
            ledger.appendTransaction(self, BookAccount.Costs, -self._amount, part=self.PART_VALUE, category=category, peer=self._peer_id)
        if self._tax:
            ledger.appendTransaction(self, BookAccount.Costs, self._tax, part=self.PART_TAX, category=PredefinedCategory.Taxes, peer=self._peer_id)


# ----------------------------------------------------------------------------------------------------------------------
# The asset itself arriving, at no cost to the account that receives it: shares granted as a dividend or a vesting,
# coins earned by staking, dust nobody asked for. The amount is a QUANTITY of that asset and never a sum of money,
# and what the ledger does with it is always the same - it opens a lot: shares at their stated price, crypto at zero.
# The tax, where a broker withheld one, is money and leaves the Money book like any other tax.
class AssetIncome(AssetPaymentBase):
    StockDividend = 1
    StockVesting = 2
    StakingReward = 3      # Coins received for staking
    # Coins received for something other than staking (a referral, a bonus, a late fee rebate). Booked as a
    # StakingReward; kept apart because it may be taxed differently.
    Reward = 4
    DustAttack = 5         # Unsolicited native-coin dust from address-poisoning, below the per-chain threshold
    # Quantity a rebasing receipt token gained without ever announcing it. An aToken balance is a scaled number times
    # the protocol's index, and the amount each Transfer event reports is re-derived from that ray math and truncates,
    # so the sum of every event a wallet ever saw is a few units of the last decimal BELOW the balance the protocol
    # will actually hand back. The gap stays invisible until the position is closed in full - a "withdraw max" burns
    # the true balance - and the books are then short by the accumulated truncation. This operation books that
    # quantity, and books it at ZERO value: the position's cost basis is whatever was paid for it and none of it
    # belongs to the crumb, so the crumb comes in free and the per-unit basis of the rest is left exactly as it was.
    # Never written by hand - see RebaseResidue.absorb(), which is the only thing that may create one and refuses
    # anything whose value is not negligible.
    RebaseAdjustment = 6
    # The coin coming back when a token account is closed (see ChainAction.TokenAccountRent for the side that pays).
    # It may arrive on another account than the payer, so nothing links it to the rent; a zero-cost lot like any income.
    TokenRentReturn = 7
    # Interest a lending position paid in its own receipt token; its own lot, dated on arrival, apart from the principal
    LendingInterest = 8
    _db_table = "asset_incomes"
    _otype = LedgerTransaction.AssetIncome
    _extra_columns = ('price',)   # The price a grant was made at, which only a source can state
    _db_fields = {
        "timestamp": {"type": int, "mandatory": True, "validation": True},
        "timestamp_day_only": {"type": bool, "mandatory": False, "validation": False},
        "ex_date": {"type": int, "mandatory": False, "validation": False},
        "number": {"type": str, "mandatory": False, "validation": True, "default": '', "matches_empty": True},
        "type": {"type": int, "mandatory": True, "validation": True},
        "account_id": {"type": int, "mandatory": True, "validation": True},
        "symbol_id": {"type": int, "mandatory": True, "validation": True},
        "amount": {"type": Decimal, "mandatory": True, "validation": True},
        "tax": {"type": Decimal, "mandatory": False, "validation": False},
        "price": {"type": Decimal, "mandatory": False, "validation": False},
        "note": {"type": str, "mandatory": False, "validation": True},
        **FeeCarrier.FEE_CHILD
    }

    @classmethod
    def subtype_names(cls) -> dict:
        return {
            AssetIncome.NA: LedgerTransaction.tr("UNDEFINED"),
            AssetIncome.StockDividend: LedgerTransaction.tr("Stock Dividend"),
            AssetIncome.StockVesting: LedgerTransaction.tr("Stock Vesting"),
            AssetIncome.StakingReward: LedgerTransaction.tr("Staking reward"),
            AssetIncome.Reward: LedgerTransaction.tr("Reward"),
            AssetIncome.DustAttack: LedgerTransaction.tr("Dust attack"),
            AssetIncome.RebaseAdjustment: LedgerTransaction.tr("Rebase adjustment"),
            AssetIncome.TokenRentReturn: LedgerTransaction.tr("Token account rent returned"),
            AssetIncome.LendingInterest: LedgerTransaction.tr("Lending interest")
        }

    @classmethod
    def subtype_icons(cls) -> dict:
        return {
            AssetIncome.StockDividend: JalIcon.STOCK_DIVIDEND,
            AssetIncome.StockVesting: JalIcon.STOCK_VESTING,
            AssetIncome.StakingReward: JalIcon.STAKING_REWARD,
            AssetIncome.Reward: JalIcon.REWARD,
            AssetIncome.DustAttack: JalIcon.DUST,
            AssetIncome.RebaseAdjustment: JalIcon.REBASE,
            AssetIncome.TokenRentReturn: JalIcon.TOKEN_RENT_RETURN,
            AssetIncome.LendingInterest: JalIcon.INTEREST
        }

    def __init__(self, oid=None, opart=None):
        super().__init__(oid, opart=opart)
        # Empty is "the price was never stated", which is not the same as a stated zero - a zero is a real price,
        # and a wrong one for shares that were granted.
        self._price = Decimal(self._data['price']) if self._data['price'] else None

    def _subject_text(self) -> str:
        return LedgerTransaction.tr("Received:") + f" {self._symbol.symbol()} ({self._asset.name()})"

    # The per-unit cost the lot opens at: the stated grant price for shares, zero for every crypto income
    def price(self) -> Decimal:
        if self._subtype in (AssetIncome.StockDividend, AssetIncome.StockVesting):
            if self._price is None:
                logging.debug(f"Unpriced stock dividend/vesting. Operation: {self.dump()}")
                raise LedgerError(LedgerTransaction.tr("No price for a stock dividend or vesting: {} on {}. "
                                          "Open the operation, state the price it was granted at "
                                          "and rebuild the ledger.").format(
                                          self._asset.symbol(self._account.currency()), ts2d(self._timestamp)))
            return self._price
        return Decimal('0')   # nothing was paid for it; what it was worth is reported by amount()

    # Coins that came at zero cost are worth nothing here: their whole value is in the profit of the position already
    def booked_value(self) -> Decimal:
        return super().booked_value() if self._subtype in self.IncomeCategory else Decimal('0')

    # Returns the quantity received, or what it was worth when a currency is asked for
    def amount(self, currency_id: int = 0) -> Decimal:
        if not currency_id:
            return self._amount
        if self._subtype in (AssetIncome.StockDividend, AssetIncome.StockVesting):
            if self._price is None:
                logging.error(LedgerTransaction.tr("No price data for stock dividend/vesting: ") + f"{self.dump()}")
            amount = self._amount * (self._price if self._price is not None else Decimal('0'))
        elif self._subtype == AssetIncome.RebaseAdjustment:
            # Worth nothing by definition, the same zero price() gives the ledger: this books quantity a position
            # already owned, not something acquired, so pricing it at market here would report money the account
            # never received and would disagree with the zero the position's value carries on the books.
            amount = Decimal('0')
        else:
            # A crypto quote is daily, so it never falls on the exact block timestamp the way an exchange quote
            # does for a stock dividend - the last known price is the best available and is not an error.
            timestamp, price = self._asset.quote(self._timestamp, self._account.currency(),
                                                 report_missing=self._subtype != AssetIncome.DustAttack)
            if not timestamp and self._subtype != AssetIncome.DustAttack:
                # Dust is the one of these with nothing to report: the coins arrived unsolicited and a token
                # nobody trades has no quote to be found anywhere, so zero is the right value and not a miss -
                # exactly what price() states for the same operation.
                logging.error(LedgerTransaction.tr("No price data to value an asset-denominated payment: ") + f"{self.dump()}")
            amount = self._amount * price
        if currency_id != self._account.currency():
            amount *= JalAsset(self._account.currency()).quote(self._timestamp, currency_id)[1]
        return amount

    # The amount is a quantity of the asset, so that is what the row names - and the account currency beside it
    # whenever a tax was withheld in money.
    def value_currency(self) -> str:
        if self.is_fee_row() or self._opart:
            return super().value_currency()
        return f"{self._symbol.symbol()}\n{self._account_currency}" if self._tax else f"{self._symbol.symbol()}"

    def value_currency_icons(self) -> list:
        if self.is_fee_row() or self._opart:
            return super().value_currency_icons()
        icons = [self._symbol.id()]
        if self._tax:
            icons.append(JalAsset(self._account.currency()).listing_id())
        return icons

    def value_total(self) -> list:
        if self.is_fee_row():
            return super().value_total()
        qty = self._asset_total(self._account.id(), self._asset.id())
        if qty is None:
            return [Decimal('NaN')]
        balance = [qty]
        amount = self._money_total(self._account.id())
        if not amount.is_nan():
            balance.append(amount)
        if len(balance) < 2:
            balance.append(None)
        return balance

    TaxStatusBySubtype = {
        StockDividend: TaxStatus.Taxable,
        StockVesting: TaxStatus.Taxable,
        StakingReward: TaxStatus.Taxable,
        Reward: TaxStatus.Taxable,
        DustAttack: TaxStatus.NotTaxable,
        RebaseAdjustment: TaxStatus.NotTaxable,
        TokenRentReturn: TaxStatus.Taxable,
        LendingInterest: TaxStatus.Taxable
    }

    # The category of the Incomes row that balances a valued receipt; crypto income enters at zero and books none
    IncomeCategory = {
        StockDividend: PredefinedCategory.Dividends,
        StockVesting: PredefinedCategory.Income
    }

    def taxable(self) -> int:
        return self._subtype_tax_status()

    # The income part is money: the value the Incomes row booked, not the quantity received
    def value_change(self, part_only=False) -> list:
        if part_only and self._opart == self.PART_VALUE and not self.is_fee_row():
            income = self._read("SELECT amount FROM ledger WHERE otype=:otype AND oid=:oid AND opart=:opart "
                                "AND book_account=:book", [(":otype", self._otype), (":oid", self._oid),
                                                           (":opart", self.PART_VALUE), (":book", BookAccount.Incomes)])
            return [-Decimal(income)] if income is not None else [Decimal('NaN')]
        return super().value_change(part_only)

    # A received asset opens a lot at the price it is valued at
    def process_lots(self, engine, parked=None):
        if self.is_fee_row():
            return super().process_lots(engine)
        engine.acquire(self._account, self._asset, self, engine.policy.income_cost(self), self._amount)

    def processLedger(self, ledger):
        if self.is_fee_row():
            self.processFee(ledger)
            return
        if not self._peer_id:
            raise LedgerError(LedgerTransaction.tr("Can't process asset income as bank isn't set for investment account: ")
                              + self._account_name)
        asset_amount = ledger.getAmount(BookAccount.Assets, self._account.id(), self._asset.id())
        if asset_amount < Decimal('0'):
            # A LedgerError, so the rebuild stops with a reason for the user instead of a traceback
            raise LedgerError(LedgerTransaction.tr("Not supported action: asset income closes short trade.") +
                              f" Operation: {self.dump()}")
        self.process_lots(ledger.lots)
        value = self._amount * ledger.lots.policy.income_cost(self)
        ledger.appendTransaction(self, BookAccount.Assets, self._amount, asset_id=self._asset.id(), value=value)
        if value:
            ledger.appendTransaction(self, BookAccount.Incomes, -value, part=self.PART_VALUE,
                                     category=self.IncomeCategory[self._subtype], peer=self._peer_id)
        if self._tax:
            credit_taken = ledger.takeCredit(self, self._account.id(), self._tax)
            if credit_taken < self._tax:
                ledger.appendTransaction(self, BookAccount.Money, -(self._tax - credit_taken))
            ledger.appendTransaction(self, BookAccount.Costs, self._tax,
                                     part=self.PART_TAX, category=PredefinedCategory.Taxes, peer=self._peer_id)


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
            self._icon = JalIcon[JalIcon.SELL]
            self._oname = LedgerTransaction.tr("Sell")
        else:
            self._icon = JalIcon[JalIcon.BUY]
            self._oname = LedgerTransaction.tr("Buy")
        if self._opart is not None and self._opart == self.PART_PROFIT:
            profit = self._read("SELECT amount FROM ledger WHERE otype=:otype AND oid=:oid AND opart=:opart AND book_account=:book",
                                [(":otype", self._otype), (":oid", self._oid), (":opart", self._opart), (":book", BookAccount.Incomes)])
            try:
                self._profit = -Decimal(profit)
            except:
                self._profit = Decimal('NaN')
        else:
            self._profit = Decimal('NaN')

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
# Market value of an exchange in 'currency_id': the disposed asset's quote, or the acquired asset's if the disposed one
# has none; None if neither is quoted
def exchange_value(out_asset, out_qty: Decimal, out_timestamp: int, in_asset, in_qty: Decimal, in_timestamp: int,
                   currency_id: int):
    _, price = out_asset.quote(out_timestamp, currency_id)
    if price != Decimal('0'):
        return price * out_qty
    _, price = in_asset.quote(in_timestamp, currency_id)
    return None if price == Decimal('0') else price * in_qty


# ----------------------------------------------------------------------------------------------------------------------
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
        icons = {Swap.Whole: JalIcon.SWAP, Swap.Outgoing: JalIcon.TRANSFER_ASSET_OUT,
                 Swap.Incoming: JalIcon.TRANSFER_ASSET_IN, Swap.Fee: self.fee_icon(),
                 Swap.Profit: JalIcon.TRANSFER_ASSET_OUT if self._cross_chain else JalIcon.SWAP}
        if self.treatment() == SwapTreatment.Conversion:
            names = {Swap.Whole: LedgerTransaction.tr("Swap (conversion)"),
                     Swap.Outgoing: LedgerTransaction.tr("Outgoing swap (conversion)"),
                     Swap.Incoming: LedgerTransaction.tr("Incoming swap (conversion)")}
        else:
            names = {Swap.Whole: LedgerTransaction.tr("Swap"), Swap.Outgoing: LedgerTransaction.tr("Outgoing swap"),
                     Swap.Incoming: LedgerTransaction.tr("Incoming swap")}
        names[Swap.Fee] = LedgerTransaction.tr("Swap fee")
        names[Swap.Profit] = names[Swap.Outgoing] if self._cross_chain else names[Swap.Whole]
        self._icon = JalIcon[icons[self._opart]]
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


# ----------------------------------------------------------------------------------------------------------------------
# A movement of money or of an asset between two accounts. Either end may be UNKNOWN when the transfer is recorded -
# a statement or a chain fetcher sees the side it was taken from, and the account on the other side may live on a
# chain that isn't fetched yet or reach the user through an exchange whose statement comes later. Such a leg is left
# NULL ("money on the way") instead of being guessed at import time and is settled when its counterpart is met; until
# then the value sits in the Transfers book, which turns an unanswered question into a visible balance rather than a
# silent wrong one. See the description of the table in jal_init.sql.
#
# Only the legs that exist are processed: sequence_parts() below leaves out the part whose account is NULL, so a pending
# transfer contributes exactly one part to the ledger.
class Transfer(FeeCarrier, LedgerTransaction):
    Fee = 0
    Outgoing = -1
    Incoming = 1
    PART_FEE = Fee          # The fee posts into the part it is drawn as - see FeeCarrier.PART_FEE
    FeeFields = {'fee': 'amount', 'fee_symbol_id': 'symbol_id', 'fee_account': 'account_id'}
    FeeAccountFields = ('withdrawal_account', 'deposit_account')
    _db_table = "transfers"
    _otype = LedgerTransaction.Transfer
    LedgerRank = 5
    _db_fields = {
        "withdrawal_timestamp": {"type": int, "mandatory": True, "validation": True},
        "withdrawal_account": {"type": int, "mandatory": False, "validation": True, "default": None},
        "withdrawal": {"type": Decimal, "mandatory": True, "validation": True,},
        "deposit_timestamp": {"type": int, "mandatory": True, "validation": True},
        "deposit_account": {"type": int, "mandatory": False, "validation": True, "default": None},
        # An asset transfer's 'deposit' is a cost basis, not a part of the movement, so it is no duplicate key there
        "deposit": {"type": Decimal, "mandatory": True, "validation": True, "ignored_with": "symbol_id"},
        "number": {"type": str, "mandatory": False, "validation": True, "default": ''},
        # The address of the end that has no account. It is descriptive, not part of the identity of the movement:
        # the two sightings of one transfer name each other's addresses, so making it a validation field would make
        # two records of one movement look like two movements (the same reason 'note' isn't one).
        "counterparty_address": {"type": str, "mandatory": False, "validation": False, "default": None},
        "symbol_id": {"type": int, "mandatory": False, "validation": True, "default": None},
        "note": {"type": str, "mandatory": False, "validation": False},
        **FeeCarrier.FEE_CHILD
    }

    def __init__(self, oid=None, opart=0, duplicate_before=None):
        assert opart in [Transfer.Outgoing, Transfer.Incoming, Transfer.Fee], "Unknown transfer type"
        icons = {
            (Transfer.Outgoing, True): JalIcon.TRANSFER_OUT,
            (Transfer.Incoming, True): JalIcon.TRANSFER_IN,
            (Transfer.Outgoing, False): JalIcon.TRANSFER_ASSET_OUT,
            (Transfer.Incoming, False): JalIcon.TRANSFER_ASSET_IN,
        }
        self.names = {
            (Transfer.Outgoing, True): LedgerTransaction.tr("Outgoing transfer"),
            (Transfer.Incoming, True): LedgerTransaction.tr("Incoming transfer"),
            (Transfer.Fee, True): LedgerTransaction.tr("Transfer fee"),
            (Transfer.Outgoing, False): LedgerTransaction.tr("Outgoing asset transfer"),
            (Transfer.Incoming, False): LedgerTransaction.tr("Incoming asset transfer"),
            (Transfer.Fee, False): LedgerTransaction.tr("Asset transfer fee"),
        }
        super().__init__(oid, duplicate_before)
        self._opart = opart
        self._data = self._read("SELECT t.withdrawal_timestamp, t.withdrawal_account, t.withdrawal, "
                                "t.deposit_timestamp, t.deposit_account, t.deposit, "
                                "t.symbol_id, t.number, t.counterparty_address, t.note "
                                "FROM transfers AS t WHERE t.oid=:oid",
                                [(":oid", self._oid)], named=True)
        if self._data is None:
            raise IndexError(LedgerTransaction.NoOpException)
        present = lambda v: v is not None and v != ''   # _read() returns '' (not None) for a SQL NULL - an absent leg
        self._has_out = present(self._data['withdrawal_account'])
        self._has_in = present(self._data['deposit_account'])
        self._withdrawal_account = jal.db.account.JalAccount(self._data['withdrawal_account']) if self._has_out else None
        self._withdrawal_account_name = self._withdrawal_account.name() if self._has_out else LedgerTransaction.tr("(pending)")
        self._withdrawal_timestamp = int(self._data['withdrawal_timestamp'])
        self._withdrawal = Decimal(self._data['withdrawal'])
        self._withdrawal_currency = JalAsset(self._withdrawal_account.currency()).symbol() if self._has_out else ''
        self._deposit_account = jal.db.account.JalAccount(self._data['deposit_account']) if self._has_in else None
        self._deposit_account_name = self._deposit_account.name() if self._has_in else LedgerTransaction.tr("(pending)")
        self._deposit = Decimal(self._data['deposit'])
        self._deposit_currency = JalAsset(self._deposit_account.currency()).symbol() if self._has_in else ''
        self._deposit_timestamp = int(self._data['deposit_timestamp'])
        self._fees = self._read_fees()
        # The fee part is drawn on the account that bore the fee, which is a leg of the transfer or a third account
        self._fee_account = self._part_fee().account()
        self._fee_currency = JalAsset(self._fee_account.currency()).symbol()
        self._fee_account_name = self._fee_account.name()
        self._symbol = JalSymbol(self._data['symbol_id'])
        self._asset = self._symbol.asset()
        self._number = self._data['number']
        self._counterparty_address = self._data['counterparty_address']
        # The source account is where the deals of BOTH legs are recorded - the arriving leg reads them back with
        # LotEngine.carried() to move the lots on. A transfer that has no source has none to move, so its
        # only account stands here (and the lookup then correctly finds nothing).
        self._account = self._withdrawal_account if self._has_out else self._deposit_account
        self._note = self._data['note']
        # Icon and name describe the transfer itself, so they are resolved from the transferred asset before the
        # fee part re-points self._asset/_account below
        self._icon = JalIcon[self._deposit_box_icon() or icons.get((opart, self._asset.id() == 0), self.fee_icon())]
        self._oname = self.names[(opart, self._asset.id() == 0)]
        if self._opart == Transfer.Fee and self._part_fee().is_asset_fee():
            # A fee paid in an asset is withdrawn from the fee account, not from the account the transfer starts at.
            # FIFO processing and the closed-deal bookkeeping both read account()/asset(), so they must describe the
            # fee here or the gas would be taken out of the transferred asset's position instead.
            self._account = self._part_fee().account()
            self._asset = self._part_fee().asset()
        if self._opart == Transfer.Outgoing:
            self._reconciled = self._has_out and self._withdrawal_account.reconciled_at() >= self._withdrawal_timestamp
        if self._opart == Transfer.Incoming:
            self._reconciled = self._has_in and self._deposit_account.reconciled_at() >= self._deposit_timestamp
        if self._opart == Transfer.Fee:
            self._reconciled = self._fee_account.reconciled_at() >= self._withdrawal_timestamp

    # A movement with a term deposit at one of its ends is drawn as what it does to that deposit - money put into
    # it or taken out of it - instead of a plain transfer arrow.
    def _deposit_box_icon(self):
        is_box = lambda account: account is not None and account.account_type() == PredefinedAccountType.Deposit
        if self._opart == Transfer.Fee or self._asset.id():
            return None
        if is_box(self._deposit_account):
            return JalIcon.DEPOSIT_OPEN
        if is_box(self._withdrawal_account):
            return JalIcon.DEPOSIT_CLOSE
        return None

    # A transfer states who bore its fee, so a transfer with no fee has no payer to fall back to either
    def _fee_payer(self):
        return jal.db.account.JalAccount()

    # A transfer is pending while one of its two ends is still unknown (the value is in transit, or it arrived from
    # a source that hasn't been imported yet)
    def is_pending(self) -> bool:
        return not (self._has_out and self._has_in)

    # The address of the end that has no account ('' when the movement doesn't name one). It is what a settlement
    # resolves into the missing account, and the only exact statement about that end JAL ever holds.
    def counterparty_address(self) -> str:
        return self._counterparty_address if self._counterparty_address else ''

    # A leg whose account isn't known yet is left out: nothing processes a leg that doesn't exist (see the
    # description of 'transfers' in jal_init.sql).
    @classmethod
    def sequence_parts(cls) -> str:
        return (f"SELECT oid AS oid, {cls.Outgoing} AS opart, withdrawal_timestamp AS timestamp, "
                "withdrawal_account AS account_id FROM transfers WHERE NOT withdrawal_account IS NULL "
                f"UNION ALL SELECT oid, {cls.Incoming}, deposit_timestamp, deposit_account FROM transfers "
                "WHERE NOT deposit_account IS NULL "
                "UNION ALL " + cls.fee_parts("withdrawal_timestamp"))

    def timestamp(self):
        if self._opart == Transfer.Incoming:
            return self._deposit_timestamp
        else:
            return self._withdrawal_timestamp

    # This is required for compatibility with other asset actions, but it will also allow to get finish time of transfer
    def settlement(self):
        return self._deposit_timestamp

    def account_name(self):
        if self._opart == Transfer.Fee:
            return self._fee_account_name
        elif self._opart == Transfer.Outgoing:
            return self._withdrawal_account_name + " -> " + self._deposit_account_name
        elif self._opart == Transfer.Incoming:
            return self._deposit_account_name + " <- " + self._withdrawal_account_name
        else:
            assert False, "Unknown transfer type"

    # 0 when the part has no account of its own - such a part is never processed, but the operation may still be
    # asked about it (a pending leg is a legitimate object to display or to update a fee on)
    def account_id(self):
        if self._opart == Transfer.Fee:
            return self._fee_account.id()
        elif self._opart == Transfer.Outgoing:
            return self._withdrawal_account.id() if self._has_out else 0
        elif self._opart == Transfer.Incoming:
            return self._deposit_account.id() if self._has_in else 0
        else:
            assert False, "Unknown transfer type"

    def description(self, part_only=False) -> str:
        if self._opart == Transfer.Fee:
            note = f" ({self._note})" if self._note else ''
            return LedgerTransaction.tr("Transfer fee") + note
        if self.is_pending():   # There is no second currency to restate a cost basis in, and no rate to show
            return self._note
        if self._asset.id():
            if self._opart == Transfer.Incoming and self._withdrawal_currency != self._deposit_currency:
                return self._note + " [" + LedgerTransaction.tr("Cost basis:") + f" @{self._deposit:.2f} {self._deposit_currency}]"
        else:
            try:
                rate = self._withdrawal / self._deposit
            except ZeroDivisionError:
                rate = Decimal('0')
            if self._withdrawal_currency != self._deposit_currency:
                if rate != Decimal('0'):
                    if rate > Decimal('1.0'):
                        return self._note + f" [1 {self._deposit_currency} = {rate:.4f} {self._withdrawal_currency}]"
                    if rate < Decimal('1.0'):
                        rate = Decimal('1.0') / rate
                        return self._note + f" [{rate:.4f} {self._deposit_currency} = 1 {self._withdrawal_currency}]"
                else:
                    return self._note + " " + LedgerTransaction.tr("Error. Zero rate")
        return self._note

    # oid of the transfer that already records the same movement of assets, or 0 if there is none.
    #
    # Identity here is the movement itself, not the record: the transaction it happened in ('number' - a tx hash for
    # a blockchain fetch), the quantity of the asset it moved and the two accounts it moved between. That is exactly
    # what both sides of an on-chain transfer between two wallets of the user's own agree on, while the rest of the
    # record does not - only the sender's side carries the gas - so find_operation(), which compares every validated
    # field, cannot recognize the two as one and the same movement.
    #
    # The search is deliberately narrow. It requires a non-empty 'number', so it can never collapse two transfers
    # that merely look alike, and it keys on the transaction that produced them; and it requires a symbol, so a
    # money transfer (which carries no asset and whose 'number' is a free-form reference) is never matched.
    # 'not_after_oid' bounds it to transfers stored earlier, which is what makes it a search for what an EARLIER
    # import wrote rather than for what the running one just did.
    #
    # An unknown account is part of the key, not a wildcard: a movement seen from its sending wallet alone and the
    # same movement seen from its receiving wallet alone are two DIFFERENT records of one transaction, and the second
    # brings the account the first did not know. Matching them here would drop it and lose that account for good -
    # pairing the two legs into one settled transfer is settlement's job, not deduplication's. So a NULL matches a
    # NULL and nothing else, which is what re-fetching an already imported history produces.
    @classmethod
    def find_by_movement(cls, data: dict, not_after_oid: int) -> int:
        if not data.get('number') or not data.get('symbol_id'):
            return 0
        params = [(":number", data['number']), (":symbol_id", data['symbol_id']),
                  (":withdrawal", data['withdrawal']),
                  (":withdrawal_timestamp", data['withdrawal_timestamp']), (":not_after_oid", not_after_oid)]
        accounts = ''
        for field in ("withdrawal_account", "deposit_account"):
            if data.get(field) is None:
                accounts += f"AND {field} IS NULL "
            else:
                accounts += f"AND {field}=:{field} "
                params.append((f":{field}", data[field]))
        oid = cls._read("SELECT oid FROM transfers WHERE number=:number AND symbol_id=:symbol_id " + accounts +
                        "AND withdrawal=:withdrawal AND withdrawal_timestamp=:withdrawal_timestamp "
                        "AND oid<=:not_after_oid", params)
        return int(oid) if oid else 0

    # The transfer stored earlier that already holds this one-sided record of a movement with both of its accounts,
    # or 0. Assets are compared rather than listings, as the two sides may name different ones, and time isn't compared.
    @classmethod
    def find_completed_counterpart(cls, data: dict, not_after_oid: int) -> int:
        if not data.get('number') or not data.get('symbol_id'):
            return 0
        sending, arriving = data.get('withdrawal_account'), data.get('deposit_account')
        if (sending is None) == (arriving is None):
            return 0
        known = 'deposit_account' if sending is None else 'withdrawal_account'
        oid = cls._read("SELECT t.oid FROM transfers AS t JOIN asset_symbol AS s ON s.id=t.symbol_id "
                        "WHERE t.number=:number AND s.asset_id=:asset_id AND t.withdrawal=:withdrawal "
                        "AND t.oid<=:not_after_oid AND t.withdrawal_account IS NOT NULL "
                        f"AND t.deposit_account IS NOT NULL AND t.{known}=:account",
                        [(":number", data['number']), (":asset_id", JalSymbol(data['symbol_id']).asset().id()),
                         (":withdrawal", data['withdrawal']), (":not_after_oid", not_after_oid),
                         (":account", data[known])])
        return int(oid) if oid else 0

    # Money transfers into or out of 'account_id' between 'begin' and 'end', settled or not, as seen from that account:
    # [{oid, incoming, timestamp, amount}]
    @classmethod
    def money_movements(cls, account_id: int, begin: int, end: int) -> list:
        movements = []
        query = cls._exec("SELECT oid, 1, deposit_timestamp, deposit FROM transfers WHERE deposit_account=:account_id "
                          "AND symbol_id IS NULL AND deposit_timestamp>=:begin AND deposit_timestamp<=:end "
                          "UNION ALL "
                          "SELECT oid, 0, withdrawal_timestamp, withdrawal FROM transfers "
                          "WHERE withdrawal_account=:account_id AND symbol_id IS NULL "
                          "AND withdrawal_timestamp>=:begin AND withdrawal_timestamp<=:end",
                          [(":account_id", account_id), (":begin", begin), (":end", end)])
        while query.next():
            oid, incoming, timestamp, amount = cls._read_record(query)
            movements.append({'oid': int(oid), 'incoming': bool(incoming), 'timestamp': int(timestamp),
                              'amount': Decimal(amount)})
        return movements

    # oid of the money transfer that records the movement the one-ended 'data' describes, or 0 if there is none.
    # The far end may have been filled in since (by hand or by settlement), so only the known side is compared;
    # 'number' stays in the key, as it is all that tells two same-day payments of one amount apart.
    @classmethod
    def find_money_leg(cls, data: dict, not_after_oid: int = None) -> int:
        if data.get('symbol_id') is not None:
            return 0
        known = [x for x in ('withdrawal', 'deposit') if data.get(f"{x}_account") is not None]
        if len(known) != 1:
            return 0
        side = known[0]
        query = (f"SELECT oid FROM transfers WHERE symbol_id IS NULL AND {side}_account=:account "
                 f"AND {side}_timestamp=:timestamp AND {side}=:amount AND number=:number")
        params = [(":account", data[f"{side}_account"]), (":timestamp", data[f"{side}_timestamp"]),
                  (":amount", data[side]), (":number", data.get('number', ''))]
        if not_after_oid is not None:
            query += " AND oid<=:not_after_oid"
            params.append((":not_after_oid", not_after_oid))
        oid = cls._read(query + " ORDER BY oid LIMIT 1", params)
        return int(oid) if oid else 0

    # oid of the pending transfer that records the same movement as 'data' from the side 'data' completes, or 0 if
    # there is none (and 0 as well if there are several, which is not an answer but an ambiguity).
    #
    # This is the counterpart of find_by_movement() for the case that deduplication deliberately doesn't cover: a
    # record that names BOTH ends of a movement one of whose ends is already stored as unknown. The two are the same
    # movement - same transaction, same asset, same quantity - and the second one brings exactly what the first was
    # missing, so it must complete that leg instead of being stored as a transfer of its own.
    #
    # 'not_after_oid' bounds the search to legs stored by an EARLIER import, and that is what makes this safe rather
    # than merely tidy: within ONE import "A -> ?" and "A -> B" of the same transaction, asset and amount is what a
    # multisend paying two addresses looks like when only one of them could be resolved, and folding those together
    # would delete a real movement. A leg an earlier import left pending cannot be the other half of a multisend the
    # running import is writing now.
    @classmethod
    def find_pending_counterpart(cls, data: dict, not_after_oid: int) -> int:
        if not data.get('number') or not data.get('symbol_id'):
            return 0
        if data.get('withdrawal_account') is None or data.get('deposit_account') is None:
            return 0   # a record that doesn't know both ends completes nothing - it is a pending leg itself
        # The ASSET is the identity that is compared, not the listing that names it: the leg stored earlier may have
        # been recorded on another chain or in another currency, and those are two listings of one and the same thing
        # (the rule TransferSettlement follows throughout - see _movements_with_a_pending_leg).
        oid = cls._read("SELECT t.oid FROM transfers AS t JOIN asset_symbol AS s ON s.id=t.symbol_id "
                        "WHERE t.number=:number AND s.asset_id=:asset_id "
                        "AND t.withdrawal=:withdrawal AND t.oid<=:not_after_oid "
                        "AND ((t.withdrawal_account IS NULL AND t.deposit_account=:deposit_account) "
                        "OR (t.deposit_account IS NULL AND t.withdrawal_account=:withdrawal_account))",
                        [(":number", data['number']), (":asset_id", JalSymbol(data['symbol_id']).asset().id()),
                         (":withdrawal", data['withdrawal']), (":not_after_oid", not_after_oid),
                         (":withdrawal_account", data['withdrawal_account']),
                         (":deposit_account", data['deposit_account'])], check_unique=True)
        return int(oid) if oid else 0

    # Fills the end this transfer doesn't know in from 'data', a record of the same movement that names both of them,
    # and reports whether it did. The transfer stops being pending; the record 'data' describes is then stored here and
    # must not be stored again.
    #
    # Only the missing side is taken. Everything the stored leg already states is what the side that WAS known
    # reported, and this record is the other side of the same movement, which is not a better witness to it - the
    # single exception is a fee the stored leg has none of, adopted for the same reason update_fee() exists.
    def settle_with(self, data: dict) -> bool:
        if not self.is_pending():
            return False
        # 'deposit' of an asset transfer is a cost basis rather than an amount, and is left as it is unless the stored
        # leg has none at all - see TransferSettlement._merge() on what a missing one means
        deposit = self._deposit if self._deposit else Decimal(data['deposit'])
        # Across currencies it is read, and no statement states it - importers put the quantity there
        if self._asset.id() and self._crosses_currencies(data):
            deposit = Decimal('0')
        if self._has_out:
            account, timestamp = int(data['deposit_account']), int(data['deposit_timestamp'])
            if account == self._withdrawal_account.id():
                return False   # an account doesn't transfer to itself
            if self._withdrawal_timestamp > timestamp:
                logging.warning(LedgerTransaction.tr("Arrival precedes departure, transfer is left unsettled: ") + self.dump())
                return False
            # The address named the end that had no account; that end is now an account, so it has nothing left to
            # name and is dropped rather than kept as a second statement of the same thing.
            self._exec("UPDATE transfers SET deposit_account=:account, deposit_timestamp=:timestamp, "
                       "deposit=:deposit, note=:note, counterparty_address=NULL WHERE oid=:oid",
                       [(":account", account), (":timestamp", timestamp), (":deposit", deposit),
                        (":note", TransferMark.settled_note(self._note)), (":oid", self._oid)], commit=True)
        else:
            account, timestamp = int(data['withdrawal_account']), int(data['withdrawal_timestamp'])
            if account == self._deposit_account.id():
                return False
            if timestamp > self._deposit_timestamp:
                logging.warning(LedgerTransaction.tr("Arrival precedes departure, transfer is left unsettled: ") + self.dump())
                return False
            self._exec("UPDATE transfers SET withdrawal_account=:account, withdrawal_timestamp=:timestamp, "
                       "deposit=:deposit, note=:note, counterparty_address=NULL WHERE oid=:oid",
                       [(":account", account), (":timestamp", timestamp), (":deposit", deposit),
                        (":note", TransferMark.settled_note(self._note)), (":oid", self._oid)], commit=True)
        if 'fee' in data:
            self.update_fee(data['fee'], data.get('fee_account', 0), data.get('fee_symbol_id'))
        logging.info(LedgerTransaction.tr("Transfer settled by transaction hash: ") + f"{self._number}")
        return True

    # Whether the end 'data' fills in is kept in another currency than the end this pending transfer knows
    def _crosses_currencies(self, data: dict) -> bool:
        known = self._withdrawal_account if self._has_out else self._deposit_account
        other = int(data['deposit_account'] if self._has_out else data['withdrawal_account'])
        return known.currency() != jal.db.account.JalAccount(other).currency()

    # The ticker to show for a leg of pending_legs(): the text of the very listing the leg names.
    #
    # The listing, not the asset: an asset held on several chains has one ACTIVE listing per chain (see
    # JalAsset.add_symbol), so asking the ASSET for its symbol in the leg's currency answers with all of them at once
    # ("USDTUSDT"). Only a money transfer has no listing of its own - it moves the currency of its own account, which
    # is a single symbol.
    @staticmethod
    def leg_symbol(leg: dict) -> str:
        return leg['symbol'].symbol() if leg['symbol'] else leg['asset'].symbol()

    # Every transfer leg that is still unsettled as of 'timestamp'.
    #
    # This is read straight from 'transfers' and involves no ledger at all: an unsettled leg IS a row with a NULL
    # account, so the answer is exact, complete and always fresh - it cannot disagree with the operations themselves
    # and cannot go stale between ledger rebuilds. ('bridges' answers "which halves are pending" the same way.)
    #
    # Each record describes the leg from the side that IS known, and 'opart' says which side that is:
    #   Outgoing - sent from 'account_id', destination unknown: value that left an account and reached none, so it
    #              belongs to no account and is invisible in any per-account balance
    #   Incoming - arrived at 'account_id', source unknown: already counted there, but holding a cost basis of zero
    #              until the sending leg is found (see processPendingArrival)
    # 'qty' is what the leg moves: for an asset transfer both legs carry the quantity in 'withdrawal', while a money
    # transfer may convert currency and so states each side separately.
    @classmethod
    def pending_legs(cls, timestamp: int = None) -> list:
        timestamp = Setup.MAX_TIMESTAMP if timestamp is None else timestamp
        legs = []
        query = cls._exec(
            "SELECT oid, withdrawal_timestamp, deposit_timestamp, withdrawal_account, deposit_account, "
            "withdrawal, deposit, symbol_id, number, counterparty_address, note FROM transfers "
            "WHERE (withdrawal_account IS NULL OR deposit_account IS NULL) "
            "AND (CASE WHEN deposit_account IS NULL THEN withdrawal_timestamp ELSE deposit_timestamp END)<=:timestamp "
            "ORDER BY CASE WHEN deposit_account IS NULL THEN withdrawal_timestamp ELSE deposit_timestamp END, oid",
            [(":timestamp", timestamp)])
        while query.next():
            leg = cls._read_record(query, named=True)
            outgoing = not leg['deposit_account']
            symbol = JalSymbol(leg['symbol_id']) if leg['symbol_id'] else None
            account = jal.db.account.JalAccount(leg['withdrawal_account'] if outgoing else leg['deposit_account'])
            legs.append({
                'oid': int(leg['oid']),
                'opart': Transfer.Outgoing if outgoing else Transfer.Incoming,
                'timestamp': int(leg['withdrawal_timestamp'] if outgoing else leg['deposit_timestamp']),
                'account': account,
                'symbol': symbol,
                # A money transfer moves the account currency itself, which is the asset its value is measured in
                'asset': symbol.asset() if symbol else JalAsset(account.currency()),
                'qty': Decimal(leg['withdrawal'] if (symbol or outgoing) else leg['deposit']),
                'number': leg['number'],
                # The address of the unknown end, when the movement named one - what the leg says about the end it
                # is waiting for, and the only exact thing anyone knows about it
                'address': leg['counterparty_address'],
                'note': leg['note']
            })
        return legs

    # Every asset transfer that arrived with NO COST BASIS for its position to open at, as of 'timestamp'.
    #
    # 'deposit' of an asset transfer is not an amount but the cost basis the arrived asset opens at, and it is read
    # only when the two accounts are kept in different currencies (see processAssetTransfer): a basis travels with the
    # asset when they agree, and has to be restated when they don't. Nothing that records a transfer knows that
    # restatement - an import stores it as zero and a settlement asks the user (see TransferSettlement.settle_linked)
    # - so a cross-currency transfer opens its destination lots at ZERO unless somebody fills it in, and what was paid
    # for the asset is lost at the moment it crosses.
    #
    # A zero is not necessarily wrong - an asset that genuinely cost nothing has no basis to carry - which is why
    # this is a list to look through rather than a fault to report. What makes it worth keeping is that such a
    # transfer sits in no other list: it is complete, so every settlement view is done with it, and the zero surfaces
    # only as a gain when the asset is finally sold.
    #
    # Read straight from 'transfers' like pending_legs() above, and for the same reason: the answer is exact and
    # cannot go stale between ledger rebuilds.
    @classmethod
    def legs_without_cost_basis(cls, timestamp: int = None) -> list:
        timestamp = Setup.MAX_TIMESTAMP if timestamp is None else timestamp
        legs = []
        query = cls._exec(
            "SELECT t.oid, t.deposit_timestamp, t.withdrawal_account, t.deposit_account, t.withdrawal, t.symbol_id, "
            "t.number, t.note FROM transfers AS t "
            "JOIN accounts AS w ON w.id=t.withdrawal_account JOIN accounts AS d ON d.id=t.deposit_account "
            "WHERE NOT t.symbol_id IS NULL AND w.currency_id<>d.currency_id AND CAST(t.deposit AS REAL)=0 "
            "AND t.deposit_timestamp<=:timestamp ORDER BY t.deposit_timestamp, t.oid", [(":timestamp", timestamp)])
        while query.next():
            leg = cls._read_record(query, named=True)
            symbol = JalSymbol(leg['symbol_id'])
            legs.append({
                'oid': int(leg['oid']),
                'timestamp': int(leg['deposit_timestamp']),
                'from_account': jal.db.account.JalAccount(leg['withdrawal_account']),
                'to_account': jal.db.account.JalAccount(leg['deposit_account']),
                'symbol': symbol,
                'asset': symbol.asset(),
                'qty': Decimal(leg['withdrawal']),
                'number': leg['number'],
                'note': leg['note']
            })
        return legs

    # Attaches a fee to a transfer that was stored without one, and reports whether it did.
    #
    # The two sides of an on-chain transfer are not equally complete: gas is paid by the sender alone, so whichever
    # side reaches the database first may know nothing about it. Dropping the second sight of the movement would
    # then lose the gas - which consumes a real quantity of the native coin and must reach the ledger - so the fee
    # it brings is filled in instead. An existing fee is never overwritten: a transfer has one, whoever paid it.
    def update_fee(self, fee: Decimal, fee_account_id: int, fee_symbol_id) -> bool:
        if self._part_fee().amount() or not fee:
            return False
        payer = fee_account_id if fee_account_id else self._account.id()   # the fallback of FeeAccountFields
        _ = self._exec("INSERT INTO fees (operation_id, idx, account_id, symbol_id, amount, kind) "
                       "VALUES (:oid, :idx, :account, :symbol, :amount, :kind)",
                       [(":oid", self._oid),
                        (":idx", self._next_child_index("fees", "operation_id", self._oid, "idx")),
                        (":account", payer), (":symbol", fee_symbol_id if fee_symbol_id else None),
                        (":amount", fee), (":kind", FeeKind.Gas if fee_symbol_id else FeeKind.Commission)],
                       commit=True)
        self._fees = self._read_fees()
        self._fee_account = self._part_fee().account()
        self._fee_currency = JalAsset(self._fee_account.currency()).symbol()
        self._fee_account_name = self._fee_account.name()
        return True

    # Price is undefined for transfer but method is required in FIFO processing of asset transfer
    def price(self):
        return None

    def value_change(self, part_only=False) -> list:
        if self._opart == Transfer.Outgoing:
            return [-self._withdrawal]
        elif self._opart == Transfer.Incoming:
            if self._asset.id():
                return [self._withdrawal]  # amount of asset doesn't change and self._deposit contains a cost basis
            else:
                return [self._deposit]
        elif self._opart == Transfer.Fee:
            return [-self._part_fee().amount()]
        else:
            assert False, "Unknown transfer type"

    def value_currency(self) -> str:
        if self._opart == Transfer.Outgoing:
            if self._asset.id():
                return self._symbol.symbol()
            else:
                return self._withdrawal_currency
        elif self._opart == Transfer.Incoming:
            if self._asset.id():
                return self._symbol.symbol()
            else:
                return self._deposit_currency
        elif self._opart == Transfer.Fee:
            fee = self._part_fee()
            return fee.symbol().symbol() if fee.is_asset_fee() else self._fee_currency
        else:
            assert False, "Unknown transfer type"

    # One line, so one listing: the asset moved, or the currency of the account the leg belongs to. A leg with no
    # account yet (a pending transfer) names no currency either, and gets nothing.
    def value_currency_icons(self) -> list:
        if self._opart == Transfer.Outgoing:
            if self._asset.id():
                return [self._symbol.id()]
            return [JalAsset(self._withdrawal_account.currency()).listing_id()] if self._has_out else []
        elif self._opart == Transfer.Incoming:
            if self._asset.id():
                return [self._symbol.id()]
            return [JalAsset(self._deposit_account.currency()).listing_id()] if self._has_in else []
        elif self._opart == Transfer.Fee:
            if self._part_fee().is_asset_fee():
                return [self._part_fee().symbol_id()]
            # A leg with no account of its own names no currency either - and an absent line takes no icon
            return [JalAsset(self._fee_account.currency()).listing_id()] if self._fee_currency else []
        else:
            assert False, "Unknown transfer type"

    def value_total(self) -> list:
        assert self._opart in (Transfer.Outgoing, Transfer.Incoming, Transfer.Fee), "Unknown transfer type"
        # account_id() gives the account of the part being displayed, and 0 for a leg that has none yet - the totals
        # are then simply not found, which is the same "nothing to show" the helpers return for an unprocessed part
        asset = self._part_fee().asset() if self._opart == Transfer.Fee else self._asset
        if asset.id():
            amount = self._asset_total(self.account_id(), asset.id())
        else:
            amount = self._money_total(self.account_id())
        return [amount]

    def taxable(self) -> int:
        return TaxStatus.NotTaxable

    def processLedger(self, ledger):
        if self._opart == Transfer.Outgoing:
            if self._asset.id():
                self.processAssetTransfer(ledger)
            else:
                credit_taken = ledger.takeCredit(self, self._withdrawal_account.id(), self._withdrawal)
                ledger.appendTransaction(self, BookAccount.Money, -(self._withdrawal - credit_taken))
                ledger.appendTransaction(self, BookAccount.Transfers, self._withdrawal)
        elif self._opart == Transfer.Fee:
            self.processFee(ledger)
        elif self._opart == Transfer.Incoming:
            if self._asset.id():
                self.processAssetTransfer(ledger)
            else:
                credit_returned = ledger.returnCredit(self, self._deposit_account.id(), self._deposit)
                if credit_returned < self._deposit:
                    ledger.appendTransaction(self, BookAccount.Money, self._deposit - credit_returned)
                ledger.appendTransaction(self, BookAccount.Transfers, -self._deposit)
        else:
            assert False, "Unknown transfer type"

    def processAssetTransfer(self, ledger):
        transfer_amount = self._withdrawal
        if self._opart == Transfer.Outgoing:   # Withdraw asset from source account
            asset_amount = ledger.getAmount(BookAccount.Assets, self._withdrawal_account.id(), self._asset.id())
            if asset_amount < transfer_amount:   # in fields too: a sent rebasing token may realize its accrual here
                raise LedgerAssetShortage(
                    LedgerTransaction.tr("Asset amount is not enough for asset transfer processing. Date: ")
                    + f"{ts2dt(self._withdrawal_timestamp)}, Asset amount: {asset_amount}, "
                    + f"Required: {transfer_amount}, Operation: {self.dump()}",
                    self, self._withdrawal_account.id(), self._data['symbol_id'], asset_amount, transfer_amount)
            processed_qty, processed_value = self.process_lots(ledger.lots)
            processed_value = self._transit_value(processed_value, self._withdrawal_account, self._deposit_account)
            crumb = ledger.appendTransaction(self, BookAccount.Assets, -processed_qty, asset_id=self._asset.id(),
                                             value=-processed_value)
            ledger.appendTransaction(self, BookAccount.Transfers, transfer_amount, asset_id=self._asset.id(),
                                     value=processed_value - crumb)
        elif self._opart == Transfer.Incoming:
            if not self._has_out:
                self.processPendingArrival(ledger, transfer_amount)
                return
            # get initial value of withdrawn asset
            value = self._read("SELECT value FROM ledger "
                               "WHERE book_account=:book_transfers AND otype=:otype AND oid=:id",
                               [(":book_transfers", BookAccount.Transfers), (":otype", self._otype),
                                (":id", self._oid)], check_unique=True)
            if not value:
                raise LedgerError(LedgerTransaction.tr("Asset withdrawal not found for transfer.") + f" Operation:  {self.dump()}")
            transfer_value = self.process_lots(ledger.lots, parked=Decimal(value))
            ledger.appendTransaction(self, BookAccount.Transfers, -transfer_amount, asset_id=self._asset.id(), value=-transfer_value)
            ledger.appendTransaction(self, BookAccount.Assets, transfer_amount, asset_id=self._asset.id(), value=transfer_value)
        else:
            assert False, "Unknown transfer type for asset transfer"

    # The sending leg closes the lots at basis: (qty, basis). The arriving leg re-opens them and returns their value;
    # an arrival from an unknown source opens a lot at zero.
    def process_lots(self, engine, parked=None):
        if self.is_fee_row():
            return super().process_lots(engine)
        if not self._asset.id():
            return None
        transfer_amount = self._withdrawal
        if self._opart == Transfer.Outgoing:
            processed_qty, processed_value = engine.carry_out(self._account, self._asset, self, transfer_amount)
            if processed_qty < transfer_amount:
                raise LedgerError(LedgerTransaction.tr("Processed asset amount is less than transfer amount. Date: ")
                                  + f"{ts2dt(self._withdrawal_timestamp)}, Processed amount: {processed_qty}, "
                                  + f"Required: {transfer_amount}, Operation: {self.dump()}")
            engine.park(self, processed_value)
            return processed_qty, processed_value
        if not self._has_out:
            engine.acquire(self._deposit_account, self._asset, self, Decimal('0'), transfer_amount)
            return Decimal('0')
        parked = engine.parked(self) if parked is None else parked
        transfer_trades = engine.carried(self, self._account, self._asset)
        # A zero withdrawn value is treated like the same-currency case: there is no rate that rescales zero to
        # the destination value, and a zero-cost lot stays zero-cost whatever it is multiplied by. This happens
        # when the asset was received with its cost basis left to be filled in later (e.g. a fetched transfer),
        # and without this guard a single unfilled cost basis divides by zero and aborts the whole ledger rebuild.
        if self._withdrawal_account.currency() == self._deposit_account.currency() or parked == 0:
            # A transfer moves a quantity without changing it, so each lot arrives holding exactly what left
            engine.carry_in(transfer_trades, self._deposit_account, self._asset, self)
            return parked
        rate = self._deposit / parked
        engine.carry_in(transfer_trades, self._deposit_account, self._asset, self, fx_factor=rate)
        return self._deposit

    # An asset that arrived from a source that is still unknown. There is no sending leg, so there is neither a value
    # parked in the Transfers book to drain nor a closed deal whose lots could be carried over - the position is
    # opened here instead, at ZERO cost basis. That is the same treatment the zero-value branch of the settled path
    # above already gives an asset "received with its cost basis left to be filled in later"; without it an unmatched
    # arrival would abort the whole ledger rebuild on "Asset withdrawal not found".
    #
    # Zero is deliberately not a guess: it keeps the whole of a later disposal as profit rather than understating it,
    # and it is corrected the moment the transfer is settled and its source leg supplies the real basis. The negative
    # Transfers entry is what makes the arrival visible as in-transit value of its own (the transfer
    # settlement invariant: positive = sent but not arrived, negative = arrived from an unknown source), so a settled
    # pair cancels exactly.
    def processPendingArrival(self, ledger, transfer_amount):
        self.process_lots(ledger.lots)
        ledger.appendTransaction(self, BookAccount.Transfers, -transfer_amount, asset_id=self._asset.id(), value=Decimal('0'))
        ledger.appendTransaction(self, BookAccount.Assets, transfer_amount, asset_id=self._asset.id(), value=Decimal('0'))


# ----------------------------------------------------------------------------------------------------------------------
class CorporateAction(LedgerTransaction):
    Merger = CorporateActionType.Merger
    SpinOff = CorporateActionType.SpinOff
    SymbolChange = CorporateActionType.SymbolChange
    Split = CorporateActionType.Split
    Delisting = CorporateActionType.Delisting
    WriteOff = CorporateActionType.WriteOff
    NoResults = (Delisting, WriteOff)   # the position vanishes, its cost becomes a loss
    _db_table = "asset_actions"
    _otype = LedgerTransaction.CorporateAction
    LedgerRank = 3
    _db_fields = {
        "timestamp": {"type": int, "mandatory": True, "validation": True},
        "timestamp_day_only": {"type": bool, "mandatory": False, "validation": False},
        "number": {"type": str, "mandatory": False, "validation": True, "default": ''},
        "account_id": {"type": int, "mandatory": True, "validation": True},
        "type": {"type": int, "mandatory": True, "validation": True},
        "symbol_id": {"type": int, "mandatory": True, "validation": True},
        "qty": {"type": Decimal, "mandatory": True, "validation": True},
        "note": {"type": str, "mandatory": False, "validation": False},
        "outcome": {
            "mandatory": True, "validation": False, "children": True,
            "child_table": "asset_action_results", "child_pid": "action_id",
            "child_fields": {
                "action_id": {"type": int, "mandatory": True, "validation": False},
                "symbol_id": {"type": int, "mandatory": True, "validation": False},
                "qty": {"type": Decimal, "mandatory": True, "validation": False},
                "value_share": {"type": Decimal, "mandatory": True, "validation": False},
                "keep_date": {"type": int, "mandatory": False, "validation": False}
            }
        }
    }

    @classmethod
    def subtype_names(cls) -> dict:
        return {
            CorporateAction.NA: LedgerTransaction.tr("UNDEFINED"),
            CorporateAction.SymbolChange: LedgerTransaction.tr("Symbol change"),
            CorporateAction.Split: LedgerTransaction.tr("Split"),
            CorporateAction.SpinOff: LedgerTransaction.tr("Spin-off"),
            CorporateAction.Merger: LedgerTransaction.tr("Merger"),
            CorporateAction.Delisting: LedgerTransaction.tr("Delisting"),
            CorporateAction.WriteOff: LedgerTransaction.tr("Write-off")
        }

    def __init__(self, oid=None):
        if type(oid) == dict:   # a result without an explicit choice gets the rule's default
            for result in oid.get('outcome', []):
                result.setdefault('keep_date', int(self.keeps_date(oid['type'], oid['symbol_id'], result['symbol_id'])))
        icons = {
            CorporateAction.NA: JalIcon.NONE,
            CorporateAction.Merger: JalIcon.MERGER,
            CorporateAction.SpinOff: JalIcon.SPINOFF,
            CorporateAction.Split: JalIcon.SPLIT,
            CorporateAction.SymbolChange:  JalIcon.SYMBOL_CHANGE,
            CorporateAction.Delisting: JalIcon.DELISTING,
            CorporateAction.WriteOff: JalIcon.WRITE_OFF
        }
        self.names = self.subtype_names()
        super().__init__(oid)
        self._data = self._read("SELECT a.type, a.timestamp, a.timestamp_day_only, a.number, a.account_id, "
                                "a.qty, a.symbol_id, a.note "
                                "FROM asset_actions AS a WHERE a.oid=:oid",
                                [(":oid", self._oid)], named=True)
        if self._data is None:
            raise IndexError(LedgerTransaction.NoOpException)
        results_query = self._exec("SELECT s.asset_id, r.symbol_id, r.qty, r.value_share, r.keep_date "
                                   "FROM asset_action_results AS r "
                                   "LEFT JOIN asset_symbol AS s ON r.symbol_id=s.id WHERE action_id=:oid",
                                   [(":oid", self._oid)])
        self._results = []
        while results_query.next():
            self._results.append(self._read_record(results_query, named=True, cast=[int, int, Decimal, Decimal, int]))
        self._view_rows = len(self._results) + 1
        self._subtype = self._data['type']
        self._oname = self.names[self._subtype]
        if self._subtype == CorporateAction.SpinOff or self._view_rows < 2:
            self._view_rows = 2
        self._icon = JalIcon[icons[self._subtype]]
        self._timestamp = self._data['timestamp']
        self._timestamp_day_only = bool(self._data['timestamp_day_only'])
        self._account = jal.db.account.JalAccount(self._data['account_id'])
        self._account_name = self._account.name()
        self._account_currency = JalAsset(self._account.currency()).symbol()
        self._reconciled = self._account.reconciled_at() >= self._timestamp
        self._symbol = JalSymbol(self._data['symbol_id'])
        self._asset = self._symbol.asset()
        self._qty = Decimal(self._data['qty'])
        self._number = self._data['number']
        self._note = self._data['note']
        self._broker = self._account.organization()

    # A result keeps the original purchase date for a split, a symbol change and the action's own
    # asset; a spun-off company or a merger result is acquired at the action's date
    @staticmethod
    def keeps_date(action_type: int, symbol_id: int, result_symbol_id: int) -> bool:
        if action_type in (CorporateAction.Split, CorporateAction.SymbolChange):
            return True
        return JalSymbol(result_symbol_id).asset().id() == JalSymbol(symbol_id).asset().id()

    # Settlement returns timestamp as corporate action happens immediately in Jal
    def settlement(self) -> int:
        return self._timestamp

    def description(self, part_only=False) -> str:
        description = self.names[self._subtype]
        if self._note:
            description += ": " + self._note
        for result in self._results:
            if self._subtype == CorporateAction.SpinOff and result['asset_id'] == self._asset.id():
                continue   # Don't display initial asset in list
            description += "\n" + JalAsset(result['asset_id']).name()
            if result['value_share'] < Decimal('1.0'):
                description += f" ({result['value_share'] * Decimal('100')} %)"
        return description

    def value_change(self, part_only=False) -> list:
        result = []
        if self._subtype != CorporateAction.SpinOff:
            result.append(Decimal(-self._qty))
        result += [x['qty'] for x in self._results]
        if len(result) == 1:  # Need to feed at least 2 lines
            result.append(None)
        return result

    def value_currency(self) -> str:
        if self._subtype != CorporateAction.SpinOff:
            symbol = f"{self._symbol.symbol()}\n"
        else:
            symbol = ""
        for x in self._results:
            symbol += f"{JalSymbol(x['symbol_id']).symbol()}\n"
        return symbol[:-1]  # Crop ending line break

    def value_currency_icons(self) -> list:
        icons = [] if self._subtype == CorporateAction.SpinOff else [self._symbol.id()]
        return icons + [x['symbol_id'] for x in self._results]

    def value_total(self) -> list:
        if self._subtype == CorporateAction.SpinOff:
            balance = []
        elif self._subtype == CorporateAction.Split:
            balance = [Decimal('0')]
        else:
            balance = [self._account.get_asset_amount(self._timestamp, self._asset.id())]
        for asset_id in [x['asset_id'] for x in self._results]:
            balance.append(self._account.get_asset_amount(self._timestamp, asset_id))
        return balance  # Crop ending line break

    def qty(self) -> Decimal:
        return self._qty

    # The results as asset_action_results rows: {'asset_id', 'symbol_id', 'qty', 'value_share', 'keep_date'}
    def results(self) -> list:
        return self._results

    # True if one of the results is money in the account's currency
    def pays_cash(self) -> bool:
        return any(x['asset_id'] == self._account.currency() for x in self._results)

    # Price is undefined for corporate action but method is required in FIFO processing
    def price(self):
        return None

    # Returns a list of all results of corporate action. Elements are {"asset_id, qty, value_share}
    def get_results(self) -> list:
        return self._results

    # Sets value_share for the result of corporate action that corresponds to given asset (used by tests only)
    def set_result_share(self, asset, share: Decimal) -> None:
        out = [x for x in self._results if x['asset_id'] == asset.id()]
        if len(out) == 1:
            self._exec("UPDATE asset_action_results SET value_share=:share WHERE action_id=:action_id AND symbol_id=:symbol_id",
                       [(":share", format_decimal(share)), (":action_id", self._oid), (":symbol_id", out[0]['symbol_id'])])
            out[0]['value_share'] = format_decimal(share)
        else:
            raise LedgerError(LedgerTransaction.tr("Asset isn't a part of corporate action results: ") + f"{asset.name()}")

    # Returns a list {"timestamp", "amount", "note"} that represents payments out of corporate actions to given account
    # in given account currency
    @classmethod
    def get_payments(cls, account) -> list:
        payments = []
        query = cls._exec("SELECT a.oid, a.timestamp, a.timestamp_day_only, r.qty, a.note FROM asset_actions AS a "
                          "LEFT JOIN asset_action_results AS r ON r.action_id=a.oid "
                          "LEFT JOIN asset_symbol AS s ON r.symbol_id=s.id "
                          "WHERE a.account_id=:account_id AND s.asset_id=:account_currency",
                          [(":account_id", account.id()), (":account_currency", account.currency())])
        while query.next():
            oid, timestamp, day_only, amount, note = cls._read_record(query, cast=[int, int, bool, Decimal, str])
            payments.append({"oid": oid, "timestamp": timestamp, "day_only": day_only, "amount": amount, "note": note})
        return payments

    # A short position is carried over by a split and by a symbol change only, and it has to stay short
    def _verify_short_position_action(self) -> None:
        if self._subtype not in (CorporateAction.Split, CorporateAction.SymbolChange):
            raise LedgerError(LedgerTransaction.tr("Corporate action of this type isn't supported for a short position. Date: ")
                              + f"{ts2dt(self._timestamp)}, Operation: {self.dump()}")
        if any(x['qty'] >= Decimal('0') for x in self._results):
            raise LedgerError(LedgerTransaction.tr("Corporate action on a short position has to result in a short position. Date: ")
                              + f"{ts2dt(self._timestamp)}, Operation: {self.dump()}")

    # A result that keeps the lot running is no event, one that ends it is - a new stock, cash.
    # A lost position (delisting, write-off) is no event: no tax rule realizes that loss
    def _results_tax_status(self) -> int:
        if any(not x['keep_date'] for x in self._results):
            return TaxStatus.Taxable
        return TaxStatus.NotTaxable

    TaxStatusBySubtype = {
        Merger: _results_tax_status,
        SpinOff: _results_tax_status,
        SymbolChange: _results_tax_status,
        Split: _results_tax_status,
        Delisting: TaxStatus.NotTaxable,
        WriteOff: TaxStatus.NotTaxable
    }

    def taxable(self) -> int:
        return self._subtype_tax_status()

    def processLedger(self, ledger):
        if self._subtype == CorporateAction.NA:
            raise LedgerError(LedgerTransaction.tr("Corporate action type isn't defined. Date: ") \
                  + f"{ts2dt(self._timestamp)}, " + f"{self._account.name()} - {self._symbol.symbol()}")
        # Get asset amount accumulated before current operation
        asset_amount = ledger.getAmount(BookAccount.Assets, self._account.id(), self._asset.id())
        # An action with a negative quantity is an action on a short position: every quantity and value is mirrored
        sign = Decimal('-1') if self._qty < Decimal('0') else Decimal('1')
        if sign < Decimal('0'):
            self._verify_short_position_action()
        if sign * asset_amount < sign * self._qty:
            raise LedgerError(LedgerTransaction.tr("Asset amount is not enough for corporate action processing. Date: ")
                              + f"{ts2dt(self._timestamp)}, "
                              + f"Asset amount: {asset_amount}, Operation: {self.dump()}")
        if sign * asset_amount > sign * self._qty:
            raise LedgerError(LedgerTransaction.tr("Unhandled case: Corporate action covers not full open position. Date: ")
                              + f"{ts2dt(self._timestamp)}, "
                              + f"Asset amount: {asset_amount}, Operation: {self.dump()}")
        # Calculate total asset allocation after corporate action and verify it equals 100%
        allocation = Decimal('0') + sum([x['value_share'] for x in self._results])
        if self._subtype not in CorporateAction.NoResults and allocation != Decimal('1.0'):
            raise LedgerError(LedgerTransaction.tr("Results value of corporate action doesn't match 100% of initial asset value. ")
                              + f"Date: {ts2dt(self._timestamp)}, Asset amount: {asset_amount}, "
                              + f"Distributed: {100.0 * float(allocation)}%, Operation: {self.dump()}")
        processed_qty, processed_value = self.process_lots(ledger.lots)
        # Withdraw value with old quantity of old asset
        crumb = ledger.appendTransaction(self, BookAccount.Assets, -sign * processed_qty, asset_id=self._asset.id(),
                                         value=-sign * processed_value)
        if self._subtype in CorporateAction.NoResults:  # Map value to costs and exit - nothing more to process
            category = PredefinedCategory.Losses if self._subtype == CorporateAction.WriteOff else PredefinedCategory.Profit
            ledger.appendTransaction(self, BookAccount.Costs, processed_value - crumb, category=category,
                                     peer=self._broker)
            return
        crumb_taker = [x for x in self._results if JalSymbol(x['symbol_id']).asset().type() != PredefinedAsset.Money][-1:]
        for result in self._results:
            asset = JalSymbol(result['symbol_id']).asset()
            qty = Decimal(result['qty'])
            value = ledger.lots.policy.action_result(self, result).share * processed_value
            if crumb_taker and result is crumb_taker[0]:   # the last asset result takes the rounding crumb
                value -= sign * crumb
            if asset.type() == PredefinedAsset.Money:
                ledger.appendTransaction(self, BookAccount.Money, qty)
                ledger.appendTransaction(self, BookAccount.Incomes, -qty, category=PredefinedCategory.Interest, peer=self._broker)
            else:
                ledger.appendTransaction(self, BookAccount.Assets, qty, asset_id=asset.id(), value=sign * value)

    # The lot half of a corporate action: the position closes at basis and every asset result re-opens its lots,
    # with the share of their cost and the date the policy gives it. Returns the quantity closed and its basis.
    def process_lots(self, engine, parked=None):
        processed_qty, processed_value = engine.carry_out(self._account, self._asset, self, self._qty)
        if self._subtype in CorporateAction.NoResults:
            return processed_qty, processed_value
        closed_trades = engine.carried(self, self._account, self._asset)
        for result in self._results:
            asset = JalSymbol(result['symbol_id']).asset()
            if asset.type() == PredefinedAsset.Money:
                continue
            qty = Decimal(result['qty'])
            treatment = engine.policy.action_result(self, result)
            if treatment.basis == jal.db.basis_policy.Basis.DISPOSAL:   # its share of each lot sold at the value
                if treatment.value is None:
                    raise ValueError("A corporate action result can't be realized without a value")
                engine.realize(closed_trades, self._account, self._asset, self, treatment.share, treatment.value,
                               abs(qty))
                engine.acquire(self._account, asset, self, treatment.value / abs(qty), abs(qty))
                continue
            # The quantity the action produced is allocated over the lots it carries over, so they add up to it
            # exactly; their price keeps the coefficient that preserves the value of each lot.
            acquired = None if treatment.clock == jal.db.basis_policy.Clock.KEEP else self._timestamp
            engine.carry_in(closed_trades, self._account, asset, self, qty=abs(qty),
                            price_factor=treatment.share * self._qty / qty, acquired=acquired)
        return processed_qty, processed_value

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


# ----------------------------------------------------------------------------------------------------------------------
# An on-chain event that moved no value at all: a token approval, a transaction that reverted, a command to a position,
# a call that asked for nothing. Gas is spent by an EVENT, so the operation is the event and the gas is a fee of it -
# these were stored the other way round until now, as a payment whose amount was the coin burned and whose description
# was a translated sentence about what had happened, so nothing about the event could be counted or queried.
#
# It has no value leg. Its base part posts NOTHING to the ledger and is kept all the same: it gives the event a line
# of its own to be named on, with its cost beneath it, and it lets the sequence, the editors and the reports treat a
# chain action like any other operation instead of special-casing a one-part one.
#
# 'symbol_id' is the SUBJECT - the token an approval was granted for - and not the coin that was spent, which is named
# by the fee row. It is NULL whenever JAL doesn't already know that asset: a wallet phished into approving a scam token
# keeps a full record of what happened (the address goes into the note) without the token entering the asset list.
class ChainAction(FeeCarrier, LedgerTransaction):
    Authorization = 1      # A right was granted to a contract - an ERC-20 'approve', an operator toggled on
    FailedTransaction = 2  # It reverted: the only one of these where the gas bought nothing at all
    PositionCommand = 3    # A lifecycle command on a position that moves nothing by itself - a cooldown, an unstake
    NoOp = 4               # It did what it was asked and what it was asked moved nothing - a claim that claimed zero
    ContractCall = 5       # Something finer is not known; what the importer can't yet tell apart lands here
    # Native coin locked as the rent of a token account. Not consumed the way gas is - it is returned in full if that
    # account is ever closed - so its cost row is told apart by FeeKind.Rent and it stays an operation of its own
    # rather than becoming a second fee of the send that caused it (see AssetIncome.TokenRentReturn for the other side).
    TokenAccountRent = 6

    Whole = 0    # The event itself. It posts nothing - what it cost is the fee part below
    # The part the fee is drawn and posted as. 3 like every other half of the payment family, where 1 and 2 are the
    # value and the tax - this class has neither, and one numbering across the three is worth more than a free number.
    Fee = 3
    PART_FEE = Fee
    AssetFeeOnly = True    # Gas and rent are paid in a coin of the chain; a cost naming no asset is a data error

    @classmethod
    def sequence_parts(cls) -> str:
        return (f"SELECT oid AS oid, {cls.Whole} AS opart, timestamp AS timestamp, account_id AS account_id "
                "FROM chain_actions "
                "UNION ALL " + cls.fee_parts("timestamp"))

    _db_table = "chain_actions"
    _otype = LedgerTransaction.ChainAction
    LedgerRank = 2    # The rank the whole payment family shares - three tables, one place in the processing order
    # What identifies one: the transaction it happened in, on the account that signed it. 'type' is deliberately NOT
    # part of it - the importer recognises two of the six events today and will be taught the rest, and a finer answer
    # to "what was this" must not make a second copy of a record that is already stored.
    _db_fields = {
        "timestamp": {"type": int, "mandatory": True, "validation": True},
        "timestamp_day_only": {"type": bool, "mandatory": False, "validation": False},
        "number": {"type": str, "mandatory": False, "validation": True, "default": '', "matches_empty": True},
        "type": {"type": int, "mandatory": True, "validation": False},
        "account_id": {"type": int, "mandatory": True, "validation": True},
        "symbol_id": {"type": int, "mandatory": False, "validation": False, "default": None},
        "note": {"type": str, "mandatory": False, "validation": False},
        **FeeCarrier.FEE_CHILD
    }
    FeeFields = {'fee': 'amount', 'fee_symbol_id': 'symbol_id', 'fee_account': 'account_id', 'fee_kind': 'kind'}
    FeeAccountFields = ('account_id',)

    @classmethod
    def subtype_names(cls) -> dict:
        return {
            ChainAction.NA: LedgerTransaction.tr("UNDEFINED"),
            ChainAction.Authorization: LedgerTransaction.tr("Authorization"),
            ChainAction.FailedTransaction: LedgerTransaction.tr("Failed transaction"),
            ChainAction.PositionCommand: LedgerTransaction.tr("Position command"),
            ChainAction.NoOp: LedgerTransaction.tr("No-op"),
            ChainAction.ContractCall: LedgerTransaction.tr("Contract call"),
            ChainAction.TokenAccountRent: LedgerTransaction.tr("Token account rent")
        }

    def __init__(self, oid=None, opart=Whole):
        icons = {
            ChainAction.Authorization: JalIcon.GAS_FEE,
            ChainAction.FailedTransaction: JalIcon.GAS_FEE,
            ChainAction.PositionCommand: JalIcon.GAS_FEE,
            ChainAction.NoOp: JalIcon.GAS_FEE,
            ChainAction.ContractCall: JalIcon.GAS_FEE,
            ChainAction.TokenAccountRent: JalIcon.TOKEN_RENT
        }
        self.names = self.subtype_names()
        super().__init__(oid)
        self._opart = ChainAction.Fee if opart == ChainAction.Fee else ChainAction.Whole
        self._data = self._read("SELECT type, timestamp, timestamp_day_only, number, account_id, symbol_id, note "
                                "FROM chain_actions WHERE oid=:oid", [(":oid", self._oid)], named=True)
        if self._data is None:
            raise IndexError(LedgerTransaction.NoOpException)
        self._subtype = self._data['type']
        self._timestamp = self._data['timestamp']
        self._timestamp_day_only = bool(self._data['timestamp_day_only'])
        self._account = jal.db.account.JalAccount(self._data['account_id'])
        self._number = self._data['number']
        self._note = self._data['note']
        # The event names itself on the first line and describes itself on the second, the way every operation that
        # carries a transaction hash does; its cost is a row of its own and needs one line.
        self._view_rows = 1 if opart == ChainAction.Fee else 2
        self._fees = self._read_fees()
        is_fee = self.is_fee_row()
        if is_fee:   # The cost is charged in its own coin, on the account that bore it - it names both
            self._account = self._part_fee().account()
            self._symbol = self._part_fee().symbol()
        else:
            self._symbol = JalSymbol(self._data['symbol_id']) if self._data['symbol_id'] else JalSymbol()
        self._asset = self._symbol.asset()
        self._account_name = self._account.name()
        self._account_currency = JalAsset(self._account.currency()).symbol()
        self._icon = JalIcon[self.fee_icon() if is_fee else icons[self._subtype]]
        self._oname = self._charge_name() if is_fee else self.names[self._subtype]
        self._peer_id = self._account.organization()
        self._reconciled = self._account.reconciled_at() >= self._timestamp

    # A chain action happens in one transaction, at one moment
    def settlement(self) -> int:
        return self._timestamp

    def qty(self) -> Decimal:
        return self._part_fee().amount() if self.is_fee_row() else Decimal('0')

    def price(self):
        return None

    def note(self) -> str:
        return self._note

    # The event failed, so what it was trying to do never happened - the description is struck through and the cost
    # is not. The intent failed; the gas did not come back.
    def is_failed(self) -> bool:
        return self._subtype == ChainAction.FailedTransaction and not self.is_fee_row()

    # What the event cost, named by what sort of charge it is. It does not repeat the event - the row above says
    # that - and a rent is deliberately not called a fee: it is locked rather than consumed.
    def _charge_name(self) -> str:
        return {FeeKind.Rent: LedgerTransaction.tr("Rent")}.get(self._part_fee().kind(), LedgerTransaction.tr("Gas"))

    def description(self, part_only=False) -> str:
        if self.is_fee_row():
            return self._charge_name()
        return self.names[self._subtype] + "\n" + (self._note if self._note else '')

    # The event moves nothing, and saying so with a zero is the point of the part: a cost happened and no value did
    def value_change(self, part_only=False) -> list:
        return [-self._part_fee().amount()] if self.is_fee_row() else [Decimal('0')]

    # ... and a part that changes no balance has none to state
    def value_total(self) -> list:
        if self.is_fee_row():
            return [self._asset_total(self._account.id(), self._part_fee().asset().id())]
        return [None]

    def value_currency(self) -> str:
        return self._part_fee().symbol().symbol() if self.is_fee_row() else ''

    def value_currency_icons(self) -> list:
        return [self._part_fee().symbol_id()] if self.is_fee_row() else []

    TaxStatusBySubtype = {
        Authorization: TaxStatus.NotTaxable,
        FailedTransaction: TaxStatus.NotTaxable,
        PositionCommand: TaxStatus.NotTaxable,
        NoOp: TaxStatus.NotTaxable,
        ContractCall: TaxStatus.NotTaxable,
        TokenAccountRent: TaxStatus.NotTaxable
    }

    def taxable(self) -> int:
        return self._subtype_tax_status()

    def processLedger(self, ledger):
        if self.is_fee_row():
            self.processFee(ledger)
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
