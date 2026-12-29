from bisect import bisect_right
from decimal import Decimal
from jal.constants import PredefinedAgents
from jal.db.db import JalDB
import jal.db.operations
import jal.db.basis_policy
import jal.db.lots
import jal.db.account
import jal.db.asset
import jal.db.closed_trade


# ----------------------------------------------------------------------------------------------------------------------
# Access to 'operation_portfolios': the portfolio (a tag) of the lots an operation opens. Report input only, the
# ledger never reads it. An instance is a snapshot that answers for lots and operations without a query each.
class JalPortfolio(JalDB):
    Unassigned = 0

    def __init__(self):
        super().__init__()
        self._assigned = self.assignments()

    # Every assignment, as {operation_id: tag_id}
    @classmethod
    def assignments(cls) -> dict:
        query = cls._exec("SELECT operation_id, tag_id FROM operation_portfolios")
        assigned = {}
        while query.next():
            operation_id, tag_id = cls._read_record(query, cast=[int, int])
            assigned[operation_id] = tag_id
        return assigned

    # Assigns the operation to the portfolio 'tag_id'; Unassigned drops the assignment
    @classmethod
    def assign(cls, operation_id: int, tag_id: int) -> None:
        if tag_id == cls.Unassigned:
            cls._exec("DELETE FROM operation_portfolios WHERE operation_id=:oid", [(":oid", operation_id)], commit=True)
        else:
            cls._exec("INSERT INTO operation_portfolios (operation_id, tag_id) VALUES (:oid, :tag) "
                      "ON CONFLICT (operation_id) DO UPDATE SET tag_id=excluded.tag_id",
                      [(":oid", operation_id), (":tag", tag_id)], commit=True)

    # The portfolio the operation acts in
    def of_operation(self, operation) -> int:
        return self.of_id(operation.id())

    def of_id(self, operation_id: int) -> int:
        return self._assigned.get(operation_id, self.Unassigned)

    # True for a short lot: one opened by a sale
    @staticmethod
    def is_short(lot) -> bool:
        operation = lot.open_operation()
        return operation.type() == jal.db.operations.LedgerTransaction.Trade and operation.qty() < Decimal('0')

    # The portfolio of a lot: that of the operation that opened it; a short lot belongs to none
    def of_lot(self, lot) -> int:
        return self.Unassigned if self.is_short(lot) else self.of_operation(lot.open_operation())


# ----------------------------------------------------------------------------------------------------------------------
# A policy that takes the lots of the disposing operation's own portfolio first, then the rest, each part in the
# wrapped policy's order; the other questions go to the wrapped policy unchanged. For a portfolio replay only.
class PortfolioPolicy(jal.db.basis_policy.BasisPolicy):
    def __init__(self, policy, portfolio: JalPortfolio):
        self._policy = policy
        self._portfolio = portfolio

    def treatment(self, operation):
        return self._policy.treatment(operation)

    def action_result(self, action, result: dict):
        return self._policy.action_result(action, result)

    def income_cost(self, income) -> Decimal:
        return self._policy.income_cost(income)

    def order(self, lots: list, operation=None) -> list:
        ordered = self._policy.order(lots, operation)
        tag_id = JalPortfolio.Unassigned if operation is None else self._portfolio.of_operation(operation)
        if tag_id == JalPortfolio.Unassigned:
            return ordered
        own = [x for x in ordered if self._portfolio.of_lot(x) == tag_id]
        return own + [x for x in ordered if self._portfolio.of_lot(x) != tag_id]


