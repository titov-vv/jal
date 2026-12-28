import pytest
from decimal import Decimal

from PySide6.QtWidgets import QApplication

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import create_quotes, d2t
from jal.constants import PredefinedAsset, AssetLocation
from jal.db.asset import JalAsset, JalAssetCreator

# Seeded currencies of an empty database
RUB, USD, EUR = 1, 2, 3

TS = 1600000000          # A timestamp that all quotes below precede
EARLIER, LATER = 1500000000, 1550000000


def _create_crypto(name: str, symbol: str) -> int:
    creator = JalAssetCreator(PredefinedAsset.Crypto, name)
    creator.add_symbol(symbol, USD, location_id=AssetLocation.TRX_BLOCKCHAIN)
    return creator.commit().id()


def _create_currency(symbol: str) -> int:
    currency = JalAssetCreator(PredefinedAsset.Money, symbol).commit()
    currency.add_symbol(symbol, currency.id(), AssetLocation.BANK_ACCOUNT)
    return currency.id()


# ----------------------------------------------------------------------------------------------------------------------
def test_direct_quote_is_preferred(prepare_db):
    asset = _create_crypto("Tron", "TRX")
    create_quotes(asset, USD, [(LATER, '0.30')])
    create_quotes(asset, EUR, [(LATER, '0.25')])
    # Nothing is converted while the requested currency has a series of its own
    assert JalAsset(asset).quote(TS, USD) == (LATER, Decimal('0.30'))
    assert JalAsset(asset).quote(TS, EUR) == (LATER, Decimal('0.25'))


def test_crypto_quote_is_cross_converted(prepare_db):
    # A crypto asset quoted in USD only - which is all DeFiLlama returns - held in a EUR account
    asset = _create_crypto("Tron", "TRX")
    create_quotes(asset, USD, [(LATER, '0.30')])
    create_quotes(USD, EUR, [(LATER, '0.90')])   # 1 USD = 0.90 EUR

    timestamp, rate = JalAsset(asset).quote(TS, EUR)
    assert rate == Decimal('0.27')               # 0.30 USD * 0.90 = 0.27 EUR
    assert timestamp == LATER                    # the timestamp of the quote actually used, not the requested one


def test_latest_quote_of_any_currency_is_used(prepare_db):
    # Two series exist but neither is in the requested currency: the most recent quote wins
    asset = _create_crypto("Tron", "TRX")
    create_quotes(asset, USD, [(EARLIER, '0.20')])
    create_quotes(asset, EUR, [(LATER, '0.25')])
    create_quotes(EUR, RUB, [(LATER, '100')])

    timestamp, rate = JalAsset(asset).quote(TS, RUB)
    assert rate == Decimal('25')                 # 0.25 EUR * 100 = 25 RUB, taken from the EUR series as it is newer
    assert timestamp == LATER


def test_quote_before_requested_timestamp_only(prepare_db):
    # A quote that is newer than the requested moment must never be used to value a past holding
    asset = _create_crypto("Tron", "TRX")
    create_quotes(asset, USD, [(LATER, '0.30')])
    create_quotes(USD, EUR, [(EARLIER, '0.90'), (LATER, '0.90')])
    assert JalAsset(asset).quote(EARLIER, EUR) == (0, Decimal('0'))


def test_no_quote_at_all_returns_zero(prepare_db):
    asset = _create_crypto("Nothing", "NIL")
    assert JalAsset(asset).quote(TS, USD) == (0, Decimal('0'))


def test_missing_pivot_rate_returns_zero(prepare_db):
    # The asset is quoted, but the currency it is quoted in can't be converted into the requested one
    asset = _create_crypto("Tron", "TRX")
    create_quotes(asset, USD, [(LATER, '0.30')])
    assert JalAsset(asset).quote(TS, RUB) == (0, Decimal('0'))


def test_currency_quote_is_unchanged(prepare_db):
    # Currencies keep resolving through the base-currency cross-rate and must never enter the non-Money path:
    # two currencies quoting each other would recurse endlessly there. RUB is the seeded base currency, so
    # RUB -> EUR is 1 / (EUR -> RUB) exactly as it was before crypto cross-conversion existed.
    create_quotes(EUR, RUB, [(LATER, '100')])
    assert JalAsset(EUR).quote(TS, RUB) == (LATER, Decimal('100'))
    assert JalAsset(RUB).quote(TS, EUR) == (LATER, Decimal('0.01'))   # dated by the rate it is made of


