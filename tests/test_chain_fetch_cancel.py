import logging
from decimal import Decimal
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMessageBox

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_assets, symbol_id_for
from jal.constants import PredefinedAccountType, PredefinedAsset, AssetLocation, AccountData
from jal.data_import.statement import SkippedRecord, Statement, JSF
from jal.data_import.token_filter import TokenCandidate
from jal.db.account import JalAccount, JalAccountCreator
from jal.net.chain_fetchers.fetcher import ChainFetcher
from jal.net.chain_fetchers.fetchers import ChainFetchers
from jal.db.display_format import ts2dt

# 'Stop' during a blockchain fetch. A fetch may only be given up on while it is READING the chain - between the two
# halves of a wallet (import_into_db() and the sync cursor that follows it) an interruption would either lose the
# operations that were fetched or move the cursor past operations that were never stored. These tests pin down where
# the interruption is taken and, just as importantly, where it isn't.

# Two published BIP84 test-vector addresses, so nothing here belongs to anybody
ADDRESS_1 = "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu"
ADDRESS_2 = "bc1qnjg0jd8228aq7egyzacy8cys3knf9xvrerkf9g"


# Stands in for a WebRequest: it reports "not finished yet" for a few slices of the waiting loop, which is where a
# fetch that is stopped notices it. 'on_slice' is the user pressing the button during one of them.
class _SlowRequest:
    def __init__(self, slices=4, on_slice=None, at=2):
        self._left = slices
        self._on_slice = on_slice
        self._at = at

    def wait(self, deadline=None) -> bool:
        self._left -= 1
        if self._on_slice is not None and self._left == self._at:
            self._on_slice()
        return self._left <= 0


# A fetcher that touches no network: it waits the way a real one does, then reports an empty history. BTC is chosen
# because that chain needs no token lists, so ChainFetchers.load() reaches the fetch without any stubbing.
class _FakeFetcher(ChainFetcher):
    name = 'Fake chain'
    location_id = AssetLocation.BTC_BLOCKCHAIN
    native_symbol = 'BTC'
    native_name = 'Bitcoin'
    fetched = []           # names of the accounts whose fetch was entered, in order
    imported = []          # ... and of those that reached import_fetched()
    interrupt = None       # callable that presses 'Stop' while the first wallet is being read
    interrupt_on_import = None    # ... or while it is being imported
    spam = []              # (address, symbol) of worthless tokens every wallet's history holds

    def _fetch(self) -> str:
        _FakeFetcher.fetched.append(self._account.name())
        for address, symbol in _FakeFetcher.spam:
            self._filter.accept(TokenCandidate(self.location_id, address, symbol=symbol, value=None))
        hook = _FakeFetcher.interrupt if len(_FakeFetcher.fetched) == 1 else None
        self._wait_for(_SlowRequest(on_slice=hook))
        return f"cursor-{self._account.name()}"

    def import_fetched(self) -> dict:
        _FakeFetcher.imported.append(self._account.name())
        if _FakeFetcher.interrupt_on_import is not None and len(_FakeFetcher.imported) == 1:
            _FakeFetcher.interrupt_on_import()
        return super().import_fetched()


@pytest.fixture
def wallets(prepare_db):
    accounts = []
    for i, address in enumerate((ADDRESS_1, ADDRESS_2), start=1):
        accounts.append(JalAccountCreator(currency_id=2, number='', name=f'BTC wallet {i}', investing=1,
                                          organization=1, account_type=PredefinedAccountType.Wallet,
                                          address=address, chain=AssetLocation.BTC_BLOCKCHAIN).commit())
    yield accounts


