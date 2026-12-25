import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from tests.fixtures import project_root
from jal import __version__
import jal.net.web_request as web_request
from jal.net.web_request import EXTRA_ROOTS, MIN_REQUEST_GAP, REQUEST_BURST, ExtraRootAdapter, WebRequest

ROOT_CN = 'Russian Trusted Root CA'


def _roots(adapter) -> list:
    return [dict(x[0] for x in cert['subject']).get('commonName') for cert in adapter._context.get_ca_certs()]


# The shipped root is trusted for MOEX only; every other host keeps the standard bundle
def test_extra_root_is_scoped_to_its_host():
    session = requests.Session()
    for prefix, root_file in EXTRA_ROOTS.items():
        session.mount(prefix, ExtraRootAdapter(root_file))
    moex = session.get_adapter("https://iss.moex.com/iss/securities.json")
    assert isinstance(moex, ExtraRootAdapter)
    assert ROOT_CN in _roots(moex)
    assert len(_roots(moex)) > 1                         # the standard bundle is kept alongside it
    assert not isinstance(session.get_adapter("https://www.cbr.ru/scripts/XML_daily.asp"), ExtraRootAdapter)
    assert not isinstance(session.get_adapter("https://iss.moex.com.example.org/"), ExtraRootAdapter)


# One session per source: the same scheme and host share it, another host or port gets its own
def test_one_session_per_source():
    moex, moex_lock = WebRequest._session_for("https://iss.moex.com/iss/securities.json")
    assert WebRequest._session_for("https://ISS.moex.com/iss/history/x.json") == (moex, moex_lock)
    assert WebRequest._session_for("https://www.cbr.ru/scripts/XML_daily.asp")[0] is not moex
    assert WebRequest._session_for("http://iss.moex.com/")[0] is not moex
    assert isinstance(moex.get_adapter("https://iss.moex.com/iss/securities.json"), ExtraRootAdapter)


# ----------------------------------------------------------------------------------------------------------------------
# A local server: /cookie sets a cookie, /echo returns the Cookie header it got, /slow holds the answer for a moment
# and counts how many requests it serves at once, /hang holds it for longer, /limited answers 429 'server.refusals'
# times (with 'server.retry_after' as Retry-After, if set) before it answers
class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        server = self.server
        headers = {}
        if self.path.startswith('/limited') and server.refusals > 0:
            server.refusals -= 1
            headers = {'Retry-After': server.retry_after} if server.retry_after else {}
            self.send_response(429)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        if self.path.startswith('/limited'):
            body = 'served'
        elif self.path == '/cookie':
            headers['Set-Cookie'] = 'visit=1; Path=/'
            body = 'set'
        elif self.path.startswith('/refused'):    # repeats the address, as some services do
            body = f'no such key: {self.path}'
        elif self.path == '/echo':
            body = self.headers.get('Cookie', '') + '|' + self.headers.get('X-Test', '')
        elif self.path == '/hang':
            time.sleep(2.0)
            body = 'late'
        else:
            with server.guard:
                server.active += 1
                server.peak = max(server.peak, server.active)
            time.sleep(0.3)
            with server.guard:
                server.active -= 1
            body = 'slow'
        self.send_response(403 if self.path.startswith('/refused') else 200)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def local_server():
    servers = []

    def start():
        server = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
        server.guard, server.active, server.peak = threading.Lock(), 0, 0
        server.refusals, server.retry_after = 0, ''
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server, f"http://127.0.0.1:{server.server_address[1]}"
    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def _get(url, headers=None) -> WebRequest:
    request = WebRequest(WebRequest.GET, url, headers=headers)
    request.wait(WebRequest.FOREVER)
    return request


# A service is told the name and the version of the program, and nothing about the computer
def test_user_agent_has_no_system_details():
    session, _lock = WebRequest._session_for("https://www.cbr.ru/scripts/XML_daily.asp")
    assert session.headers['User-Agent'] == f"JAL/{__version__}"


# A shared session keeps no cookie a server sets, and a request's own headers stay with that request
def test_shared_session_keeps_no_cookies(project_root, local_server):
    _server, base = local_server()
    assert _get(base + '/cookie').data() == 'set'
    assert _get(base + '/echo', headers={'X-Test': 'a'}).data() == '|a'
    assert _get(base + '/echo').data() == '|'


