from __future__ import annotations
from decimal import Decimal
from functools import partial
from typing import Iterator

from jal.constants import BookAccount
from jal.db.db import JalDB
from jal.db.account import JalAccount
from jal.db.asset import JalAsset
from jal.db.chain_balance import JalChainBalance
from jal.db.receivable import JalReceivable


# ----------------------------------------------------------------------------------------------------------------------
# What accounts were worth at many moments, in one pass over the ledger. It must agree with JalAccount.valuation(),
# which answers for one account and one moment and is far slower for a long history.
class NetWorthHistory(JalDB):
    def __init__(self, accounts: list):
        super().__init__()
        self._currencies = {x.id(): x.currency() for x in accounts}
        self._postings = None    # read once, so an object is good for one calculation

    # Timestamp of the first ledger row of the accounts, 0 if there are none
    def start(self) -> int:
        first = self._read(f"SELECT MIN(timestamp) FROM ledger WHERE {self._accounts_filter()}")
        return int(first) if first else 0

    # For each of 'points' (timestamps in ascending order) yields {(account_id, asset_id): value}, where the asset of
    # money is its currency. The value is in 'currency_id' or, without it, in the currency of the account. What is
    # earned but not booked yet is included.
    # 'gaps' is a ValuationGaps that collects what had no price at any of the points or an old one at the last of them
    def values(self, points: list, currency_id: int = 0, gaps=None) -> Iterator[dict]:
        measured = self._first_readings("chain_balances", "account_id, asset_id")
        owed = self._first_readings("receivables", "account_id")
        for timestamp, held in self._holdings(points):
            note = None if gaps is None else partial(self._note_gap, gaps, timestamp, timestamp == points[-1])
            values = {}
            for (book, account_id, asset_id), amount in held.items():
                if book == BookAccount.Assets and measured.get((account_id, asset_id), timestamp + 1) <= timestamp:
                    amount += JalChainBalance().accrual(account_id, asset_id, timestamp)['delta']
                self._add(values, account_id, asset_id, amount, timestamp, note)
            for account_id, first in owed.items():
                if first <= timestamp:
                    for claim in JalReceivable().claims(account_id, timestamp):
                        self._add(values, account_id, claim['asset_id'], claim['amount'], timestamp, note)
            yield self._converted(values, currency_id, timestamp, note) if currency_id else values

    # How many positions are to be valued at each of 'points': the time values() needs is proportional to it
    def work(self, points: list) -> list:
        return [len(held) + 1 for _, held in self._holdings(points)]

    # The same as {account_id: balance}, what JalAccount.balance() returns; an account that holds nothing is absent
    def balances(self, points: list) -> Iterator[dict]:
        for values in self.values(points):
            balances = {}
            for (account_id, _), value in values.items():
                balances[account_id] = balances.get(account_id, Decimal('0')) + value
            yield balances

    # Yields every point with what the accounts held then: {(book, account_id, asset_id): amount}
    def _holdings(self, points: list) -> Iterator[tuple]:
        if self._postings is None:
            self._postings = self._load_postings()
        postings = self._postings
        held = {}
        i = 0
        for timestamp in points:
            while i < len(postings) and postings[i][0] <= timestamp:
                _, book, account_id, asset_id, amount = postings[i]
                i += 1
                if book != BookAccount.Assets and asset_id != self._currencies[account_id]:
                    continue
                amount = Decimal(amount)
                if amount:
                    held[(book, account_id, asset_id)] = amount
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
        rates = {}
        for account_id in {x[0] for x in values}:
            currency = self._currencies[account_id]
            if currency not in rates:
                quote_ts, rates[currency] = JalAsset(currency).quote(timestamp, currency_id)
                if note is not None:
                    note(JalAsset(currency), currency_id, quote_ts)
        return {key: value * rates[self._currencies[key[0]]] for key, value in values.items()}

    @staticmethod
    def _note_gap(gaps, timestamp: int, last: bool, asset: JalAsset, currency_id: int, quote_ts: int) -> None:
        if last or not quote_ts:
            gaps.add(asset, currency_id, quote_ts, timestamp)

    def _accounts_filter(self) -> str:
        return f"account_id IN ({','.join(str(int(x)) for x in self._currencies)})"

    # Ledger rows that change what the accounts hold: [timestamp, book, account_id, asset_id, amount after the row]
    def _load_postings(self) -> list:
        return self._read_to_list(
            "SELECT timestamp, book_account, account_id, asset_id, amount_acc FROM ledger "
            f"WHERE book_account IN ({BookAccount.Money}, {BookAccount.Liabilities}, {BookAccount.Assets}) "
            f"AND {self._accounts_filter()} ORDER BY id")

    # When each key was read first, as {key: timestamp}: the tables are asked only about moments they can answer for
    def _first_readings(self, table: str, key: str) -> dict:
        rows = self._read_to_list(f"SELECT MIN(timestamp), {key} FROM {table} WHERE {self._accounts_filter()} GROUP BY {key}")
        return {tuple(x[1:]) if len(x) > 2 else x[1]: x[0] for x in rows}