@pytest.fixture
def registry(wallets, monkeypatch):
    _FakeFetcher.fetched = []
    _FakeFetcher.imported = []
    _FakeFetcher.interrupt = None
    _FakeFetcher.interrupt_on_import = None
    _FakeFetcher.spam = []
    fetchers = ChainFetchers(None)
    fetchers.items = [{'name': 'Fake chain', 'module': SimpleNamespace(FakeFetcher=_FakeFetcher),
                       'loader_class': 'FakeFetcher', 'location_id': _FakeFetcher.location_id, 'icon': ''}]
    # Both wallets are fetched without asking, and the checks that follow a run are only recorded, not run
    monkeypatch.setattr(fetchers, '_select_wallets', lambda name, accounts: accounts)
    fetchers.checks = []
    for check in ('_settle_transfers', '_absorb_rebase_residue', '_audit_swaps'):
        monkeypatch.setattr(fetchers, check, lambda name=check: fetchers.checks.append(name))
    fetchers.compared = []      # names of the wallets given to the comparison with the blockchain
    monkeypatch.setattr(fetchers, '_check_balances', lambda found: fetchers.compared.extend(x.name() for x, _ in found))
    yield fetchers


def _load(fetchers):
    fetchers.load(SimpleNamespace(data=lambda: 0))


# The sync cursor as the database holds it now. It is read through a fresh account object on purpose: JalAccount
# caches its attributes per instance, so the one the test created still shows what it saw when it was made.
def _cursor(account) -> str:
    return JalAccount(account.id()).get_data(AccountData.SyncCursor) or ''


# ----------------------------------------------------------------------------------------------------------------------
def test_a_fetch_that_is_not_stopped_reads_every_wallet(registry, wallets):
    _load(registry)
    assert _FakeFetcher.fetched == ['BTC wallet 1', 'BTC wallet 2']
    assert _FakeFetcher.imported == ['BTC wallet 1', 'BTC wallet 2']
    assert _cursor(wallets[0]) == 'cursor-BTC wallet 1'
    assert _cursor(wallets[1]) == 'cursor-BTC wallet 2'
    assert registry.checks == ['_settle_transfers', '_absorb_rebase_residue', '_audit_swaps']
    assert registry.compared == ['BTC wallet 1', 'BTC wallet 2']


# A fetch that stopped halfway knows that the balance can't agree yet
def test_a_wallet_that_was_not_read_to_the_end_is_not_compared(registry, monkeypatch):
    monkeypatch.setattr(_FakeFetcher, 'complete', lambda self: self._account.name() != 'BTC wallet 1')
    _load(registry)
    assert registry.compared == ['BTC wallet 2']


# The run counts as running through its reports and checks too, and ends with nothing left running
def test_a_run_is_running_until_its_reports_and_checks_are_over(registry, monkeypatch):
    running = []
    registry.show_progress.connect(lambda visible: running.append(1 if visible else -1))
    depth_at = {}
    for step in ('_report_skipped', '_report_quarantined', '_report_failures',
                 '_settle_transfers', '_absorb_rebase_residue', '_audit_swaps', '_check_balances'):
        monkeypatch.setattr(registry, step, lambda *args, name=step: depth_at.update({name: sum(running)}))
    _load(registry)
    assert depth_at == {'_report_skipped': 1, '_report_quarantined': 1, '_report_failures': 1,
                        '_settle_transfers': 1, '_absorb_rebase_residue': 1, '_audit_swaps': 1,
                        '_check_balances': 1}
    assert sum(running) == 0


def test_a_run_that_fails_unexpectedly_is_no_longer_running(registry):
    running = []
    registry.show_progress.connect(lambda visible: running.append(1 if visible else -1))
    _FakeFetcher.interrupt_on_import = lambda: (_ for _ in ()).throw(RuntimeError("broken"))
    with pytest.raises(RuntimeError):
        _load(registry)
    assert sum(running) == 0


# Tokens hidden as spam are named once per run, in a warning, and a run that hid nothing says nothing
def test_a_run_names_the_tokens_it_has_hidden(registry, caplog):
    with caplog.at_level('WARNING'):
        _load(registry)
    assert caplog.records == []
    _FakeFetcher.spam = [('fake-token-1', 'FAKE'), ('fake-token-2', 'SCAM')]
    with caplog.at_level('WARNING'):
        _load(registry)
    assert [x.levelname for x in caplog.records] == ['WARNING']
    lines = caplog.records[0].getMessage().split("\n")
    assert lines[0].endswith(" - Fake chain:")
    assert lines[1:] == ['FAKE (fake-token-1)', 'SCAM (fake-token-2)']   # the second wallet met them blacklisted
    caplog.clear()
    with caplog.at_level('WARNING'):
        _load(registry)
    assert caplog.records == []   # nothing new was hidden by the third run


