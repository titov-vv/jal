from bisect import bisect_right
from jal.db.db import JalDB, JalQueryError
from jal.db.helpers import day_begin, now_ts
from jal.db.cache import DbCache


# ----------------------------------------------------------------------------------------------------------------------
# Where the user lived, as a timeline: one row of the 'residence' table per change, in force from its own date until
# the next one. A row carries three facts - the currency reports are made in, the country and the wall clock - and a
# row need not state all of them: 'country_id' 0 and an empty 'timezone' mean "this row doesn't say", in which case
# the last row that did say still holds. That carrying forward is done once, while the timeline is loaded, so that
# asking for a moment is a single bisect over dates.
#
# The timeline is asked for every timestamp that gets displayed or bucketed into a tax day, so it is kept in memory
# rather than queried each time - a query costs more than formatting the date it is needed for. It is written by the
# residence dialog and by state() below, both drop the cache; restoring a database asks for a restart, so nothing
# else can leave the cache stale.
class JalResidence(JalDB):
    db_cache = DbCache()
    _INITIAL = (946684800, 1, 0, '')   # the row a new database has (see jal_init.sql)

    # True while the timeline is the one of a new database, i.e. the user has said nothing yet
    @classmethod
    def is_initial(cls) -> bool:
        query = cls._exec("SELECT since_timestamp, currency_id, country_id, timezone FROM residence")
        rows = []
        while query.next():
            rows.append(tuple(cls._read_record(query, cast=[int, int, int, str])))
        return rows == [cls._INITIAL]

    # Puts the facts into the row of a new database. False if it isn't a new one or the row can't be written.
    @classmethod
    def state(cls, currency_id: int, country_id: int, timezone: str) -> bool:
        if not cls.is_initial():
            return False
        try:
            cls._exec("UPDATE residence SET currency_id=:currency, country_id=:country, timezone=:timezone",
                      [(":currency", currency_id), (":country", country_id), (":timezone", timezone)], commit=True)
        except JalQueryError:
            return False
        cls.db_cache.clear_cache()
        return True

    # Returns the timeline as two parallel lists: the dates rows are in force from, and the (currency, country,
    # timezone) each of them states - with the facts of the earlier rows already carried forward.
    @classmethod
    def _load_timeline(cls) -> tuple:
        dates, rows = [], []
        currency = country = 0
        zone = ''
        query = cls._exec("SELECT since_timestamp, currency_id, country_id, timezone FROM residence "
                          "ORDER BY since_timestamp")
        while query.next():
            since, row_currency, row_country, row_zone = cls._read_record(query, cast=[int, int, int, str])
            currency = row_currency if row_currency else currency
            country = row_country if row_country else country
            zone = row_zone if row_zone else zone
            dates.append(since)
            rows.append((currency, country, zone))
        return dates, rows

    @classmethod
    def _timeline(cls) -> tuple:
        return cls.db_cache.get_data(cls._load_timeline)

    # The residence in force at the given moment, or today's one if no moment is given. Answers with an empty
    # residence for a moment that precedes the whole timeline - there is nothing to derive it from.
    @classmethod
    def _at(cls, timestamp: int = None) -> tuple:
        if timestamp is None:
            timestamp = day_begin(now_ts())
        dates, rows = cls._timeline()
        position = bisect_right(dates, timestamp)
        return rows[position - 1] if position else (0, 0, '')

    # Id of the currency the user reported in at the given moment (0 if the timeline doesn't reach that far back)
    @classmethod
    def currency(cls, timestamp: int = None) -> int:
        return cls._at(timestamp)[0]

    # Id of the country the user lived in at the given moment, or 0 if it was never stated for that moment
    @classmethod
    def country(cls, timestamp: int = None) -> int:
        return cls._at(timestamp)[1]

    # IANA name of the zone the user's wall clock was on at the given moment. Empty if the timeline doesn't state
    # one for that moment - a caller then keeps doing whatever it did before, as a fact the user never entered
    # can't be guessed for them.
    @classmethod
    def timezone(cls, timestamp: int = None) -> str:
        return cls._at(timestamp)[2]

    # The timeline as (since, until, country id) spans of one country each, with the carried-forward country; rows
    # that change only the currency or the clock merge into the span they continue; 'until' is None for the last one
    @classmethod
    def spans(cls) -> list:
        dates, rows = cls._timeline()
        spans = []
        for since, (_currency, country, _zone) in zip(dates, rows):
            if spans and spans[-1][2] == country:
                continue
            if spans:
                spans[-1] = (spans[-1][0], since, spans[-1][2])
            spans.append((since, None, country))
        return spans
