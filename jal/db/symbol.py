import logging
from jal.constants import SymbolId, BookAccount, AssetLocation
from jal.db.db import JalDB
from jal.db.asset import JalAsset
from jal.db.receivable import JalReceivable
from jal.db.cache import DbCache


# ----------------------------------------------------------------------------------------------------------------------
# A single row of the 'asset_symbol' table: one listing/ticker of an asset in a given currency, together with the
# identifiers (ISIN/CUSIP/reg.code/... - see SymbolId) that belong to that specific listing (table 'symbol_ids').
# Operations reference a symbol (not an asset) via their symbol_id column, so this is the natural handle for them:
# the owning asset is available via asset(). An empty object (id 0, or an unknown/None id) has no asset - asset()
# returns JalAsset(0) - which keeps callers that pass a NULL symbol_id (e.g. cash transfers) working.
class JalSymbol(JalDB):
    db_cache = DbCache()

    def __init__(self, symbol_id: int = 0) -> None:
        super().__init__()
        try:
            self._id = int(symbol_id)
        except (TypeError, ValueError):
            self._id = 0
        self._data = self.db_cache.get_data(self._load_symbol_data, (self._id,))  # Load symbol data from cache or DB
        self._symbol = self._data.get('symbol', '')
        self._asset_id = self._data.get('asset_id', 0)
        self._currency = self._data.get('currency_id', None)
        self._location = self._data.get('location_id', 0)
        self._active = self._data.get('active', 0)

    # Returns a list of {"symbol": JalSymbol, "currency": currency_id} that describes symbols involved into ledger
    # operations between begin and end timestamps or that have non-zero value in ledger, together with the symbols of
    # the operations that the ledger doesn't cover yet (see _symbols_beyond_ledger) and of what accounts are owed
    # (see _symbols_of_receivables). The 'symbol' is the active listing for its currency, so its text, identifiers
    # and location resolve against that exact listing. An asset with ledger activity but no active listing in the
    # account currency is reported by its live listings in their own currencies - the series its sources have.
    # A (symbol, currency) pair is reported once - the same pair may come from several accounts and from several
    # sources, while its consumers (a quote download, an icon fetch) have nothing to do with it a second time.
    # An account 'a' holds an asset through its listing 's' in the account's currency, or through a crypto listing,
    # which is kept in its venue's currency - and that currency is then the one of the quote series
    _CRYPTO_LIST = ','.join(str(x) for x in AssetLocation.CRYPTO_LOCATIONS)
    _LISTING_CURRENCY = f"(s.currency_id=a.currency_id OR s.location_id IN ({_CRYPTO_LIST}))"
    _SERIES_CURRENCY = f"CASE WHEN s.location_id IN ({_CRYPTO_LIST}) THEN s.currency_id ELSE a.currency_id END"

    @classmethod
    def get_active_symbols(cls, begin: int, end: int) -> list:
        symbols = []
        listed = set()
        query = cls._exec("SELECT DISTINCT l.asset_id, " + cls._SERIES_CURRENCY + ", s.id "
                          "FROM ledger l LEFT JOIN accounts a ON a.id=l.account_id "
                          "LEFT JOIN asset_symbol s ON s.asset_id=l.asset_id AND " + cls._LISTING_CURRENCY + " AND s.active=1 "
                          "WHERE l.book_account=:assets "
                          "GROUP BY l.asset_id, a.currency_id, l.account_id, s.id "
                          "HAVING l.id = MAX(l.id) AND (l.amount_acc!='0' OR l.value_acc!='0' OR (l.timestamp>=:begin AND l.timestamp<=:end))",
                          [(":assets", BookAccount.Assets), (":begin", begin), (":end", end)])
        unlisted = set()
        while query.next():
            try:
                # symbol_id may legitimately be NULL (no active asset_symbol row for this currency) - the QSQLITE
                # driver reports such a NULL from this LEFT JOIN as '' rather than None, so both are treated as
                # "no symbol" (default to 0) rather than as a malformed asset_id/currency_id
                asset_id, currency_id, symbol_id = cls._read_record(
                    query, cast=[int, int, lambda x: int(x) if x not in (None, '') else 0])
            except TypeError:  # Skip if None is returned (i.e. there are no assets)
                continue
            if not symbol_id:
                unlisted.add(asset_id)
                continue
            if (symbol_id, currency_id) in listed:
                continue
            listed.add((symbol_id, currency_id))
            symbols.append({"symbol": cls(symbol_id), "currency": currency_id})
        own = [pair for asset_id in unlisted for pair in cls._own_series(asset_id)]
        for symbol_id, currency_id in own + cls._symbols_beyond_ledger(end) + cls._symbols_of_receivables(end):
            if (symbol_id, currency_id) in listed:
                continue
            listed.add((symbol_id, currency_id))
            symbols.append({"symbol": cls(symbol_id), "currency": currency_id})
        return symbols

    # (symbol_id, currency_id) pairs of an asset that isn't listed in its account's currency: its live listings, each
    # in its own currency - the series its sources have
    @classmethod
    def _own_series(cls, asset_id: int) -> list:
        return [(x['id'], x['currency_id']) for x in JalAsset(asset_id).dump().get('symbols', []) if x['active']]

    # (symbol_id, currency_id) pairs of the assets an account is owed at 'end' (see JalReceivable.claims) - a reward
    # token nobody holds yet has no ledger row or operation, yet its claim is valued with its quote.
    @classmethod
    def _symbols_of_receivables(cls, end: int) -> list:
        pairs = []
        receivables = JalReceivable()
        for account_id in receivables.accounts_with_claims(end):
            for claim in receivables.claims(account_id, end):
                query = cls._exec("SELECT s.id, " + cls._SERIES_CURRENCY + " FROM accounts a "
                                  "JOIN asset_symbol s ON s.asset_id=:asset_id AND " + cls._LISTING_CURRENCY + " AND s.active=1 "
                                  "WHERE a.id=:account_id",
                                  [(":asset_id", claim['asset_id']), (":account_id", account_id)])
                if query.next():
                    pairs.append(tuple(cls._read_record(query, cast=[int, int])))
                else:
                    pairs += cls._own_series(claim['asset_id'])
        return pairs

    # (symbol_id, currency_id) pairs of the operations that the ledger hasn't accounted for - those at or after its
    # frontier and no later than 'end'.
    # The ledger is not the whole truth about which symbols exist: it ends at its frontier, and it stops there for
    # good when an operation can't be processed - a swap with no quote on either side to value it, for one. An asset
    # first acquired beyond that point has no ledger row at all, so a list built from the ledger alone leaves it out
    # of the quote download, which in turn is what the ledger is waiting for. Reading the operations directly breaks
    # that deadlock: the asset gets its quotes and the next rebuild carries the ledger past the operation.
    # Only the tail beyond the frontier is read - what the ledger does cover is already reported from it - so this
    # costs a scan of the operation tables over a range that is normally empty.
    # The listing is resolved exactly as it is for a ledger row (the asset's active listing in the currency of the
    # account the operation belongs to) so that both sources describe a symbol in the same way.
    @classmethod
    def _symbols_beyond_ledger(cls, end: int) -> list:
        frontier = cls._read("SELECT ledger_frontier FROM frontier")   # '' when the ledger is empty
        frontier = 0 if frontier in ('', None) else int(frontier)
        pairs = []
        query = cls._exec("SELECT DISTINCT os.asset_id, s.id, " + cls._SERIES_CURRENCY + " FROM (" + cls._OPERATION_SYMBOLS + ") AS o "
                          "LEFT JOIN asset_symbol os ON os.id=o.symbol_id "
                          "LEFT JOIN accounts a ON a.id=o.account_id "
                          "LEFT JOIN asset_symbol s ON s.asset_id=os.asset_id AND " + cls._LISTING_CURRENCY + " AND s.active=1 "
                          "WHERE o.timestamp>=:frontier AND o.timestamp<=:end AND NOT os.asset_id IS NULL",
                          [(":frontier", frontier), (":end", end)])
        while query.next():
            try:
                asset_id, symbol_id, currency_id = cls._read_record(
                    query, cast=[int, lambda x: int(x) if x not in (None, '') else 0, int])
            except TypeError:
                continue
            if not symbol_id:   # not listed in the account's currency
                pairs += cls._own_series(asset_id)
                continue
            pairs.append((symbol_id, currency_id))
        return pairs

    # Loads a single asset_symbol row (as a dict) plus its identifiers (in ['ID'] keyed by id_type), or an empty
    # dict if there is no such symbol. Used as the loader behind the shared DbCache (keyed by symbol id).
    @classmethod
    def _load_symbol_data(cls, symbol_id: int) -> dict:
        data = {}
        query = cls._exec("SELECT * FROM asset_symbol WHERE id=:id", [(":id", symbol_id)])
        if query.next():
            data = cls._read_record(query, named=True)
            data['ID'] = {}  # Dictionary of identifiers (id_type -> id_value) linked to this symbol
            id_query = cls._exec("SELECT id_type, id_value FROM symbol_ids WHERE symbol_id=:id ORDER BY id_type",
                                 [(":id", symbol_id)])
            while id_query.next():
                id_type, id_value = cls._read_record(id_query)
                data['ID'][id_type] = id_value
        return data

    def id(self) -> int:
        return self._id

    # Returns the symbol (ticker) text
    def symbol(self) -> str:
        return self._symbol

    # Returns the asset that owns this symbol (JalAsset(0) if the symbol is empty/unknown)
    def asset(self) -> JalAsset:
        return JalAsset(self._asset_id)

    # Returns the id of the currency this listing is denominated in (may be None)
    def currency(self) -> int:
        return self._currency

    # Returns the location (data source, see AssetLocation) of this listing
    def location(self) -> int:
        return self._location

    def active(self) -> bool:
        return bool(self._active)

    # Returns identifier of given type (see SymbolId) for this symbol, or '' if there is none
    def identifier(self, id_type: int) -> str:
        return self._data.get('ID', {}).get(id_type, '')

    # Counts what the deletion of the symbol takes with it: (operations deleted, operations that lose a fee or a result)
    # With with_asset=True its asset goes too, and so do the listings that are priced in that asset
    def removal_losses(self, with_asset: bool = False) -> tuple:
        listings = "SELECT id FROM asset_symbol WHERE id=:id"
        if with_asset:
            listings += " OR :asset IN (asset_id, currency_id)"
        cte = (f"WITH listings AS ({listings}), deleted AS ("
               "SELECT oid FROM trades WHERE symbol_id IN listings "
               "UNION SELECT oid FROM asset_payments WHERE symbol_id IN listings "
               "UNION SELECT oid FROM asset_incomes WHERE symbol_id IN listings "
               "UNION SELECT oid FROM asset_actions WHERE symbol_id IN listings "
               "UNION SELECT oid FROM chain_actions WHERE symbol_id IN listings "
               "UNION SELECT oid FROM opening_balances WHERE symbol_id IN listings "
               "UNION SELECT oid FROM transfers WHERE symbol_id IN listings "
               "UNION SELECT oid FROM conversions WHERE out_symbol_id IN listings OR in_symbol_id IN listings "
               "UNION SELECT oid FROM swaps WHERE out_symbol_id IN listings OR in_symbol_id IN listings "
               "UNION SELECT oid FROM bridges WHERE out_symbol_id IN listings OR in_symbol_id IN listings) ")
        params = [(":id", self._id)] + ([(":asset", self._asset_id)] if with_asset else [])
        deleted = self._read(cte + "SELECT COUNT(*) FROM deleted", params)
        changed = self._read(cte + "SELECT COUNT(*) FROM (SELECT operation_id AS oid FROM fees WHERE symbol_id IN listings "
                             "UNION SELECT action_id FROM asset_action_results WHERE symbol_id IN listings) "
                             "WHERE oid NOT IN deleted", params)
        return deleted, changed

    # Returns the symbol carrying the given identifier: the live one, else the latest. An empty JalSymbol if no listing
    # has it or listings of different assets do.
    # Used to resolve a token by its contract address, which is the only identity of a token that can be trusted.
    # The value is compared exactly as stored, so an address must be normalized by the caller before the lookup.
    @classmethod
    def find_by_identifier(cls, id_type: int, id_value: str) -> "JalSymbol":
        listings = cls.listings_by_identifier(id_type, id_value)
        if len({x.asset().id() for x in listings}) != 1:
            return cls(0)
        live = [x for x in listings if x.active()]
        return live[0] if live else listings[-1]

    # Returns the only symbol with the given ticker at the location, an empty JalSymbol if there is none or several
    @classmethod
    def find_by_ticker(cls, location_id: int, ticker: str) -> "JalSymbol":
        symbol_id = cls._read("SELECT id FROM asset_symbol WHERE location_id=:location AND symbol=:ticker",
                              [(":location", location_id), (":ticker", ticker)], check_unique=True)
        return cls(int(symbol_id) if symbol_id else 0)

    # Every listing that carries the given identifier, in id order
    @classmethod
    def listings_by_identifier(cls, id_type: int, id_value: str) -> list:
        if not id_value:
            return []
        ids = cls._read_to_list("SELECT symbol_id FROM symbol_ids WHERE id_type=:id_type AND id_value=:id_value "
                                "ORDER BY symbol_id", [(":id_type", id_type), (":id_value", id_value)])
        return [cls(x) for x in ids]

    # Returns a dict {id_type: id_value} of all identifiers linked to this symbol
    def identifiers(self) -> dict:
        return dict(self._data.get('ID', {}))

    # Attaches an identifier of given type (see SymbolId) to this symbol.
    def add_identifier(self, id_type: int, id_value: str) -> None:
        if not self._id:
            logging.error(JalDB.tr("Can't add an identifier to an empty symbol: ") + f"{id_type} = {id_value}")
            return
        _ = self._exec("INSERT INTO symbol_ids (symbol_id, id_type, id_value) VALUES (:symbol_id, :id_type, :id_value)",
                       [(":symbol_id", self._id), (":id_type", id_type), (":id_value", id_value)])
        self._reload()  # Identifiers are part of JalAsset's cache too - refresh both

    # Moves this listing to another venue
    def set_location(self, location_id: int) -> None:
        _ = self._exec("UPDATE asset_symbol SET location_id=:location WHERE id=:id",
                       [(":location", location_id), (":id", self._id)], commit=True)
        self._reload()

    # Adds identifier of given type to this symbol unless one is already present. An existing identifier is never
    # overwritten - a mismatching new value is only reported as an error.
    def update_identifier(self, id_type: int, id_value: str) -> None:
        existing = self.identifier(id_type)
        if existing:
            if existing != id_value:
                logging.error(JalDB.tr("Unexpected attempt to update identifier for ")
                              + f"{self._symbol}: {existing} -> {id_value}")
            return
        self.add_identifier(id_type, id_value)

    # Applies asset details (e.g. downloaded from a data source): identifier fields (isin/reg_number/cusip) are
    # written to THIS symbol, while everything else (name/country/expiry/principal) is delegated to the owning
    # asset. This mirrors the split a symbol-scoped JalAsset.update_data used to perform.
    def update_data(self, data: dict) -> None:
        identifier_types = {'isin': SymbolId.ISIN, 'reg_number': SymbolId.REG_CODE, 'cusip': SymbolId.CUSIP}
        asset_data = {key: value for key, value in data.items() if key not in identifier_types}
        if asset_data:   # Goes first: it raises on an unknown key before anything is written
            self.asset().update_data(asset_data)
        for key, id_type in identifier_types.items():
            if data.get(key):
                self.update_identifier(id_type, data[key])

    # Refreshes this symbol's data after a write. Identifiers also appear in JalAsset's cache (_data['ID']), so the
    # global invalidation is used to keep both caches consistent (mirrors JalTag.replace_with).
    def _reload(self) -> None:
        JalDB().invalidate_cache()
        self._data = self.db_cache.get_data(self._load_symbol_data, (self._id,))
