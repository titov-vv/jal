from __future__ import annotations
from decimal import Decimal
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

    # For each of 'points' (timestamps in ascending order) yields {(account_id, asset_id): value in the currency of
    # the account}, where the asset of money is its currency. What is earned but not booked yet is included.
    def values(self, points: list) -> Iterator[dict]:
        postings = self._postings()
        measured = self._first_readings("chain_balances", "account_id, asset_id")
        owed = self._first_readings("receivables", "account_id")
        held = {}   # {(book, account_id, asset_id): amount}
        i = 0
        for timestamp in points:
            while i < len(postings) and postings[i][0] <= timestamp:
                _, book, account_id, asset_id, amount = postings[i]
                held[(book, account_id, asset_id)] = Decimal(amount)
                i += 1
            values = {}
            for (book, account_id, asset_id), amount in held.items():
                if not amount or (book != BookAccount.Assets and asset_id != self._currencies[account_id]):
                    continue
                if book == BookAccount.Assets and measured.get((account_id, asset_id), timestamp + 1) <= timestamp:
                    amount += JalChainBalance().accrual(account_id, asset_id, timestamp)['delta']
                self._add(values, account_id, asset_id, amount, timestamp)
            for account_id, first in owed.items():
                if first <= timestamp:
                    for claim in JalReceivable().claims(account_id, timestamp):
                        self._add(values, account_id, claim['asset_id'], claim['amount'], timestamp)
            yield values

    # The same as {account_id: balance}, what JalAccount.balance() returns; an account that holds nothing is absent
    def balances(self, points: list) -> Iterator[dict]:
        for values in self.values(points):
            balances = {}
            for (account_id, _), value in values.items():
                balances[account_id] = balances.get(account_id, Decimal('0')) + value
            yield balances

    def _add(self, values: dict, account_id: int, asset_id: int, amount: Decimal, timestamp: int) -> None:
        value = amount * JalAsset(asset_id).quote(timestamp, self._currencies[account_id])[1]
        values[(account_id, asset_id)] = values.get((account_id, asset_id), Decimal('0')) + value

    def _accounts_filter(self) -> str:
        return f"account_id IN ({','.join(str(int(x)) for x in self._currencies)})"

    # Ledger rows that change what the accounts hold: [timestamp, book, account_id, asset_id, amount after the row]
    def _postings(self) -> list:
        return self._read_to_list(
            "SELECT timestamp, book_account, account_id, asset_id, amount_acc FROM ledger "
            f"WHERE book_account IN ({BookAccount.Money}, {BookAccount.Liabilities}, {BookAccount.Assets}) "
            f"AND {self._accounts_filter()} ORDER BY id")

    # When each key was read first, as {key: timestamp}: the tables are asked only about moments they can answer for
    def _first_readings(self, table: str, key: str) -> dict:
        rows = self._read_to_list(f"SELECT MIN(timestamp), {key} FROM {table} WHERE {self._accounts_filter()} GROUP BY {key}")
        return {tuple(x[1:]) if len(x) > 2 else x[1]: x[0] for x in rows}
