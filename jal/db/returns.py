from __future__ import annotations
import math
from bisect import bisect_right
from collections import deque, namedtuple
from decimal import Decimal
from typing import Iterator

from jal.constants import BookAccount, PredefinedCategory
from jal.db.category import JalCategory
from jal.db.clock import day_finish, local_datetime
from jal.db.net_worth import NetWorthHistory, Reason
from jal.db.operations import LedgerTransaction
from jal.db.portfolio import PortfolioShares

DAY = 86400
YEAR = 365 * DAY


# ----------------------------------------------------------------------------------------------------------------------
# Yearly rate (0.05 is 5 %) at which 'flows' [(timestamp, money put in)] grow to 'end_value' at 'end', the same as XIRR.
# None if there is no such rate or there are several of them: neither tells what was earned.
def yearly_rate(flows: list, end: int, end_value: Decimal):
    STEPS, LOWEST, HIGHEST = 200, math.log(0.001), math.log(1000)   # growth in a year, from a loss of 99.9 %
    paid = [((end - timestamp) / YEAR, float(amount)) for timestamp, amount in flows if amount]
    if not paid:
        return None

    def excess(growth: float) -> float:   # what the flows would have grown to above the end value
        return sum(amount * math.exp(growth * years) for years, amount in paid) - float(end_value)

    points = [LOWEST + (HIGHEST - LOWEST) * i / STEPS for i in range(STEPS + 1)]
    signs = [excess(x) > 0 for x in points]
    crossed = [i for i in range(STEPS) if signs[i] != signs[i + 1]]
    if len(crossed) != 1:
        return None
    low, high, sign = points[crossed[0]], points[crossed[0] + 1], signs[crossed[0]]
    for _ in range(60):
        middle = (low + high) / 2
        if (excess(middle) > 0) == sign:
            low = middle
        else:
            high = middle
    return Decimal(repr(math.expm1(low)))


# ----------------------------------------------------------------------------------------------------------------------
# What the money put into something earned between two moments, all in one currency
class Return:
    # 'flows' is [(timestamp, amount)], money put in (+) and taken out (-). 'corrections' has the same form: what the
    # real rates of exchanges changed in the money put in.
    def __init__(self, begin: int, end: int, start_value: Decimal, end_value: Decimal, flows: list, corrections: list):
        zero = Decimal('0')
        self._begin, self._end = begin, end
        self.start_value, self.end_value = start_value, end_value
        self.correction = sum((x for _, x in corrections), zero)
        self.put_in = sum((x for _, x in flows if x > 0), zero) + self.correction
        self.taken_out = -sum((x for _, x in flows if x < 0), zero)
        if self.put_in < 0:    # more was lost in exchanges than was put in
            self.put_in, self.taken_out = zero, self.taken_out - self.put_in
        self.earned = end_value - start_value - self.put_in + self.taken_out
        by_day = {begin: start_value} if start_value else {}
        for timestamp, amount in flows + corrections:
            by_day[timestamp] = by_day.get(timestamp, zero) + amount
        self._flows = sorted((x, amount) for x, amount in by_day.items() if amount)
        self.most_money, self._money_time = self._measure()

    # What was earned to the most money that was in at once, None if there was none
    def percent(self):
        return self.earned / self.most_money if self.most_money else None

    def is_empty(self) -> bool:
        return not (self.start_value or self.end_value or self.put_in or self.taken_out)

    # The yearly rate, None if it can't be told or would mislead
    def yearly(self):
        if not self.is_long_enough():
            return None
        return yearly_rate(self._flows, self._end, self.end_value)

    # A yearly rate of money that was in for days is absurd. It was in for long enough if that makes a year of the most
    # money, or half of it in a period of a year, as money added during a year is in for a part of it only.
    def is_long_enough(self) -> bool:
        if not self.most_money:
            return False
        lasted = self._end - self._flows[0][0]
        return self._money_time >= self.most_money * YEAR \
            or (lasted >= YEAR - DAY and self._money_time * 2 >= self.most_money * lasted)

    # What a deposit at the yearly 'rate' (0.03 is 3 %) would have at every one of 'moments' (in ascending order) if the
    # same money came and went on the same days. It gets below zero if more was taken out than the deposit had.
    def deposit(self, rate: Decimal, moments: list) -> list:
        balances, balance, i = [], Decimal('0'), 0
        since = self._begin
        for moment in moments:
            while i < len(self._flows) and self._flows[i][0] <= moment:
                timestamp, amount = self._flows[i]
                balance = balance * (1 + rate) ** (Decimal(timestamp - since) / YEAR) + amount
                since = timestamp
                i += 1
            balance *= (1 + rate) ** (Decimal(moment - since) / YEAR)
            since = moment
            balances.append(balance)
        return balances

    # The most money that was in at once, and money multiplied by the time it was in
    def _measure(self) -> tuple:
        money = most = money_time = Decimal('0')
        moments = [x for x, _ in self._flows[1:]] + [self._end]
        for (timestamp, amount), until in zip(self._flows, moments):
            money += amount
            most = max(most, money)
            money_time += max(money, Decimal('0')) * (until - timestamp)
        return most, money_time


