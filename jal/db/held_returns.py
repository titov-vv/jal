from __future__ import annotations
from decimal import Decimal

from jal.constants import PredefinedAgents
from jal.db.db import JalDB
from jal.db.account import JalAccount
from jal.db.asset import JalAsset
from jal.db.clock import day_finish, local_datetime
from jal.db.lots import LedgerLotStore
from jal.db.operations import AssetIncome
from jal.db.portfolio import JalPortfolio, PortfolioLots


# ----------------------------------------------------------------------------------------------------------------------
# Money that went into the lots held at 'timestamp' and came out of them since they were bought: their cost, fees and
# taxes against their part of every payment. What was sold is left out together with what it was paid. In 'currency_id',
# at the rate of the day of each flow.
# A lot is known by the operation that opened it, also after transfers and corporate actions, and what it was paid
# travels with it. Its 'basis' is how many units of that operation it carries the cost of: a split or a transfer
# doesn't change it and a spin-off shares it between two assets.
class HeldReturns(JalDB):
    def __init__(self, timestamp: int, currency_id: int, by_portfolio: bool = False):
        super().__init__()
        self._currency_id = currency_id
        self._portfolio = JalPortfolio()
        self._shorts = set(self._read_to_list("SELECT oid FROM trades WHERE CAST(qty AS REAL)<0"))
        accounts = JalAccount.get_all_accounts(min_status=0, include_hidden=True)
        self._currencies = {x.id(): x.currency() for x in accounts}
        self._organizations = {x.id(): x.organization() for x in accounts}
        self._charges = self._load_charges()
        self._opened = {}     # {operation_id: (account_id, timestamp, price)} where, when and at what price
        self._held = {}       # {(account_id, asset_id): {slice_id: (operation_id, qty, basis, payments)}}
        self._taken = {}      # {(operation_id, m_oid): (basis, payments)} taken from a lot by the operation 'm_oid'
        store = PortfolioLots.store() if by_portfolio else LedgerLotStore()
        self._load([x for x in store.states(list(self._currencies)) if x[0] <= timestamp], self._load_payments(timestamp))

    # {portfolio: [(day, amount)]} of the position, money that was put in (+) and taken out (-). None for a short one.
    def flows(self, account_id: int, asset_id: int):
        flows = {}
        for operation_id, qty, basis, payments in self._held.get((account_id, asset_id), {}).values():
            if not qty:
                continue
            if operation_id in self._shorts:
                return None
            on_account, opened_at, price = self._opened[operation_id]
            charge, is_free = self._charges.get(operation_id, (Decimal('0'), False))
            lot = flows.setdefault(self._portfolio.of_id(operation_id), [])
            lot.append(self._flow(opened_at, on_account, basis * (charge if is_free else price + charge)))
            lot += [self._flow(paid_at, payer_id, -amount) for paid_at, payer_id, amount in payments]
        return flows

    # {portfolio: (cost, day)} of the position: what its lots cost when they were bought, without fees, at the rate of
    # that day, which is None if there were several. The cost is None if a rate is missing. A short lot has a negative
    # cost, as it was received.
    def costs(self, account_id: int, asset_id: int) -> dict:
        costs = {}
        for operation_id, _, basis, _ in self._lots(account_id, asset_id):
            on_account, opened_at, price = self._opened[operation_id]
            is_short = operation_id in self._shorts
            day, cost = self._flow(opened_at, on_account, -basis * price if is_short else basis * price)
            portfolio = JalPortfolio.Unassigned if is_short else self._portfolio.of_id(operation_id)
            total, bought = costs.get(portfolio, (Decimal('0'), day))
            total = None if total is None or (basis * price and not cost) else total + cost
            costs[portfolio] = (total, day if bought == day else None)
        return costs

    def _flow(self, timestamp: int, account_id: int, amount: Decimal) -> tuple:
        day = day_finish(local_datetime(timestamp).date())
        return day, amount * JalAsset(self._currencies[account_id]).quote(day, self._currency_id)[1]

    # [(moment of the right to it, paid at, account_id, asset_id, amount after tax)] in the order of time
    def _load_payments(self, timestamp: int) -> list:
        payments = self._read_to_list(
            "SELECT p.timestamp, p.ex_date, p.account_id, s.asset_id, p.amount, p.tax FROM asset_payments AS p "
            f"JOIN asset_symbol AS s ON s.id=p.symbol_id WHERE p.timestamp<={int(timestamp)}")
        return sorted([(ex_date - 1 if ex_date else paid_at, paid_at, account_id, asset_id, Decimal(amount) - Decimal(tax))
                       for paid_at, ex_date, account_id, asset_id, amount, tax in payments])

    # Goes through the states of lots and the payments in the order of time
    def _load(self, states: list, payments: list) -> None:
        i = 0
        for right_at, *payment in payments:
            while i < len(states) and states[i][0] <= right_at:
                self._apply_state(states[i])
                i += 1
            self._apply_payment(*payment)
        for state in states[i:]:
            self._apply_state(state)

    # A lot that gets smaller loses a part of what it was paid, and lots made of this part by the same operation get it
    def _apply_state(self, state: list) -> None:
        _, _, operation_id, m_oid, account_id, asset_id, price, qty, slice_id, c_price, _, acquired = state
        self._opened.setdefault(operation_id, (account_id, acquired, Decimal(price)))
        position = self._held.setdefault((account_id, asset_id), {})
        qty, basis = Decimal(qty), Decimal(qty) * Decimal(c_price)
        if slice_id in position:
            _, old_qty, old_basis, payments = position[slice_id]
            if qty < old_qty:
                left = qty / old_qty
                taken_basis, taken = self._taken.get((operation_id, m_oid), (Decimal('0'), []))
                self._taken[(operation_id, m_oid)] = (taken_basis + old_basis * (1 - left),
                                                      taken + self._part(payments, 1 - left))
                payments = self._part(payments, left)
        else:
            taken_basis, taken = self._taken.get((operation_id, m_oid), (Decimal('0'), []))
            payments = self._part(taken, basis / taken_basis) if taken_basis else []
        position[slice_id] = (operation_id, qty, basis, payments)

    @staticmethod
    def _part(payments: list, share: Decimal) -> list:
        return [(paid_at, account_id, amount * share) for paid_at, account_id, amount in payments] if share else []

    # Shares a payment among the lots that had the right to it
    def _apply_payment(self, paid_at: int, account_id: int, asset_id: int, amount: Decimal) -> None:
        lots = self._lots(account_id, asset_id)
        if not lots:     # a broker may hold an asset on one account and pay for it to another one
            lots = [x for linked in self._linked(account_id) for x in self._lots(linked, asset_id)]
        total = sum((qty for _, qty, _, _ in lots), Decimal('0'))
        for _, qty, _, payments in lots:
            payments.append((paid_at, account_id, amount * qty / total))

    def _lots(self, account_id: int, asset_id: int) -> list:
        return [x for x in self._held.get((account_id, asset_id), {}).values() if x[1]]

    # The other accounts of the same broker
    def _linked(self, account_id: int) -> list:
        organization = self._organizations.get(account_id, PredefinedAgents.Empty)
        if organization == PredefinedAgents.Empty:
            return []
        return [x for x, other in self._organizations.items() if other == organization and x != account_id]

    # {operation_id: (fee or tax per unit, True if the asset itself was a payment)}. Shares received as a
    # dividend cost nothing, those received as pay cost what they were given for.
    def _load_charges(self) -> dict:
        charges = {}
        for operation_id, account_id, qty, fee, payer_id in self._read_to_list(
                "SELECT t.oid, t.account_id, t.qty, f.amount, f.account_id FROM trades AS t "
                "JOIN fees AS f ON f.operation_id=t.oid "
                "WHERE f.symbol_id IS NULL"):     # a fee taken in coins costs no money
            if self._currencies[payer_id] == self._currencies[account_id] and Decimal(qty):
                charge, _ = charges.get(operation_id, (Decimal('0'), False))
                charges[operation_id] = (charge + Decimal(fee) / abs(Decimal(qty)), False)
        for operation_id, kind, qty, tax in self._read_to_list("SELECT oid, type, amount, tax FROM asset_incomes"):
            if Decimal(qty):
                charges[operation_id] = (Decimal(tax) / Decimal(qty), kind == AssetIncome.StockDividend)
        return charges
