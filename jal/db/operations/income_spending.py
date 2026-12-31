import logging
from collections import defaultdict
from decimal import Decimal
from jal.constants import BookAccount, PredefinedCategory
import jal.db.account
from jal.db.asset import JalAsset
from jal.db.operations.base import TaxStatus, LedgerTransaction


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
            self._oname = LedgerTransaction.tr("Spending")
        else:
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

    # The note of the last operation of the seller whose document has the 'number', '' if there is none. Numbers of one
    # seller begin with the same tax number, or till in Russia: 'NIF:FS 001/123'
    @classmethod
    def last_note_of_seller(cls, number: str) -> str:
        seller, colon, _ = number.partition(':')
        if not seller or not colon:
            return ''
        return cls._read("SELECT note FROM actions WHERE substr(number, 1, length(:seller))=:seller "
                         "ORDER BY timestamp DESC, oid DESC LIMIT 1", [(":seller", seller + colon)]) or ''

    # The operation of a document by the number printed on it, which lacks the tax number of the shop, and a time less
    # than a day away; 0 if there is none
    @classmethod
    def find_by_printed_number(cls, number: str, timestamp: int) -> int:
        if not number:
            return 0
        oid = cls._read("SELECT oid FROM actions WHERE substr(number, instr(number, ':') + 1)=:number "
                        "AND ABS(timestamp - :timestamp) < 86400",
                        [(":number", number), (":timestamp", timestamp)])
        return int(oid) if oid else 0

    # The operation of this total, spent or got back, that is the closest to the time and not more than 'distance'
    # seconds away from it, on any account; 0 if there is none. 'unnumbered' skips those with a document number.
    @classmethod
    def find_by_amount(cls, amount: Decimal, timestamp: int, distance: int, unnumbered: bool = False) -> int:
        rows = cls._read_to_list("SELECT a.oid, a.timestamp, d.amount FROM actions AS a "
                                 "JOIN action_details AS d ON d.pid=a.oid "
                                 "WHERE ABS(a.timestamp - :timestamp) <= :distance AND (a.number='' OR :any=1)",
                                 [(":timestamp", timestamp), (":distance", distance), (":any", int(not unnumbered))],
                                 cast=[int, int, Decimal])
        totals = defaultdict(Decimal)
        for oid, moment, value in rows:
            totals[(abs(moment - timestamp), oid)] += value
        return min((x for x, total in totals.items() if total == amount), default=(0, 0))[1]

    # Every amount the account has in the category, as (timestamp, amount)
    @classmethod
    def category_amounts(cls, account_id: int, category_id: int) -> list:
        return cls._read_to_list("SELECT a.timestamp, d.amount FROM actions AS a JOIN action_details AS d ON d.pid=a.oid "
                                 "WHERE a.account_id=:account_id AND d.category_id=:category",
                                 [(":account_id", account_id), (":category", category_id)], cast=[int, Decimal])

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