# ----------------------------------------------------------------------------------------------------------------------
# Returns of investments between any two of 'points' (timestamps in ascending order), in 'currency_id'.
# Whole accounts are measured by what comes to them from outside: transfers, opening balances, income and spending.
# With 'securities_only' money of the accounts is outside too, so a purchase puts money in and a sale or a dividend takes
# it out. With 'before_taxes' a tax is taken out like any spending, otherwise it lowers what was earned.
# With 'by_portfolio' the securities are shared out by the portfolios of their lots, whatever account they are in: then
# the methods take ids of portfolios (tags) in place of accounts.
class InvestmentReturns(NetWorthHistory):
    Flow = namedtuple('Flow', ['timestamp', 'day', 'owner_id', 'operation_id', 'amount', 'side'])
    # Operations that turn money into securities and back
    _SECURITIES = (LedgerTransaction.AssetPayment, LedgerTransaction.Trade, LedgerTransaction.CorporateAction,
                   LedgerTransaction.Conversion, LedgerTransaction.Swap, LedgerTransaction.AssetIncome)
    _OUTSIDE = (Reason.Income, Reason.Spending, Reason.Transfers, Reason.Opening)

    def __init__(self, accounts: list, points: list, currency_id: int, securities_only: bool = False,
                 before_taxes: bool = False, gaps=None):
        super().__init__(accounts)
        self._points = points
        self._currency_id = currency_id
        self._gaps = gaps
        self._taxes = {}        # {category_id: True if it is a tax}
        self._cells = []        # {(account_id, asset_id): value} at every point
        self.measure(securities_only, before_taxes)

    # Changes what is measured, the values of the points stay calculated
    def measure(self, securities_only: bool, before_taxes: bool, by_portfolio: bool = False) -> None:
        self._securities_only = securities_only or by_portfolio
        self._before_taxes = before_taxes
        self._shares = PortfolioShares(list(self._currencies)) if by_portfolio else None
        self._values = None     # {account or portfolio id: value} at every point
        self._moves = None      # in the order of time
        self._moments = []

    # Ids of the portfolios that may be asked for
    def portfolios(self) -> list:
        return sorted(self._shares.portfolios())

    # Values one point after another, for the caller to show how it goes. It is optional, results do it themselves.
    def calculate(self) -> Iterator:
        self._cells = []
        for cells in self.values(self._points, self._currency_id, self._gaps):
            self._cells.append(cells)
            yield cells

    # The return of 'owner_ids' taken together, between the points number 'first' and 'last'
    def result(self, owner_ids: list, first: int = 0, last: int = -1) -> Return:
        begin, end = self._points[first], self._points[last]
        flows, corrections = self._flows_of(set(owner_ids), begin, end)
        return Return(begin, end, self.value(owner_ids, first), self.value(owner_ids, last), flows, corrections)

    def value(self, owner_ids: list, point: int) -> Decimal:
        if self._values is None:
            if len(self._cells) < len(self._points):
                deque(self.calculate(), maxlen=0)
            self._values = [self._owned_values(x, point) for x, point in zip(self._cells, self._points)]
        return sum((self._values[point].get(x, Decimal('0')) for x in set(owner_ids)), Decimal('0'))

    # Value at every point and the money that was in by then: what was there at the first point and was added since
    def history(self, owner_ids: list) -> list:
        flows, corrections = self._flows_of(set(owner_ids), self._points[0], self._points[-1])
        added = [Decimal('0')] * len(self._points)
        for timestamp, amount in flows + corrections:
            added[bisect_right(self._points, timestamp - 1)] += amount
        money, history = self.value(owner_ids, 0), []
        for i, amount in enumerate(added):
            money += amount
            history.append((self.value(owner_ids, i), money))
        return history

    # (flows, corrections) of the owners as Return takes them. A transfer between two of them isn't a flow. Only an
    # exchange of currencies leaves a difference, as the real rate isn't the one its two sides are valued at.
    def _flows_of(self, owner_ids: set, begin: int, end: int) -> tuple:
        if self._moves is None:
            self._moves = self._load_moves()
            self._moments = [x.timestamp for x in self._moves]
        period = self._moves[bisect_right(self._moments, begin):bisect_right(self._moments, end)]
        moves = [x for x in period if x.owner_id in owner_ids]
        sides = {}
        for move in moves:
            if move.side:
                sides.setdefault(move.operation_id, set()).add(move.side)
        flows, corrections = [], []
        for move in moves:
            inside = move.side and len(sides[move.operation_id]) > 1
            (corrections if inside else flows).append((min(move.day, end), move.amount))
        return flows, corrections

    def _owned_values(self, values: dict, timestamp: int) -> dict:
        if self._securities_only:
            values = {key: x for key, x in values.items() if key[1] != self._currencies[key[0]]}
        if self._shares is None:
            return self._by_account(values)
        owned = {}
        for (account_id, asset_id), value in values.items():
            for portfolio, share in self._shares.held(account_id, asset_id, timestamp).items():
                owned[portfolio] = owned.get(portfolio, Decimal('0')) + value * share
        return owned

    # Everything that crosses the border of what is measured between the first and the last point
    def _load_moves(self) -> list:
        if not self._points:
            return []
        rows = self._read_to_list(
            "SELECT timestamp, book_account, account_id, asset_id, amount, value, category_id, otype, oid FROM ledger "
            f"WHERE (book_account!={BookAccount.Assets} OR otype={LedgerTransaction.OpeningBalance}) "
            f"AND timestamp>{int(self._points[0])} AND timestamp<={int(self._points[-1])} "
            f"AND {self._accounts_filter()} ORDER BY timestamp, id")
        opened = {x[-1] for x in rows if x[1] == BookAccount.Assets}   # opening balances of assets
        moves = []
        for timestamp, book, account_id, asset_id, amount, cost, category_id, otype, oid in rows:
            is_money = asset_id == self._currencies[account_id]
            amount, cost = -Decimal(amount), -Decimal(cost)   # the books add up to zero: what one gets another one gives
            if oid in opened:       # its other side is money at cost, so what was opened tells more
                crossed = book == BookAccount.Assets
                amount, cost = -amount, -cost
            elif self._securities_only:
                crossed = self._crossed_securities(book, is_money, category_id, otype)
            else:
                crossed = self._crossed_account(book, category_id)
            if crossed and amount:
                day = day_finish(local_datetime(timestamp).date())
                worth = amount if is_money else self._worth(account_id, asset_id, amount, cost, day)
                worth *= self._rate(self._currencies[account_id], self._currency_id, day)
                side = account_id if book == BookAccount.Transfers else 0    # a transfer has two of them
                owners = {account_id: Decimal('1')} if self._shares is None else self._shares.of_operation(oid, account_id)
                moves += [self.Flow(timestamp, day, x, oid, worth * share, side) for x, share in owners.items()]
        return moves if self._shares is None else sorted(moves + self._load_exchanges(), key=lambda x: x.timestamp)

    # Assets that went from one portfolio to another, as the lot sold and the one received for it belong to different ones
    def _load_exchanges(self) -> list:
        moves = []
        for timestamp, oid, account_id, giver, receiver, asset_id, qty, price in self._shares.exchanges():
            if not self._points[0] < timestamp <= self._points[-1]:
                continue
            day = day_finish(local_datetime(timestamp).date())
            worth = self._worth(account_id, asset_id, qty, qty * price, day)
            worth *= self._rate(self._currencies[account_id], self._currency_id, day)
            for owner, amount, side in ((giver, -worth, 1), (receiver, worth, 2)):
                moves.append(self.Flow(timestamp, day, owner, (oid, giver), amount, side))
        return moves

    # An asset that has no price of the day is taken at its cost
    def _worth(self, account_id: int, asset_id: int, amount: Decimal, cost: Decimal, day: int) -> Decimal:
        price = self._rate(asset_id, self._currencies[account_id], day)
        return amount * price if price else cost

    def _crossed_account(self, book: int, category_id: int) -> bool:
        if book in (BookAccount.Transfers, BookAccount.Opening):
            return True
        return book in (BookAccount.Incomes, BookAccount.Costs) and self._is_outside(category_id)

    def _crossed_securities(self, book: int, is_money: bool, category_id: int, otype: int) -> bool:
        if book in (BookAccount.Transfers, BookAccount.Opening):
            return not is_money or otype == LedgerTransaction.Swap   # a swap between chains sends the proceeds of a sale
        if otype not in self._SECURITIES:
            return False
        if book in (BookAccount.Money, BookAccount.Liabilities):
            return True
        if self._before_taxes and self._is_tax(category_id):
            return True
        # Shares received as pay are bought with it
        return otype == LedgerTransaction.AssetIncome and self._is_outside(category_id)

    def _is_outside(self, category_id: int) -> bool:
        reason = self._reason(category_id)
        return reason is None or reason in self._OUTSIDE or (self._before_taxes and self._is_tax(category_id))

    def _is_tax(self, category_id: int) -> bool:
        if category_id not in self._taxes:
            category = JalCategory(category_id)
            while category.id() and category.id() != PredefinedCategory.Taxes:
                category = JalCategory(category.parent_id())
            self._taxes[category_id] = bool(category.id())
        return self._taxes[category_id]
