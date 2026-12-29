import csv
import os
from collections import namedtuple
from decimal import Decimal

from PySide6.QtWidgets import QApplication
from jal.constants import AccountStatus, AssetLocation, BookAccount, PredefinedAccountType, PredefinedAgents, \
    PredefinedAsset, SymbolId
from jal.db.account import JalAccount
from jal.db.asset import JalAsset
from jal.db.clock import local_time
from jal.db.db import JalDB
from jal.db.helpers import format_decimal, is_day_marker
from jal.db.operations import LedgerTransaction, AssetPayment, AssetIncome, ChainAction, CorporateAction, OpeningBalance
from jal.db.peer import JalPeer
from jal.db.display_format import ts2dt


# A lot as one operation left it; 'qty' is negative for a short position and 'cost' is per unit, in account currency
LotState = namedtuple('LotState', ['account', 'asset', 'lot', 'opened_by', 'acquired', 'acquired_day', 'qty', 'cost'])


# ----------------------------------------------------------------------------------------------------------------------
# Writes the ledger of the given accounts between two timestamps, both included, into a set of CSV files. It only reads
# what the ledger rebuild has stored. The columns are described in the user manual: a change here is a change there.
# Names of columns, operations and types are data for other programs and are never translated.
class CsvExport(JalDB):
    ACCOUNTS = 'accounts.csv'
    ASSETS = 'assets.csv'
    MOVEMENTS = 'movements.csv'
    LOT_CHANGES = 'lot_changes.csv'
    OPEN_LOTS = 'open_lots.csv'
    BALANCES = 'balances.csv'
    COLUMNS = {
        ACCOUNTS: ['account_id', 'name', 'number', 'type', 'currency', 'status', 'organization', 'country', 'precision',
                   'opened_on', 'closed_on'],
        ASSETS: ['asset_id', 'type', 'symbol', 'other_symbols', 'name', 'exchange', 'isin', 'cusip', 'figi', 'reg_code',
                 'country', 'expiry', 'principal'],
        MOVEMENTS: ['operation_id', 'time', 'operation', 'subtype', 'account_id', 'account', 'book', 'asset_id',
                    'asset', 'quantity', 'value', 'currency', 'peer', 'category', 'tag', 'number', 'note'],
        LOT_CHANGES: ['operation_id', 'time', 'operation', 'account_id', 'account', 'asset_id', 'asset', 'lot_id',
                      'opened_by', 'acquired', 'quantity', 'unit_cost', 'currency'],
        OPEN_LOTS: ['moment', 'time', 'account_id', 'account', 'asset_id', 'asset', 'lot_id', 'opened_by', 'acquired',
                    'quantity', 'unit_cost', 'currency'],
        BALANCES: ['moment', 'time', 'account_id', 'account', 'asset_id', 'asset', 'quantity', 'value', 'currency']
    }
    START, END = 'start', 'end'   # values of 'moment'
    # Money and debt are one balance: the ledger splits a payment between them when it goes beyond the money available
    BOOKS = {BookAccount.Costs: 'spending', BookAccount.Incomes: 'income', BookAccount.Money: 'money',
             BookAccount.Assets: 'asset', BookAccount.Liabilities: 'money', BookAccount.Transfers: 'transit',
             BookAccount.Opening: 'opening'}
    OPERATIONS = {
        LedgerTransaction.IncomeSpending: 'income_spending', LedgerTransaction.AssetPayment: 'asset_payment',
        LedgerTransaction.Trade: 'trade', LedgerTransaction.Transfer: 'transfer',
        LedgerTransaction.CorporateAction: 'corporate_action', LedgerTransaction.Conversion: 'conversion',
        LedgerTransaction.Swap: 'swap', LedgerTransaction.Bridge: 'bridge',
        LedgerTransaction.AssetIncome: 'asset_income', LedgerTransaction.ChainAction: 'chain_action',
        LedgerTransaction.OpeningBalance: 'opening_balance'
    }
    SUBTYPES = {
        LedgerTransaction.AssetPayment: {
            AssetPayment.Dividend: 'dividend', AssetPayment.BondInterest: 'bond_interest',
            AssetPayment.AssetFee: 'asset_fee', AssetPayment.DepositaryFee: 'depositary_fee',
            AssetPayment.PositionFinancing: 'position_financing', AssetPayment.TransactionTax: 'transaction_tax'},
        LedgerTransaction.AssetIncome: {
            AssetIncome.StockDividend: 'stock_dividend', AssetIncome.StockVesting: 'stock_vesting',
            AssetIncome.StakingReward: 'staking_reward', AssetIncome.Reward: 'reward',
            AssetIncome.DustAttack: 'dust_attack', AssetIncome.RebaseAdjustment: 'rebase_adjustment',
            AssetIncome.TokenRentReturn: 'token_rent_return', AssetIncome.LendingInterest: 'lending_interest'},
        LedgerTransaction.CorporateAction: {
            CorporateAction.Merger: 'merger', CorporateAction.SpinOff: 'spin_off',
            CorporateAction.SymbolChange: 'symbol_change', CorporateAction.Split: 'split',
            CorporateAction.Delisting: 'delisting', CorporateAction.WriteOff: 'write_off'},
        LedgerTransaction.ChainAction: {
            ChainAction.Authorization: 'authorization', ChainAction.FailedTransaction: 'failed_transaction',
            ChainAction.PositionCommand: 'position_command', ChainAction.NoOp: 'no_op',
            ChainAction.ContractCall: 'contract_call', ChainAction.TokenAccountRent: 'token_account_rent'},
        LedgerTransaction.OpeningBalance: {OpeningBalance.Money: 'money', OpeningBalance.Asset: 'asset'}
    }
    # What an operation says of itself: (id, subtype, number, second number, note, whether its time is a day only)
    _DETAILS = {
        LedgerTransaction.IncomeSpending: "SELECT oid, 0, number, '', note, 0 FROM actions",
        LedgerTransaction.AssetPayment: "SELECT oid, type, number, '', note, timestamp_day_only FROM asset_payments",
        LedgerTransaction.Trade: "SELECT oid, 0, number, '', note, 0 FROM trades",
        LedgerTransaction.Transfer: "SELECT oid, 0, number, '', note, 0 FROM transfers",
        LedgerTransaction.CorporateAction: "SELECT oid, type, number, '', note, timestamp_day_only FROM asset_actions",
        LedgerTransaction.Conversion: "SELECT oid, 0, tx_hash, '', note, 0 FROM conversions",
        LedgerTransaction.Swap: "SELECT oid, 0, tx_hash, in_tx_hash, note, 0 FROM swaps",
        LedgerTransaction.Bridge: "SELECT oid, 0, out_tx_hash, in_tx_hash, note, 0 FROM bridges",
        LedgerTransaction.AssetIncome: "SELECT oid, type, number, '', note, timestamp_day_only FROM asset_incomes",
        LedgerTransaction.ChainAction: "SELECT oid, type, number, '', note, timestamp_day_only FROM chain_actions",
        LedgerTransaction.OpeningBalance: "SELECT oid, type, '', '', note, 0 FROM opening_balances"
    }

    def __init__(self, account_ids: list, begin: int, end: int):
        super().__init__()
        self._accounts = {x: JalAccount(x) for x in sorted(set(account_ids))}
        self._ids = ','.join(str(int(x)) for x in self._accounts)
        self._begin = begin
        self._end = end
        self._symbols = {}    # {asset id: symbol} of every asset the files mention
        self._details = {}    # {operation id: (subtype, number, note, time is a day only)}

    @staticmethod
    def tr(text):
        return QApplication.translate("CsvExport", text)

    # Why the export can't be made, an empty string if it can
    def refusal(self) -> str:
        if not self._accounts:
            return self.tr("No account is selected for export")
        if self._begin > self._end:
            return self.tr("The export period ends before it starts")
        reached = self._read("SELECT MAX(timestamp) FROM ledger")
        reached = int(reached) if reached else 0
        # A rebuild may have stopped between operations of the same second. The event of a chain action posts nothing.
        missing = self._read("SELECT COUNT(*) FROM ledger_sequence AS s JOIN operations AS o ON o.id=s.operation_id "
                             "WHERE s.timestamp>=:reached AND s.timestamp<=:end "
                             "AND NOT (o.otype=:chain_action AND s.opart=:event) AND NOT EXISTS "
                             "(SELECT 1 FROM ledger AS l WHERE l.timestamp>=:reached AND l.oid=s.operation_id "
                             "AND l.account_id=s.account_id)",
                             [(":reached", reached), (":end", self._end),
                              (":chain_action", LedgerTransaction.ChainAction), (":event", ChainAction.Whole)])
        if missing and not reached:
            return self.tr("The ledger is empty, rebuild it first")
        if missing:
            return self.tr("Not all operations of the period are in the ledger, it ends at ") + ts2dt(reached) + ".\n" \
                + self.tr("Rebuild the ledger or export a period that ends earlier.")
        return ''

    # Names of the files that are in the folder already
    @classmethod
    def existing_files(cls, folder: str) -> list:
        return [x for x in cls.COLUMNS if os.path.exists(os.path.join(folder, x))]

    # Writes all the files; they replace the existing ones only when every one of them is written
    def save(self, folder: str) -> None:
        refusal = self.refusal()
        if refusal:
            raise ValueError(refusal)
        written = {}
        try:
            for name, rows in self.tables().items():
                path = os.path.join(folder, name)
                written[path + '.tmp'] = path
                with open(path + '.tmp', 'w', encoding='utf-8-sig', newline='') as csv_file:   # Excel needs the BOM
                    writer = csv.writer(csv_file)
                    writer.writerow(self.COLUMNS[name])
                    writer.writerows(rows)
            for temporary, path in written.items():
                os.replace(temporary, path)
        finally:
            for temporary in written:
                if os.path.exists(temporary):
                    os.remove(temporary)

    # The content of the files, {name: rows}
    def tables(self) -> dict:
        self._symbols = {}
        self._details = self._load_details()
        lot_changes, open_lots = self._lots()
        tables = {self.MOVEMENTS: self._movements(), self.LOT_CHANGES: lot_changes, self.OPEN_LOTS: open_lots,
                  self.BALANCES: self._balances(), self.ACCOUNTS: self._account_rows()}
        tables[self.ASSETS] = self._asset_rows()   # the last one, as it lists what the others mention
        return tables

    # ------------------------------------------------------------------------------------------------------------------
    # Name of the constant of 'constants' that has the given value, in lower case
    @staticmethod
    def _constant(constants, value: int) -> str:
        return next((k.lower() for k, v in vars(constants).items() if type(v) is int and v == value), '')

    # All the significant digits, without an exponent or trailing zeros
    @staticmethod
    def _number(value: Decimal) -> str:
        return format(Decimal(format_decimal(value)), 'f') if value else '0'

    # A moment on the user's own clock with its UTC offset, or just the date if only the day is known
    @staticmethod
    def _time(timestamp: int, day_only: bool = False) -> str:
        if day_only or is_day_marker(timestamp):
            return local_time(timestamp, day_only=True).date().isoformat()
        return local_time(timestamp).isoformat()

    def _symbol(self, asset_id: int) -> str:
        if asset_id not in self._symbols:
            self._symbols[asset_id] = JalAsset(asset_id).symbol()
        return self._symbols[asset_id]

    def _currency(self, account_id: int) -> str:
        return self._symbol(self._accounts[account_id].currency())

    def _load_details(self) -> dict:
        details = {}
        for otype, sql in self._DETAILS.items():
            subtypes = self.SUBTYPES.get(otype, {})
            for oid, subtype, number, second, note, day_only in self._read_to_list(sql):
                numbers = [x for x in dict.fromkeys([number, second]) if x]
                details[oid] = (subtypes.get(subtype, ''), ';'.join(numbers), note or '', bool(day_only))
        return details

    # {id: name with the names of its parents, 'Spending/Food'} for a table that is a tree
    def _paths(self, table: str, name_field: str) -> dict:
        rows = {x[0]: (x[1], x[2]) for x in self._read_to_list(f"SELECT id, pid, {name_field} FROM {table}")}
        paths = {}
        for item in rows:
            names, pid = [], item
            while pid and pid in rows:   # the root is 0 and may be a row that is its own parent
                names.insert(0, rows[pid][1])
                pid = rows[pid][0]
            paths[item] = '/'.join(names)
        return paths

    # ------------------------------------------------------------------------------------------------------------------
    # Every posting of the ledger. The values of one operation add up to zero on every account it touches.
    def _movements(self) -> list:
        categories = self._paths('categories', 'name')
        tags = self._paths('tags', 'tag')
        peers = dict(self._read_to_list("SELECT id, name FROM agents WHERE id!=:empty",
                                        [(":empty", PredefinedAgents.Empty)]))
        line_notes = dict(self._read_to_list("SELECT id, note FROM action_details WHERE note!=''"))
        rows = []
        query = self._exec("SELECT timestamp, otype, oid, opart, book_account, asset_id, account_id, amount, value, "
                           f"peer_id, category_id, tag_id FROM ledger WHERE account_id IN ({self._ids}) "
                           "AND timestamp>=:begin AND timestamp<=:end ORDER BY id",
                           [(":begin", self._begin), (":end", self._end)], forward_only=True)
        while query.next():
            timestamp, otype, oid, opart, book, asset_id, account_id, amount, value, peer, category, tag = \
                self._read_record(query)
            subtype, number, note, day_only = self._details[oid]
            if otype == LedgerTransaction.IncomeSpending and book in (BookAccount.Costs, BookAccount.Incomes):
                note = line_notes.get(opart, '')   # the note of the operation itself goes with its money
            if not self._carries_asset(book, asset_id, account_id):
                value = amount
            rows.append([oid, self._time(timestamp, day_only), self.OPERATIONS[otype], subtype,
                         account_id, self._accounts[account_id].name(), self.BOOKS[book], asset_id,
                         self._symbol(asset_id), self._number(Decimal(amount)), self._number(Decimal(value)),
                         self._currency(account_id), peers.get(peer, ''), categories.get(category, ''),
                         tags.get(tag, ''), number, note])
        return rows

    # True for a posting of a quantity that has a value apart from it, false for a posting of money
    def _carries_asset(self, book: int, asset_id: int, account_id: int) -> bool:
        return book == BookAccount.Assets or \
            (book == BookAccount.Transfers and asset_id != self._accounts[account_id].currency())

    # What every account held before the first moment of the period and at its last one
    def _balances(self) -> list:
        rows = []
        for moment, timestamp in ((self.START, self._begin - 1), (self.END, self._end)):
            held = {}
            query = self._exec("SELECT account_id, asset_id, book_account, amount_acc, value_acc FROM ledger "
                               f"WHERE id IN (SELECT MAX(id) FROM ledger WHERE account_id IN ({self._ids}) "
                               "AND book_account IN (:money, :debt, :assets) AND timestamp<=:timestamp "
                               "GROUP BY account_id, asset_id, book_account)",
                               [(":money", BookAccount.Money), (":debt", BookAccount.Liabilities),
                                (":assets", BookAccount.Assets), (":timestamp", timestamp)])
            while query.next():
                account_id, asset_id, book, amount, value = self._read_record(query)
                amount = Decimal(amount)
                value = Decimal(value) if book == BookAccount.Assets else amount
                before = held.get((account_id, asset_id), (Decimal('0'), Decimal('0')))
                held[(account_id, asset_id)] = (before[0] + amount, before[1] + value)
            for (account_id, asset_id), (amount, value) in sorted(held.items()):
                if amount or value:
                    rows.append([moment, self._period_bound(moment), account_id, self._accounts[account_id].name(),
                                 asset_id, self._symbol(asset_id), self._number(amount), self._number(value),
                                 self._currency(account_id)])
        return rows

    # The start and the end are moments even at midnight, when a stored time would mean a day
    def _period_bound(self, moment: str) -> str:
        return local_time(self._begin if moment == self.START else self._end).isoformat()

    # ------------------------------------------------------------------------------------------------------------------
    # Rows of LOT_CHANGES and of OPEN_LOTS, from the states of the lots that the ledger rebuild stores
    def _lots(self) -> tuple:
        changes, open_lots = [], []
        lots, start_is_taken = {}, False
        short = {x for x in self._read_to_list("SELECT oid FROM trades WHERE CAST(qty AS REAL)<0")}
        opened_at = {}
        for oid, timestamp in self._read_to_list("SELECT oid, MIN(timestamp) FROM trades_opened WHERE m_oid=oid "
                                                 "GROUP BY oid"):
            opened_at[oid] = timestamp
        query = self._exec("SELECT timestamp, otype, oid, m_otype, m_oid, account_id, asset_id, price, remaining_qty, "
                           f"c_price, c_fx, slice_id, acquired FROM trades_opened WHERE account_id IN ({self._ids}) "
                           "AND timestamp<=:end ORDER BY timestamp, id", [(":end", self._end)], forward_only=True)
        while query.next():
            timestamp, otype, oid, m_otype, m_oid, account_id, asset_id, price, qty, c_price, c_fx, lot, acquired = \
                self._read_record(query)
            if timestamp >= self._begin and not start_is_taken:
                open_lots += self._open_lot_rows(self.START, lots)
                start_is_taken = True
            qty = -Decimal(qty) if otype == LedgerTransaction.Trade and oid in short else Decimal(qty)
            day_only = acquired == opened_at.get(oid) and self._details[oid][3]
            state = LotState(account_id, asset_id, lot, oid, acquired, day_only, qty,
                             Decimal(price) * Decimal(c_price) * Decimal(c_fx))
            previous = lots.get(lot)
            lots[lot] = state
            if timestamp >= self._begin:
                for change in self._lot_change(previous, state):
                    changes.append([m_oid, self._time(timestamp, self._details[m_oid][3]), self.OPERATIONS[m_otype]]
                                   + self._lot_row(change))
        if not start_is_taken:
            open_lots += self._open_lot_rows(self.START, lots)
        open_lots += self._open_lot_rows(self.END, lots)
        return changes, open_lots

    # What has to be added to 'previous' to get 'state'; a lot that got another cost or date is taken out and put back
    @staticmethod
    def _lot_change(previous, state) -> list:
        if previous is None:
            changes = [state]
        elif (previous.cost, previous.acquired) == (state.cost, state.acquired):
            changes = [state._replace(qty=state.qty - previous.qty)]
        else:
            changes = [previous._replace(qty=-previous.qty), state]
        return [x for x in changes if x.qty]

    def _open_lot_rows(self, moment: str, lots: dict) -> list:
        held = sorted([x for x in lots.values() if x.qty], key=lambda x: (x.account, x.asset, x.acquired, x.lot))
        return [[moment, self._period_bound(moment)] + self._lot_row(x) for x in held]

    def _lot_row(self, lot) -> list:
        return [lot.account, self._accounts[lot.account].name(), lot.asset, self._symbol(lot.asset), lot.lot,
                lot.opened_by, self._time(lot.acquired, lot.acquired_day), self._number(lot.qty),
                self._number(lot.cost), self._currency(lot.account)]

    # ------------------------------------------------------------------------------------------------------------------
    # The address of a wallet is left out: an extended public key kept there reveals all addresses of the wallet
    def _account_rows(self) -> list:
        return [[account_id, x.name(), x.number(), self._constant(PredefinedAccountType, x.account_type()),
                 self._currency(account_id), self._constant(AccountStatus, x.status()),
                 JalPeer(x.organization()).name() if x.organization() != PredefinedAgents.Empty else '',
                 x.country().code(), x.precision(),
                 self._date(x.opened_on()), self._date(x.closed_on())] for account_id, x in self._accounts.items()]

    def _asset_rows(self) -> list:
        rows = []
        for asset_id, symbol in sorted(self._symbols.items()):
            asset = JalAsset(asset_id)
            listings = self._read_to_list("SELECT symbol, location_id FROM asset_symbol WHERE asset_id=:id ORDER BY id",
                                          [(":id", asset_id)])
            others = [x for x in dict.fromkeys(x[0] for x in listings) if x != symbol]
            exchanges = dict.fromkeys(self._constant(AssetLocation, x[1]) for x in listings
                                      if x[1] != AssetLocation.UNDEFINED)
            identifiers = [';'.join(dict.fromkeys(asset.identifiers_of(x)))
                           for x in (SymbolId.ISIN, SymbolId.CUSIP, SymbolId.FIGI, SymbolId.REG_CODE)]
            principal = asset.principal()
            rows.append([asset_id, self._constant(PredefinedAsset, asset.type()), symbol, ';'.join(others),
                         asset.name(), ';'.join(exchanges)] + identifiers +
                        [asset.country().code(), self._date(asset.expiry()),
                         self._number(principal) if principal else ''])
        return rows

    # A date kept as a timestamp, empty if there is none
    def _date(self, timestamp: int) -> str:
        return self._time(timestamp, day_only=True) if timestamp else ''