# Requests to one source run one at a time; requests to different sources don't wait for each other
def test_one_request_at_a_time_per_source(project_root, local_server):
    first, first_url = local_server()
    second, second_url = local_server()
    started = time.monotonic()
    requests_ = [WebRequest(WebRequest.GET, url + '/slow') for url in (first_url, first_url, second_url, second_url)]
    for request in requests_:
        request.wait(WebRequest.FOREVER)
    assert [x.data() for x in requests_] == ['slow'] * 4
    assert first.peak == 1 and second.peak == 1
    assert time.monotonic() - started < 1.0       # two sources side by side: ~0.6 s, not ~1.2 s


# Requests to a rate-limited source start at least MIN_REQUEST_GAP apart; other sources aren't slowed
def test_min_gap_between_requests(project_root, local_server, monkeypatch):
    _limited, limited_url = local_server()
    _free, free_url = local_server()
    monkeypatch.setitem(MIN_REQUEST_GAP, limited_url, 0.3)
    started = time.monotonic()
    for _ in range(4):
        assert _get(limited_url + '/echo').data() == '|'
    assert time.monotonic() - started >= 0.9      # three gaps after the first request
    started = time.monotonic()
    for _ in range(4):
        assert _get(free_url + '/echo').data() == '|'
    assert time.monotonic() - started < 0.5


# A source with a burst takes that many requests at once and keeps its gap after them; a 429 cancels the burst
def test_burst_before_gap(project_root, local_server, monkeypatch, fast_retries):
    _server, base = local_server()
    monkeypatch.setitem(MIN_REQUEST_GAP, base, 0.3)
    monkeypatch.setitem(REQUEST_BURST, base, 3)
    started = time.monotonic()
    for _ in range(3):
        assert _get(base + '/echo').data() == '|'
    assert time.monotonic() - started < 0.25
    for _ in range(2):
        assert _get(base + '/echo').data() == '|'
    assert time.monotonic() - started >= 0.6      # the 4th one gap after the burst, the 5th two

    server, base = local_server()
    monkeypatch.setitem(MIN_REQUEST_GAP, base, 0.3)
    monkeypatch.setitem(REQUEST_BURST, base, 3)
    server.refusals = 1
    assert _get(base + '/limited').data() == 'served'
    started = time.monotonic()
    for _ in range(3):
        assert _get(base + '/echo').data() == '|'
    assert time.monotonic() - started >= 0.9      # paced from the first one, at the learned gap


# wait_for() returns once the request has ended
def test_wait_for_returns_the_answer(project_root, local_server):
    _server, base = local_server()
    request = WebRequest(WebRequest.GET, base + '/echo')
    WebRequest.wait_for(request, lambda: False)
    assert request.data() == '|'


# A stopped wait raises, and the next request to the same source doesn't queue behind the one given up on
def test_stop_frees_the_source(project_root, local_server):
    _server, base = local_server()
    hanging = WebRequest(WebRequest.GET, base + '/hang')
    with pytest.raises(KeyboardInterrupt):
        WebRequest.wait_for(hanging, lambda: True)
    started = time.monotonic()
    assert _get(base + '/echo').data() == '|'
    assert time.monotonic() - started < 1.0       # not the ~2 s the abandoned request still holds its lock for
    assert hanging.isRunning()
    WebRequest.wait_for_all()
    assert hanging.data() == 'late'               # the abandoned request still ends by itself


@pytest.fixture
def fast_retries(monkeypatch):
    monkeypatch.setattr(web_request, 'RATE_LIMIT_WAITS', (0.1, 0.1, 0.1))
    monkeypatch.setattr(WebRequest, '_learned_gaps', {})


# A 429 is waited out and repeated, and the source is paced from then on
def test_rate_limit_is_retried(project_root, local_server, fast_retries):
    server, base = local_server()
    server.refusals = 2
    request = _get(base + '/limited')
    assert (request.status(), request.data()) == (200, 'served')
    assert WebRequest._learned_gaps[base] == 2 * web_request.FIRST_LEARNED_GAP


# A server's Retry-After takes the place of the default wait
def test_rate_limit_honours_retry_after(project_root, local_server, fast_retries):
    server, base = local_server()
    server.refusals, server.retry_after = 1, '1'
    started = time.monotonic()
    assert _get(base + '/limited').data() == 'served'
    assert time.monotonic() - started >= 1.0