# ----------------------------------------------------------------------------------------------------------------------
# The open lots of a position with the portfolio of each, for the reports. When every assigned operation only opens
# lots the live lots are the answer; otherwise a portfolio replay, kept for the session until the ledger is rebuilt
# or an assignment changes.
class PortfolioLots:
    _store = None
    _assigned = None   # the assignments the replay in '_store' was made with

    # True if the assignments need a replay that hasn't run yet
    @classmethod
    def needs_replay(cls) -> bool:
        assigned = JalPortfolio.assignments()
        return cls._disposes() and (cls._store is None or cls._assigned != assigned)

    # Runs the replay if needed; 'progress(done, total)' is called after each operation
    @classmethod
    def prepare(cls, progress=None) -> None:
        if not cls.needs_replay():
            return
        cls.forget()
        assigned = JalPortfolio.assignments()
        store = jal.db.lots.ScratchLotStore('portfolio_lots')
        try:
            jal.db.lots.replay(store, PortfolioPolicy(jal.db.basis_policy.JalPolicy(), JalPortfolio()),
                               progress=progress)
        except Exception:
            store.detach()
            raise
        cls._store, cls._assigned = store, assigned

    # The store with the lots as the portfolios hold them
    @classmethod
    def store(cls):
        cls.prepare()
        return jal.db.lots.LedgerLotStore() if cls._store is None else cls._store

    # [(portfolio, lot)] of the position at 'timestamp'
    @classmethod
    def lots(cls, account, asset, timestamp: int) -> list:
        cls.prepare()
        portfolio = JalPortfolio()
        return [(portfolio.of_lot(x), x) for x in account.open_trades_list(asset, timestamp, store=cls._store)]

    # [(portfolio, deal)] of the account, from the replay when one is needed
    @classmethod
    def deals(cls, account, close_otypes=None) -> list:
        cls.prepare()
        portfolio = JalPortfolio()
        return [(portfolio.of_lot(x), x) for x in account.closed_trades_list(close_otypes=close_otypes, store=cls._store)]

    # {portfolio: (amount, tax)} of an asset payment or income, shared out by what each portfolio held before the
    # ex-date (or at payment time without one); an income opens a lot, so it goes whole to its own portfolio
    @classmethod
    def payment_parts(cls, payment) -> dict:
        if isinstance(payment, jal.db.operations.AssetIncome):
            return {JalPortfolio().of_operation(payment): (payment.amount(), payment.tax())}
        timestamp = payment.ex_date() - 1 if payment.ex_date() else payment.timestamp()
        held = {}
        for tag_id, lot in cls.lots(payment.account(), payment.asset(), timestamp):
            held[tag_id] = held.get(tag_id, Decimal('0')) + lot.open_qty()
        amounts = cls.share_out(payment.amount(), held)
        taxes = cls.share_out(payment.tax(), held)
        return {x: (amounts[x], taxes[x]) for x in amounts}

    # {portfolio: part} of 'value' in proportion to 'held' {portfolio: qty}; the last part takes the remainder, and
    # with nothing held the whole value is Unassigned
    @staticmethod
    def share_out(value: Decimal, held: dict) -> dict:
        total = sum(held.values(), Decimal('0'))
        if not total:
            return {JalPortfolio.Unassigned: value}
        parts, left = {}, value
        for i, tag_id in enumerate(sorted(held)):
            parts[tag_id] = left if i == len(held) - 1 else value * held[tag_id] / total
            left -= parts[tag_id]
        return parts

    # Drops the replay: the ledger it was made of is being rebuilt
    @classmethod
    def forget(cls) -> None:
        if cls._store is not None:
            cls._store.detach()
        cls._store = cls._assigned = None

    # True if an assigned operation disposes of lots, so that its portfolio may change which lots it takes
    @staticmethod
    def _disposes() -> bool:
        kinds = jal.db.operations.LedgerTransaction
        return bool(JalDB._read(
            "SELECT COUNT(*) FROM operation_portfolios AS p JOIN operations AS o ON o.id=p.operation_id "
            "LEFT JOIN trades AS t ON t.oid=o.id WHERE o.otype NOT IN (:income, :opening) "
            "AND NOT (o.otype=:trade AND CAST(t.qty AS REAL)>0)",
            [(":income", kinds.AssetIncome), (":opening", kinds.OpeningBalance), (":trade", kinds.Trade)]))