# ----------------------------------------------------------------------------------------------------------------------
DAY = 86400


# The ECB froze RUB/EUR in 2022 while the CBR goes on with EUR/RUB
def test_a_frozen_rate_gives_way_to_the_fresher_reversed_one(prepare_db):
    create_quotes(RUB, EUR, [(EARLIER, '0.0085')])
    create_quotes(EUR, RUB, [(TS - DAY, '80')])
    rub = JalAsset(RUB)
    assert rub.quote(TS, EUR) == (TS - DAY, Decimal('0.0125'))
    assert rub.quote(TS, EUR, official=True) == (EARLIER, Decimal('0.0085'))      # what taxes take
    assert rub.quote(TS, EUR, direct_only=True) == (EARLIER, Decimal('0.0085'))


# A few days without a rate are normal, so the stored pair is kept though the other one is newer
def test_a_recent_rate_is_kept(prepare_db):
    create_quotes(RUB, EUR, [(TS - 7 * DAY, '0.0085')])
    create_quotes(EUR, RUB, [(TS - DAY, '80')])
    assert JalAsset(RUB).quote(TS, EUR) == (TS - 7 * DAY, Decimal('0.0085'))
    assert JalAsset(RUB).quote(TS + 1, EUR) == (TS - DAY, Decimal('0.0125'))


def test_an_old_rate_is_used_when_nothing_is_fresher(prepare_db):
    create_quotes(RUB, EUR, [(LATER, '0.0085')])
    create_quotes(EUR, RUB, [(EARLIER, '80')])
    assert JalAsset(RUB).quote(TS, EUR) == (LATER, Decimal('0.0085'))


# With EUR as the base currency the frozen rate is a half of every cross-rate of RUB
def test_a_cross_rate_is_made_of_the_freshest_halves(prepare_db, monkeypatch):
    monkeypatch.setattr(JalAsset, 'get_base_currency', classmethod(lambda _cls, _timestamp=None: EUR))
    create_quotes(RUB, EUR, [(EARLIER, '0.0085')])
    create_quotes(EUR, RUB, [(TS - DAY, '80')])
    create_quotes(USD, EUR, [(TS - 2 * DAY, '0.5')])
    assert JalAsset(RUB).quote(TS, USD) == (TS - 2 * DAY, Decimal('0.025'))
    assert JalAsset(RUB).quote(TS, USD, official=True) == (EARLIER, Decimal('0.017'))
    asset = _create_crypto("Tron", "TRX")
    create_quotes(asset, RUB, [(TS - DAY, '40')])
    assert JalAsset(asset).quote(TS, EUR) == (TS - DAY, Decimal('0.5'))
    assert JalAsset(asset).quote(TS, EUR, official=True) == (TS - DAY, Decimal('0.34'))


# A coin has old quotes in EUR while its source gives USD only
def test_an_old_price_gives_way_to_a_fresher_one_in_another_currency(prepare_db):
    asset = JalAsset(_create_crypto("Near", "NEAR"))
    create_quotes(asset.id(), EUR, [(TS - 100 * DAY, '1.45')])
    create_quotes(asset.id(), USD, [(TS - 100 * DAY, '1.6'), (TS - DAY, '2.2')])
    create_quotes(USD, EUR, [(TS - DAY, '0.9')])
    assert asset.quote(TS, EUR) == (TS - DAY, Decimal('1.98'))
    assert asset.quote(TS, EUR, official=True) == (TS - DAY, Decimal('1.98'))   # an old price isn't an official one
    assert asset.quote(TS, EUR, direct_only=True) == (TS - 100 * DAY, Decimal('1.45'))
    assert asset.quote(TS - 93 * DAY, EUR) == (TS - 100 * DAY, Decimal('1.45'))   # was recent enough then


def test_an_old_price_stays_when_the_fresher_one_cant_be_converted(prepare_db):
    asset = JalAsset(_create_crypto("Near", "NEAR"))
    create_quotes(asset.id(), EUR, [(LATER, '1.45')])
    create_quotes(asset.id(), USD, [(TS - DAY, '2.2')])
    assert asset.quote(TS, EUR) == (LATER, Decimal('1.45'))


