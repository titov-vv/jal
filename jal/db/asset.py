import logging
import math
from bisect import bisect_right
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from PySide6.QtCore import Qt, QObject, Signal, Slot
from jal.constants import AssetLocation, AssetData, BookAccount, PredefinedAsset, SymbolId, IconOwner, CorporateActionType
from jal.db.db import JalDB
from jal.db.clock import local_moment, local_reading
from jal.db.helpers import format_decimal, day_begin, now_ts
from jal.db.country import JalCountry
from jal.db.residence import JalResidence
from jal.widgets.helpers import ts2d
from jal.db.cache import DbCache


# A quote older than this doesn't describe the moment asked about: rates and prices appear every business day
STALE_RATE_LIMIT = 7 * 24 * 60 * 60
# Rates of currencies are downloaded against these only (see QuoteDownloader.download_currency_rates())
BANK_RATE_CURRENCIES = ("RUB", "EUR")


# Helper function to convert db timestamp string into an integer and replace it as 0 if error happens
def db_timestamp2int(timestamp_string: str) -> int:
    try:
        timestamp = int(timestamp_string)
    except ValueError:
        timestamp = 0
    return timestamp


# ----------------------------------------------------------------------------------------------------------------------
# Collects the quotes that were asked for in vain and logs one line for every asset and currency, with the first and
# the last day, when the control returns to the event loop
class MissingQuotes(QObject):
    _found = Signal()

    def __init__(self):
        super().__init__()
        self._logged = {}    # {(asset, currency): (first day, last day)}
        self._waiting = {}   # the same for those not logged yet
        self._found.connect(self._log, Qt.ConnectionType.QueuedConnection)

    def add(self, name: str, currency: str, timestamp: int) -> None:
        pair, day = (name, currency), day_begin(timestamp)
        begin, end = self._logged.get(pair, (day + 1, day))
        if begin <= day <= end:
            return
        if not self._waiting:
            self._found.emit()
        begin, end = self._waiting.get(pair, (day, day))
        self._waiting[pair] = (min(begin, day), max(end, day))

    # To be called when a quote reported as missing may be present now: only then a repeat of the message is news
    def clear(self) -> None:
        self._logged.clear()

    @Slot()
    def _log(self) -> None:
        for pair, (begin, end) in sorted(self._waiting.items()):
            logged = self._logged.get(pair, (begin, end))
            begin, end = min(begin, logged[0]), max(end, logged[1])
            self._logged[pair] = (begin, end)
            period = ts2d(begin) if begin == end else f"{ts2d(begin)} - {ts2d(end)}"
            logging.warning(JalDB.tr("There are no quote/rate for ") + f"{pair[0]} ({pair[1]}) {period}")
        self._waiting.clear()


