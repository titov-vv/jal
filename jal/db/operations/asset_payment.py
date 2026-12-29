import logging
from decimal import Decimal
from jal.constants import BookAccount, PredefinedCategory
from jal.db.helpers import format_decimal
import jal.db.account
from jal.db.asset import JalAsset
from jal.db.symbol import JalSymbol
from jal.db.display_format import ts2d
from jal.widgets.icons import JalIcon
from jal.db.operations.base import LedgerError, TaxStatus, LedgerTransaction
from jal.db.operations.fees import FeeCarrier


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