def test_stop_while_the_chain_is_being_read_abandons_that_wallet_and_the_rest_of_the_run(registry, wallets):
    _FakeFetcher.interrupt = registry.on_cancel      # pressed while the first wallet is being read
    _load(registry)
    assert _FakeFetcher.fetched == ['BTC wallet 1']  # the second wallet was never started ...
    assert _FakeFetcher.imported == []               # ... and the first one was not imported
    # Nothing was written for it, so its next fetch starts where this one did
    assert _cursor(wallets[0]) == ''
    assert _cursor(wallets[1]) == ''


def test_stop_during_an_import_lets_that_import_finish_and_stops_before_the_next_wallet(registry, wallets):
    _FakeFetcher.interrupt_on_import = registry.on_cancel
    _load(registry)
    # The wallet being imported is carried through to the end - its operations and its cursor stay in step ...
    assert _FakeFetcher.imported == ['BTC wallet 1']
    assert _cursor(wallets[0]) == 'cursor-BTC wallet 1'
    # ... and only then is the run stopped, so the second wallet is left untouched
    assert _FakeFetcher.fetched == ['BTC wallet 1']
    assert _cursor(wallets[1]) == ''


def test_a_stopped_run_does_not_go_on_to_the_checks_that_follow_it(registry):
    _FakeFetcher.interrupt_on_import = registry.on_cancel
    _load(registry)
    assert registry.checks == []


def test_the_next_run_is_not_stopped_by_the_previous_one(registry, wallets):
    _FakeFetcher.interrupt = registry.on_cancel
    _load(registry)
    assert _FakeFetcher.fetched == ['BTC wallet 1']
    _FakeFetcher.fetched = []
    _FakeFetcher.interrupt = None
    _load(registry)
    assert _FakeFetcher.fetched == ['BTC wallet 1', 'BTC wallet 2']


def test_on_cancel_reaches_the_fetcher_that_is_running_now(registry):
    fetcher = _FakeFetcher()
    registry._fetcher = fetcher
    registry.on_cancel()
    assert fetcher._cancelled
    with pytest.raises(KeyboardInterrupt):
        fetcher._wait_for(_SlowRequest())


def test_a_fetcher_nobody_stopped_waits_to_the_end(registry):
    fetcher = _FakeFetcher()
    request = _SlowRequest(slices=3)
    fetcher._wait_for(request)     # returns instead of raising
    assert request._left <= 0      # ... and only once the request was really over


# ----------------------------------------------------------------------------------------------------------------------
# The checks that follow a run make one network request per leg or per swap, so they are stoppable too - each is
# handed a predicate that reports whether 'Stop' has been pressed since the run began.
def test_the_checks_that_follow_a_run_can_notice_a_stop(prepare_db, monkeypatch):
    import jal.net.chain_fetchers.fetchers as fetchers_mod
    asked = {}

    class _Reconciler:
        def settle_pending_transfers(self, progress=None, interrupted=None):
            asked['settle'] = interrupted
            return 0, []

        def audit_swaps(self, from_oid=0, progress=None, interrupted=None):
            asked['audit'] = interrupted
            return from_oid, []

    monkeypatch.setattr(fetchers_mod, 'ArrivalReconciler', _Reconciler)
    fetchers = ChainFetchers(None)
    fetchers._settle_transfers()
    fetchers._audit_swaps()

    assert asked['settle']() is False and asked['audit']() is False   # nothing was stopped ...
    fetchers.on_cancel()
    assert asked['settle']() is True and asked['audit']() is True     # ... until the button is pressed


# Once one phase has been stopped the ones after it never start - and a phase that never started must not claim it
# was interrupted, or a single 'Stop' reads as three separate things having been cut short.
def test_the_phases_after_a_stopped_one_stay_silent(prepare_db, monkeypatch, caplog):
    import jal.net.chain_fetchers.fetchers as fetchers_mod
    monkeypatch.setattr(fetchers_mod, 'ArrivalReconciler',
                        lambda: pytest.fail("a phase that was already stopped must not be started"))
    fetchers = ChainFetchers(None)
    fetchers.on_cancel()

    with caplog.at_level('WARNING'):
        fetchers._settle_transfers()
        fetchers._absorb_rebase_residue()
        fetchers._audit_swaps()

    assert caplog.records == []