# ----------------------------------------------------------------------------------------------------------------------
class JalAsset(JalDB):
    db_cache = DbCache()
    _missing_quotes = MissingQuotes()

    def __init__(self, asset_id: int = 0) -> None:
        super().__init__()
        try:
            self._id = int(asset_id)
        except (TypeError, ValueError):
            self._id = 0
        self._attach()

    # Takes the cached record of this asset, read from the database again first if 'reload' is set
    def _attach(self, reload: bool = False) -> None:
        read = self.db_cache.update_data if reload else self.db_cache.get_data
        self._record = read(self._load_asset_data, (self._id,))
        self._data = self._record.row

    # The asset as it is cached, parsed once: 'row' is its 'assets' row with the listings, identifiers and
    # 'asset_data' attributes attached (an empty dict if there is no such asset), the rest are the values read
    # from it. Read-only. Keyed by asset id.
    def _load_asset_data(self, asset_id: int) -> SimpleNamespace:
        row = self._load_asset_row(asset_id)
        attributes = row.get('data', {})
        record = SimpleNamespace(row=row)
        record.type = row.get('type_id', None)
        record.name = row.get('full_name', '')
        record.country_id = row.get('country_id', 0)
        record.expiry = int(attributes.get(AssetData.ExpiryDate, 0))
        principal = attributes.get(AssetData.PrincipalValue, '')
        record.principal = Decimal(principal) if principal else Decimal('0')
        record.coin_id = attributes.get(AssetData.CoinGeckoId, '')
        record.protocol = attributes.get(AssetData.Protocol, '')
        try:
            record.pegged_to = int(attributes.get(AssetData.PeggedTo, 0))
        except (ValueError, TypeError):
            record.pegged_to = 0
        # Anything unreadable is taken as "not rebasing": the flag adds quantity to a position, so the safe reading
        # of a value nobody can make sense of is the one that changes nothing.
        try:
            record.rebasing = int(attributes.get(AssetData.Rebasing, 0)) != 0
        except (ValueError, TypeError):
            record.rebasing = False
        record.no_quotes = attributes.get(AssetData.NoQuotes, '0') == '1'
        # Left as None when absent or unreadable - "not known" rather than "zero", see decimals()
        try:
            record.decimals = int(attributes[AssetData.Decimals])
        except (KeyError, ValueError, TypeError):
            record.decimals = None
        return record

    def _load_asset_row(self, asset_id: int) -> dict:
        asset_data = {}
        query = self._exec("SELECT * FROM assets WHERE id=:id", [(":id", asset_id)])
        if query.next():
            asset_data = self._read_record(query, named=True)
            asset_data['symbols'] = []
            asset_data['ID'] = {}  # Dictionary of various asset IDs linked to symbols
            # Ordered so that the listings answer in a stable order: tickers() hands out the first of them and
            # symbol() lists them, and neither may say something different from one run to the next
            symbols_query = self._exec("SELECT * FROM asset_symbol WHERE asset_id=:id ORDER BY id",
                                       [(":id", asset_data['id'])])
            while symbols_query.next():
                symbol = self._read_record(symbols_query, named=True)
                del symbol['asset_id']
                asset_data['symbols'].append(symbol)
                id_query = self._exec("SELECT id_type, id_value FROM symbol_ids WHERE symbol_id=:id ORDER BY id_type",
                                        [(":id", symbol['id'])])
                while id_query.next():
                    it_type, id_value = self._read_record(id_query)
                    asset_data['ID'][(symbol['id'], it_type)] = id_value
            extra_data = {}
            data_query = self._exec("SELECT datatype, value FROM asset_data WHERE asset_id=:id ORDER BY datatype",
                                    [(":id", asset_data['id'])])
            while data_query.next():
                datatype, value = self._read_record(data_query)
                extra_data[datatype] = value
            if extra_data:
                asset_data['data'] = extra_data
        return asset_data

    # returns a list of IDs of given type that are defined for this asset
    def _get_id(self, id_type: int) -> list:
        return [value for (key, value) in self._data['ID'].items() if key[1] == id_type]

    # Creates a JalAsset object from a symbol id by resolving the owning asset (see also JalSymbol.asset())
    @classmethod
    def from_symbol(cls, symbol_id: int) -> "JalAsset":
        asset_id = cls._read("SELECT asset_id FROM asset_symbol WHERE id=:id", [(":id", symbol_id)])
        return cls(asset_id)

    def dump(self) -> dict:
        return self._data

    def id(self) -> int:
        return self._id

    def type(self) -> int:
        return self._record.type

    def name(self) -> str:
        return self._record.name

    # Returns the first identifier of given type found across any of the asset's symbols ('' if not present).
    # For an identifier scoped to a specific listing use JalSymbol.identifier().
    def symbol_id(self, id_type: int) -> str:
        matches = self._get_id(id_type)
        return matches[0] if matches else ''

    # Returns asset symbol for given currency or all symbols if no currency is given.
    # For a specific listing's symbol text use JalSymbol.symbol().
    #
    # A currency alone doesn't always name ONE listing: a blockchain token is a separate active listing per chain
    # (see add_symbol below), so an asset held on several chains has several active listings in one and the same
    # currency. 'location' picks the listing of one chain among them; a location the asset isn't listed on is
    # ignored rather than answered with an empty string, so an account whose chain says nothing about the asset
    # still gets the answer the currency alone gives.
    #
    # Whatever is left is answered by its TICKERS rather than by its listings, which is what keeps several listings
    # of one and the same ticker - a token held on three chains - from being run together into 'USDCUSDCUSDC', a
    # ticker that exists nowhere and reads as if it did. Several DIFFERENT tickers of a security is a real ambiguity
    # and stays visible as the comma-separated list the no-currency answer above has always been: the caller that
    # needs one listing has to say which. A crypto asset that no chain narrows down is named by its listing on its
    # native chain, or else by its first live listing.
    #
    # This never raises. Several active listings is a state add_symbol() creates on purpose, and this is asked from
    # logging, from tax report builders and from inside Qt model data() - places where an exception costs a download,
    # a document or the process, and where a ticker is being displayed rather than acted on. A caller that STORES
    # what it gets back has to ask tickers() instead and refuse an answer that names more than one.
    def symbol(self, currency: int = None, location: int = None) -> str:
        tickers = self.tickers(currency, location)
        if currency is not None and self._record.type != PredefinedAsset.Money and len(tickers) > 1:
            logging.warning(JalDB.tr("Asset is listed under several tickers in one currency, "
                                    "the listing has to be named to get one of them: ") + f"{tickers}")
        return ','.join(tickers)   # return symbol or empty string

    # The distinct tickers of this asset's active listings, narrowed by currency and location exactly as symbol()
    # describes above - what symbol() answers with, before they are run together for display. More than one of them
    # is an ambiguity nothing here can resolve, so a caller that acts on the answer rather than showing it looks at
    # the list rather than at the text: a text naming two tickers is a display, and storing it would create a
    # listing under a ticker that exists nowhere.
    def tickers(self, currency: int = None, location: int = None) -> list:
        return list(dict.fromkeys(x['symbol'] for x in self._active_listings(currency, location)))   # de-duplicated, first listing first

    # The active listings of this asset, narrowed by currency and location as symbol() describes above. It is the
    # one place that narrowing is written, so everything that shows a listing - its ticker, its icon - shows the
    # same one. With no active listing in the currency the latest one there names the asset.
    def _active_listings(self, currency: int = None, location: int = None) -> list:
        if not self._data:
            return []
        currency = None if self._record.type == PredefinedAsset.Money else currency  # Money have one unique symbol
        listings = self._data['symbols']
        if currency is not None:   # a crypto listing is kept in its venue's currency whatever the account's is
            listings = [x for x in listings
                        if x['currency_id'] == currency or x['location_id'] in AssetLocation.CRYPTO_LOCATIONS]
        active = [x for x in listings if x['active'] == 1]
        listings = active if active else listings[-1:]   # symbols are loaded in id order
        if currency is not None and location and [x for x in listings if x['location_id'] == location]:
            listings = [x for x in listings if x['location_id'] == location]
        if currency is not None and all(x['location_id'] in AssetLocation.CRYPTO_LOCATIONS for x in listings):
            native = [x for x in listings if AssetLocation.is_native_coin(x['location_id'], x['symbol'])]
            listings = (native or listings)[:1]   # a coin is named by its own chain's listing, not by a wrapper's
        return listings

    # Id of the listing that names this asset for the given currency and location - the very row whose ticker
    # symbol() prints, so that an icon taken by this id belongs to the ticker shown beside it. 0 if there is none.
    def listing_id(self, currency: int = None, location: int = None) -> int:
        listings = self._active_listings(currency, location)
        return listings[0]['id'] if listings else 0

    # Returns list of ids of asset's active symbols
    def active_symbol_ids(self) -> list:
        return [x['id'] for x in self._data.get('symbols', []) if x['active'] == 1]

    # A symbol/identifier write touches both this (asset-keyed) cache and the separate JalSymbol (symbol-keyed)
    # cache - e.g. add_symbol deactivates sibling symbols and add_identifier changes a symbol's identifiers.
    # JalSymbol can't be imported here (it imports JalAsset), so the global invalidation is used to clear every
    # JalDB cache at once (mirrors JalTag.replace_with); this asset's data is then reloaded for continued use.
    def _refresh_after_symbol_write(self) -> None:
        JalDB().invalidate_cache()
        self._attach()

    # The currency a listing at 'location_id' is kept in: a crypto venue's quote currency (0 if the ledger has no such
    # currency), 'currency_id' anywhere else
    @classmethod
    def listing_currency(cls, currency_id: int, location_id: int) -> int:
        iso_code = AssetLocation.QUOTE_CURRENCIES.get(location_id)
        if iso_code is None:
            return currency_id
        found = cls._read("SELECT s.asset_id FROM symbol_ids i JOIN asset_symbol s ON s.id=i.symbol_id "
                          "WHERE i.id_type=:iso_type AND i.id_value=:iso_code",
                          [(":iso_type", SymbolId.ISO4217_CODE), (":iso_code", iso_code)])
        return int(found) if found else 0

    # Adds a new symbol to the asset (or returns the existing one's id if it already exists).
    # Returns the id of the resulting asset_symbol row.
    # active=False stores a superseded listing: the row is made or marked inactive and its siblings are left as they are.
    # 'identifiers' {SymbolId: value} pick among rows of one ticker: a row whose identifiers all differ is another period.
    def add_symbol(self, symbol: str, currency_id, location_id: int, active: bool = True, identifiers=None) -> int:
        currency_id = self.listing_currency(currency_id, location_id)
        if not currency_id or JalAsset(currency_id).type() != PredefinedAsset.Money:
            raise ValueError(f"A listing has to be kept in a currency: {symbol} {currency_id}")
        # A listing is one venue's - a chain, an exchange, or the unknown venue 0 - so the match and the deactivation
        # are scoped by location, and a new venue adds a second active symbol. The importer decides which venue a
        # record means (Statement._listing_venue) before it gets here.
        scope = [(":asset_id", self._id), (":currency", currency_id), (":location_id", location_id)]
        location_clause = " AND location_id=:location_id"
        rows = self._read_to_list("SELECT id FROM asset_symbol "
                                  "WHERE asset_id=:asset_id AND symbol=:symbol AND currency_id=:currency" + location_clause +
                                  " ORDER BY active DESC, id DESC", scope + [(":symbol", symbol)])
        existing = self._same_period(rows, {k: v for k, v in (identifiers or {}).items() if v})
        if existing is None:  # Deactivate the superseded symbol(s) and create a new one
            if active:
                _ = self._exec("UPDATE asset_symbol SET active=0 "
                               "WHERE asset_id=:asset_id AND currency_id=:currency" + location_clause, scope)
            query = self._exec(
                "INSERT INTO asset_symbol (asset_id, symbol, currency_id, location_id, active) "
                "VALUES (:asset_id, :symbol, :currency, :location_id, :active)",
                [(":asset_id", self._id), (":symbol", symbol), (":currency", currency_id),
                 (":location_id", location_id), (":active", int(active))])
            new_id = query.lastInsertId() if query is not None else 0
            _ = self._exec("INSERT INTO icons (entity, item_id, image, source) SELECT entity, :new, image, source "
                           "FROM icons WHERE entity=:owner AND length(image)>0 AND item_id IN "
                           "(SELECT id FROM asset_symbol WHERE asset_id=:asset_id AND id<>:new) "
                           "ORDER BY item_id DESC LIMIT 1",
                           [(":new", new_id), (":owner", IconOwner.Symbol), (":asset_id", self._id)])  # the asset's icon
        else:
            new_id = existing
            if not active:
                _ = self._exec("UPDATE asset_symbol SET active=0 WHERE id=:id", [(":id", new_id)])
        self._refresh_after_symbol_write()  # add_symbol may deactivate sibling symbols - refresh JalSymbol cache too
        return new_id

    # The first of 'rows' (listing ids, the preferred first) whose identifiers agree with 'identifiers' - one of them
    # equal and none different - else the first that has none of them, else None
    def _same_period(self, rows: list, identifiers: dict):
        compatible = []
        for row in rows:
            stored = {(k[1]): v for k, v in self._data['ID'].items() if k[0] == row and k[1] in identifiers}
            if any(stored[k] != identifiers[k] for k in stored):
                continue
            if stored:
                return row
            compatible.append(row)
        return compatible[0] if compatible else None

    # Values of the given identifier type on any listing of this asset, live or superseded
    def identifiers_of(self, id_type: int) -> list:
        return self._get_id(id_type)

    # Attaches an identifier of given type (see SymbolId) to a specific, caller-supplied symbol id.
    # Never guesses which symbol an identifier belongs to - the caller must know it already.
    def add_identifier(self, symbol_id: int, id_type: int, id_value: str) -> None:
        _ = self._exec("INSERT INTO symbol_ids (symbol_id, id_type, id_value) VALUES (:symbol_id, :id_type, :id_value)",
                       [(":symbol_id", symbol_id), (":id_type", id_type), (":id_value", id_value)])
        self._refresh_after_symbol_write()  # identifiers are part of the JalSymbol cache too - refresh it

    # Adds identifier of given type to given symbol of the asset unless the symbol already has one.
    # An existing identifier is never overwritten - a mismatching new value is only reported as an error.
    def update_identifier(self, symbol_id: int, id_type: int, id_value: str) -> None:
        if not symbol_id:
            logging.error(JalDB.tr("No exact symbol to link identifier with: ")
                          + f"{self.symbol()}: {id_type} = {id_value}")
            return
        existing = self._data['ID'].get((symbol_id, id_type), '')
        if existing:
            if existing != id_value:
                logging.error(JalDB.tr("Unexpected attempt to update identifier for ")
                              + f"{self.symbol()}: {existing} -> {id_value}")
            return
        self.add_identifier(symbol_id, id_type, id_value)

    # Returns country object for the asset
    def country(self) -> JalCountry:
        return JalCountry(self._record.country_id)

    def country_name(self) -> str:
        return self.country().name()

    # Returns tuple in form of (timestamp:int, quote:Decimal) that contains last found quotation in given currency.
    # Returns (timestamp, 1) if quotation is requested relative to itself
    # Returned timestamp might be less than given.
    # Returns (0, 0) if no quotation information present in db. Return value (timestamp, 0) is a valid quote
    # report_missing=False is for a caller to whom a missing quote is an answer, not a miss (dust)
    # A quote older than STALE_RATE_LIMIT gives way to a fresher one: a price in another currency for an asset, a
    # cross-rate or the reversed pair for a currency, and a cross-rate through a bank's own currency if these don't help
    # 'direct_only' takes the pair as stored and never a cross-rate - what a tax report needs, whose rates must all
    # come from one official source
    # 'official' keeps a stored rate of a currency however old it is: a rate the bank froze is the valid one for taxes
    def quote(self, timestamp: int, currency_id: int, report_missing: bool = True, direct_only: bool = False,
              official: bool = False) -> tuple:
        if self._id == currency_id:
            return timestamp, Decimal('1')
        quote = self._stored_quote(timestamp, currency_id)
        money = self._record.type == PredefinedAsset.Money
        stale = quote is None or timestamp - quote[0] > STALE_RATE_LIMIT
        if stale and not direct_only and (quote is None or not (money and official)):
            quotes = [quote]
            if money:
                quotes.append(self._cross_rate(timestamp, currency_id, official))
                if not official:
                    quotes.append(self._reversed_rate(timestamp, currency_id))
            else:
                quotes.append(self._cross_currency_quote(timestamp, currency_id, official))
            quote = max([x for x in quotes if x is not None], key=lambda x: x[0], default=None)
            if money and not official and (quote is None or timestamp - quote[0] > STALE_RATE_LIMIT):
                quotes = [x for x in [quote, self._bank_cross_rate(timestamp, currency_id)] if x is not None]
                quote = max(quotes, key=lambda x: x[0], default=None)
        if quote is None:
            if report_missing:
                self._report_missing_quote(timestamp, currency_id)
            return 0, Decimal('0')
        return quote

    # The last quote stored for the pair up to the given moment as (timestamp, quote), None if there is none
    def _stored_quote(self, timestamp: int, currency_id: int):
        quote = self._read("SELECT timestamp, quote FROM quotes WHERE asset_id=:asset_id "
                           "AND currency_id=:currency_id AND timestamp<=:timestamp "
                           "ORDER BY timestamp DESC LIMIT 1",
                           [(":asset_id", self._id), (":currency_id", currency_id),
                            (":timestamp", local_reading(timestamp))])
        return None if quote is None else (local_moment(int(quote[0])), Decimal(quote[1]))

    # The rate of a currency made of two rates against the base currency, dated by the older of them; None if any of
    # them is missing or if the base currency is what is asked for
    def _cross_rate(self, timestamp: int, currency_id: int, official: bool):
        base = self.get_base_currency(timestamp)
        if currency_id == base:
            return None
        moment1, rate1 = self.quote(timestamp, base, report_missing=False, official=official)
        moment2, rate2 = JalAsset(currency_id).quote(timestamp, base, report_missing=False, official=official)
        return (min(moment1, moment2), rate1 / rate2) if rate1 and rate2 else None

    # The rate of a currency as one divided by the stored rate of the opposite pair
    def _reversed_rate(self, timestamp: int, currency_id: int):
        moment, rate = JalAsset(currency_id)._stored_quote(timestamp, self._id) or (0, Decimal('0'))
        return (moment, Decimal('1') / rate) if rate else None

    # The rate of a currency through one of BANK_RATE_CURRENCIES, for a pair that has no way through the base currency.
    # Its halves are stored rates only, straight or reversed: quote() here could recurse endlessly.
    def _bank_cross_rate(self, timestamp: int, currency_id: int):
        def half(asset: JalAsset, pivot: int):
            rates = [asset._stored_quote(timestamp, pivot), asset._reversed_rate(timestamp, pivot)]
            return max([x for x in rates if x is not None and x[1]], key=lambda x: x[0], default=None)

        rates = []
        for symbol in BANK_RATE_CURRENCIES:
            pivot = self.find({'symbol': symbol, 'type': PredefinedAsset.Money}).id()
            if not pivot or pivot in (self._id, currency_id):
                continue
            half1, half2 = half(self, pivot), half(JalAsset(currency_id), pivot)
            if half1 and half2:
                rates.append((min(half1[0], half2[0]), half1[1] / half2[1]))
        return max(rates, key=lambda x: x[0], default=None)

    # A non-Money asset is often quoted in one currency only while it may be held in an account denominated in
    # any other - crypto sources, for example.
    # The value is taken from the asset's own most recent quote in whatever currency it exists and converted with
    # the Money cross-rate of that currency. Without this the asset values at zero for every consumer - balances,
    # holdings and reports alike - whenever the account currency differs from the currency of the source.
    # Returns None when the asset has no quote at all, leaving the caller to report the miss.
    # Only ever called for a non-Money asset: currencies resolve through the base-currency cross-rate above, and
    # letting a currency in here could recurse endlessly between two currencies that quote each other.
    def _cross_currency_quote(self, timestamp: int, currency_id: int, official: bool = False):
        quote = self._read("SELECT timestamp, quote, currency_id FROM quotes WHERE asset_id=:asset_id "
                           "AND timestamp<=:timestamp ORDER BY timestamp DESC LIMIT 1",
                           [(":asset_id", self._id), (":timestamp", local_reading(timestamp))])
        if quote is None:
            return None
        quote_timestamp = local_moment(int(quote[0]))
        value, quote_currency = Decimal(quote[1]), int(quote[2])
        # The pivot is a currency, so this recursion always lands in the Money branch above and never comes back here
        rate = JalAsset(quote_currency).quote(timestamp, currency_id, official=official)[1]
        if rate == Decimal('0'):
            return None
        return quote_timestamp, value * rate

    # Reports a quote that is missing, once per asset, currency and date.
    # A single holdings or report calculation asks for the same quote hundreds of times, and repeating an identical
    # line that many times buries every other message in the log instead of telling the user anything new. What has
    # to be said is which asset needs a download, so it is said once and the log stays readable.
    # The asset is named by its ticker in the requested currency when it has one and by any of its tickers when it
    # doesn't: crypto is listed in USD only while the value of a portfolio is asked for in the base currency, so the
    # currency-scoped name of the asset that is missing its quotes is empty exactly when it is needed most.
    def _report_missing_quote(self, timestamp: int, currency_id: int) -> None:
        name = self.symbol(currency_id) or self.symbol() or self._record.name or f"id={self._id}"
        self._missing_quotes.add(name, JalAsset(currency_id).symbol(), timestamp)

    # Return a list of tuples (timestamp:int, quote:Decimal) of all quotes available for asset
    # for time interval begin-end
    # If adjust_splits is True then quotes will be corrected for each split
    # If fill is True then the days for which the last quote is older than STALE_RATE_LIMIT are filled from another currency
    # Each moment is spelled as quote() spells it - the instant the user's own clock stood at when that price was
    # quoted - so a caller may mix these points with the timestamps of operations, which is what a price chart does.
    def quotes(self, begin: int, end: int, currency_id: int, adjust_splits=False, fill=False) -> list:
        quotes = []
        splits = self.splits() if adjust_splits else {}
        query = self._exec(
            "SELECT timestamp, quote FROM quotes WHERE asset_id=:asset_id "
            "AND currency_id=:currency_id AND timestamp>=:begin AND timestamp<=:end ORDER BY timestamp",
            [(":asset_id", self._id), (":currency_id", currency_id),
             (":begin", local_reading(begin)), (":end", local_reading(end))])
        while query.next():
            timestamp, quote = self._read_record(query, cast=[int, Decimal])
            quotes.append((local_moment(timestamp), quote))
        if self._record.type != PredefinedAsset.Money and (fill or not quotes):
            known = [x[0] for x in [self._stored_quote(begin, currency_id)] + quotes if x is not None] if fill else []
            quotes = sorted(quotes + self._cross_currency_quotes(begin, end, currency_id, known))
        quotes = [(t_q, q * self.split_factor(t_q, splits)) for t_q, q in quotes]
        return quotes

    # {timestamp: coefficient} of every split recorded for the asset
    def splits(self) -> dict:
        splits = {}
        query = self._exec("SELECT a.timestamp, a.qty AS x, r.qty AS y "
                           "FROM asset_actions AS a LEFT JOIN asset_action_results AS r ON a.oid=r.action_id "
                           "LEFT JOIN asset_symbol AS s ON a.symbol_id=s.id "
                           "WHERE s.asset_id=:asset_id AND a.type=:split ORDER BY a.timestamp",
                           [(":asset_id", self._id), (":split", CorporateActionType.Split)])
        while query.next():
            timestamp, x, y = self._read_record(query, cast=[int, Decimal, Decimal])
            splits[timestamp] = x / y
        return splits

    # What a price of 'timestamp' is multiplied by to be on the basis of today's units, after the later 'splits'
    @staticmethod
    def split_factor(timestamp: int, splits: dict) -> Decimal:
        return math.prod([splits[t_s] for t_s in splits if day_begin(t_s) > timestamp], start=Decimal('1'))

    # The series counterpart of _cross_currency_quote() above. A quote is left out if one of the ordered moments in
    # 'known' precedes it by STALE_RATE_LIMIT or less.
    def _cross_currency_quotes(self, begin: int, end: int, currency_id: int, known: list) -> list:
        source_id = self._read("SELECT currency_id FROM quotes WHERE asset_id=:asset_id AND timestamp<=:end "
                               "AND currency_id!=:currency_id ORDER BY timestamp DESC LIMIT 1",
                               [(":asset_id", self._id), (":end", local_reading(end)), (":currency_id", currency_id)])
        if source_id is None:
            return []
        source = JalAsset(int(source_id))
        quotes = []
        query = self._exec(
            "SELECT timestamp, quote FROM quotes WHERE asset_id=:asset_id "
            "AND currency_id=:currency_id AND timestamp>=:begin AND timestamp<=:end ORDER BY timestamp",
            [(":asset_id", self._id), (":currency_id", int(source_id)),
             (":begin", local_reading(begin)), (":end", local_reading(end))])
        while query.next():
            timestamp, quote = self._read_record(query, cast=[int, Decimal])
            timestamp = local_moment(timestamp)
            i = bisect_right(known, timestamp)
            if i and timestamp - known[i - 1] <= STALE_RATE_LIMIT:
                continue
            rate = source.quote(timestamp, currency_id)[1]
            if rate:
                quotes.append((timestamp, quote * rate))
        return quotes

    # Returns the timestamp of the earliest ledger record of the asset, or of its earliest operation when the ledger
    # has none, or 0 if the asset was never operated at all.
    # A quote series is only of use from the moment the asset first appears, so this is the natural beginning of the
    # interval to download (see QuoteDownloader._adjust_start).
    # The fallback is what makes that beginning right for an asset the ledger doesn't cover - the ledger ends at its
    # frontier, and an asset acquired beyond it has no ledger record at all (see JalSymbol._symbols_beyond_ledger).
    # Without it such an asset would be downloaded from whatever date the user happened to ask for, which is the one
    # that leaves the operation blocking the ledger unpriced and the ledger stuck exactly where it was.
    def first_operation_timestamp(self) -> int:
        timestamp = self._read("SELECT MIN(timestamp) FROM ledger WHERE asset_id=:asset_id AND book_account=:book",
                               [(":asset_id", self._id), (":book", BookAccount.Assets)])
        if timestamp:
            return db_timestamp2int(timestamp)
        timestamp = self._read("SELECT MIN(o.timestamp) FROM (" + self._OPERATION_SYMBOLS + ") AS o "
                               "LEFT JOIN asset_symbol s ON s.id=o.symbol_id WHERE s.asset_id=:asset_id",
                               [(":asset_id", self._id)])
        return db_timestamp2int(timestamp) if timestamp else 0

    # Returns tuple (begin_timestamp: int, end_timestamp: int) that defines timestamp range for which quotations are
    # available in database for given currency
    # Both ends are moments spelled as quote() and quotes() spell them, the caller weighing them against the day a
    # download was asked to start from and against the first operation of the asset (see QuoteDownloader._adjust_start).
    # An absent series is (0, 0), which states no moment at all and is left alone.
    def quotes_range(self, currency_id: int) -> tuple:
        try:
            begin, end = self._read("SELECT MIN(timestamp), MAX(timestamp) FROM quotes "
                                    "WHERE asset_id=:asset_id AND currency_id=:currency_id",
                                    [(":asset_id", self._id), (":currency_id", currency_id)])
        except TypeError:
            begin = end = 0
        begin = db_timestamp2int(begin)
        end = db_timestamp2int(end)
        return local_moment(begin), local_moment(end)

    # Returns the location (see AssetLocation) of the symbol defined for given currency (currency_id can be None).
    # For a specific listing's location use JalSymbol.location().
    def location(self, currency_id: int) -> int:
        location_id = self._read("SELECT location_id FROM asset_symbol "
                                 "WHERE asset_id=:asset AND currency_id IS :currency",
                                 [(":asset", self._id), (":currency", currency_id)])
        return location_id

    # Returns a dict (ID-Name) of all available locations
    @classmethod
    def get_sources_list(cls) -> dict:
        return AssetLocation().get_all_names()

    # Set quotations for given currency_id. Quotations is a list of {'timestamp':int, 'quote':Decimal} values
    def set_quotes(self, quotations: list, currency_id: int) -> None:
        data = [x for x in quotations if x['timestamp'] is not None and x['quote'] is not None]  # Drop Nones
        if data:
            db = JalDB()
            db.start_transaction()
            try:
                for quote in quotations:
                    _ = self._exec("INSERT OR REPLACE INTO quotes (asset_id, currency_id, timestamp, quote) "
                                   "VALUES(:asset_id, :currency_id, :timestamp, :quote)",
                                   [(":asset_id", self._id), (":currency_id", currency_id),
                                    (":timestamp", quote['timestamp']), (":quote", format_decimal(quote['quote']))])
            except Exception:
                db.rollback_transaction()
                raise
            db.commit_transaction()
            begin = min(data, key=lambda x: x['timestamp'])['timestamp']
            end = max(data, key=lambda x: x['timestamp'])['timestamp']
            JalAsset._missing_quotes.clear()   # A quote that was reported as missing may be present now
            logging.info(JalDB.tr("Quotations were updated: ") +
                         f"{self.symbol(currency_id)} ({JalAsset(currency_id).symbol()}) {ts2d(begin)} - {ts2d(end)}")

    # returns expiration timestamp
    def expiry(self) -> int:
        return self._record.expiry

    # Returns number of days before expiration (negative value if asset is expired)
    def days2expiration(self) -> int:
        if self._record.expiry == 0:
            return 0
        return int((self._record.expiry - local_reading(now_ts())) / 86400)

    def principal(self) -> Decimal:
        return self._record.principal

    # CoinGecko id of this coin ('polkadot', 'algorand', ...) or '' if none is recorded. It is the identity of a
    # coin that has no contract address on a chain JAL supports (see AssetData.CoinGeckoId) and is what the crypto
    # quote source is keyed by in that case - llama_coin_keys() in the downloader.
    def coin_id(self) -> str:
        return self._record.coin_id

    # The protocol whose receipt token this is ('Aave v3', 'Fluid', ...) or '' if the asset isn't marked as one
    # (see AssetData.Protocol). A wrapping names its own row from the marked side of the pair.
    def protocol(self) -> str:
        return self._record.protocol

    # Id of the currency the asset is pegged to (see AssetData.PeggedTo), 0 if it isn't marked as pegged
    def pegged_to(self) -> int:
        return self._record.pegged_to

    # True for a rebasing receipt token - one whose on-chain balance grows with no transfer and no event behind it,
    # so that the ledger is structurally short of the real quantity (see AssetData.Rebasing). It is what decides
    # whether a balance is read from the chain and kept in 'chain_balances' at all: an asset that cannot grow gets no
    # row, which is what keeps that table free of zero deltas.
    def rebasing(self) -> bool:
        return self._record.rebasing

    # True if the download of quotes leaves the asset out (see AssetData.NoQuotes)
    def no_quotes(self) -> bool:
        return self._record.no_quotes

    # Decimal places of this token's on-chain integer amount, or None when JAL has never had to ask.
    #
    # None and 0 are different answers and must stay so: 0 is a real, valid value (a token with no fractional part),
    # while None means "unknown" - and treating unknown as 0 would read a raw integer as a whole quantity, inflating a
    # balance by up to 10^18. Every caller has to handle the None.
    def decimals(self):
        return self._record.decimals

    # Records the decimals of this token, which is learned rather than entered: the first balance read that needs
    # them asks the contract and stores the answer here, so the question is asked once per token ever.
    def set_decimals(self, decimals: int) -> None:
        if self._record.decimals is not None:
            return
        _ = self._exec("INSERT OR REPLACE INTO asset_data(asset_id, datatype, value) "
                       "VALUES(:asset_id, :datatype, :value)",
                       [(":asset_id", self._id), (":datatype", AssetData.Decimals), (":value", str(int(decimals)))],
                       commit=True)
        self._attach(reload=True)

    def set_country(self, country_id: int) -> None:
        if self._record.country_id == country_id:
            return
        _ = self._exec("UPDATE assets SET country_id=:country_id WHERE id=:asset_id",
                       [(":country_id", country_id), (":asset_id", self._id)])
        self._attach(reload=True)

    # Updates asset-level data fields with information provided in data dictionary. Per-symbol identifiers
    # (isin/reg_number/cusip) are NOT handled here - they belong to a listing and are written via JalSymbol.
    def update_data(self, data: dict) -> None:
        updaters = {
            'name': self._update_name,
            'country': self._update_country,
            'expiry': self._update_expiration,
            'principal': self._update_principal,
            'coin_id': self._update_coin_id,
            'rebasing': self._update_rebasing,
            'protocol': self._update_protocol
        }
        unknown = [key for key in data if key not in updaters]
        if unknown:   # Nothing is written if any key is wrong
            raise ValueError(f"Unknown asset data key(s) {unknown}, expected any of {list(updaters)}")
        if not self._id:
            return
        for key in data:
            if data[key]:   # An empty value means 'not known' and is skipped
                updaters[key](data[key])
        self._attach(reload=True)

    # ------------------------------------------------------------------------------------------------------------------
    # Folds this asset into 'new_id', which is kept, and reports '' when it did or why it did not.
    #
    # Two records of ONE asset happen where a token's identity is a contract address and its ticker is only a label:
    # a coin renamed on one chain (Tether's 'USDT' became 'USD₮0' on Arbitrum) shares no ticker with the asset JAL
    # already holds, so the cross-chain prompt that would have offered the merge never fires and a second asset is
    # created - see Statement._resolve_cross_chain_token(). What the user then holds is one coin counted as two,
    # which no report adds up and no transfer settles across (a transfer moves ONE asset, see
    # TransferSettlement._refusal).
    #
    # What moves is what names the asset. Every operation references a LISTING (asset_symbol.id) rather than an
    # asset, so repointing the listings carries the whole history with them and nothing else has to be rewritten -
    # the trades, transfers, swaps and payments never learn that anything happened.
    #
    # The ledger and everything derived from it is DISCARDED instead of being moved, and the caller has to rebuild.
    # It cannot be kept: deleting the merged asset cascades away its ledger rows, which would leave the running
    # balances of every later row for that asset short of what it had, while the frontier went on claiming the ledger
    # was calculated up to today - a ledger that is silently incomplete rather than visibly absent. Dropping it takes
    # the frontier with it (it is MAX(ledger.timestamp)), so the next rebuild is a full one, exactly as after a
    # restore. This is what the operation tables' own triggers do for a much smaller change.
    #
    # Nothing already stated about the surviving asset is overwritten. Extra data and quotes it lacks are adopted
    # from the one being folded in - the merged asset may be the one whose price was downloaded - while a value the
    # survivor has is kept and a disagreement is reported rather than silently resolved.
    def replace_with(self, new_id: int) -> str:
        refusal = self.refusal_to_replace(new_id)
        if refusal:
            return refusal
        # Adopted first, while the rows still name this asset: a quote or a datatype the survivor already has stays
        # its own, so only what it is missing crosses over. The rest goes with the asset that is deleted.
        self._exec("UPDATE OR IGNORE asset_data SET asset_id=:new_id WHERE asset_id=:old_id",
                   [(":new_id", new_id), (":old_id", self._id)])
        self._exec("UPDATE OR IGNORE quotes SET asset_id=:new_id WHERE asset_id=:old_id",
                   [(":new_id", new_id), (":old_id", self._id)])
        self._exec("UPDATE asset_symbol SET asset_id=:new_id WHERE asset_id=:old_id",
                   [(":new_id", new_id), (":old_id", self._id)])
        # ON DELETE CASCADE takes the asset_data and quotes rows that did not cross over (the survivor stated them
        # already), and nothing that names a listing is reached: the listings belong to the other asset now.
        self._exec("DELETE FROM assets WHERE id=:old_id", [(":old_id", self._id)])
        for table in ("trades_closed", "trades_opened", "ledger_totals"):
            self._exec(f"DELETE FROM {table}")
        self._exec("DELETE FROM ledger", commit=True)
        logging.info(JalDB.tr("Assets merged: ") + f"{self._record.name} -> {JalAsset(new_id).name()}")
        JalDB().invalidate_cache()   # listings moved, so both assets' and both symbols' cached rows are stale
        self._id = 0
        return ''

    # Why this asset cannot be folded into 'new_id', or '' when it can - the same answer replace_with() gives, asked
    # before anything is written, so a chooser can say what a merge would do instead of letting the user try it.
    def refusal_to_replace(self, new_id: int) -> str:
        if not self._id or not new_id:
            return JalDB.tr("one of the assets doesn't exist")
        if self._id == new_id:
            return JalDB.tr("an asset can't be merged into itself")
        target = JalAsset(new_id)
        if not target.name() and not target.tickers():
            return JalDB.tr("the asset to merge into doesn't exist")
        # A currency is what accounts, quotes and the base currency are KEPT IN, not something operations hold, so
        # folding one into another rewrites what every balance is denominated in - a different operation from this
        # one, and not one to reach by way of a token that shares its ticker.
        if self._record.type == PredefinedAsset.Money or target.type() == PredefinedAsset.Money:
            return JalDB.tr("a currency can't be merged")
        if self._record.type != target.type():
            return JalDB.tr("the two are assets of different types")
        return ''

    def rename(self, new_name: str) -> None:
        _ = self._exec("UPDATE assets SET full_name=:new_name WHERE id=:id", [(":new_name", new_name), (":id", self._id)])
        self._attach(reload=True)

    def _update_name(self, new_name: str) -> None:
        if not self._record.name:
            _ = self._exec("UPDATE assets SET full_name=:new_name WHERE id=:id",
                           [(":new_name", new_name), (":id", self._id)])

    def _update_country(self, new_code: str) -> None:
        if new_code.lower() != self.country().code().lower():
            new_country = JalCountry(data={'code': new_code.lower()}, search=True)
            if new_country.id():
                _ = self._exec("UPDATE assets SET country_id=:new_country_id WHERE id=:asset_id",
                               [(":new_country_id", new_country.id()), (":asset_id", self._id)])
                logging.info(JalDB.tr("Country updated for ")
                             + f"{self.symbol()}: {self.country().name()} -> {new_country.name()}")

    def _update_expiration(self, new_expiration: int) -> None:
        _ = self._exec("INSERT OR REPLACE INTO asset_data(asset_id, datatype, value) "
                       "VALUES(:asset_id, :datatype, :expiry)",
                       [(":asset_id", self._id), (":datatype", AssetData.ExpiryDate), (":expiry", str(new_expiration))])

    # Records the CoinGecko id of this coin (see AssetData.CoinGeckoId). Unlike a name or a country it is
    # overwritten when a new value is given: it is not descriptive data but the key a price is downloaded by, so a
    # correction has to take effect.
    def _update_coin_id(self, coin_id: str) -> None:
        if self._record.type != PredefinedAsset.Crypto:
            return
        _ = self._exec("INSERT OR REPLACE INTO asset_data(asset_id, datatype, value) "
                       "VALUES(:asset_id, :datatype, :coin_id)",
                       [(":asset_id", self._id), (":datatype", AssetData.CoinGeckoId), (":coin_id", coin_id)])

    # Marks the asset as a rebasing receipt token (see AssetData.Rebasing)
    def _update_rebasing(self, _rebasing) -> None:
        self._set_data(AssetData.Rebasing, '1')

    # Names the protocol whose receipt token the asset is (see AssetData.Protocol)
    def _update_protocol(self, protocol: str) -> None:
        self._set_data(AssetData.Protocol, protocol)

    def _set_data(self, datatype: int, value: str) -> None:
        _ = self._exec("INSERT OR REPLACE INTO asset_data(asset_id, datatype, value) "
                       "VALUES(:asset_id, :datatype, :value)",
                       [(":asset_id", self._id), (":datatype", datatype), (":value", value)])

    def _update_principal(self, principal: str) -> None:
        if self._record.type != PredefinedAsset.Bond:
            return
        try:
            principal = Decimal(principal)
        except InvalidOperation:
            return
        if principal > Decimal('0'):
            _ = self._exec("INSERT OR REPLACE INTO asset_data(asset_id, datatype, value) "
                           "VALUES(:asset_id, :datatype, :principal)",
                           [(":asset_id", self._id), (":datatype", AssetData.PrincipalValue),
                            (":principal", principal)])

    # Searches for an asset matching the given heuristic data (isin -> reg_number -> symbol(+type+expiry) -> name,
    # in that priority order) and returns a JalAsset for it (whose .id() is 0 if nothing was found).
    @classmethod
    def find(cls, data: dict) -> "JalAsset":
        data = dict(data)   # don't pollute caller's dict with the defaults below
        for key in ('isin', 'name', 'country', 'symbol', 'reg_number', 'cusip', 'figi'):
            data.setdefault(key, '')
        return cls(cls._find_asset(data))

    @classmethod
    def _find_asset(cls, data: dict) -> int:
        aid = None
        if data['isin']:
            query = cls._exec("SELECT s.asset_id, s.symbol FROM symbol_ids i LEFT JOIN asset_symbol s ON s.id=i.symbol_id WHERE id_type=:datatype AND id_value=:isin",
                               [(":datatype", SymbolId.ISIN), (":isin", data['isin'])])
            while query.next():
                aid, symbol = cls._read_record(query, cast=[int, str])
                if data['symbol'] and data['symbol'] == symbol:  # Try to match by ISIN and symbol first
                    return aid
            if aid is not None:
                return aid
            # Unknown ISIN - fall through to the remaining criteria (callers like _match_asset_symbol
            # guard against ISIN conflicts themselves after the match)
        for key, id_type in (('reg_number', SymbolId.REG_CODE), ('cusip', SymbolId.CUSIP)):
            if data[key]:   # several listings of one asset may carry it - it names an asset only while one carries it
                assets = cls._read_to_list("SELECT DISTINCT s.asset_id FROM symbol_ids i LEFT JOIN asset_symbol s "
                                           "ON s.id=i.symbol_id WHERE id_type=:datatype AND id_value=:value",
                                           [(":datatype", id_type), (":value", data[key])])
                if len(assets) == 1:
                    return assets[0]
        if data['figi']:   # A FIGI outlives a change of ISIN, so it names an asset only while one asset carries it
            assets = cls._read_to_list("SELECT DISTINCT s.asset_id FROM symbol_ids i LEFT JOIN asset_symbol s ON s.id=i.symbol_id WHERE id_type=:datatype AND id_value=:figi",
                                       [(":datatype", SymbolId.FIGI), (":figi", data['figi'])])
            if len(assets) == 1:
                return assets[0]
        if data['symbol']:
            symbols = cls._read_to_list("SELECT s.asset_id, a.type_id, d.value AS expiry FROM asset_symbol s "
                                         "LEFT JOIN assets a ON s.asset_id=a.id "
                                         "LEFT JOIN asset_data d ON s.asset_id=d.asset_id AND d.datatype=:datatype "
                                         "WHERE s.symbol=:symbol COLLATE NOCASE",
                                         [(":datatype", AssetData.ExpiryDate), (":symbol", data['symbol'])], named=True)
            if 'type' in data:
                if 'expiry' in data:
                    def expiry_match(x):  # asset_data values are stored as strings while statement provides int timestamp
                        try:
                            return int(x['expiry']) == int(data['expiry'])
                        except (TypeError, ValueError):
                            return False
                    symbols = list(filter(lambda x: x['type_id'] == data['type'] and expiry_match(x), symbols))
                else:
                    symbols = list(filter(lambda x: x['type_id'] == data['type'], symbols))
            # The ticker has to point at one unambiguous ASSET - not at one row. An asset routinely carries the same
            # ticker in several listings: a security quoted on two venues, or a coin listed both on the chain it is
            # native to and on another chain that holds a wrapped form of it (TRX on Tron and on Ethereum). Those
            # rows all name the same asset, so they are no ambiguity at all; counting them made the second listing
            # look like a conflict and left the asset unmatched - and an import answers an unmatched asset by
            # creating one, so the ledger ended up with two assets for a coin it already had, positions split
            # between them and the two ends of one on-chain transfer no longer recognizable as the same movement.
            # Rows of genuinely different assets are still a conflict and still leave the ticker unresolved.
            asset_ids = {x['asset_id'] for x in symbols}
            if len(asset_ids) == 1:
                aid = asset_ids.pop()
            if aid is not None:
                return aid
        if data['name']:
            aid = cls._read("SELECT id FROM assets WHERE full_name=:name COLLATE NOCASE", [(":name", data['name'])])
        if aid is None:
            return 0
        else:
            return aid

    # Returns the ids of crypto assets that carry an active listing with the given ticker (case-insensitive). Used to
    # spot a possible cross-chain duplicate when a fetched token has no contract-address match but reuses a ticker
    # that a known crypto asset already uses - matching by ticker alone is never safe (tickers are attacker-chosen),
    # so the caller only offers these as candidates for a user-confirmed merge.
    @classmethod
    def get_crypto_assets_by_symbol(cls, symbol: str) -> list:
        asset_ids = []
        query = cls._exec("SELECT DISTINCT s.asset_id FROM asset_symbol s LEFT JOIN assets a ON a.id=s.asset_id "
                          "WHERE s.symbol=:symbol COLLATE NOCASE AND a.type_id=:crypto AND s.active=1",
                          [(":symbol", symbol), (":crypto", PredefinedAsset.Crypto)])
        while query is not None and query.next():
            asset_ids.append(cls._read_record(query, cast=[int]))
        return asset_ids

    # Every crypto asset there is, together with the ticker of an active listing and its name, ordered by name.
    #
    # A ticker match is a good SUGGESTION and a poor filter: a coin renamed on one chain (Tether's 'USDT' is called
    # 'USD₮0' on Arbitrum) shares no ticker with the asset that already holds it, and offering only ticker matches
    # left the user with nothing to merge into and no way to say so. This is what the chooser searches instead.
    @classmethod
    def get_crypto_assets(cls) -> list:
        assets = []
        query = cls._exec("SELECT a.id, a.full_name, "
                          "(SELECT s.symbol FROM asset_symbol s WHERE s.asset_id=a.id AND s.active=1 "
                          "ORDER BY s.id LIMIT 1) AS symbol "
                          "FROM assets a WHERE a.type_id=:crypto ORDER BY a.full_name COLLATE NOCASE",
                          [(":crypto", PredefinedAsset.Crypto)])
        while query is not None and query.next():
            record = cls._read_record(query, named=True)
            assets.append({'id': int(record['id']), 'name': record['full_name'], 'symbol': record['symbol']})
        return assets

    # Method returns a list of JalAsset objects that describe all assets defined in ledger
    @classmethod
    def get_assets(cls) -> list:
        assets = []
        query = cls._exec("SELECT id FROM assets")
        while query.next():
            asset_id = cls._read_record(query, cast=[int])
            assets.append(JalAsset(asset_id))
        return assets

    # Method returns a list of JalAsset objects that describe currencies defined in ledger
    @classmethod
    def get_currencies(cls) -> list:
        currencies = []
        query = cls._exec("SELECT id FROM currencies")
        while query.next():
            currencies.append(JalAsset(super(JalAsset, JalAsset)._read_record(query, cast=[int])))
        return currencies

    # Returns id of the base currency that was in effect for given timestamp or current base currency (for now) if
    # timestamp isn't given. The currency reports are made in is one of the facts a residence states, so the answer
    # comes from the residence timeline - see JalResidence.
    @classmethod
    def get_base_currency(cls, timestamp: int=None) -> int:
        return JalResidence.currency(timestamp)