# Retries are limited, and the last 429 is the request's result
def test_rate_limit_gives_up(project_root, local_server, fast_retries):
    server, base = local_server()
    server.refusals = 10
    request = _get(base + '/limited')
    assert (request.status(), request.data()) == (429, '')
    assert server.refusals == 10 - 4                       # the first try and 3 repeats


# A caller that handles 429 itself gets it at once
def test_expected_rate_limit_is_not_retried(project_root, local_server, fast_retries):
    server, base = local_server()
    server.refusals = 1
    request = WebRequest(WebRequest.GET, base + '/limited', expected_errors=(429,))
    request.wait(WebRequest.FOREVER)
    assert request.status() == 429 and server.refusals == 0
    assert base not in WebRequest._learned_gaps


# Abandoning a request ends its wait for a repeat
def test_abandon_ends_rate_limit_wait(project_root, local_server, fast_retries):
    server, base = local_server()
    server.refusals, server.retry_after = 1, '30'
    request = WebRequest(WebRequest.GET, base + '/limited')
    with pytest.raises(KeyboardInterrupt):
        WebRequest.wait_for(request, lambda: time.sleep(0.2) is None)
    started = time.monotonic()
    request.wait(WebRequest.FOREVER)
    assert time.monotonic() - started < 1.0
    assert request.status() == 429


# Abandoning a request that waits for its source's gap ends the wait, and the request is never sent
def test_abandon_ends_gap_wait(project_root, local_server, monkeypatch):
    server, base = local_server()
    monkeypatch.setitem(MIN_REQUEST_GAP, base, 30)
    assert _get(base + '/limited').data() == 'served'
    server.refusals = 1                                    # a request that reached the server would take it
    request = WebRequest(WebRequest.GET, base + '/limited')
    request.abandon()
    started = time.monotonic()
    request.wait(WebRequest.FOREVER)
    assert time.monotonic() - started < 1.0
    assert request.status() == 0 and server.refusals == 1


# The log is published with problem reports: no key in it, wherever the request carries it and whatever goes wrong
@pytest.mark.parametrize("in_url, params, headers", [
    ('?api-key=S3cret%2Bkey', None, None), ('', {'apikey': 'S3cret+key', 'page': 7}, None),
    ('?page=7', None, {'TRON-PRO-API-KEY': 'S3cret+key'})])
def test_log_has_no_keys(project_root, local_server, fast_retries, monkeypatch, caplog, in_url, params, headers):
    caplog.set_level(logging.DEBUG)
    logging.getLogger('urllib3').setLevel(logging.INFO)      # as setup_root_logging() does
    server, base = local_server()

    def ask(url, **kwargs):
        caplog.clear()
        request = WebRequest(WebRequest.GET, url + in_url, params=params, headers=headers, **kwargs)
        request.wait(WebRequest.FOREVER)
        assert caplog.records and 'S3cret' not in caplog.text and base[:16] in caplog.text
        return caplog.text
    ask(base + '/refused')
    ask(base + '/refused', expected_errors=(403,))
    if params:
        assert '***' in ask(base + '/refused') and 'page=7' in caplog.text       # the rest stays readable
    ask('http://127.0.0.1:1/closed')                         # its error text holds the whole address
    monkeypatch.setattr(WebRequest, 'READ_TIMEOUT', 0.2)
    ask(base + '/hang')

    def fail(*args):
        raise ValueError(f"unexpected {in_url} {params} {headers}")
    monkeypatch.setattr(WebRequest, '_send', fail)
    ask(base + '/echo')


def test_log_of_a_rate_limit_has_no_keys(project_root, local_server, fast_retries, caplog):
    caplog.set_level(logging.INFO)
    server, base = local_server()
    server.refusals = 1
    _get(base + '/limited?api-key=S3cret')
    assert '/limited?api-key=***' in caplog.text and 'S3cret' not in caplog.text


def test_only_keys_are_masked():
    assert WebRequest._secrets_of('https://a.b/c?apikey=&token=0xabc', {'API_KEY': 'k', 'keyword': 'x'}, None) == {'k'}
    assert WebRequest._secrets_of('https://a.b/c', '["raw"]', {'Accept': 'text/csv'}) == set()
