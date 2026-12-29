from decimal import Decimal
from jal.constants import BookAccount, PredefinedCategory
from jal.db.db import JalDB
from jal.db.asset import JalAsset
from jal.db.operations import IncomeSpending


class JalCategory(JalDB):
    def __init__(self, id: int = 0):
        super().__init__()
        self._id = id
        self._data = self._read("SELECT pid, name FROM categories WHERE id=:category_id",
                                [(":category_id", self._id)], named=True)
        self._pid = self._data['pid'] if self._data is not None else 0
        self._name = self._data['name'] if self._data is not None else None

    def id(self) -> int:
        return self._id

    def parent_id(self) -> int:
        return self._pid

    def name(self) -> str:
        return self._name

    # Returns True if it is a predefined category (that can't be removed)
    def is_predefined(self) -> bool:
        return self._id in PredefinedCategory()

    # Names the first predefined element found below this one, '' if there is none
    def predefined_inside(self) -> str:
        query = self._exec("WITH RECURSIVE tree(id) AS (SELECT id FROM categories WHERE pid=:id "
                           "UNION SELECT x.id FROM categories x JOIN tree ON x.pid=tree.id) SELECT id FROM tree",
                           [(":id", self._id)])
        while query.next():
            child = JalCategory(self._read_record(query, cast=[int]))
            if child.is_predefined():
                return child.name()
        return ''

    # The sign its amounts usually have: 1 for money coming in, -1 for money going out, 0 if it can't be told
    def usual_sign(self) -> int:
        if self._id == PredefinedCategory.Discounts:   # reduces a spending, though it belongs to them
            return 1
        query = self._exec("WITH RECURSIVE up(id, pid) AS (SELECT id, pid FROM categories WHERE id=:id "
                           "UNION SELECT c.id, c.pid FROM categories c JOIN up ON c.id=up.pid) SELECT id FROM up",
                           [(":id", self._id)])
        signs = {PredefinedCategory.Income: 1, PredefinedCategory.Profits: 1, PredefinedCategory.Spending: -1}
        while query.next():
            if sign := signs.get(self._read_record(query, cast=[int]), 0):
                return sign
        return 0

    # Number of operations that have lines with the category or any of its sub-categories
    def operations_count(self) -> int:
        return self._read("WITH RECURSIVE tree(id) AS (SELECT :id UNION SELECT c.id FROM categories c JOIN tree ON c.pid=tree.id) "
                          "SELECT COUNT(DISTINCT pid) FROM action_details WHERE category_id IN (SELECT id FROM tree)",
                          [(":id", self._id)])

    # Returns a list of JalCategory objects that represent child categories of the current category
    def get_child_categories(self) -> list:
        children = []   # Not equal 0 because it is ID of root category
        query = self._exec("SELECT id FROM categories WHERE pid=:category_id AND id<>0", [(":category_id", self._id)])
        while query.next():
            children.append(JalCategory(self._read_record(query)))
        return children

    # Calculates overall turnover in ledger for the category between begin and end timestamps in given currency
    # (conversion rate is used for the day of operation)
    def get_turnover(self, begin: int, end: int, output_currency_id: int) -> Decimal:
        turnover = Decimal('0')
        query = self._exec("SELECT l.timestamp, l.amount, a.currency_id FROM ledger l "
                           "LEFT JOIN accounts AS a ON l.account_id=a.id "
                           "WHERE (l.book_account=:book_costs OR l.book_account=:book_incomes) "
                           "AND l.timestamp>=:begin AND l.timestamp<=:end AND l.category_id=:category_id",
                           [(":book_costs", BookAccount.Costs), (":book_incomes", BookAccount.Incomes),
                            (":begin", begin), (":end", end), (":category_id", self._id)])
        while query.next():
            timestamp, amount, currency_id = self._read_record(query, cast=[int, Decimal, int])
            if currency_id == output_currency_id:
                rate = Decimal('1')
            else:
                rate = JalAsset(currency_id).quote(timestamp, output_currency_id)[1]
            turnover += amount * rate
        return -turnover

    # Returns a list of operations that include this category
    def get_operations(self, begin: int, end: int) -> list:
        operations = []
        query = self._exec("SELECT DISTINCT a.oid FROM actions a LEFT JOIN action_details d ON a.oid=d.pid "
                           "WHERE d.category_id=:category AND a.timestamp>=:begin AND a.timestamp<:end",
                           [(":category", self._id), (":begin", begin), (":end", end)])
        while query.next():
            operations.append(IncomeSpending(self._read_record(query, cast=[int])))
        return operations

    def replace_with(self, new_id):
        if new_id == self._id or self.is_predefined():   # the replaced one is deleted
            return
        with self.transaction():
            self._exec("UPDATE action_details SET category_id=:new_id WHERE category_id=:old_id",
                       [(":new_id", new_id), (":old_id", self._id)])
            self._exec("UPDATE receipt_items SET category_id=:new_id WHERE category_id=:old_id",
                       [(":new_id", new_id), (":old_id", self._id)])
            # Children move one level up, or they would be deleted together with their parent
            self._exec("UPDATE categories SET pid=(SELECT pid FROM categories WHERE id=:old_id) WHERE pid=:old_id",
                       [(":old_id", self._id)])
            self._exec("DELETE FROM categories WHERE id=:old_id", [(":old_id", self._id)])
        self._id = 0