# ----------------------------------------------------------------------------------------------------------------------
# Which part of everything belongs to each portfolio, for many moments and operations: all the lots of the accounts are
# read once. A part is given as {portfolio: share}, the shares add up to 1 and what belongs to no lot is Unassigned.
class PortfolioShares(JalDB):
    def __init__(self, account_ids: list):
        super().__init__()
        self._assigned = JalPortfolio.assignments()
        self._shorts = set(self._read_to_list("SELECT oid FROM trades WHERE CAST(qty AS REAL)<0"))
        self._held = {}      # {(account_id, asset_id): ([timestamp], [{portfolio: qty}])}, what is held since then
        self._received = {}  # {(operation_id, account_id): {portfolio: qty}}
        self._opened = {}    # {(operation_id, account_id): [(timestamp, asset_id, qty, price)]}, brand new lots
        self._closed = {}    # {(operation_id, account_id): {portfolio: qty}}
        self._closed_assets = {}
        self._organizations = {x: jal.db.account.JalAccount(x).organization() for x in account_ids}
        self._payments = {}  # {operation_id: (account_id, asset_id, moment of holding, timestamp)}
        if account_ids:
            self._load(account_ids)

    def _load(self, account_ids: list) -> None:
        store = PortfolioLots.store()
        slices = {}
        for timestamp, otype, oid, m_oid, account_id, asset_id, price, qty, slice_id, *_ in store.states(account_ids):
            portfolio, qty = self._portfolio(otype, oid), Decimal(qty)
            change = qty - slices.get(slice_id, Decimal('0'))
            if slice_id not in slices:
                self._count(self._received, (m_oid, account_id), portfolio, qty)
                if oid == m_oid:
                    self._opened.setdefault((oid, account_id), []).append((timestamp, asset_id, qty, Decimal(price)))
            slices[slice_id] = qty
            moments, states = self._held.setdefault((account_id, asset_id), ([], []))
            held = dict(states[-1]) if states else {}
            held[portfolio] = held.get(portfolio, Decimal('0')) + change
            moments.append(timestamp)
            states.append({x: amount for x, amount in held.items() if amount})
        for m_oid, account_id, asset_id, otype, oid, qty in store.closings(account_ids):
            self._count(self._closed, (m_oid, account_id), self._portfolio(otype, oid), abs(Decimal(qty)))
            self._closed_assets.setdefault((m_oid, account_id), set()).add(asset_id)
        for oid, account_id, asset_id, ex_date, timestamp in self._read_to_list(
                "SELECT p.oid, p.account_id, s.asset_id, p.ex_date, p.timestamp FROM asset_payments AS p "
                "JOIN asset_symbol AS s ON s.id=p.symbol_id"):
            self._payments[oid] = (account_id, asset_id, ex_date - 1 if ex_date else timestamp, timestamp)

    def _portfolio(self, otype: int, oid: int) -> int:
        is_short = otype == jal.db.operations.LedgerTransaction.Trade and oid in self._shorts
        return JalPortfolio.Unassigned if is_short else self._assigned.get(oid, JalPortfolio.Unassigned)

    @staticmethod
    def _count(quantities: dict, key: tuple, portfolio: int, qty: Decimal) -> None:
        parts = quantities.setdefault(key, {})
        parts[portfolio] = parts.get(portfolio, Decimal('0')) + qty

    # Every portfolio that has ever had a lot, Unassigned included
    def portfolios(self) -> set:
        return {JalPortfolio.Unassigned} | {x for _, states in self._held.values() for held in states for x in held}

    # Shares of the portfolios in what the account holds of the asset at 'timestamp'
    def held(self, account_id: int, asset_id: int, timestamp: int) -> dict:
        return self._shares(self._quantities(account_id, asset_id, timestamp))

    # {portfolio: qty} of what the account holds of the asset at 'timestamp'
    def _quantities(self, account_id: int, asset_id: int, timestamp: int) -> dict:
        moments, states = self._held.get((account_id, asset_id), ([], []))
        i = bisect_right(moments, timestamp)
        return dict(states[i - 1]) if i else {}

    # Shares of the portfolios in the money or assets that an operation moved on the account
    def of_operation(self, operation_id: int, account_id: int) -> dict:
        key = (operation_id, account_id)
        if operation_id in self._payments:
            return self._of_payment(*self._payments[operation_id])
        if key not in self._closed:
            return self._shares(self._received.get(key, {}))
        parts = dict(self._closed[key])
        # A trade that closes a position may open the opposite one with the rest of its quantity
        for _, asset_id, qty, _ in self._opened.get(key, []):
            if asset_id in self._closed_assets[key]:
                owner = self._portfolio(jal.db.operations.LedgerTransaction.Trade, operation_id)
                parts[owner] = parts.get(owner, Decimal('0')) + qty
        return self._shares(parts)

    # Those who held the asset at the moment that gives the right to the payment: on the account or, as a broker may pay
    # to another account than it holds the asset on, on the other accounts of the broker. If nobody did, as with the
    # interest received in a sale of all bonds, those who were the last to hold it on the account.
    def _of_payment(self, account_id: int, asset_id: int, held_on: int, timestamp: int) -> dict:
        held = self._quantities(account_id, asset_id, held_on)
        if not held:
            for linked_id in self._linked(account_id):
                for portfolio, qty in self._quantities(linked_id, asset_id, held_on).items():
                    held[portfolio] = held.get(portfolio, Decimal('0')) + qty
        if not held:
            moments, states = self._held.get((account_id, asset_id), ([], []))
            held = next((x for x in reversed(states[:bisect_right(moments, timestamp)]) if x), {})
        return self._shares(held)

    # The other accounts of the same broker
    def _linked(self, account_id: int) -> list:
        organization = self._organizations.get(account_id, PredefinedAgents.Empty)
        if organization == PredefinedAgents.Empty:
            return []
        return [x for x, other in self._organizations.items() if other == organization and x != account_id]

    # Lots swapped for a lot of another portfolio, as the new lot belongs to the portfolio of the operation:
    # [(timestamp, operation_id, account_id, portfolio that gave, portfolio that received, asset_id, qty, price)]
    def exchanges(self) -> list:
        exchanges = []
        for key, opened in self._opened.items():
            for timestamp, asset_id, qty, price in opened:
                if key not in self._closed or asset_id in self._closed_assets[key]:
                    continue
                receiver = self._assigned.get(key[0], JalPortfolio.Unassigned)
                for giver, share in self._shares(self._closed[key]).items():
                    if giver != receiver:
                        exchanges.append((timestamp, *key, giver, receiver, asset_id, qty * share, price))
        return exchanges

    @staticmethod
    def _shares(quantities: dict) -> dict:
        return PortfolioLots.share_out(Decimal('1'), {x: qty for x, qty in quantities.items() if qty})


