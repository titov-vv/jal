import json
from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from jal.constants import AssetLocation, PredefinedAsset
from jal.data_import.statement import JSF, Statement, Statement_ImportError
from jal.db.asset import JalAssetCreator
from jal.db.symbol import JalSymbol
import jal.net.downloader
import jal.net.moex
from jal.net.downloader import QuoteDownloader
from jal.net.moex import MOEX
from jal.net.web_request import NoAnswerError, WebRequest

USD = 2


# A finished request with the given text for an answer
def _answered(text):
    request = WebRequest.__new__(WebRequest)
    request._data = text
    return request


@pytest.mark.parametrize("text", ['', '<html>', '{"cut":', None, b'\xff\xfe\x00'])
def test_unreadable_answer_is_none(text):
    assert _answered(text).json() is None


def test_amounts_are_exact_only_if_asked():
    text = '{"price": 0.1234567890123456789, "size": 3}'
    assert _answered(text).json(parse_float=Decimal) == {'price': Decimal('0.1234567890123456789'), 'size': 3}
    assert isinstance(_answered(text).json()['price'], float)


# Stands for WebRequest: gives the text 'answer(url, params)' returns and keeps what was asked
def _web(monkeypatch, module, answer) -> list:
    asked = []

    class _Request:
        GET = POST_JSON = 0
        json = WebRequest.json
        wait_for = staticmethod(lambda _request, _cancelled=None: None)

        def __init__(self, _operation, url, params=None, **_kwargs):
            asked.append((url, params))
            self._text = answer(url, params)

        def data(self):
            return self._text

    monkeypatch.setattr(module, "WebRequest", _Request)
    return asked


# Silence isn't "not found": the lookup stops instead of trying the next key, which may name a different asset
def test_moex_silence_stops_the_lookup(project_root, monkeypatch):
    asked = _web(monkeypatch, jal.net.moex, lambda _url, _params: '')
    with pytest.raises(NoAnswerError, match="iss.moex.com"):
        MOEX().find_asset(isin='RU0009029540', name='SBER')
    assert len(asked) == 1
    with pytest.raises(NoAnswerError):
        MOEX().asset_info(symbol='SBER', isin='RU0009029540')
    assert len(asked) == 2


def test_moex_tries_the_next_key_if_nothing_is_found(project_root, monkeypatch):
    nothing = json.dumps({'securities': {'columns': ['secid', 'isin', 'name', 'shortname'], 'data': []}})
    asked = _web(monkeypatch, jal.net.moex, lambda _url, _params: nothing)
    assert MOEX().find_asset(isin='RU0009029540', name='SBER') == ''
    assert [x[1]['q'] for x in asked] == ['RU0009029540', 'SBER']


def test_import_stops_with_a_reason_if_moex_is_silent(prepare_db, monkeypatch):
    _web(monkeypatch, jal.net.moex, lambda _url, _params: '')
    statement = Statement()
    statement._data = {JSF.ASSETS: []}
    with pytest.raises(Statement_ImportError, match="moex.com.*RU0009029540.*no answer"):
        statement.asset_id({'isin': 'RU0009029540', 'symbol': 'SBER', 'search_online': "MOEX"})


# An exchange that doesn't answer costs its own asset only
@pytest.mark.parametrize("location", [AssetLocation.TMX_EXCHANGE, AssetLocation.MILAN_EXCHANGE,
                                      AssetLocation.NYSE_EXCHANGE, AssetLocation.MOEX_EXCHANGE])
def test_quotes_go_on_after_a_silent_source(prepare_db, monkeypatch, caplog, location):
    listings = []
    for ticker in ('AAA', 'BBB'):
        creator = JalAssetCreator(PredefinedAsset.Stock, ticker)
        listings.append(JalSymbol(creator.add_symbol(ticker, USD, location_id=location)))
        creator.commit()
    monkeypatch.setattr(JalSymbol, 'get_active_symbols',
                        classmethod(lambda cls, begin, end: [{"symbol": x, "currency": USD} for x in listings]))
    for module in (jal.net.downloader, jal.net.moex):
        _web(monkeypatch, module, lambda _url, _params: '')
    downloader = QuoteDownloader()
    monkeypatch.setattr(downloader, 'download_icons', lambda _listings: None)
    downloader.download_asset_prices(1700000000, 1700100000, [location])
    assert [x in caplog.text for x in ("No quotes were downloaded for AAA", "No quotes were downloaded for BBB")] == [True] * 2
