import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from tests.fixtures import project_root
from jal.net.web_request import EXTRA_ROOTS, MIN_REQUEST_GAP, ExtraRootAdapter, WebRequest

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
# and counts how many requests it serves at once, /hang holds it for longer
class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        server = self.server
        headers = {}
        if self.path == '/cookie':
            headers['Set-Cookie'] = 'visit=1; Path=/'
            body = 'set'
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
        self.send_response(200)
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
