from decimal import Decimal, DecimalException

import jal.db.account
from jal.db.db import JalDB


# ----------------------------------------------------------------------------------------------------------------------
# Access to 'chain_balances' - the balance an account REALLY holds of an asset, as the chain itself reports it.
# A chain balance drifts away from the imported movements where a quantity grows without a transaction: a rebasing
# receipt token or a staking box. It is an unrealized gain, so it is valuation data like a quote and not an operation:
# the ledger neither writes nor reads it, only reports do.
class JalChainBalance(JalDB):
    def __init__(self):
        super().__init__()

    # Records what the chain reports for one (account, asset) at 'timestamp'.
    # Rows are appended, as their series is the yield history of the position; a second reading of the same second
    # replaces the first.
    # The amount is stored as text, as every other quantity: a float would lose the last digits, which are what is
    # measured here.
    def store(self, timestamp: int, account_id: int, asset_id: int, amount: Decimal) -> None:
        self._exec("INSERT OR REPLACE INTO chain_balances(timestamp, account_id, asset_id, amount) "
                   "VALUES(:timestamp, :account_id, :asset_id, :amount)",
                   [(":timestamp", int(timestamp)), (":account_id", account_id), (":asset_id", asset_id),
                    (":amount", Decimal(str(amount)))], commit=True)

    # The most recent measurement for (account, asset) that is not newer than 'timestamp', as
    # {'timestamp', 'amount'}, or None when the chain was never read for it.
    #
    # 'timestamp' is not decoration and callers must pass the date of the report they are drawing: a snapshot is a
    # "now" value, and letting today's reading into a report dated last January would rewrite history with a
    # quantity that did not exist then. Asking for the latest reading AS OF a date is what keeps that impossible.
    def latest(self, account_id: int, asset_id: int, timestamp: int) -> dict:
        record = self._read("SELECT timestamp, amount FROM chain_balances "
                            "WHERE account_id=:account_id AND asset_id=:asset_id AND timestamp<=:timestamp "
                            "ORDER BY timestamp DESC LIMIT 1",
                            [(":account_id", account_id), (":asset_id", asset_id), (":timestamp", timestamp)],
                            named=True)
        if not record:
            return None
        try:
            return {'timestamp': int(record['timestamp']), 'amount': Decimal(record['amount'])}
        except (DecimalException, ValueError, TypeError):
            # A row nobody can read is not a reason to stop a report. Answering "never measured" makes the caller
            # fall back to the ledger quantity, which is the same thing it does for every asset that has no row at
            # all - i.e. the reading that adds nothing to a position.
            return None

    # Every measurement for (account, asset), oldest first, as [{'timestamp', 'amount'}]. This is the yield history
    # the growth chart draws; unreadable rows are left out rather than breaking the series.
    def history(self, account_id: int, asset_id: int) -> list:
        records = []
        query = self._exec("SELECT timestamp, amount FROM chain_balances "
                           "WHERE account_id=:account_id AND asset_id=:asset_id ORDER BY timestamp",
                           [(":account_id", account_id), (":asset_id", asset_id)])
        while query.next():
            timestamp, amount = self._read_record(query)
            try:
                records.append({'timestamp': int(timestamp), 'amount': Decimal(amount)})
            except (DecimalException, ValueError, TypeError):
                continue
        return records

    # ------------------------------------------------------------------------------------------------------------------
    # How much MORE the chain holds of (account, asset) than the books do, as {'delta', 'measured'} - the quantity a
    # report has to add to the ledger one, and the moment it was measured (0 when nothing was ever measured).
    # The books are taken at the reading's moment (delta_at_reading()), so a later deposit or withdrawal doesn't move
    # it.
    # This is the only place of the rule, so that all reports agree on what a position holds:
    #  * a measurement is never applied to a report dated BEFORE it (latest() enforces this);
    #  * the delta is never NEGATIVE: a chain that holds less than the books means a missed movement or a slashed stake,
    #    and it has to stay visible as a difference and not be hidden by the display;
    #  * there is no delta while a PENDING LEG exists for the position (see _has_pending_leg).
    def accrual(self, account_id: int, asset_id: int, timestamp: int) -> dict:
        snapshot = self.latest(account_id, asset_id, timestamp)
        if snapshot is None:
            return {'delta': Decimal('0'), 'measured': 0}
        delta = self.delta_at_reading(account_id, asset_id, snapshot)
        if delta <= Decimal('0') or self._has_pending_leg(account_id, asset_id, timestamp):
            return {'delta': Decimal('0'), 'measured': snapshot['timestamp']}
        return {'delta': delta, 'measured': snapshot['timestamp']}

    # A reading minus the books at the reading's own moment: movements after it don't change what it measured
    def delta_at_reading(self, account_id: int, asset_id: int, snapshot: dict) -> Decimal:
        books = jal.db.account.JalAccount(account_id).get_asset_amount(snapshot['timestamp'], asset_id)
        return snapshot['amount'] - books

    # True while a movement of this asset has been imported but not yet assigned to both of its ends.
    # Such coins have left the wallet and have not arrived in the container by the books, while the chain has them
    # there, so the whole deposit would be shown as accrued profit.
    # The delta is suppressed and the snapshot is kept: without it the previous one would be compared with a ledger that
    # has moved.
    # Wallets that fill a staking box are checked too, as the unassigned leg of a stake sits on the wallet.
    def _has_pending_leg(self, account_id: int, asset_id: int, timestamp: int) -> bool:
        accounts = {account_id} | {x.id() for x in jal.db.account.JalAccount(account_id).transfer_sources()}
        placeholders = ', '.join(str(int(x)) for x in accounts)
        count = self._read(
            "SELECT COUNT(*) FROM transfers t JOIN asset_symbol s ON s.id=t.symbol_id "
            "WHERE (t.withdrawal_account IS NULL OR t.deposit_account IS NULL) AND s.asset_id=:asset_id "
            f"AND (t.withdrawal_account IN ({placeholders}) OR t.deposit_account IN ({placeholders})) "
            "AND (CASE WHEN t.deposit_account IS NULL THEN t.withdrawal_timestamp ELSE t.deposit_timestamp END)<=:timestamp",
            [(":asset_id", asset_id), (":timestamp", timestamp)])
        return bool(int(count)) if count else False

    # The yield history of a position, as [{'timestamp', 'chain', 'ledger', 'accrued'}] oldest first.
    # 'accrued' is each measurement against the books as they stood at that moment, and never negative (see accrual()).
    # A point exists where quotes were refreshed, so the steps are uneven.
    # A reading taken while a custody leg was unassigned shows the whole deposit as accrual, and stays so after it is
    # settled: it is what was measured. The chart shows both quantities of every point, so such a spike can be
    # recognized.
    def accrual_history(self, account_id: int, asset_id: int) -> list:
        account = jal.db.account.JalAccount(account_id)
        series = []
        for point in self.history(account_id, asset_id):
            ledger = account.get_asset_amount(point['timestamp'], asset_id)
            accrued = point['amount'] - ledger
            series.append({'timestamp': point['timestamp'], 'chain': point['amount'], 'ledger': ledger,
                           'accrued': accrued if accrued > Decimal('0') else Decimal('0')})
        return series

    # Forgets the measurements of a position that is gone from both the chain and the books.
    #
    # Deletion is deliberately NOT eager: the stored delta is what the realization rule books when a
    # withdrawal digs into the accrual, so it has to outlive the position long enough to be asked. A row is dropped
    # only once there is nothing left for it to describe.
    def forget(self, account_id: int, asset_id: int) -> None:
        self._exec("DELETE FROM chain_balances WHERE account_id=:account_id AND asset_id=:asset_id",
                   [(":account_id", account_id), (":asset_id", asset_id)], commit=True)