# The price is the freshest one for taxes too, while the rate it is converted at is the official one
def test_a_fresher_price_is_converted_at_the_official_rate(prepare_db):
    asset = JalAsset(_create_crypto("Near", "NEAR"))
    create_quotes(asset.id(), EUR, [(EARLIER, '1')])
    create_quotes(asset.id(), RUB, [(TS - DAY, '200')])
    create_quotes(RUB, EUR, [(EARLIER, '0.0085')])
    create_quotes(EUR, RUB, [(TS - DAY, '80')])
    assert asset.quote(TS, EUR) == (TS - DAY, Decimal('2.5'))
    assert asset.quote(TS, EUR, official=True) == (TS - DAY, Decimal('1.7'))


# A cross-rate with a missing half is no rate, and it says so with a zero timestamp
def test_a_cross_rate_without_a_half_is_missing(prepare_db):
    create_quotes(USD, RUB, [(LATER, '70')])
    assert JalAsset(USD).quote(TS, EUR) == (0, Decimal('0'))


# Rates are downloaded into EUR and RUB only, so with any other base currency these are what links a pair
@pytest.mark.parametrize("base", ["USD", "GBP"])
def test_a_pair_is_linked_through_a_bank_currency(prepare_db, monkeypatch, base):
    gbp = _create_currency("GBP")
    base_id = {"USD": USD, "GBP": gbp}[base]
    monkeypatch.setattr(JalAsset, 'get_base_currency', classmethod(lambda _cls, _timestamp=None: base_id))
    create_quotes(gbp, EUR, [(TS - DAY, '1.2')])
    create_quotes(USD, EUR, [(TS - 2 * DAY, '0.8')])
    assert JalAsset(gbp).quote(TS, USD) == (TS - 2 * DAY, Decimal('1.5'))
    assert JalAsset(USD).quote(TS, gbp)[1] == Decimal('0.8') / Decimal('1.2')
    assert JalAsset(gbp).quote(TS, USD, report_missing=False, official=True) == (0, Decimal('0'))
    assert JalAsset(gbp).quote(TS, USD, report_missing=False, direct_only=True) == (0, Decimal('0'))
    asset = _create_crypto("Tron", "TRX")
    create_quotes(asset, USD, [(TS - DAY, '3')])
    assert JalAsset(asset).quote(TS, gbp) == (TS - DAY, 3 * (Decimal('0.8') / Decimal('1.2')))


# The ECB has no rate of the lari, the CBR has: its way to EUR is the reversed EUR/RUB
def test_a_currency_of_one_bank_reaches_the_currency_of_the_other(prepare_db, monkeypatch):
    monkeypatch.setattr(JalAsset, 'get_base_currency', classmethod(lambda _cls, _timestamp=None: EUR))
    gel = _create_currency("GEL")
    create_quotes(gel, RUB, [(TS - DAY, '30')])
    create_quotes(EUR, RUB, [(TS - DAY, '100')])
    create_quotes(RUB, EUR, [(EARLIER, '0.0085')])
    create_quotes(USD, EUR, [(TS - DAY, '0.8')])
    assert JalAsset(gel).quote(TS, EUR) == (TS - DAY, Decimal('0.3'))
    assert JalAsset(gel).quote(TS, USD) == (TS - DAY, Decimal('0.375'))


# The freshest way wins and a recent rate is never replaced
def test_a_bank_cross_rate_replaces_an_old_rate_only(prepare_db, monkeypatch):
    monkeypatch.setattr(JalAsset, 'get_base_currency', classmethod(lambda _cls, _timestamp=None: USD))
    gbp = _create_currency("GBP")
    create_quotes(gbp, USD, [(TS - 30 * DAY, '1.4')])
    create_quotes(gbp, EUR, [(TS - 25 * DAY, '1.2'), (TS - DAY, '1.2')])
    create_quotes(USD, EUR, [(TS - 25 * DAY, '0.8'), (TS - DAY, '0.8')])
    assert JalAsset(gbp).quote(TS - 24 * DAY, USD) == (TS - 30 * DAY, Decimal('1.4'))
    assert JalAsset(gbp).quote(TS, USD) == (TS - DAY, Decimal('1.5'))


# ----------------------------------------------------------------------------------------------------------------------
# The same mismatch seen as a series - what a price chart asks for
def test_quotes_series_prefers_the_requested_currency(prepare_db):
    asset = _create_crypto("Tron", "TRX")
    create_quotes(asset, USD, [(EARLIER, '0.20'), (LATER, '0.30')])
    create_quotes(asset, EUR, [(EARLIER, '0.15'), (LATER, '0.25')])
    create_quotes(USD, EUR, [(EARLIER, '0.90'), (LATER, '0.80')])
    # Nothing is converted while the requested currency has a series of its own
    assert JalAsset(asset).quotes(0, TS, EUR) == [(EARLIER, Decimal('0.15')), (LATER, Decimal('0.25'))]