DbCache.also_clear(JalAsset._missing_quotes.clear)   # the data behind the reported misses is re-read as well

# ----------------------------------------------------------------------------------------------------------------------
# Stages a brand-new asset (assets row + symbol(s) + identifiers) before it becomes a real JalAsset.
# Deliberately NOT a JalAsset subclass: JalAsset carries a shared, class-level cache keyed by asset id
# (db_cache), and touching that cache mid-assembly would risk handing an incomplete asset
# to unrelated code that just does JalAsset(id) for some other purpose. This class talks to the DB directly
# and only ever creates a real, cacheable JalAsset once commit() is called.
class JalAssetCreator(JalDB):
    def __init__(self, type_id: int, name: str, country: str = '') -> None:
        super().__init__()
        query = self._exec(
            "INSERT INTO assets (type_id, full_name, country_id) "
            "VALUES (:type, :full_name, coalesce((SELECT id FROM countries WHERE code=:country), 0))",
            [(":type", type_id), (":full_name", name), (":country", country)])
        self._id = query.lastInsertId() if query is not None else 0

    def id(self) -> int:
        return self._id

    # Returns the id of the newly created asset_symbol row.
    def add_symbol(self, symbol: str, currency_id, location_id: int) -> int:
        query = self._exec(
            "INSERT INTO asset_symbol (asset_id, symbol, currency_id, location_id) "
            "VALUES (:asset_id, :symbol, :currency, :location_id)",
            [(":asset_id", self._id), (":symbol", symbol), (":currency", currency_id),
             (":location_id", location_id)])
        return query.lastInsertId() if query is not None else 0

    # Attaches an identifier to a specific symbol id (obtained from add_symbol() above) - never guesses.
    def add_identifier(self, symbol_id: int, id_type: int, id_value: str) -> None:
        self._exec("INSERT INTO symbol_ids (symbol_id, id_type, id_value) VALUES (:symbol_id, :id_type, :id_value)",
                   [(":symbol_id", symbol_id), (":id_type", id_type), (":id_value", id_value)])

    # Finalizes staging and returns a normal, cacheable JalAsset for subsequent use.
    def commit(self) -> JalAsset:
        return JalAsset(self._id)