# ----------------------------------------------------------------------------------------------------------------------
# The on-chain balance reading that ends a quote download stops on 'Stop' too
def test_balance_reader_stops_while_waiting(project_root, monkeypatch):
    import jal.net.chain_balances as chain_balances

    class _SlowGet(_SlowRequest):
        GET = POST_JSON = None
        json = chain_balances.WebRequest.json
        wait_for = staticmethod(chain_balances.WebRequest.wait_for)

        def __init__(self, *args, **kwargs):
            super().__init__()

        def data(self):
            return ''
    monkeypatch.setattr(chain_balances, "WebRequest", _SlowGet)
    with pytest.raises(KeyboardInterrupt):
        chain_balances.ChainBalanceReader(cancelled=lambda: True)._get("https://example.org/", {})
    assert chain_balances.ChainBalanceReader()._get("https://example.org/", {}) is None   # nobody stopped it


# ----------------------------------------------------------------------------------------------------------------------
# The window counts the skipped transactions, the log describes each one
def test_skipped_transactions_are_listed_in_the_log(registry, monkeypatch, caplog):
    shown = []
    monkeypatch.setattr(QMessageBox, 'information', lambda self, *args: shown.append(args[2]))
    records = [('Solana', 'Wallet 2', SkippedRecord('spam', 'hash2', 1771424309, 'free\nmoney ' + 'x' * 1000)),
               ('Solana', 'Wallet 1', SkippedRecord('spam', 'hash1', 0, ''))]
    with caplog.at_level(logging.INFO):
        registry._report_skipped({'spam': 2, 'waiting': 3}, records)
    [message] = [x for x in caplog.messages if 'not imported' in x]
    lines = message.split('\n')
    assert lines[1:3] == ['2 x spam', '    time unknown | Solana | Wallet 1 | hash1']
    assert lines[3].startswith(f'    {ts2dt(1771424309)} | Solana | Wallet 2 | free money xxx')
    assert lines[3].endswith('x... | hash2') and len(lines[3]) < 400
    assert lines[4:] == ['3 x waiting']
    assert '2 x spam' in shown[0] and 'hash1' not in shown[0] and 'log' in shown[0]


def test_a_long_list_of_skipped_transactions_is_cut_in_the_log(registry, monkeypatch, caplog):
    monkeypatch.setattr(QMessageBox, 'information', lambda self, *args: None)
    records = [('Solana', 'Wallet', SkippedRecord('spam', f'hash{i}', i + 1, '')) for i in range(60)]
    with caplog.at_level(logging.INFO):
        registry._report_skipped({'spam': 60}, records)
    [message] = [x for x in caplog.messages if 'not imported' in x]
    assert message.count('| hash') == 50 and message.endswith('... and more: 10')


# The sends awaiting their arrival belong to the whole database, so fetching two wallets must not count them twice
def test_a_pending_bridge_is_counted_once_per_run(registry, wallets, monkeypatch, caplog):
    create_assets([('ETH', 'Ethereum', '', 2, PredefinedAsset.Crypto, 0)])   # ID = 4
    statement = Statement()
    statement.set_mapped_id(JSF.ACCOUNTS, 1, wallets[0].id())
    statement.set_mapped_id(JSF.SYMBOLS, 100, symbol_id_for(4, 2))
    statement._import_bridges([{"id": 1, "account": 1, "symbol": 100, "qty": Decimal('2'),
                                "timestamp": d2t(210103), "tx_hash": "0xsend", "description": ""}])
    shown = []
    monkeypatch.setattr(QMessageBox, 'information', lambda self, *args: shown.append(args[2]))
    with caplog.at_level(logging.INFO):
        _load(registry)
    assert len(_FakeFetcher.imported) == 2
    assert '1 x cross-chain transactions awaiting matching' in shown[0]
    [message] = [x for x in caplog.messages if 'not imported' in x]
    line = message.split('\n')[2]
    assert line.startswith(f"    {ts2dt(d2t(210103))} | ") and line.endswith(" | BTC wallet 1 | sent: 2 ETH | 0xsend")
