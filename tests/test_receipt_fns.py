import json
import logging
from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import pinned_tz
from jal.db.settings import JalSettings
from jal.data_import.receipt_api import ru_fns
from jal.data_import.receipt_api.ru_fns import LoginFNS, ReceiptRuFNS

FNS_URL = "https://irkkt-mobile.nalog.ru:8888/v2/"


class _Answer:
    def __init__(self, data, status_code=200):
        self.status_code = status_code
        self.text = json.dumps(data, ensure_ascii=False) if status_code == 200 else ''


# Answers of FNS recorded on 2026-10-13 for a real receipt (100.00 RUB paid to a mobile operator), with the buyer's
# contacts and the numbers that identify the receipt replaced
class _RecordedFNS:
    def __init__(self, recorded: dict):
        self.headers = {}
        self.posted = []
        self.refused = ()       # what is answered with HTTP 408, as FNS does to an address outside Russia
        self._recorded = recorded

    def get(self, url):
        if url == FNS_URL + "tickets":      # the authorization check
            return _Answer([], 408 if "check" in self.refused else 200)
        assert url == FNS_URL + "tickets/" + self._recorded['found']['id']
        return _Answer(self._recorded['loaded'])

    def post(self, url, data=None):
        assert url == FNS_URL + "ticket"
        self.posted.append(data)
        return _Answer(self._recorded['found'], 408 if "lookup" in self.refused else 200)


@pytest.fixture
def fns_receipt(prepare_db, data_path):
    with open(data_path + "fns_receipt.json", 'r', encoding='utf-8') as f:
        recorded = json.load(f)
    JalSettings().setValue('RuTaxSessionId', "session")      # a stored session: no login dialog
    receipt = ReceiptRuFNS(qr_text=recorded['qr'])
    receipt.web_session = _RecordedFNS(recorded)
    return receipt


def test_fns_receipt_is_read_as_the_paper_states_it(fns_receipt):
    loaded = []
    fns_receipt.slip_load_ok.connect(lambda: loaded.append(True))
    assert fns_receipt.activate_session()
    fns_receipt.query_slip()
    assert loaded == [True]
    assert fns_receipt.web_session.posted == \
           ['{"qr": "t=20260824T123300&s=100.00&fn=7380440900000000&i=100001&fp=1234567890&n=1"}']
    assert fns_receipt.shop_name() == 'ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ "Т2 МОБАЙЛ"'
    assert fns_receipt.number() == "7380440900000000:100001:1234567890"
    with pinned_tz("Europe/Moscow"):      # the till's clock, which the QR code states as 12:33
        assert fns_receipt.datetime().toString("yyyy-MM-dd HH:mm") == "2026-08-24 12:33"
    lines = fns_receipt.slip_lines()
    assert [(x['name'], x['quantity'], x['unit_price'], x['amount']) for x in lines] == \
           [("Аванс за услуги связи 70000000000", Decimal('1'), Decimal('100'), Decimal('-100'))]
    assert all(type(x[key]) is Decimal for x in lines for key in ('quantity', 'unit_price', 'amount'))
    assert -sum(x['amount'] for x in lines) == fns_receipt.amount == Decimal('100.00')
    assert fns_receipt.slip_lines() == lines      # asking again changes nothing


def test_refused_fns_request_says_why(fns_receipt):
    reasons = []
    fns_receipt.slip_load_failed.connect(reasons.append)
    fns_receipt.web_session.refused = ("check",)
    assert not fns_receipt.activate_session()
    fns_receipt.web_session.refused = ("lookup",)
    assert fns_receipt.activate_session()
    fns_receipt.query_slip()
    assert len(reasons) == 2
    assert reasons[0] == "FNS API failed with: 408/ (FNS may accept requests from Russian IP addresses only)"
    assert reasons[1].startswith("Get ticket id failed: 408/ (FNS may accept requests from Russian IP addresses only)")


def test_inn_padded_with_spaces_is_trimmed(fns_receipt):
    fns_receipt.slip_json = {'userInn': "123  "}     # too short to be looked up, so no request is made
    assert fns_receipt.shop_name() == "123"


# The answers to a login and to a refresh hold the keys of the session, which are stored but never logged
def test_session_keys_are_not_logged(fns_receipt, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    keys = {'sessionId': "new-session-key", 'refresh_token': "new-refresh-key"}
    monkeypatch.setattr(fns_receipt.web_session, 'get', lambda url: _Answer({}, 401))
    monkeypatch.setattr(fns_receipt.web_session, 'post', lambda url, data=None: _Answer(keys))
    assert fns_receipt.activate_session()

    class Login:     # what the login methods of the dialog use of it
        phone_number = "70000000000"
        web_session = fns_receipt.web_session
        tr = staticmethod(lambda text: text)
        accept = staticmethod(lambda: None)

        class ui:
            class CodeEdit:
                text = staticmethod(lambda: "1234")
            InnEdit = PasswordEdit = CodeEdit
    for login in (lambda: LoginFNS.login_sms(Login), lambda: LoginFNS.login_fns(Login),
                  lambda: LoginFNS.response_esia(Login, "code", "state")):
        JalSettings().setValue('RuTaxSessionId', '')
        login()
        assert JalSettings().getStr('RuTaxSessionId') == "new-session-key"
    assert JalSettings().getStr('RuTaxRefreshToken') == "new-refresh-key"
    assert "FNS session refreshed" in caplog.text and caplog.text.count("login successful") == 3
    assert "new-session-key" not in caplog.text and "new-refresh-key" not in caplog.text


def test_loaded_receipt_is_not_logged(fns_receipt, caplog):
    caplog.set_level(logging.INFO)
    assert fns_receipt.activate_session()
    fns_receipt.query_slip()
    assert "Receipt was loaded" in caplog.text and "Аванс" not in caplog.text


# The company is asked for by its INN; an answer that names none leaves the INN itself
@pytest.mark.parametrize("answer, name", [
    ({'rows': [{'c': "SHORT", 'n': "LONG"}]}, "SHORT"),
    ({'rows': [{'n': "LONG"}]}, "LONG"),
    ({'rows': []}, "7740000076"),
    ({'status': "wait"}, "7740000076"),
    (None, "7740000076")
])
def test_company_name_by_inn(fns_receipt, monkeypatch, answer, name):
    class _Request:
        GET = POST = 0
        json = ru_fns.WebRequest.json
        wait_for = staticmethod(lambda request: None)

        def __init__(self, _operation, url, params=None):
            self._answer = {'t': "token"} if params else answer

        def data(self):
            return json.dumps(self._answer)

    monkeypatch.setattr(ru_fns, "WebRequest", _Request)
    fns_receipt.slip_json = {'userInn': "7740000076  "}
    assert fns_receipt.shop_name() == name


def test_company_name_without_an_answer(fns_receipt, monkeypatch):
    class _Request:
        GET = POST = 0
        json = ru_fns.WebRequest.json
        wait_for = staticmethod(lambda request: None)
        data = staticmethod(lambda: '')

        def __init__(self, *_args, **_kwargs):
            pass

    monkeypatch.setattr(ru_fns, "WebRequest", _Request)
    fns_receipt.slip_json = {'userInn': "7740000076"}
    assert fns_receipt.shop_name() == "7740000076"
