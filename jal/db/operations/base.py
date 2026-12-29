from decimal import Decimal
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon
from jal.constants import BookAccount, PredefinedCategory
from jal.db.db import JalDB
import jal.db.account
import jal.db.operations
import jal.db.portfolio
from jal.db.asset import JalAsset
from jal.db.symbol import JalSymbol
from jal.db.display_format import ts2d, ts2dt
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
        operations = jal.db.operations
        return [operations.IncomeSpending, operations.AssetPayment, operations.AssetIncome, operations.Trade,
                operations.Transfer, operations.CorporateAction, operations.Conversion, operations.Swap,
                operations.Bridge, operations.ChainAction, operations.OpeningBalance]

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

    # The class that handles operations of the given type
    @staticmethod
    def _class_of(operation_type: int):
        for operation_class in LedgerTransaction.operation_classes():
            if operation_class._otype == operation_type:
                return operation_class
        raise ValueError(f"Unknown operation type: {operation_type}")

    @staticmethod
    def get_operation(operation_type, oid, opart=0):
        return LedgerTransaction._class_of(operation_type)(oid, opart=opart)

    # 'duplicate_before' bounds the "is this operation stored already" check to operations stored earlier than it -
    # see JalDB.locate_operation(). A trade and a transfer take it, because their importers compute the boundary of
    # the running import; another operation type adopts it by threading the same parameter through its constructor.
    @staticmethod
    def create_new(operation_type, operation_data, duplicate_before=None):
        assert duplicate_before is None or operation_type in (LedgerTransaction.Trade, LedgerTransaction.Transfer), \
            "Bounded duplicate check is implemented for trades and transfers only"
        operation_class = LedgerTransaction._class_of(operation_type)
        if operation_type == LedgerTransaction.Trade:
            return operation_class(operation_data, duplicate_before=duplicate_before)
        if operation_type == LedgerTransaction.Transfer:
            return operation_class(operation_data, operation_class.Outgoing, duplicate_before=duplicate_before)
        return operation_class(operation_data)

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
        operation_class = self._class_of(operation_type)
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
# Market value of an exchange in 'currency_id': the disposed asset's quote, or the acquired asset's if the disposed one
# has none; None if neither is quoted
def exchange_value(out_asset, out_qty: Decimal, out_timestamp: int, in_asset, in_qty: Decimal, in_timestamp: int,
                   currency_id: int):
    _, price = out_asset.quote(out_timestamp, currency_id)
    if price != Decimal('0'):
        return price * out_qty
    _, price = in_asset.quote(in_timestamp, currency_id)
    return None if price == Decimal('0') else price * in_qty
