import json
from decimal import Decimal
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_trades
from jal.constants import AccountData, AssetLocation, PredefinedAccountType, PredefinedAsset, SymbolId
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.asset import JalAsset, JalAssetCreator
from jal.models.balances_model import BalancesModel
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.db.settings import JalSettings
from jal.db.staking import JalStakingBox
from jal.net import wallet_balances
from jal.net.chain_balances import ChainBalanceReader
from jal.net.chain_readers.reader import ChainReader
from jal.net.chain_fetchers.fetchers import ChainFetchers
from jal.net.wallet_balances import NATIVE, BalanceMismatch, WalletBalanceCheck, WalletBalanceReader, \
    encode_multicall, decode_multicall
from jal.widgets.custom.treeview_with_footer import TreeViewWithFooter

USD = 2
OWNER = '0x' + '1' * 40
TOKEN = '0x' + 'a' * 40
SOL_ADDRESS = '7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU'
MINT = 'EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v'
BTC_1, BTC_2 = 'bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu', 'bc1qnjg0jd8228aq7egyzacy8cys3knf9xvrerkf9g'
DOT_ADDRESS = '15oF4uVJwmo4TdGW7VfQxNLavjCXviqxT9S1MgbjMNHr6Sp5'
STAKE_ADDRESS = 'stake1uyehkck0lajq8gr28t9uxnuvgcqrc6070x3k9r8048z8y5gh6ffgw'


def _wallet(chain, address, name='Wallet') -> JalAccount:
    return JalAccountCreator(currency_id=USD, number='', name=name, investing=1, organization=1, precision=18,
                             account_type=PredefinedAccountType.Wallet, address=address, chain=chain).commit()


def _coin(ticker, location, id_type=None, address='') -> int:
    creator = JalAssetCreator(PredefinedAsset.Crypto, f"{ticker} coin")
    symbol_id = creator.add_symbol(ticker, USD, location)
    if address:
        creator.add_identifier(symbol_id, id_type, address)
    return creator.commit().id()


