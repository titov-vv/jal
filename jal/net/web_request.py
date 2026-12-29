import json
import logging
import os
import re
import ssl
import threading
import time
from enum import auto
from http.cookiejar import DefaultCookiePolicy
from urllib.parse import parse_qsl, quote_plus, urlsplit
import requests
from requests.adapters import HTTPAdapter
from requests.exceptions import Timeout, RequestException
from PySide6.QtCore import QThread, QDeadlineTimer, QCoreApplication
from jal import __version__


# Hosts whose certificate chain ends in a root that the standard CA bundle lacks, with that root shipped in net/certs
EXTRA_ROOTS = {
    "https://iss.moex.com/": "russian_trusted_root_ca.pem"   # MOEX: Russian Trusted Root CA, valid to Feb 2032
}

# Minimum time in seconds between the starts of two requests to one source (scheme + host), for APIs that limit the rate
MIN_REQUEST_GAP = {
    "https://api.etherscan.io": 0.4,     # Etherscan free tier: 3 calls per second
    "https://mempool.space": 3.0,        # ~20 requests burst, refilled at ~1 per 3 s (measured 2026-12-21)
    "https://api.nearblocks.io": 10.5    # NearBlocks free tier: 6 calls a minute
}
# Requests a rate-limited source takes at once before its gap applies; kept below the measured burst, whose
# server-side state is unknown at start. A 429 cancels it for the session.
REQUEST_BURST = {
    "https://mempool.space": 15
}

# Names of the parameters and headers that carry a key of the user, which must not get into the log
SECRET_NAME = re.compile(r'api[-_]?key', re.IGNORECASE)

TOO_MANY_REQUESTS = 429
# Waits in seconds before each repeat of a request answered 429, used when the answer has no Retry-After header
RATE_LIMIT_WAITS = (2, 4, 8, 16, 32)
MAX_RATE_LIMIT_WAIT = 60    # cap on a server's Retry-After
# A 429 also slows the source down for the rest of the session: its gap doubles from FIRST up to MAX seconds
FIRST_LEARNED_GAP = 0.5
MAX_LEARNED_GAP = 5.0


# Verifies a host against the standard CA bundle plus one extra root, which stays trusted for the mounted prefix only
class ExtraRootAdapter(HTTPAdapter):
    _contexts = {}   # root file name -> SSLContext, built once

    def __init__(self, root_file: str):
        if root_file not in self._contexts:
            context = ssl.create_default_context(cafile=requests.certs.where())
            context.load_verify_locations(cafile=os.path.join(os.path.dirname(__file__), "certs", root_file))
            self._contexts[root_file] = context
        self._context = self._contexts[root_file]
        super().__init__()

    def init_poolmanager(self, *args, **kwargs):
        kwargs['ssl_context'] = self._context
        return super().init_poolmanager(*args, **kwargs)


# Raised by a caller that can't go on without the answer it asked for: "no answer" must not be taken for "not found"
class NoAnswerError(RuntimeError):
    pass


