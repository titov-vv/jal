from decimal import Decimal
from jal.constants import BookAccount, PredefinedCategory, PredefinedAsset, CorporateActionType
from jal.db.helpers import format_decimal
import jal.db.account
import jal.db.basis_policy
from jal.db.asset import JalAsset
from jal.db.symbol import JalSymbol
from jal.db.display_format import ts2dt
from jal.widgets.icons import JalIcon
from jal.db.operations.base import LedgerError, TaxStatus, LedgerTransaction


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

    def __init__(self, oid=None, opart=None):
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