def _hold(account, asset_id, qty, timestamp=d2t(260101)):
    create_trades(account.id(), [(timestamp, timestamp, asset_id, Decimal(qty), Decimal('1'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)


@pytest.fixture
def eth_wallet(prepare_db):
    JalSettings().setValue("ApiKey_Etherscan", "test-key")
    wallet = _wallet(AssetLocation.ETH_BLOCKCHAIN, OWNER)
    eth = _coin('ETH', AssetLocation.ETH_BLOCKCHAIN)
    token = _coin('USDC', AssetLocation.ETH_BLOCKCHAIN, SymbolId.ETH_ADDRESS, TOKEN)
    _hold(wallet, eth, '1.5')
    _hold(wallet, token, '100')
    yield SimpleNamespace(wallet=wallet, eth=eth, token=token)


# Answers of the blockchain are given as {address: amount}; an address that is absent couldn't be read
def _fake_chain(monkeypatch, balances):
    monkeypatch.setattr(WalletBalanceReader, 'read',
                        lambda self, account, assets: {x: Decimal(balances[x]) for x in assets if x in balances})


def _run(wallet, dust='0') -> list:
    return WalletBalanceCheck().run([(wallet, Decimal(dust))])


def _stored(wallet):
    return JalAccount(wallet.id()).get_data(AccountData.BalanceCheck)


def _reconciled(wallet) -> int:
    return JalAccount(wallet.id()).reconciled_at()


# ----------------------------------------------------------------------------------------------------------------------
# The comparison
def test_a_wallet_that_agrees_is_reconciled(eth_wallet, monkeypatch):
    _fake_chain(monkeypatch, {NATIVE: '1.5', TOKEN: '100'})
    assert _run(eth_wallet.wallet) == []
    assert _reconciled(eth_wallet.wallet) > d2t(260101)
    assert _stored(eth_wallet.wallet) is None


# One asset that agrees must not reconcile the wallet while another one differs
@pytest.mark.parametrize("balances, expected", [
    ({NATIVE: '1.5', TOKEN: '90'}, [('USDC', '100', '90')]),
    ({NATIVE: '1.5', TOKEN: '110'}, [('USDC', '100', '110')]),
    ({NATIVE: '1.4', TOKEN: '100'}, [('ETH', '1.5', '1.4')]),
    ({NATIVE: '0', TOKEN: '0'}, [('ETH', '1.5', '0'), ('USDC', '100', '0')])])
def test_any_difference_leaves_the_wallet_unreconciled(eth_wallet, monkeypatch, balances, expected):
    _fake_chain(monkeypatch, balances)
    found = _run(eth_wallet.wallet)
    assert [(x.symbol, x.booked, x.chain) for x in found] == [(s, Decimal(b), Decimal(c)) for s, b, c in expected]
    assert _reconciled(eth_wallet.wallet) == 0
    assert [x[0] for x in json.loads(_stored(eth_wallet.wallet))['assets']] == [x[0] for x in expected]


# A balance that couldn't be read is neither a zero nor an agreement
def test_an_unread_balance_is_unknown(eth_wallet, monkeypatch, caplog):
    _fake_chain(monkeypatch, {NATIVE: '1.5'})
    assert _run(eth_wallet.wallet) == []
    assert _reconciled(eth_wallet.wallet) == 0
    assert _stored(eth_wallet.wallet) is None
    assert 'USDC' in caplog.text


def test_a_difference_is_reported_even_if_another_balance_is_unread(eth_wallet, monkeypatch):
    _fake_chain(monkeypatch, {TOKEN: '90'})
    assert [x.symbol for x in _run(eth_wallet.wallet)] == ['USDC']
    assert _reconciled(eth_wallet.wallet) == 0


# The import drops the native coin received as dust, so that much more on the chain is expected - but never less
@pytest.mark.parametrize("native, agrees", [('1.51', True), ('1.52', False), ('1.49', False)])
def test_native_dust_may_be_missing_from_the_books(eth_wallet, monkeypatch, native, agrees):
    _fake_chain(monkeypatch, {NATIVE: native, TOKEN: '100'})
    assert (_run(eth_wallet.wallet, dust='0.01') == []) is agrees


@pytest.mark.parametrize("amount, agrees", [('100', True), ('130', True), ('99.99999999', True), ('99.9', False)])
def test_a_growing_token_may_exceed_the_books(eth_wallet, monkeypatch, amount, agrees):
    JalDB()._exec("INSERT INTO asset_data(asset_id, datatype, value) VALUES(:a, 5, '1')", [(":a", eth_wallet.token)],
                  commit=True)
    JalAsset(eth_wallet.token).invalidate_cache()
    _fake_chain(monkeypatch, {NATIVE: '1.5', TOKEN: amount})
    assert (_run(eth_wallet.wallet) == []) is agrees


# Coins that arrived in a wallet JAL believes to be empty are seen too
def test_a_native_coin_that_jal_does_not_hold_is_checked(prepare_db, monkeypatch):
    wallet = _wallet(AssetLocation.ETH_BLOCKCHAIN, OWNER)
    _fake_chain(monkeypatch, {NATIVE: '2'})
    assert _run(wallet) == [BalanceMismatch('Wallet', 'ETH', Decimal('0'), Decimal('2'))]


# A ledger that stopped before the wallet's last operations can't be compared with anything
def test_an_incomplete_ledger_is_not_compared(eth_wallet, monkeypatch):
    JalDB()._exec("DELETE FROM ledger", commit=True)
    _fake_chain(monkeypatch, {NATIVE: '0', TOKEN: '0'})
    assert _run(eth_wallet.wallet) == []
    assert _reconciled(eth_wallet.wallet) == 0


@pytest.mark.parametrize("amount, agrees", [('40', True), ('41', True), ('39', False)])
def test_a_staking_box_may_hold_more_than_the_books_but_not_less(eth_wallet, monkeypatch, amount, agrees):
    from jal.db.operations import LedgerTransaction
    from tests.helpers import symbol_id_for
    box = JalStakingBox.create(eth_wallet.wallet, 'Box', chain=AssetLocation.ETH_BLOCKCHAIN, address='0x' + 'b' * 40)
    moved = d2t(260201)
    LedgerTransaction.create_new(LedgerTransaction.Transfer, {
        'withdrawal_timestamp': moved, 'withdrawal_account': eth_wallet.wallet.id(), 'withdrawal': '40',
        'deposit_timestamp': moved, 'deposit_account': box.id(), 'deposit': '40', 'number': '', 'note': '',
        'symbol_id': symbol_id_for(eth_wallet.token)})
    Ledger().rebuild(from_timestamp=0)
    _fake_chain(monkeypatch, {NATIVE: '1.5', TOKEN: '60'})
    monkeypatch.setattr(ChainBalanceReader, 'box_balance',
                        lambda self, b, timestamp: (eth_wallet.token, Decimal(amount)))
    assert [x.account for x in _run(eth_wallet.wallet)] == ([] if agrees else ['Box'])
    assert bool(_reconciled(box)) is agrees
    assert _reconciled(eth_wallet.wallet)      # the wallet itself agrees either way


# ----------------------------------------------------------------------------------------------------------------------
# What is kept of a difference
def test_a_difference_is_shown_until_the_account_is_reconciled(eth_wallet, monkeypatch):
    _fake_chain(monkeypatch, {NATIVE: '1.5', TOKEN: '90'})
    _run(eth_wallet.wallet)
    account = JalAccount(eth_wallet.wallet.id())
    assert account.chain_differences()['assets'] == [['USDC', '100', '90']]
    account.reconcile(account.chain_differences()['timestamp'])     # by hand
    assert account.chain_differences() == {}

    _fake_chain(monkeypatch, {NATIVE: '1.5', TOKEN: '100'})
    _run(eth_wallet.wallet)
    assert _stored(eth_wallet.wallet) is None


def test_the_balances_list_names_the_difference(eth_wallet, monkeypatch):
    _fake_chain(monkeypatch, {NATIVE: '1.5', TOKEN: '90'})
    _run(eth_wallet.wallet)
    view = TreeViewWithFooter(None)
    model = BalancesModel(view)
    view.setModel(model)
    model.setCurrency(USD)
    group = model.index(0, 0)
    assert model.data(group, Qt.ToolTipRole) is None
    tooltip = model.data(model.index(0, 1, group), Qt.ToolTipRole)
    assert 'USDC' in tooltip and '100' in tooltip and '90' in tooltip


# ----------------------------------------------------------------------------------------------------------------------
# Reading of the chains
# The call and the answer below follow the ABI specification: https://docs.soliditylang.org/en/latest/abi-spec.html
def test_a_multicall_is_encoded_by_the_abi():
    data = encode_multicall([(TOKEN, '0x70a08231' + '0' * 24 + '1' * 40)])
    words = [data[10 + i:10 + i + 64] for i in range(0, len(data) - 10, 64)]
    assert data[:10] == '0x82ad56cb'
    assert [int(x, 16) for x in words[:3]] == [0x20, 1, 0x20]
    assert words[3] == '0' * 24 + 'a' * 40
    assert [int(x, 16) for x in words[4:7]] == [1, 0x60, 36]
    assert ''.join(words[7:]) == '70a08231' + '0' * 24 + '1' * 40 + '0' * 56


# aggregate3() answer with the given (success, value or None) results
def _multicall_answer(results) -> str:
    word = lambda x: f"{x:064x}"
    entries = [word(int(ok)) + word(64) + (word(32) + word(value) if value is not None else word(0))
               for ok, value in results]
    offsets, position = '', 32 * len(entries)
    for entry in entries:
        offsets += word(position)
        position += len(entry) // 2
    return '0x' + word(32) + word(len(entries)) + offsets + ''.join(entries)


def test_a_failed_call_is_not_a_zero():
    answer = _multicall_answer([(True, 5), (False, None), (True, None), (True, 0)])
    assert decode_multicall(answer) == [5, None, None, 0]
    with pytest.raises(ValueError):
        decode_multicall(answer[:-64])


def _evm_assets(count) -> dict:
    known = SimpleNamespace(decimals=lambda: 6)
    return {NATIVE: None} | {f"0x{i:040x}": known for i in range(1, count)}


def test_evm_balances_are_read_in_batches_and_repeated_after_a_refusal(eth_wallet, monkeypatch):
    answers = [{'status': '0', 'result': 'Max calls per sec rate limit reached (3/sec)'},
               {'result': _multicall_answer([(True, 15 * 10 ** 17)] + [(True, 7000000)] * 6)},
               {'result': _multicall_answer([(True, 1), (False, None), (True, 0)])}]
    monkeypatch.setattr(ChainReader, '_get', lambda self, url, params: answers.pop(0))
    assets = _evm_assets(10)
    balances = WalletBalanceReader().read(eth_wallet.wallet, assets)
    assert not answers
    tokens = list(assets)
    assert balances[NATIVE] == Decimal('1.5')
    assert [balances[x] for x in tokens[1:7]] == [Decimal('7')] * 6
    assert balances[tokens[7]] == Decimal('0.000001')
    assert tokens[8] not in balances
    assert balances[tokens[9]] == Decimal('0')


def test_a_refused_evm_reading_reports_nothing(eth_wallet, monkeypatch):
    monkeypatch.setattr(ChainReader, '_get', lambda self, url, params: {'status': '0', 'result': 'refused'})
    assert WalletBalanceReader().read(eth_wallet.wallet, _evm_assets(2)) == {}


def _account(chain, address, cursor=None):
    return SimpleNamespace(id=lambda: 1, chain=lambda: chain, address=lambda: address, get_data=lambda x: cursor)


def _fake_post(monkeypatch, answer):
    monkeypatch.setattr(ChainReader, '_post', lambda self, url, request: answer(request))


def test_solana_tokens_of_both_programs_are_summed(prepare_db, monkeypatch):
    def answer(request):
        if request['method'] == 'getBalance':
            return {'result': {'value': 440179047}}
        amount = '1.5' if request['params'][1]['programId'].startswith('Tokenkeg') else '2'
        info = {'mint': MINT, 'tokenAmount': {'uiAmountString': amount}}
        return {'result': {'value': [{'account': {'data': {'parsed': {'info': info}}}}]}}
    _fake_post(monkeypatch, answer)
    balances = WalletBalanceReader().read(_account(AssetLocation.SOL_BLOCKCHAIN, SOL_ADDRESS),
                                          {NATIVE: None, MINT: None, 'Other': None})
    assert balances == {NATIVE: Decimal('0.440179047'), MINT: Decimal('3.5'), 'Other': Decimal('0')}


def test_only_the_used_bitcoin_addresses_are_asked_for(prepare_db, monkeypatch):
    asked = []

    def fake_get(self, url, params):
        asked.append(url)
        return {'chain_stats': {'funded_txo_sum': 5000, 'spent_txo_sum': 1000},
                'mempool_stats': {'funded_txo_sum': 777, 'spent_txo_sum': 0}}      # not confirmed, so not imported
    monkeypatch.setattr(ChainReader, '_get', fake_get)
    cursor = json.dumps({'script': 'p2wpkh', 'addresses': {BTC_1: 'a', BTC_2: 'b'}})
    wallet = _account(AssetLocation.BTC_BLOCKCHAIN, 'zpub-key', cursor)
    assert WalletBalanceReader().read(wallet, {NATIVE: None}) == {NATIVE: Decimal('0.00008')}
    assert [x.rsplit('/', 1)[1] for x in asked] == [BTC_1, BTC_2]


@pytest.mark.parametrize("chain, address, answer, expected", [
    (AssetLocation.NEAR_BLOCKCHAIN, 'a.near', {'result': {'amount': '25' + '0' * 23}}, '2.5'),
    (AssetLocation.ADA_BLOCKCHAIN, STAKE_ADDRESS, [{'utxo': '642409133', 'rewards': '5'}], '642.409133'),
    (AssetLocation.ADA_BLOCKCHAIN, STAKE_ADDRESS, [], '0'),
    (AssetLocation.DOT_BLOCKCHAIN, DOT_ADDRESS,
     {'result': '0x' + '00' * 16 + (12094).to_bytes(16, 'little').hex() + 'ff' * 32}, '0.0000012094'),
    (AssetLocation.DOT_BLOCKCHAIN, DOT_ADDRESS, {'result': None}, '0')])
def test_native_balances(prepare_db, monkeypatch, chain, address, answer, expected):
    _fake_post(monkeypatch, lambda request: answer)
    assert WalletBalanceReader().read(_account(chain, address), {NATIVE: None}) == {NATIVE: Decimal(expected)}


# WebRequest answers nothing for an HTTP error, and a node reports its own errors in an answer without a result
@pytest.mark.parametrize("answer", [None, {}, {'error': {'code': -32000}}, 'text'])
@pytest.mark.parametrize("chain, address", [
    (AssetLocation.NEAR_BLOCKCHAIN, 'a.near'), (AssetLocation.ADA_BLOCKCHAIN, STAKE_ADDRESS),
    (AssetLocation.DOT_BLOCKCHAIN, DOT_ADDRESS), (AssetLocation.SOL_BLOCKCHAIN, SOL_ADDRESS),
    (AssetLocation.HL_BLOCKCHAIN, OWNER)])
def test_an_unreadable_answer_is_not_a_zero(prepare_db, monkeypatch, chain, address, answer):
    _fake_post(monkeypatch, lambda request: answer)
    assert WalletBalanceReader().read(_account(chain, address), {NATIVE: None, 'token': None}) == {}


def test_hyperliquid_tokens_are_matched_by_id(prepare_db, monkeypatch):
    meta = {'tokens': [{'index': 0, 'name': 'USDC', 'tokenId': '0xAA'}, {'index': 7, 'name': 'USDC', 'tokenId': '0xbb'}]}
    state = {'balances': [{'coin': 'USDC', 'token': 7, 'total': '9'}, {'coin': 'USDC', 'token': 0, 'total': '5.5'}]}
    _fake_post(monkeypatch, lambda request: meta if request['type'] == 'spotMeta' else state)
    assert WalletBalanceReader().read(_account(AssetLocation.HL_BLOCKCHAIN, OWNER), {'0xaa': None, '0xcc': None}) \
        == {'0xaa': Decimal('5.5'), '0xcc': Decimal('0')}


def _fake_tron(monkeypatch, *answers):
    answers = list(answers)
    monkeypatch.setattr(wallet_balances, 'WebRequest', type('Request', (), {
        'GET': 0, 'POST_JSON': 1, '__init__': lambda self, *a, **k: None,
        'wait_for': staticmethod(lambda request, cancelled: None),
        'data': lambda self: json.dumps(answers.pop(0)), 'json': wallet_balances.WebRequest.json}))


def test_tron_tokens_are_scaled_by_their_own_decimals(prepare_db, monkeypatch):
    token = _coin('USDT', AssetLocation.TRX_BLOCKCHAIN, SymbolId.TRX_ADDRESS, 'TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t')
    _fake_tron(monkeypatch, {'data': [{'balance': 3747106, 'trc20': [{'Tusdt': '1500000'}]}]},
               {'constant_result': [f"{6:064x}"]})
    balances = WalletBalanceReader().read(_account(AssetLocation.TRX_BLOCKCHAIN, 'T1'),
                                          {NATIVE: None, 'Tusdt': JalAsset(token)})
    assert balances == {NATIVE: Decimal('3.747106'), 'Tusdt': Decimal('1.5')}


# TronGrid doesn't list an address that never received TRX, though it may hold tokens
def test_tokens_of_an_unlisted_tron_address_are_unknown(prepare_db, monkeypatch):
    _fake_tron(monkeypatch, {'data': []})
    assert WalletBalanceReader().read(_account(AssetLocation.TRX_BLOCKCHAIN, 'T1'), {NATIVE: None, 'Tusdt': None}) \
        == {NATIVE: Decimal('0')}


# ----------------------------------------------------------------------------------------------------------------------
# The check in a run of fetches
def test_the_run_reports_the_differences_once(eth_wallet, monkeypatch):
    shown, refreshed = [], []
    monkeypatch.setattr(QMessageBox, 'warning', lambda self, parent, title, text, buttons: shown.append(text))
    _fake_chain(monkeypatch, {NATIVE: '1.4', TOKEN: '90'})
    fetchers = ChainFetchers(None)
    fetchers.balances_checked.connect(lambda: refreshed.append(True))
    fetchers._check_balances([(eth_wallet.wallet, Decimal('0'))])
    assert len(shown) == 1 and 'ETH' in shown[0] and 'USDC' in shown[0]
    assert refreshed == [True]


@pytest.mark.parametrize("error", [KeyboardInterrupt(), RuntimeError('broken')])
def test_a_check_that_fails_leaves_the_import_alone(eth_wallet, monkeypatch, error):
    running = []
    monkeypatch.setattr(WalletBalanceCheck, 'run', lambda *args, **kwargs: (_ for _ in ()).throw(error))
    fetchers = ChainFetchers(None)
    fetchers.show_progress.connect(lambda visible: running.append(1 if visible else -1))
    fetchers._check_balances([(eth_wallet.wallet, Decimal('0'))])
    assert running == [1, -1]