# Class that executes web-requests in a separate thread
# Request parameters are given in constructor and execution starts immediately after object creation
# Result of execution is available via data() method after thread completion
class WebRequest(QThread):
    GET = auto()        # Execute HTTP GET method
    POST = auto()       # Execute HTTP POST method with application/x-www-form-urlencoded
    POST_JSON = auto()  # Execute HTTP POST with JSON

    # Time limits of a single request, in seconds. Otherwise, it can hang forever is server "misbehaves".
    CONNECT_TIMEOUT = 30
    # The read limit is the gap allowed BETWEEN received chunks rather than the total duration, so a large but
    # progressing download is not cut off by it.
    READ_TIMEOUT = 60

    # How long wait() blocks by default: the length of one slice of a caller's waiting loop, not of a whole request.
    # A request has no completion callback, so every caller polls for it while keeping the GUI alive; polling without
    # blocking at all spins the CPU, while blocking for the whole request freezes the window.
    # One slice costs nothing and still lets the window repaint 20 times a second.
    POLL_INTERVAL_MS = 50
    # Deadline for a caller that wants the actual end of the request and has nothing to do meanwhile - see wait()
    FOREVER = QDeadlineTimer.Forever

    # Every request that has been started and hasn't been seen to finish yet.
    # A request that its caller gave up on - a cancelled download, an import that failed, a wallet fetch the user
    # stopped - can neither be stopped nor dropped: run() blocks inside 'requests' and has no event loop for quit()
    # to end, and destroying a running QThread aborts the whole application. The only safe end for such a request is
    # to let it finish by itself, which is what this list is for. It keeps the object alive meanwhile, and
    # wait_for_all() lets the application wait for the last of them instead of aborting on the way out.
    # Requests are created from the GUI thread only, so a plain list needs no protection of its own.
    _running_requests = []
    # One session per source (scheme + host), so its requests reuse an open connection; the lock lets one of them
    # run at a time. Both are created from the GUI thread only, like the list above.
    _sessions = {}
    _source_locks = {}
    _due = {}            # source -> time.monotonic() its pace allows the next request at, burst aside; under its lock
    _learned_gaps = {}   # source -> request gap learned from its 429 answers, written under the source's lock

    # 'expected_errors' lists the HTTP status codes that are an ANSWER rather than a failure for this request, and are
    # therefore logged as debug instead of as an error. An API asked "do you know this transaction?" replies 404 for
    # every transaction it does not, and a caller that asks about many of them would otherwise fill the log the user
    # reads with red lines that say nothing went wrong. The result is '' either way - an expected error is still no data.
    # A 429 not listed there is waited out and repeated, see _request().
    def __init__(self, operation, url, params=None, headers=None, binary=False, expected_errors=()):
        super().__init__()
        self._data = ''
        self._status = 0
        self._operation = operation
        self._url = url
        self._params = params
        self._headers = headers
        self._binary = binary
        self._expected_errors = expected_errors
        self._secrets = self._secrets_of(url, params, headers)
        # Translated here because tr() is not safe on the worker thread
        self._texts = {'failed': self.tr("Request failed"), 'timeout': self.tr("Timeout"), 'error': self.tr("Error"),
                       'status': self.tr("Failed"), 'rate': self.tr("Rate limit reached, retrying in")}
        self._abandoned = threading.Event()   # cuts short the wait before a repeat of a rate-limited request
        self._source = self._source_of(url)
        self._session, self._source_lock = self._session_for(url)
        # Requests that have ended are forgotten here rather than by the thread that ends them: run() executes in the
        # request's own thread and must not touch a list the GUI thread reads. Nothing is lost by the delay - whoever
        # asked for a request holds it by itself for as long as it needs the answer.
        WebRequest._running_requests = [x for x in WebRequest._running_requests if x.isRunning()]
        WebRequest._running_requests.append(self)
        self.start()

    # Waits for every request that is still running, and must be called before the application quits - a QThread
    # destroyed while running aborts the process. It is idempotent and cheap when there is nothing to wait for,
    # so it is called both on the way out of the main window and from QApplication.aboutToQuit, which also covers
    # the ways out that never close a window.
    @classmethod
    def wait_for_all(cls) -> None:
        for request in cls._running_requests:
            request._abandoned.set()
        for request in cls._running_requests:
            request.wait(cls.FOREVER)
        cls._running_requests = []

    # The request's fields are written before start() and its results read after wait() returned True, both points
    # where Qt orders memory between the threads, so no lock is needed around them
    def run(self):
        # Nothing may leave run(): an exception thrown out of a Python override of QThread::run() is reported by
        # PySide to stderr and nowhere else - it never reaches the log window the user actually reads - and it
        # leaves the result at its initial value, which the caller can't tell from a request that returned nothing.
        # _request() already answers every failure it expects with (0, ''); this covers the ones it doesn't.
        try:
            status, result = self._request(self._operation, self._url, params=self._params, headers=self._headers,
                                           binary=self._binary, expected_errors=self._expected_errors)
        except Exception as e:
            logging.error(self._masked(self._texts['failed'] + f", URL {self._url}\n{e}"))
            status, result = 0, ''
        self._data = result
        self._status = status

    # Waits for the request to finish, returning True if it did and False if the deadline ran out first.
    # QThread.wait() waits forever unless told otherwise; here the default is one POLL_INTERVAL_MS slice instead,
    # the one wait_for() processes GUI events between. Pass WebRequest.FOREVER to wait for the real end of the request.
    def wait(self, deadline=POLL_INTERVAL_MS) -> bool:
        return super().wait(deadline)

    # Waits for 'request' to finish while keeping the GUI alive, see wait(). Raises KeyboardInterrupt as soon as
    # 'cancelled()' turns true; the request is then let go of, as it can't be stopped - see abandon().
    @staticmethod
    def wait_for(request, cancelled=None) -> None:
        while not request.wait():
            QCoreApplication.processEvents()
            if cancelled is not None and cancelled():
                if isinstance(request, WebRequest):   # tests pass stand-ins
                    request.abandon()
                raise KeyboardInterrupt

    def data(self):
        return self._data

    # The answer parsed as JSON, None if there is no answer or it can't be parsed.
    # Prices and amounts are read exactly with parse_float=Decimal
    def json(self, parse_float=None):
        try:
            return json.loads(self.data(), parse_float=parse_float)
        except (ValueError, TypeError):
            return None

    # HTTP status code the server answered with. It is 0 if no answer was received at all (timeout, no connection),
    # which lets a caller tell "the server says there is no such thing" from "nobody was asked" - the result is ''
    # in both cases, but only the first one is an answer worth remembering.
    def status(self) -> int:
        return self._status

    # Lets go of a request its caller gave up on while it may still run. It keeps its session and lock to the end,
    # and its source gets fresh ones, so the next request there doesn't wait behind it.
    def abandon(self) -> None:
        self._abandoned.set()
        if self.isRunning() and WebRequest._sessions.get(self._source) is self._session:
            del WebRequest._sessions[self._source]
            del WebRequest._source_locks[self._source]

    # The keys that the request carries, each as it is and as an address spells it
    @staticmethod
    def _secrets_of(url: str, params, headers) -> set:
        fields = parse_qsl(urlsplit(url).query)
        for source in (params, headers):
            if isinstance(source, dict):
                fields += source.items()
        keys = {str(value) for name, value in fields if value and SECRET_NAME.search(str(name))}
        return keys | {quote_plus(x) for x in keys}

    # Hides the keys of the request in a text for the log: users publish it when they report a problem
    def _masked(self, text: str) -> str:
        for secret in sorted(self._secrets, key=len, reverse=True):
            text = text.replace(secret, '***')
        return text

    # The source (scheme + host) 'url' belongs to
    @staticmethod
    def _source_of(url: str) -> str:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}".lower()

    # The session and the lock of the source 'url' belongs to, created on its first request. Cookies are never kept,
    # as with a fresh session per request.
    @classmethod
    def _session_for(cls, url: str) -> tuple:
        source = cls._source_of(url)
        if source not in cls._sessions:
            session = requests.Session()
            session.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
            for prefix, root_file in EXTRA_ROOTS.items():
                session.mount(prefix, ExtraRootAdapter(root_file))
            session.headers['User-Agent'] = f"JAL/{__version__}"   # no system details, they help to recognize the user
            cls._sessions[source] = session
            cls._source_locks[source] = threading.Lock()
        return cls._sessions[source], cls._source_locks[source]

    # Waits until the source's pace allows the next request; runs in the worker thread.
    # Returns False if the request was abandoned meanwhile and must not be sent.
    def _keep_gap(self) -> bool:
        gap = max(MIN_REQUEST_GAP.get(self._source, 0), WebRequest._learned_gaps.get(self._source, 0))
        if gap:
            # Each request moves the source's due time one gap ahead; a burst lets it run that many gaps ahead of now
            burst = 1 if self._source in WebRequest._learned_gaps else REQUEST_BURST.get(self._source, 1)
            due = WebRequest._due.get(self._source, 0)
            delay = due - (burst - 1) * gap - time.monotonic()
            if delay > 0 and self._abandoned.wait(delay):
                return False
            WebRequest._due[self._source] = max(due, time.monotonic()) + gap
        return True

    # Seconds to wait before repeating a request answered 429: the server's Retry-After if it gives one in seconds
    @staticmethod
    def _rate_limit_wait(response, default: float) -> float:
        try:
            return min(max(float(response.headers.get('Retry-After', '')), 0), MAX_RATE_LIMIT_WAIT)
        except ValueError:
            return default

    def _send(self, operation, url, params, headers):
        timeout = (self.CONNECT_TIMEOUT, self.READ_TIMEOUT)
        if operation == WebRequest.GET:
            return self._session.get(url, params=params, headers=headers, timeout=timeout)
        elif operation == WebRequest.POST:
            return self._session.post(url, data=params, headers=headers, timeout=timeout)
        elif operation == WebRequest.POST_JSON:
            return self._session.post(url, json=params, headers=headers, timeout=timeout)
        else:
            raise RuntimeError(f"Unknown type of web request: {operation}")

    def _request(self, operation, url, params=None, headers=None, binary=False, expected_errors=()):
        try:
            # The source's lock is held through the waits, so its other requests queue behind the rate limit too
            with self._source_lock:
                for default_wait in (*RATE_LIMIT_WAITS, None):
                    if not self._keep_gap():
                        return 0, ''
                    response = self._send(operation, url, params, headers)
                    if response.status_code != TOO_MANY_REQUESTS or TOO_MANY_REQUESTS in expected_errors \
                            or default_wait is None:
                        break
                    gap = WebRequest._learned_gaps.get(self._source, FIRST_LEARNED_GAP / 2)
                    WebRequest._learned_gaps[self._source] = min(gap * 2, MAX_LEARNED_GAP)
                    wait = self._rate_limit_wait(response, default_wait)
                    logging.info(self._masked(self._texts['rate'] + f" {wait:g} s: {url}"))
                    if self._abandoned.wait(wait):
                        break
        except Timeout:
            logging.error(self._masked(self._texts['timeout'] + f" URL {url}"))
            return 0, ''
        # Every error 'requests' raises by design derives from RequestException - a refused or dropped connection,
        # a TLS failure, too many redirects, a malformed url. They are all "no answer was received", which is what
        # a status of 0 stands for.
        except RequestException as e:
            logging.error(self._masked(self._texts['error'] + f", URL {url}\n{e}"))
            return 0, ''
        if response.status_code == 200:
            if binary:
                return response.status_code, response.content
            else:
                return response.status_code, response.text
        elif response.status_code in expected_errors:
            logging.debug(self._masked(f"Expected [{response.status_code}] URL {url}\n{response.text}"))
            return response.status_code, ''
        else:
            logging.error(self._masked(self._texts['status'] + f" [{response.status_code}] URL {url}\n{response.text}"))
            return response.status_code, ''