# ----------------------------------------------------------------------------------------------------------------------
# Assignments to review: a portfolio's disposal that took lots of other portfolios (its own ran out), and unassigned
# lots of a position that holds assigned ones too
class PortfolioReview:
    Spill = 1
    Unassigned = 2

    # [{'issue', 'operation', 'account', 'asset', 'qty', 'portfolio', 'others'}], oldest operation first: 'portfolio'
    # is the operation's own, 'others' the portfolios of the lots it took (Spill) or held beside it (Unassigned)
    @classmethod
    def items(cls) -> list:
        PortfolioLots.prepare()
        portfolio = JalPortfolio()
        items = cls._spills(portfolio) + cls._unassigned(portfolio)
        return sorted(items, key=lambda x: (x['operation'].timestamp(), x['operation'].id(), x['issue']))

    @staticmethod
    def _spills(portfolio) -> list:
        if PortfolioLots._store is None:   # no assigned disposals, nothing can spill
            return []
        store = PortfolioLots._store
        items = {}
        for deal_id in store.deals_closed_by_any(list(portfolio._assigned)):
            deal = jal.db.closed_trade.JalClosedTrade(deal_id, store=store)
            own, taken = portfolio.of_operation(deal.close_operation()), portfolio.of_lot(deal)
            if taken == own or portfolio.is_short(deal):   # covering a short takes nobody's lots
                continue
            key = (deal.close_operation().id(), deal.account().id(), deal.asset().id())
            item = items.setdefault(key, {'issue': PortfolioReview.Spill, 'operation': deal.close_operation(),
                                          'account': deal.account(), 'asset': deal.asset(), 'qty': Decimal('0'),
                                          'portfolio': own, 'others': set()})
            item['qty'] += deal.qty()
            item['others'].add(taken)
        return list(items.values())

    @staticmethod
    def _unassigned(portfolio) -> list:
        store = jal.db.lots.LedgerLotStore() if PortfolioLots._store is None else PortfolioLots._store
        positions = {(account_id, asset_id) for account_id, asset_id, qty in store.slices() if qty}
        items = []
        for account_id, asset_id in sorted(positions):
            account, asset = jal.db.account.JalAccount(account_id), jal.db.asset.JalAsset(asset_id)
            lots = [x for x in account.open_trades_list(asset, store=PortfolioLots._store) if not portfolio.is_short(x)]
            assigned = {portfolio.of_lot(x) for x in lots} - {JalPortfolio.Unassigned}
            if not assigned:
                continue
            openers = {}
            for lot in lots:
                if portfolio.of_lot(lot) == JalPortfolio.Unassigned:
                    item = openers.setdefault(lot.open_operation().id(), {
                        'issue': PortfolioReview.Unassigned, 'operation': lot.open_operation(), 'account': account,
                        'asset': asset, 'qty': Decimal('0'), 'portfolio': JalPortfolio.Unassigned, 'others': assigned})
                    item['qty'] += lot.open_qty()
            items += list(openers.values())
        return items
