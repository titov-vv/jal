from __future__ import annotations
from bisect import bisect_right
from decimal import Decimal
from functools import partial
from typing import Iterator

from jal.constants import BookAccount, PredefinedCategory
from jal.db.db import JalDB
from jal.db.account import JalAccount
from jal.db.asset import JalAsset
from jal.db.category import JalCategory
from jal.db.chain_balance import JalChainBalance
from jal.db.clock import day_finish, local_datetime
from jal.db.operations import LedgerTransaction
from jal.db.receivable import JalReceivable


# Why the value of accounts changed
class Reason:
    Income, Spending, Payments, Gains, Prices, Rates, Costs, Transfers, Opening, Other = range(10)


# ----------------------------------------------------------------------------------------------------------------------
# What accounts were worth at many moments, in one pass over the ledger. It must agree with JalAccount.valuation(),
# which answers for one account and one moment and is far slower for a long history.
class NetWorthHistory(JalDB):
    TOLERANCE = Decimal('1e-9')    # what rounding may leave between a change and its reasons

    def __init__(self, accounts: list):
        super().__init__()
        self._currencies = {x.id(): x.currency() for x in accounts}
        self._postings = None    # read once, so an object is good for one calculation
        self._flows = None       # the same for the rows that explain changes
        self._rates = {}         # {(currency, currency, day): rate}
        self._reasons = {}       # {category_id: reason} of the categories met

    # Timestamp of the first ledger row of the accounts, 0 if there are none
    def start(self) -> int:
        first = self._read(f"SELECT MIN(timestamp) FROM ledger WHERE {self._accounts_filter()}")
        return int(first) if first else 0

    # For each of 'points' (timestamps in ascending order) yields {(account_id, asset_id): value}, where the asset of
    # money is its currency. The value is in 'currency_id' or, without it, in the currency of the account. What is
    # earned but not booked yet is included.
    # 'gaps' is a ValuationGaps that collects what had no price at any of the points or an old one at the last of them
    def values(self, points: list, currency_id: int = 0, gaps=None) -> Iterator[dict]:
        for timestamp, values, _, note in self._valued(points, gaps):
            yield self._converted(values, currency_id, timestamp, note) if currency_id else values

    # For each of 'points' yields (value of all accounts, {(reason, account_id, item): change since the point before}),
    # in 'currency_id'. The item is a category of income, spending and other reasons booked by category, an asset
    # for prices, and 0 otherwise. The changes add up to the difference of the values; there are none at the first point.
    # Money that moves is converted at the rate of its day and prices at the rate of the point. The rest is Rates.
    def changes(self, points: list, currency_id: int, gaps=None) -> Iterator[tuple]:
        flows = self._load_flows(points)
        i = 0
        before, before_unrealised = None, {}      # both in the currencies of accounts
        before_converted = {}
        for timestamp, values, costs, note in self._valued(points, gaps):
            own = {}         # the changes in the currency of the account, they must explain the whole of its change
            changes = {}
            def add(reason, account_id, item, amount, moment):
                if amount:
                    # A rate of a day that has passed may be only missing, it isn't old
                    noted = note if moment == timestamp or note is None else lambda *x: x[2] or note(*x)
                    rate = self._rate(self._currencies[account_id], currency_id, moment, noted)
                    own[account_id] = own.get(account_id, Decimal('0')) + amount
                    changes[(reason, account_id, item)] = changes.get((reason, account_id, item), Decimal('0')) + amount * rate

            while i < len(flows) and flows[i][0] <= timestamp:
                self._explain_flow(flows[i], add)
                i += 1
            unrealised = {x: values.get(x, Decimal('0')) - costs.get(x, Decimal('0')) for x in values.keys() | costs.keys()}
            totals, converted = self._by_account(values), self._by_account(self._converted(values, currency_id, timestamp, note))
            if before is None:
                yield sum(converted.values(), Decimal('0')), {}
            else:
                for account_id, asset_id in unrealised.keys() | before_unrealised.keys():
                    key = (account_id, asset_id)
                    change = unrealised.get(key, Decimal('0')) - before_unrealised.get(key, Decimal('0'))
                    add(Reason.Prices, account_id, asset_id, change, timestamp)
                for account_id in totals.keys() | before.keys():
                    unexplained = totals.get(account_id, Decimal('0')) - before.get(account_id, Decimal('0')) \
                                  - own.get(account_id, Decimal('0'))
                    if abs(unexplained) > self.TOLERANCE:
                        add(Reason.Other, account_id, 0, unexplained, timestamp)
                explained = {}
                for (_, account_id, _), amount in changes.items():
                    explained[account_id] = explained.get(account_id, Decimal('0')) + amount
                for account_id in converted.keys() | before_converted.keys() | explained.keys():
                    rest = converted.get(account_id, Decimal('0')) - before_converted.get(account_id, Decimal('0')) \
                           - explained.get(account_id, Decimal('0'))
                    if self._currencies[account_id] != currency_id and rest:
                        changes[(Reason.Rates, account_id, 0)] = rest
                yield sum(converted.values(), Decimal('0')), changes
            before, before_unrealised, before_converted = totals, unrealised, converted

    # How many positions are to be valued at each of 'points': the time values() needs is proportional to it.
    # changes() has also to go through the ledger rows between them
    def work(self, points: list, with_changes: bool = False) -> list:
        moments = [x[0] for x in self._load_flows(points)] if with_changes else []
        passed = [bisect_right(moments, x) for x in points]
        return [len(held) + 1 + rows - before
                for (_, held), rows, before in zip(self._holdings(points), passed, [0] + passed)]

    # The same as {account_id: balance}, what JalAccount.balance() returns; an account that holds nothing is absent
    def balances(self, points: list) -> Iterator[dict]:
        for values in self.values(points):
            balances = {}
            for (account_id, _), value in values.items():
                balances[account_id] = balances.get(account_id, Decimal('0')) + value
            yield balances

    # What was bought (+) and sold (-) after 'begin' and up to 'end', by account and asset, at the price of its day
    def traded(self, begin: int, end: int, currency_id: int) -> dict:
        rows = self._read_to_list(
            "SELECT timestamp, account_id, asset_id, amount FROM ledger "
            f"WHERE timestamp>{int(begin)} AND timestamp<={int(end)} AND book_account={BookAccount.Assets} "
            f"AND otype IN ({LedgerTransaction.Trade}, {LedgerTransaction.Swap}, {LedgerTransaction.Conversion}) "
            f"AND {self._accounts_filter()}")
        traded = {}
        for timestamp, account_id, asset_id, amount in rows:
            moment = day_finish(local_datetime(timestamp).date())
            currency = self._currencies[account_id]
            value = Decimal(amount) * self._rate(asset_id, currency, moment) * self._rate(currency, currency_id, moment)
            traded[(account_id, asset_id)] = traded.get((account_id, asset_id), Decimal('0')) + value
        return traded

    # Yields (timestamp, values, costs, note) of every point: what is held and what was paid for it, by account and asset
    # in the currency of the account. Money costs itself. 'note' remembers a missing or an old price in 'gaps'.
    def _valued(self, points: list, gaps) -> Iterator[tuple]:
        measured = self._first_readings("chain_balances", "account_id, asset_id")
        owed = self._first_readings("receivables", "account_id")
        for timestamp, held in self._holdings(points):
            note = None if gaps is None else partial(self._note_gap, gaps, timestamp, timestamp == points[-1])
            values, costs = {}, {}
            for (book, account_id, asset_id), (amount, cost) in held.items():
                costs[(account_id, asset_id)] = costs.get((account_id, asset_id), Decimal('0')) + cost
                if book == BookAccount.Assets and measured.get((account_id, asset_id), timestamp + 1) <= timestamp:
                    amount += JalChainBalance().accrual(account_id, asset_id, timestamp)['delta']
                self._add(values, account_id, asset_id, amount, timestamp, note)
            for account_id, first in owed.items():
                if first <= timestamp:
                    for claim in JalReceivable().claims(account_id, timestamp):
                        self._add(values, account_id, claim['asset_id'], claim['amount'], timestamp, note)
            yield timestamp, values, costs, note

    @staticmethod
    def _by_account(values: dict) -> dict:
        totals = {}
        for (account_id, _), value in values.items():
            totals[account_id] = totals.get(account_id, Decimal('0')) + value
        return totals

    # Passes a ledger row of a book that explains changes to 'add', with the opposite sign: the books add up to zero
    def _explain_flow(self, flow: list, add) -> None:
        timestamp, book, account_id, asset_id, amount, cost, category_id = flow
        currency_id = self._currencies[account_id]
        amount, cost = Decimal(amount), Decimal(cost)
        moment = day_finish(local_datetime(timestamp).date())
        if book in (BookAccount.Incomes, BookAccount.Costs):
            reason = self._reason(category_id)
            if reason is None:
                reason = Reason.Income if book == BookAccount.Incomes else Reason.Spending
            add(reason, account_id, category_id, -amount, moment)
        elif asset_id == currency_id:
            add(Reason.Transfers if book == BookAccount.Transfers else Reason.Opening, account_id, 0, -amount, moment)
        elif book == BookAccount.Opening:
            add(Reason.Opening, account_id, 0, -cost, moment)
        else:   # an asset moves at its price of the day, so the profit it brings along isn't taken for a rise of prices
            moved = amount * self._rate(asset_id, currency_id, moment)
            add(Reason.Transfers, account_id, 0, -moved, moment)
            add(Reason.Prices, account_id, asset_id, moved - cost, moment)

    # The reason that a category or one of its parents stands for, None if it is an ordinary income or spending
    def _reason(self, category_id: int):
        if category_id not in self._reasons:
            special = {PredefinedCategory.Fees: Reason.Costs, PredefinedCategory.Taxes: Reason.Costs,
                       PredefinedCategory.Dividends: Reason.Payments, PredefinedCategory.Interest: Reason.Payments,
                       PredefinedCategory.Profit: Reason.Gains, PredefinedCategory.Losses: Reason.Other}
            category = JalCategory(category_id)
            while category.id() and category.id() not in special:
                category = JalCategory(category.parent_id())
            self._reasons[category_id] = special.get(category.id())
        return self._reasons[category_id]

    # Price of an asset or a currency
    def _rate(self, asset_id: int, currency_id: int, timestamp: int, note=None) -> Decimal:
        key = (asset_id, currency_id, timestamp)
        if key not in self._rates:
            quote_ts, self._rates[key] = JalAsset(asset_id).quote(timestamp, currency_id)
            if note is not None:
                note(JalAsset(asset_id), currency_id, quote_ts)
        return self._rates[key]

    # Yields every point with what the accounts held then: {(book, account_id, asset_id): (amount, cost)}
    def _holdings(self, points: list) -> Iterator[tuple]:
        if self._postings is None:
            self._postings = self._load_postings()
        postings = self._postings
        held = {}
        i = 0
        for timestamp in points:
            while i < len(postings) and postings[i][0] <= timestamp:
                _, book, account_id, asset_id, amount, cost = postings[i]
                i += 1
                if book != BookAccount.Assets and asset_id != self._currencies[account_id]:
                    continue
                amount = Decimal(amount)
                if amount:
                    held[(book, account_id, asset_id)] = (amount, Decimal(cost) if book == BookAccount.Assets else amount)
                else:
                    held.pop((book, account_id, asset_id), None)
            yield timestamp, held

    def _add(self, values: dict, account_id: int, asset_id: int, amount: Decimal, timestamp: int, note) -> None:
        asset, currency_id = JalAsset(asset_id), self._currencies[account_id]
        quote_ts, quote = asset.quote(timestamp, currency_id)
        if note is not None:
            note(asset, currency_id, quote_ts)
        values[(account_id, asset_id)] = values.get((account_id, asset_id), Decimal('0')) + amount * quote

    def _converted(self, values: dict, currency_id: int, timestamp: int, note) -> dict:
        return {key: value * self._rate(self._currencies[key[0]], currency_id, timestamp, note)
                for key, value in values.items()}

    @staticmethod
    def _note_gap(gaps, timestamp: int, last: bool, asset: JalAsset, currency_id: int, quote_ts: int) -> None:
        if last or not quote_ts:
            gaps.add(asset, currency_id, quote_ts, timestamp)

    def _accounts_filter(self) -> str:
        return f"account_id IN ({','.join(str(int(x)) for x in self._currencies)})"

    # Ledger rows that change what the accounts hold: [timestamp, book, account_id, asset_id, amount and cost after it]
    def _load_postings(self) -> list:
        return self._read_to_list(
            "SELECT timestamp, book_account, account_id, asset_id, amount_acc, value_acc FROM ledger "
            f"WHERE book_account IN ({BookAccount.Money}, {BookAccount.Liabilities}, {BookAccount.Assets}) "
            f"AND {self._accounts_filter()} ORDER BY id")

    # Ledger rows between the points that explain changes: [timestamp, book, account_id, asset_id, amount, cost, category_id]
    def _load_flows(self, points: list) -> list:
        if self._flows is not None or not points:
            return self._flows or []
        self._flows = self._read_to_list(
            "SELECT timestamp, book_account, account_id, asset_id, amount, value, category_id FROM ledger "
            f"WHERE book_account IN ({BookAccount.Costs}, {BookAccount.Incomes}, {BookAccount.Transfers}, "
            f"{BookAccount.Opening}) AND timestamp>{int(points[0])} AND timestamp<={int(points[-1])} "
            f"AND {self._accounts_filter()} ORDER BY timestamp, id")
        return self._flows

    # When each key was read first, as {key: timestamp}: the tables are asked only about moments they can answer for
    def _first_readings(self, table: str, key: str) -> dict:
        rows = self._read_to_list(f"SELECT MIN(timestamp), {key} FROM {table} WHERE {self._accounts_filter()} GROUP BY {key}")
        return {tuple(x[1:]) if len(x) > 2 else x[1]: x[0] for x in rows}
