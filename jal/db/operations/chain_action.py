from decimal import Decimal
import jal.db.account
from jal.db.asset import JalAsset
from jal.db.symbol import JalSymbol
from jal.widgets.icons import JalIcon
from jal.db.operations.base import TaxStatus, LedgerTransaction
from jal.db.operations.fees import FeeKind, FeeCarrier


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
