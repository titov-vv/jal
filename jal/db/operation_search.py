from collections import defaultdict
from jal.constants import PredefinedAsset, SymbolId
from jal.db.db import JalDB
from jal.db.helpers import is_day_marker
from jal.db.operations import LedgerTransaction, CorporateAction, ChainAction


# ----------------------------------------------------------------------------------------------------------------------
# Texts the list of operations is searched in, read for all operations at once: building an operation object for each
# row takes many times longer. The comparison itself is left to Python, as SQLite ignores the case of Latin letters only.
class OperationSearch(JalDB):
    # What is read for a type of operation: its table and, by the kind of a text, the columns that hold it or refer to it.
    # 'money' are the accounts whose currency the operation shows, 'event' is a subtype the operation is named by.
    SOURCES = {
        LedgerTransaction.IncomeSpending: ("actions", {'text': ("note", "number"), 'account': ("account_id",),
                                           'money': ("account_id",), 'currency': ("alt_currency_id",)}),
        LedgerTransaction.AssetPayment: ("asset_payments", {'text': ("note", "number"), 'account': ("account_id",),
                                         'money': ("account_id",), 'symbol': ("symbol_id",)}),
        LedgerTransaction.AssetIncome: ("asset_incomes", {
            'text': ("note", "number"), 'account': ("account_id",),
            'money': ("CASE WHEN CAST(tax AS REAL)!=0 THEN account_id END",), 'symbol': ("symbol_id",)}),
        LedgerTransaction.Trade: ("trades", {'text': ("note", "number"), 'account': ("account_id",),
                                  'money': ("account_id",), 'symbol': ("symbol_id",)}),
        LedgerTransaction.Transfer: ("transfers", {
            'text': ("note", "number", "counterparty_address"), 'account': ("withdrawal_account", "deposit_account"),
            'money': ("CASE WHEN symbol_id IS NULL THEN withdrawal_account END",
                      "CASE WHEN symbol_id IS NULL THEN deposit_account END"), 'symbol': ("symbol_id",)}),
        LedgerTransaction.CorporateAction: ("asset_actions", {'text': ("note", "number"), 'account': ("account_id",),
                                            'symbol': ("symbol_id",), 'event': ("type",)}),
        LedgerTransaction.Conversion: ("conversions", {'text': ("note", "tx_hash"), 'account': ("account_id",),
                                       'symbol': ("out_symbol_id", "in_symbol_id")}),
        LedgerTransaction.Swap: ("swaps", {'text': ("note", "tx_hash", "in_tx_hash"),
                                 'account': ("account_id", "in_account_id"),
                                 'symbol': ("out_symbol_id", "in_symbol_id")}),
        LedgerTransaction.Bridge: ("bridges", {'text': ("note", "out_tx_hash", "in_tx_hash"),
                                   'account': ("out_account_id", "in_account_id"),
                                   'symbol': ("out_symbol_id", "in_symbol_id")}),
        LedgerTransaction.ChainAction: ("chain_actions", {'text': ("note", "number"), 'account': ("account_id",),
                                        'symbol': ("symbol_id",), 'event': ("type",)}),
        LedgerTransaction.OpeningBalance: ("opening_balances", {
            'text': ("note",), 'account': ("account_id",),
            'money': ("CASE WHEN symbol_id IS NULL THEN account_id END",), 'symbol': ("symbol_id",)})
    }
    _LISTED = "(SELECT operation_id FROM ledger_sequence WHERE timestamp>=:begin AND timestamp<=:end)"

    # Returns {operation id: lower-case text} for the operations listed in the given time range: what the list shows of
    # them and the names they refer to. Left out are dates, amounts, portfolios and the words JAL describes them with.
    @classmethod
    def texts(cls, begin: int, end: int) -> dict:
        period = [(":begin", begin), (":end", end)]
        texts = defaultdict(dict)   # dict as an ordered set: parts of an operation repeat the same names
        names = cls._names()
        for oid, *ids in cls._rows("SELECT DISTINCT oid, asset_id, peer_id, category_id, tag_id FROM ledger "
                                   "WHERE timestamp>=:begin AND timestamp<=:end", period):
            for key in zip(('asset', 'peer', 'category', 'tag'), ids):
                texts[oid].update(dict.fromkeys(names.get(key, ())))
        for otype, (table, columns) in cls.SOURCES.items():
            kinds = [(kind, column) for kind, group in columns.items() for column in group]
            events = {LedgerTransaction.CorporateAction: CorporateAction, LedgerTransaction.ChainAction: ChainAction}
            event_names = events[otype].subtype_names() if otype in events else {}
            for oid, *values in cls._rows(f"SELECT oid, {', '.join(x[1] for x in kinds)} FROM {table} "
                                          f"WHERE oid IN {cls._LISTED}", period):
                for (kind, _column), value in zip(kinds, values):
                    if kind == 'text':
                        texts[oid][value] = None
                    elif kind == 'event':
                        texts[oid][event_names.get(value, '')] = None
                    else:
                        texts[oid].update(dict.fromkeys(names.get((kind, value), ())))
        for oid, symbol_id in cls._rows("SELECT action_id, symbol_id FROM asset_action_results "
                                        f"WHERE action_id IN {cls._LISTED}", period):
            texts[oid].update(dict.fromkeys(names.get(('symbol', symbol_id), ())))
        for oid, account_id, symbol_id in cls._rows("SELECT operation_id, account_id, symbol_id FROM fees "
                                                    f"WHERE operation_id IN {cls._LISTED}", period):
            paid_in = ('symbol', symbol_id) if symbol_id else ('money', account_id)
            for key in (('account', account_id), paid_in):
                texts[oid].update(dict.fromkeys(names.get(key, ())))
        for oid, note in cls._rows(f"SELECT pid, note FROM action_details WHERE pid IN {cls._LISTED}", period):
            texts[oid][note] = None
        return {oid: "\n".join(str(x) for x in items if x).casefold() for oid, items in texts.items()}

    # Ids of the operations whose timestamp states a day without a time
    @classmethod
    def day_only(cls) -> set:
        tables = ("asset_payments", "asset_incomes", "asset_actions", "chain_actions")
        stated = cls._rows(" UNION ALL ".join(f"SELECT oid FROM {x} WHERE timestamp_day_only!=0" for x in tables))
        opened = cls._rows("SELECT oid, timestamp FROM opening_balances")
        return {x[0] for x in stated} | {oid for oid, timestamp in opened if is_day_marker(timestamp)}

    # Names of everything an operation refers to as {(kind, id): [names]}. An asset is found by any of its names, but
    # not a currency: its code finds only the operations that show it ('money' is keyed by account).
    @classmethod
    def _names(cls) -> dict:
        names = defaultdict(list)
        not_money = f"a.type_id!={PredefinedAsset.Money}"
        for kind, sql in (('asset', f"SELECT id, full_name FROM assets a WHERE {not_money}"),
                          ('asset', "SELECT s.asset_id, s.symbol FROM asset_symbol s "
                                    f"JOIN assets a ON a.id=s.asset_id WHERE {not_money}"),
                          ('asset', "SELECT s.asset_id, i.id_value FROM symbol_ids i "
                                    "JOIN asset_symbol s ON s.id=i.symbol_id JOIN assets a ON a.id=s.asset_id "
                                    f"WHERE i.id_type={SymbolId.ISIN} AND {not_money}"),
                          ('symbol', "SELECT id, symbol FROM asset_symbol"),
                          ('symbol', "SELECT s.id, a.full_name FROM asset_symbol s JOIN assets a ON a.id=s.asset_id"),
                          ('currency', "SELECT s.asset_id, s.symbol FROM asset_symbol s "
                                       f"JOIN assets a ON a.id=s.asset_id WHERE a.type_id={PredefinedAsset.Money}"),
                          ('money', "SELECT c.id, s.symbol FROM accounts c JOIN asset_symbol s ON s.asset_id=c.currency_id"),
                          ('account', "SELECT id, name FROM accounts"),
                          ('peer', "SELECT id, name FROM agents"),
                          ('category', "SELECT id, name FROM categories"),
                          ('tag', "SELECT id, tag FROM tags")):
            for item_id, name in cls._rows(sql):
                names[(kind, item_id)].append(name)
        return names

    @classmethod
    def _rows(cls, sql: str, params: list = None):
        query = cls._exec(sql, params if params else [], forward_only=True)
        columns = range(query.record().count())   # asked once, not for each of many thousands of rows
        while query.next():
            yield [query.value(i) for i in columns]