# What a price chart asks for: where the series of the currency has a hole or ends, the other one goes on
def test_quotes_series_is_filled_from_another_currency(prepare_db):
    asset = JalAsset(_create_crypto("Near", "NEAR"))
    days = lambda *numbers: [TS + x * DAY for x in numbers]
    create_quotes(asset.id(), EUR, list(zip(days(0, 1, 30), ('1', '1.1', '1.3'))))
    create_quotes(asset.id(), USD, [(x, '2') for x in days(-5, 1, 8, 9, 31, 37, 38)])
    create_quotes(USD, EUR, [(x, '0.9') for x in days(-5, 9, 38)])
    filled = asset.quotes(TS - 10 * DAY, TS + 40 * DAY, EUR, fill=True)
    assert [(int((t - TS) / DAY), q) for t, q in filled] == \
           [(x, Decimal(q)) for x, q in [(-5, '1.8'), (0, '1'), (1, '1.1'), (9, '1.8'), (30, '1.3'), (38, '1.8')]]
    # A period may begin inside a hole, and a quote stored shortly before it still counts
    assert [q for _, q in asset.quotes(TS + 2 * DAY, TS + 9 * DAY, EUR, fill=True)] == [Decimal('1.8')]
    assert [q for _, q in asset.quotes(TS + 31 * DAY, TS + 37 * DAY, EUR, fill=True)] == []
    assert [q for _, q in asset.quotes(TS, TS + 40 * DAY, EUR)] == [Decimal(x) for x in ('1', '1.1', '1.3')]


def test_quotes_series_is_cross_converted(prepare_db):
    # A crypto asset quoted in USD only, charted on a EUR account: every point takes the rate of its own moment
    asset = _create_crypto("Tron", "TRX")
    create_quotes(asset, USD, [(EARLIER, '0.20'), (LATER, '0.30')])
    create_quotes(USD, EUR, [(EARLIER, '0.90'), (LATER, '0.80')])
    assert JalAsset(asset).quotes(0, TS, EUR) == [(EARLIER, Decimal('0.18')), (LATER, Decimal('0.24'))]


def test_quotes_series_drops_points_without_a_rate(prepare_db):
    # The rate series starts later than the asset's own: the points it doesn't reach are dropped rather than
    # drawn unconverted or at zero
    asset = _create_crypto("Tron", "TRX")
    create_quotes(asset, USD, [(EARLIER, '0.20'), (LATER, '0.30')])
    create_quotes(USD, EUR, [(LATER, '0.80')])
    assert JalAsset(asset).quotes(0, TS, EUR) == [(LATER, Decimal('0.24'))]


def test_quotes_series_without_any_rate_is_empty(prepare_db):
    asset = _create_crypto("Tron", "TRX")
    create_quotes(asset, USD, [(EARLIER, '0.20'), (LATER, '0.30')])
    assert JalAsset(asset).quotes(0, TS, RUB) == []


def test_quotes_series_of_a_currency_is_unchanged(prepare_db):
    # A currency must never enter the converting path - see test_currency_quote_is_unchanged above
    create_quotes(EUR, RUB, [(LATER, '100')])
    assert JalAsset(EUR).quotes(0, TS, RUB) == [(LATER, Decimal('100'))]
    assert JalAsset(EUR).quotes(0, TS, USD) == []


def test_missing_quotes_are_logged_once_with_their_period(prepare_db, caplog):
    QApplication.processEvents()
    JalAsset._missing_quotes.clear()
    caplog.clear()
    logged = lambda: [x.getMessage().removeprefix("There are no quote/rate for ") for x in caplog.records]
    asset = JalAsset(_create_crypto("Tron", "TRX"))
    for day in (200103, 200101, 200102, 200102):
        asset.quote(d2t(day), USD)
    asset.quote(d2t(200105), EUR)
    assert logged() == []
    QApplication.processEvents()
    assert logged() == ["TRX (EUR) 05/01/2020", "TRX (USD) 01/01/2020 - 03/01/2020"]
    asset.quote(d2t(200102) + 3600, USD)     # inside the period already reported
    QApplication.processEvents()
    assert len(logged()) == 2
    asset.quote(d2t(200110), USD)
    QApplication.processEvents()
    assert logged()[2:] == ["TRX (USD) 01/01/2020 - 10/01/2020"]
