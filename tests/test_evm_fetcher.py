import json
from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from jal.constants import PredefinedAccountType, AssetLocation, AccountData, PredefinedAsset, SymbolId, \
    TokenList, TokenListKind
from jal.data_import.statement import JSF
from jal.db.account import JalAccountCreator, JalAccount
from jal.db.asset import JalAssetCreator
from jal.db.symbol import JalSymbol
from jal.db.settings import JalSettings
from jal.db.token_blacklist import JalTokenBlacklist, is_evm_address, is_solana_address
from jal.net.chain_fetchers.ethereum import EthereumFetcher
from jal.net.chain_fetchers.fetcher import TransferMark
from jal.net.chain_fetchers.protocols import _REGISTRY, ProtocolCategory, protocol_category, protocol_name
from jal.net.token_lists import TokenListProvider
from jal.net import fluid

# A sample wallet used only by the recorded fixtures - never the address of a real user, as an on-chain address
# can't be anonymized afterwards. The USDC contract is the
# real mainnet one, allow-listed below so its transfers survive the spam filter the way a real import would.
WALLET = "0x1111111111111111111111111111111111111111"
USDC_CONTRACT = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
SPAM_CONTRACT = "0x9999999999999999999999999999999999999999"

_FIXTURE = {"txlist": "eth_txlist.json", "tokentx": "eth_tokentx.json", "txlistinternal": "eth_internal.json"}

ARB_WALLET = "0x3333333333333333333333333333333333333333"

# What the chain answers to an 'eth_call', {(contract, call data): hex}, and the calls that were made. Every driver
# below serves these instead of the network; a call that isn't listed reverts.
_chain_answers, _chain_calls = {}, []


def _stub_chain(monkeypatch):
    from jal.net.chain_fetchers.evm import EVMFetcher

    def fake_call(self, contract, data):
        _chain_calls.append((contract, data))
        return _chain_answers.get((contract, data), '')
    monkeypatch.setattr(EVMFetcher, "_eth_call", fake_call)


@pytest.fixture
def arb_wallet(prepare_db):
    JalSettings().setValue("ApiKey_Etherscan", "test-key")
    TokenListProvider()._store(TokenList.UNISWAP_DEFAULT, TokenListKind.Allow, AssetLocation.ARB_BLOCKCHAIN,
                               [{'address': USDC_CONTRACT, 'symbol': 'USDT0', 'name': 'USD T0'}])
    yield JalAccountCreator(currency_id=2, number='', name='ARB wallet', investing=1, organization=1,
                            account_type=PredefinedAccountType.Wallet, address=ARB_WALLET,
                            chain=AssetLocation.ARB_BLOCKCHAIN).commit()


def _drive_arb(account, monkeypatch, pages):
    from jal.net.chain_fetchers.arbitrum import ArbitrumFetcher

    def fake_pages(self, action, start_block):
        return [r for r in pages.get(action, []) if int(r['blockNumber']) >= start_block]
    monkeypatch.setattr(ArbitrumFetcher, "_get_pages", fake_pages)
    _stub_chain(monkeypatch)
    fetcher = ArbitrumFetcher()
    return fetcher, fetcher.fetch(account)


@pytest.fixture
def eth_wallet(prepare_db):
    JalSettings().setValue("ApiKey_Etherscan", "test-key")
    # A wallet receives real tokens from addresses it never dealt with, and JAL has no quote for a token it has
    # never seen - which is exactly the shape of a dust airdrop. The allow-list is what tells the two apart.
    TokenListProvider()._store(TokenList.UNISWAP_DEFAULT, TokenListKind.Allow, AssetLocation.ETH_BLOCKCHAIN,
                               [{'address': USDC_CONTRACT, 'symbol': 'USDC', 'name': 'USD Coin'}])
    account = JalAccountCreator(currency_id=2, number='', name='ETH wallet', investing=1, organization=1,
                                account_type=PredefinedAccountType.Wallet, address=WALLET,
                                chain=AssetLocation.ETH_BLOCKCHAIN).commit()
    assert account.id() == 1
    yield account


# Replaces the network with the recorded Etherscan answers. Returns the fetcher plus the list of (action, start_block)
# requests, so a test may assert on the block cursor that was sent.
@pytest.fixture
def fetcher(eth_wallet, data_path, monkeypatch):
    calls = []

    def fake_pages(self, action, start_block):
        calls.append((action, start_block))
        with open(data_path + _FIXTURE[action], 'r', encoding='utf-8') as f:
            result = json.load(f)['result']
        # The real API filters server-side by startblock; the recorded answer is filtered here instead
        return [x for x in result if int(x.get('blockNumber', 0)) >= start_block]

    monkeypatch.setattr(EthereumFetcher, "_get_pages", fake_pages)
    _stub_chain(monkeypatch)
    instance = EthereumFetcher()
    instance.calls = calls
    yield instance


def _transfers(data) -> list:
    return data[JSF.TRANSFERS]


def _swaps(data) -> list:
    return data.get(JSF.SWAPS, [])


def _bridges(data) -> list:
    return data.get(JSF.BRIDGES, [])


def _conversions(data) -> list:
    return data.get(JSF.CONVERSIONS, [])


def _eth_symbol_ids(data) -> list:
    return [s['id'] for a in data[JSF.ASSETS] for s in a[JSF.SYMBOLS] if s['symbol'] == 'ETH']


def _usdc_symbol_ids(data) -> list:
    return [s['id'] for a in data[JSF.ASSETS] for s in a[JSF.SYMBOLS] if s['symbol'] == 'USDC']


# Minimal Etherscan-shaped records, so a test can drive the classifier with a hand-built transaction history.
# 'data' is the transaction's call data and 'function' the signature the provider decoded from the contract's ABI
# (empty for a contract it has no ABI for) - both are returned by 'txlist' on Etherscan and on Routescan alike.
def _tx(tx_hash, block, frm, to, value=0, gas_used='21000', gas_price='1000000000', is_error='0', method='0x',
        data='', function=''):
    return {'hash': tx_hash, 'blockNumber': str(block), 'transactionIndex': '0', 'timeStamp': '1758800000',
            'from': frm, 'to': to, 'value': str(value), 'gasUsed': gas_used, 'gasPrice': gas_price,
            'isError': is_error, 'methodId': method, 'input': data or method, 'functionName': function}


def _token_tx(tx_hash, block, frm, to, value, contract=USDC_CONTRACT, symbol='USDC', name='USD Coin', decimals='6'):
    return {'hash': tx_hash, 'blockNumber': str(block), 'transactionIndex': '0', 'timeStamp': '1758800000',
            'from': frm, 'to': to, 'value': str(value), 'contractAddress': contract, 'tokenSymbol': symbol,
            'tokenName': name, 'tokenDecimal': decimals}


def _internal_tx(tx_hash, block, frm, to, value):
    return {'hash': tx_hash, 'blockNumber': str(block), 'transactionIndex': '0', 'timeStamp': '1758800000',
            'from': frm, 'to': to, 'value': str(value), 'isError': '0'}


# Runs a fresh EthereumFetcher against a hand-built {action: [records]} history and returns the assembled JSF.
def _drive(eth_wallet, monkeypatch, pages):
    from jal.net.chain_fetchers.ethereum import EthereumFetcher as _EF

    def fake_pages(self, action, start_block):
        return [r for r in pages.get(action, []) if int(r['blockNumber']) >= start_block]
    monkeypatch.setattr(_EF, "_get_pages", fake_pages)
    _stub_chain(monkeypatch)
    fetcher = _EF()
    data = fetcher.fetch(eth_wallet)
    return fetcher, data


# ----------------------------------------------------------------------------------------------------------------------
def test_fetch_builds_transfers(fetcher, eth_wallet):
    data = fetcher.fetch(eth_wallet)
    # Plain transfers only: 2 native (a send + a receive), 2 USDC (a send + a receive) and 1 internal native deposit.
    # The two swap transactions are no longer split into transfers - they become Swap operations (see the swap test).
    assert len(_transfers(data)) == 5
    for transfer in _transfers(data):
        assert transfer['withdrawal'] > Decimal('0')               # a real quantity moved
        # 'deposit' is the cost basis in the destination currency, which the fetcher cannot know - left 0 for the
        # user to complete once the counterparty account (and thus its currency) is chosen during import.
        assert transfer['deposit'] == Decimal('0')
        assert transfer['account'].count(0) == 1                   # exactly one side is outside JAL
        assert transfer['number']                                  # the tx hash is always recorded


def test_token_carries_contract_address(fetcher, eth_wallet):
    data = fetcher.fetch(eth_wallet)
    usdc = [a for a in data[JSF.ASSETS] if a['type'] == JSF.ASSET_CRYPTO and a[JSF.SYMBOLS][0]['symbol'] == 'USDC']
    assert len(usdc) == 1
    symbol = usdc[0][JSF.SYMBOLS][0]
    # The contract address identifies the token - the ticker is attacker-controlled and never trusted
    assert symbol['address'] == USDC_CONTRACT
    assert symbol['location'] == AssetLocation.ETH_BLOCKCHAIN


def test_gas_is_attached_to_outgoing_transfers_only(fetcher, eth_wallet):
    data = fetcher.fetch(eth_wallet)
    eth_symbols = _eth_symbol_ids(data)
    outgoing_with_fee = [t for t in _transfers(data) if t['account'][0] == 1 and t['fee'] > Decimal('0')]
    assert len(outgoing_with_fee) == 2          # a native send and a USDC send each paid gas (the swaps are separate)
    for transfer in outgoing_with_fee:
        assert transfer['fee_symbol'] in eth_symbols    # gas is always burned in ETH, whatever asset moved
        assert transfer['account'][2] == 1              # and always by the wallet being fetched
    # Incoming transfers never carry gas - the sender paid it
    assert all(t['fee'] == Decimal('0') for t in _transfers(data) if t['account'][0] == 0)


def test_gas_only_calls_become_gas_fees(fetcher, eth_wallet):
    data = fetcher.fetch(eth_wallet)
    gas = [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_GAS_FEE]
    # The approve() and the reverted transaction both moved nothing but still burned gas
    assert len(gas) == 2
    # What KIND of event each was is asserted on the stored value, never on the note: the note is free text and the
    # event is the queryable channel (it becomes the chain action's subtype) - a note must not be a second one
    assert {p['event'] for p in gas} == {JSF.EVENT_AUTHORIZATION, JSF.EVENT_FAILED}
    for payment in gas:
        assert payment['amount'] > Decimal('0')
    # The reverted transaction carried a value, but it never actually moved, so no transfer is created for it
    assert not any(t['number'].startswith('0xddd') for t in _transfers(data))
    failed_gas = [p for p in gas if p['number'].startswith('0xddd')]
    assert len(failed_gas) == 1 and failed_gas[0]['event'] == JSF.EVENT_FAILED


def test_incoming_internal_native_is_imported(fetcher, eth_wallet):
    data = fetcher.fetch(eth_wallet)
    # A 0.002791 ETH deposit from a contract (an internal transfer) - well above the 0.0001 ETH dust threshold, so
    # it is a plain transfer, not a DustAttack payment (see test_native_dust_is_recorded_as_dust_attack for that).
    deposit = [t for t in _transfers(data) if t['number'].startswith('0x444')]
    assert len(deposit) == 1
    assert deposit[0]['withdrawal'] == Decimal('0.002791')
    assert deposit[0]['account'][0] == 0        # incoming


def test_native_dust_is_recorded_as_dust_attack(eth_wallet, monkeypatch):
    DUST_SENDER = "0x2222222222222222222222222222222222222222"
    # 10_000 wei = 1E-14 ETH, far under the 0.0000001 ETH (100 gwei) default threshold - address-poisoning dust,
    # sent from an address the wallet never dealt with, and not a transaction the wallet itself signed (own=False,
    # no gas). The amount is stated in wei on purpose: the threshold is set on the base-unit scale, not on what the
    # send is worth in fiat, so a fixture that means "negligible" has to be negligible in wei.
    pages = {"txlist": [_tx('0xdust', 100, DUST_SENDER, WALLET, value=10_000)],
            "tokentx": [], "txlistinternal": []}
    _, data = _drive(eth_wallet, monkeypatch, pages)
    assert _transfers(data) == []                     # never an ordinary Transfer implying a real counterparty...
    dust = [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_DUST_ATTACK]
    assert len(dust) == 1                              # ...it is recorded as a DustAttack payment instead
    assert dust[0]['amount'] == Decimal('1E-14')


def test_native_dust_does_not_disrupt_a_real_transfer_in_the_same_block(eth_wallet, monkeypatch):
    DUST_SENDER = "0x2222222222222222222222222222222222222222"
    REAL_SENDER = "0x3333333333333333333333333333333333333333"
    pages = {"txlist": [_tx('0xdust', 100, DUST_SENDER, WALLET, value=10_000),                      # 1E-14 ETH
                        _tx('0xreal', 100, REAL_SENDER, WALLET, value=1_000_000_000_000_000_000)],  # 1 ETH
            "tokentx": [], "txlistinternal": []}
    _, data = _drive(eth_wallet, monkeypatch, pages)
    assert len(_transfers(data)) == 1
    assert _transfers(data)[0]['withdrawal'] == Decimal('1')
    dust = [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_DUST_ATTACK]
    assert len(dust) == 1


# The rule is judged on the RAW COIN AMOUNT against the chain's own threshold, never on a fiat value - it needs no
# price data and so is never accidentally inert (see the discussion behind the redesign).
#
# The bounds are derived from the threshold in force instead of being written out as numbers. A literal here
# restates EVMFetcher.native_dust_threshold, and goes on asserting the old figure once that default is retuned or
# the user edits the 'DustThreshold_ETH' setting - which is exactly how this test came to disagree with the code it
# covers. What is worth pinning down is the rule: below the bound is dust, the bound itself is not, and a known
# counterparty is never dust at any amount.
def test_is_native_dust_judged_by_raw_amount(fetcher):
    threshold = fetcher._native_dust_threshold()
    assert threshold > Decimal('0'), "this chain must ship a dust threshold, or nothing below can mean anything"
    assert fetcher._is_native_dust(threshold / 10, known_counterparty=False)
    assert fetcher._is_native_dust(threshold - threshold / 1000, known_counterparty=False)
    assert not fetcher._is_native_dust(threshold, known_counterparty=False)   # the bound itself is not dust
    assert not fetcher._is_native_dust(threshold * 10, known_counterparty=False)
    # A transfer between two wallets of the same person is never an unsolicited airdrop, however small
    assert not fetcher._is_native_dust(threshold / 10, known_counterparty=True)


def test_spam_token_is_quarantined(fetcher, eth_wallet):
    data = fetcher.fetch(eth_wallet)
    # An unsolicited token from an unknown address, unpriced and not on any allow-list, is exactly what a dust
    # airdrop looks like: it must become no asset even though it calls itself 'USDC'.
    assert all(s.get('address') != SPAM_CONTRACT for a in data[JSF.ASSETS] for s in a[JSF.SYMBOLS])
    assert JalTokenBlacklist.is_blacklisted(AssetLocation.ETH_BLOCKCHAIN, SPAM_CONTRACT)
    assert any('dust' in reason or 'spam' in reason for reason in fetcher.skipped())


def test_cursor_is_used_and_advanced(fetcher, eth_wallet):
    fetcher.fetch(eth_wallet)
    assert fetcher.calls[0][1] == 0             # nothing fetched before, so the whole history from block 0

    fetcher.import_fetched()
    cursor = JalAccount(1).get_data(AccountData.SyncCursor)
    assert cursor and int(cursor) > 0

    # A second run asks only for what happened after the stored block, and finds nothing new
    again = EthereumFetcher()
    again.calls = fetcher.calls
    data = again.fetch(JalAccount(1))
    assert again.calls[-1][1] == int(cursor) + 1
    assert _transfers(data) == []


def test_second_import_is_idempotent(fetcher, eth_wallet):
    fetcher.fetch(eth_wallet)
    fetcher.import_fetched()
    first = len(JalAccount(1).dump_transfers())

    again = EthereumFetcher()
    again.fetch(JalAccount(1))
    again.import_fetched()
    # The cursor makes the second run see nothing, so no operation is duplicated
    assert len(JalAccount(1).dump_transfers()) == first


def test_import_creates_assets_with_address(fetcher, eth_wallet):
    fetcher.fetch(eth_wallet)
    fetcher.import_fetched()

    usdc = JalSymbol.find_by_identifier(SymbolId.ETH_ADDRESS, USDC_CONTRACT)
    assert usdc.id()
    assert usdc.symbol() == 'USDC'
    assert usdc.location() == AssetLocation.ETH_BLOCKCHAIN
    assert usdc.asset().type() == PredefinedAsset.Crypto


def test_native_asset_is_eth_without_address(fetcher, eth_wallet):
    data = fetcher.fetch(eth_wallet)
    eth = [a for a in data[JSF.ASSETS] if a[JSF.SYMBOLS][0]['symbol'] == 'ETH']
    assert len(eth) == 1
    assert 'address' not in eth[0][JSF.SYMBOLS][0]           # the native coin has no contract behind it
    assert eth[0]['name'] == 'Ethereum'


def test_zero_amount_token_transfer_is_skipped(fetcher, eth_wallet):
    data = fetcher.fetch(eth_wallet)
    # A zero-value ERC-20 Transfer event (hash 0x666...) carries no operation and must not become a transfer
    assert not any(t['number'].startswith('0x666') for t in _transfers(data))
    assert any('zero-amount' in reason for reason in fetcher.skipped())


def test_spoofed_outgoing_token_is_quarantined(fetcher, eth_wallet):
    data = fetcher.fetch(eth_wallet)
    # A fake-USDT (contract 0x8888...) 'sent' by the wallet in a transaction the wallet never initiated: a scam
    # contract emitted a Transfer event that merely names the wallet as sender. The shared filter never treats an
    # outgoing transfer as dust, so provenance is what stops it - the wallet did not sign this transaction.
    assert not any(t['number'].startswith('0x555') for t in _transfers(data))
    assert all(s.get('address') != "0x8888888888888888888888888888888888888888"
               for a in data[JSF.ASSETS] for s in a[JSF.SYMBOLS])
    assert JalTokenBlacklist.is_blacklisted(AssetLocation.ETH_BLOCKCHAIN,
                                            "0x8888888888888888888888888888888888888888")


# ----------------------------------------------------------------------------------------------------------------------
# Per-transaction classification (the P1 rewrite): a whole transaction becomes one operation.
def test_swaps_are_emitted_for_registered_routers(fetcher, eth_wallet):
    data = fetcher.fetch(eth_wallet)
    swaps = _swaps(data)
    assert len(swaps) == 2
    by_hash = {s['tx_hash'][:5]: s for s in swaps}
    eth_symbols, usdc_symbols = _eth_symbol_ids(data), _usdc_symbol_ids(data)

    # 0x111: ETH -> USDC through CoW (a swap router). One asset out, one in, gas paid in ETH as the fee.
    eth_to_usdc = by_hash['0x111']
    assert eth_to_usdc['out_symbol'] in eth_symbols and eth_to_usdc['out_qty'] == Decimal('0.3')
    assert eth_to_usdc['in_symbol'] in usdc_symbols and eth_to_usdc['in_qty'] == Decimal('900')
    assert eth_to_usdc['fee_symbol'] in eth_symbols
    assert eth_to_usdc['fee_qty'] == Decimal('120000') * Decimal('1000000000') / Decimal('10') ** 18
    assert eth_to_usdc['description'] == 'CoW Protocol GPv2Settlement'      # the venue it went through, named

    # 0x222: USDC -> ETH through LI.FI (an aggregator). Both legs are on this chain, so it is a swap, not a bridge,
    # and its single gas charge lands once as the fee - never double-counted across the two legs.
    usdc_to_eth = by_hash['0x222']
    assert usdc_to_eth['out_symbol'] in usdc_symbols and usdc_to_eth['out_qty'] == Decimal('800')
    assert usdc_to_eth['in_symbol'] in eth_symbols and usdc_to_eth['in_qty'] == Decimal('0.2')
    assert usdc_to_eth['fee_qty'] == Decimal('130000') * Decimal('1000000000') / Decimal('10') ** 18
    assert usdc_to_eth['description'] == 'LI.FI Diamond (Jumper)'


# ----------------------------------------------------------------------------------------------------------------------
# An intent-based DEX settles GASLESSLY: the order is signed off-chain and a solver submits the batch, so the wallet is
# neither the 'from' nor the 'to' of the transaction and shows up only in its token legs. The classifier used to read
# the protocol off the wallet's own record, found none, and booked the exchange as two plain transfers.
COW = "0x9008d19f58aabd9ed0d60971565aa8510560ab41"      # CoW Protocol GPv2Settlement
SOLVER = "0x8888888888888888888888888888888888888888"   # whoever submitted the batch - never the wallet
FLUID_CONTRACT = "0x6f40d4a6237c257fff2db00fa0510deeecd303eb"


def test_gasless_settlement_is_a_swap_although_the_wallet_never_signed_it(eth_wallet, monkeypatch):
    g1 = "0x91" + "0" * 62
    pages = {
        "txlist": [_tx(g1, 100, SOLVER, COW, value=0)],    # the SOLVER's transaction, not the wallet's
        "tokentx": [_token_tx(g1, 100, WALLET, COW, 800 * 10 ** 6),                          # 800 USDC out ...
                    _token_tx(g1, 100, COW, WALLET, 21 * 10 ** 18, contract=FLUID_CONTRACT,  # ... 21 FLUID in
                              symbol='FLUID', name='Fluid', decimals='18')],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert not fetcher.skipped()
    assert _transfers(data) == []            # no longer two unsettled legs waiting for a counterpart that never comes
    swaps = _swaps(data)
    assert len(swaps) == 1
    fluid_symbols = [s['id'] for a in data[JSF.ASSETS] for s in a[JSF.SYMBOLS] if s['symbol'] == 'FLUID']
    assert swaps[0]['out_symbol'] in _usdc_symbol_ids(data) and swaps[0]['out_qty'] == Decimal('800')
    assert swaps[0]['in_symbol'] in fluid_symbols and swaps[0]['in_qty'] == Decimal('21')
    # The wallet paid no gas for it - a fee invented here would be money it never spent
    assert not swaps[0].get('fee_qty') and not swaps[0].get('fee_symbol')
    # The settlement names its venue like any other swap, read off the address that moved both sides
    assert swaps[0]['description'] == 'CoW Protocol GPv2Settlement'
    # Both legs of a solver-submitted settlement look 'incoming from an unknown address' to the spam filter, because
    # the wallet signed nothing. The received token is thinly priced and on no allow-list - and it is still the user's
    # own swap, so quarantining it would delete one side of an exchange the user made.
    assert not JalTokenBlacklist.is_blacklisted(AssetLocation.ETH_BLOCKCHAIN, FLUID_CONTRACT)


def test_a_settlement_paying_the_native_coin_is_a_swap(eth_wallet, monkeypatch):
    # The received side may be the native coin, which a contract sends as an internal transaction - the shape the
    # wallet's own FLUID -> ETH settlement had.
    g3 = "0x93" + "0" * 62
    pages = {
        "txlist": [_tx(g3, 100, SOLVER, COW, value=0)],
        "tokentx": [_token_tx(g3, 100, WALLET, COW, 800 * 10 ** 6)],          # 800 USDC out ...
        "txlistinternal": [_internal_tx(g3, 100, COW, WALLET, 2 * 10 ** 17)],  # ... 0.2 ETH in
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    swaps = _swaps(data)
    assert len(swaps) == 1
    assert swaps[0]['out_symbol'] in _usdc_symbol_ids(data) and swaps[0]['out_qty'] == Decimal('800')
    assert swaps[0]['in_symbol'] in _eth_symbol_ids(data) and swaps[0]['in_qty'] == Decimal('0.2')


def test_movements_with_different_counterparties_are_not_fused_into_a_swap(eth_wallet, monkeypatch):
    # Two unrelated movements that merely share a transaction are NOT an exchange. Only a pair that both moved with
    # one and the same registered protocol is one - this is what keeps the rule from inventing swaps.
    g4 = "0x94" + "0" * 62
    outsider = "0x2222222222222222222222222222222222222222"
    pages = {
        "txlist": [_tx(g4, 100, SOLVER, COW, value=0)],
        "tokentx": [_token_tx(g4, 100, WALLET, COW, 800 * 10 ** 6)],               # USDC out, with the protocol ...
        "txlistinternal": [_internal_tx(g4, 100, outsider, WALLET, 2 * 10 ** 17)],  # ... ETH in, from someone else
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _swaps(data) == []
    assert len(_transfers(data)) == 2


def test_an_unregistered_settlement_stays_two_transfers(eth_wallet, monkeypatch):
    # An unknown contract that both takes and gives is not classified by resemblance to a swap. The wallet signed
    # nothing here, so there is nothing to halt over either - it keeps the plain-transfer treatment it had, and the
    # legs surface in the Unsettled transfers report where the user decides what they were.
    g5 = "0x95" + "0" * 62
    unknown = "0x7777777777777777777777777777777777777777"
    pages = {
        "txlist": [_tx(g5, 100, SOLVER, unknown, value=0)],
        "tokentx": [_token_tx(g5, 100, WALLET, unknown, 800 * 10 ** 6)],
        "txlistinternal": [_internal_tx(g5, 100, unknown, WALLET, 2 * 10 ** 17)],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _swaps(data) == []
    assert len(_transfers(data)) == 2


# ----------------------------------------------------------------------------------------------------------------------
# Address poisoning arrives as the GENUINE token, so the spam filter passes it on the allow-list before its value is
# ever weighed, and the amount is trivial only by convention. What gives it away is the sender: an address ground to
# match the wallet's own at both ends, so that it is copied out of the history in place of the real one.
POISONER = "0x1111beef11111111111111111111111111111111"   # WALLET is 0x1111...1111 - both ends agree


def test_poisoning_dust_is_booked_as_an_attack_and_not_as_a_transfer(eth_wallet, monkeypatch):
    p1 = "0xp1".replace('p', 'a') + "0" * 62
    pages = {
        "txlist": [],
        "tokentx": [_token_tx(p1, 100, POISONER, WALLET, 1000)],   # 0.001 USDC - real USDC, from a lookalike
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _transfers(data) == []          # it is nobody's half of anything - it must not wait for a sender
    payments = [x for x in data[JSF.ASSET_PAYMENTS] if x['type'] == JSF.PAYMENT_DUST_ATTACK]
    assert len(payments) == 1
    assert payments[0]['amount'] == Decimal('0.001')
    assert 'ETH wallet' in payments[0]['description']       # it names the wallet being imitated
    # The contract is the REAL USDC one - blacklisting it would throw away every future USDC transfer
    assert not JalTokenBlacklist.is_blacklisted(AssetLocation.ETH_BLOCKCHAIN, USDC_CONTRACT)


def test_a_token_from_an_ordinary_address_is_still_a_transfer(eth_wallet, monkeypatch):
    stranger = "0x2222222222222222222222222222222222222222"
    p2 = "0xa2" + "0" * 62
    pages = {
        "txlist": [],
        "tokentx": [_token_tx(p2, 100, stranger, WALLET, 900 * 10 ** 6)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert len(_transfers(data)) == 1
    assert not [x for x in data[JSF.ASSET_PAYMENTS] if x['type'] == JSF.PAYMENT_DUST_ATTACK]


def test_poisoning_dust_does_not_disturb_a_swap_in_the_same_transaction(eth_wallet, monkeypatch):
    # Taken out before the transaction is classified: left among the deltas, a one-out-one-in swap would look like
    # three assets moving and would halt the import instead
    allowance_holder = "0x0000000000001ff3684f28c67538d4d072c22734"
    p3 = "0xa3" + "0" * 62
    pages = {
        "txlist": [_tx(p3, 100, WALLET, allowance_holder, value=3 * 10 ** 17)],
        "tokentx": [_token_tx(p3, 100, allowance_holder, WALLET, 900 * 10 ** 6),
                    _token_tx(p3, 100, POISONER, WALLET, 1000, contract=SPAM_CONTRACT, symbol='USDC',
                              name='USD Coin')],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert len(_swaps(data)) == 1
    assert len([x for x in data[JSF.ASSET_PAYMENTS] if x['type'] == JSF.PAYMENT_DUST_ATTACK]) == 1


def test_import_halts_and_checkpoints_at_an_unregistered_exchange(eth_wallet, monkeypatch):
    unknown = "0x7777777777777777777777777777777777777777"
    other = "0x2222222222222222222222222222222222222222"
    a1, b2 = "0xa1" + "0" * 62, "0xb2" + "0" * 62
    pages = {
        "txlist": [_tx(a1, 100, other, WALLET, value=10 ** 18),                       # block 100: incoming ETH (safe)
                   _tx(b2, 101, WALLET, unknown, value=10 ** 18, method='0xabcdef01')],  # block 101: ETH out ...
        "tokentx": [_token_tx(b2, 101, unknown, WALLET, 900 * 10 ** 6)],                 # ... USDC in => A->B, unknown
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    # The safe earlier block is imported; the unregistered one-in-one-out transaction is not guessed at, and its whole
    # block is rolled back - no partial swap, no stray transfer.
    assert len(_transfers(data)) == 1 and _transfers(data)[0]['number'] == a1
    assert _swaps(data) == []
    assert not fetcher.complete()
    assert not any(s.get('address') == unknown for a in data[JSF.ASSETS] for s in a[JSF.SYMBOLS])
    assert any('stopped' in reason for reason in fetcher.skipped())
    # The cursor is parked before the halting block, so a later fetch re-tries it once the registry catches up.
    assert fetcher._new_cursor == '100'


# ----------------------------------------------------------------------------------------------------------------------
# The registry is hand-edited curated knowledge, and a malformed entry would go unnoticed until an import met that very
# contract - so its shape is checked here: every address maps to a known category AND to a name, because the name is
# what an operation that has to be reconciled by hand quotes in its description.
def test_protocol_registry_entries_are_a_known_category_and_a_name():
    categories = {value for name, value in vars(ProtocolCategory).items() if not name.startswith('_')}
    for location_id, protocols in _REGISTRY.items():
        for address, entry in protocols.items():
            assert isinstance(entry, tuple) and len(entry) == 2, f"{address} is not a (category, name) pair"
            category, name = entry
            assert category in categories, f"{address} has an unknown category {category}"
            assert name and isinstance(name, str), f"{address} has no protocol name"
            if location_id == AssetLocation.SOL_BLOCKCHAIN:     # base58, where case carries meaning
                assert is_solana_address(address)
                assert protocol_category(location_id, address) == category
                continue
            # The lookups take the address in whatever case the chain reported it
            assert protocol_category(location_id, address.upper()) == category
            assert protocol_name(location_id, address.upper()) == name
    # An address the registry doesn't hold has neither a category nor a name, and asking is not an error
    assert protocol_category(AssetLocation.ETH_BLOCKCHAIN, SPAM_CONTRACT) is None
    assert protocol_name(AssetLocation.ETH_BLOCKCHAIN, SPAM_CONTRACT) == ''
    assert protocol_name(AssetLocation.ETH_BLOCKCHAIN, '') == ''


# Supplying to a lending protocol keeps the position and only changes its shape, so it is a Conversion - not a swap
# (which would realize a profit that was never made) and not a pair of transfers.
def test_lending_supply_is_emitted_as_a_conversion(eth_wallet, monkeypatch):
    aave = "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2"     # registered as ProtocolCategory.LENDING
    c3 = "0xc3" + "0" * 62
    pages = {
        "txlist": [_tx(c3, 100, WALLET, aave, value=10 ** 18, gas_used='120000')],   # supply 1 ETH ...
        "tokentx": [_token_tx(c3, 100, aave, WALLET, 1000 * 10 ** 6)],               # ... receive a receipt token
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _transfers(data) == [] and _swaps(data) == [] and _bridges(data) == []
    conversions = _conversions(data)
    assert len(conversions) == 1
    conversion = conversions[0]
    assert conversion['out_symbol'] in _eth_symbol_ids(data) and conversion['out_qty'] == Decimal('1')
    assert conversion['in_symbol'] in _usdc_symbol_ids(data) and conversion['in_qty'] == Decimal('1000')
    assert conversion['fee_qty'] == Decimal('120000') * Decimal('1000000000') / Decimal('10') ** 18   # gas is the fee
    assert conversion['description'] == 'Aave v3 Pool'
    assert fetcher.skipped() == {}


# Withdrawing is the same move backwards, and the quantity coming back is free to exceed what was supplied - a
# rebasing receipt token folds the yield accrued since the last interaction into it.
def test_lending_withdrawal_is_emitted_as_a_conversion(eth_wallet, monkeypatch):
    aave = "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2"
    c4 = "0xc4" + "0" * 62
    pages = {
        "txlist": [_tx(c4, 100, WALLET, aave, value=0, method='0xb61d27f6')],
        "tokentx": [_token_tx(c4, 100, WALLET, aave, 1000 * 10 ** 6)],     # give back the receipt token ...
        "txlistinternal": [_internal_tx(c4, 100, aave, WALLET, 1050 * 10 ** 15)],   # ... receive 1.05 ETH
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    conversions = _conversions(data)
    assert len(conversions) == 1
    assert conversions[0]['out_symbol'] in _usdc_symbol_ids(data) and conversions[0]['out_qty'] == Decimal('1000')
    assert conversions[0]['in_symbol'] in _eth_symbol_ids(data) and conversions[0]['in_qty'] == Decimal('1.05')
    assert _transfers(data) == [] and _swaps(data) == []


# A lending protocol may also just pay out, with nothing going the other way - that is a reward, not a conversion.
def test_lending_payout_without_a_counter_leg_is_a_reward(eth_wallet, monkeypatch):
    aave = "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2"
    c5 = "0xc5" + "0" * 62
    pages = {
        "txlist": [_tx(c5, 100, WALLET, aave, value=0, method='0xb61d27f6')],
        "tokentx": [_token_tx(c5, 100, aave, WALLET, 7 * 10 ** 6)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    rewards = [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_STAKING_REWARD]
    assert len(rewards) == 1 and rewards[0]['amount'] == Decimal('7')
    assert rewards[0]['description'] == 'Aave v3 Pool'
    assert _conversions(data) == []


# A shape that is neither of the two still halts rather than being guessed at.
def test_unrecognized_lending_shape_halts(eth_wallet, monkeypatch):
    aave = "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2"
    c6 = "0xc6" + "0" * 62
    other = "0x8888888888888888888888888888888888888888"
    pages = {
        "txlist": [_tx(c6, 100, WALLET, aave, value=10 ** 18)],            # one asset out ...
        "tokentx": [_token_tx(c6, 100, aave, WALLET, 5 * 10 ** 6),         # ... two different ones in
                    _token_tx(c6, 100, aave, WALLET, 3 * 10 ** 6, contract=other, symbol='OTHER', name='Other')],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _conversions(data) == [] and _transfers(data) == [] and _swaps(data) == []
    assert any('lending' in reason for reason in fetcher.skipped())
    assert fetcher._new_cursor == ''                                 # the very first block halted, so no cursor advance


# ----------------------------------------------------------------------------------------------------------------------
# A custody contract holds the asset and gives no receipt token back, so putting money in is a transfer out - the
# position is not disposed of, it just moves to an account the user names during the import.
def test_custody_deposit_is_emitted_as_a_transfer(eth_wallet, monkeypatch):
    pool = "0xddc796a66e8b83d0bccd97df33a6ccfba8fd60ea"    # registered as ProtocolCategory.CUSTODY
    c7 = "0xc7" + "0" * 62
    pages = {
        "txlist": [_tx(c7, 100, WALLET, pool, value=0, method='0xb61d27f6', gas_used='120000')],
        "tokentx": [_token_tx(c7, 100, WALLET, pool, 1000 * 10 ** 6)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    transfers = _transfers(data)
    assert len(transfers) == 1
    assert transfers[0]['account'] == [1, 0, 1]                    # money leaves the wallet, the peer is asked for
    assert transfers[0]['withdrawal'] == Decimal('1000')
    assert transfers[0]['fee'] == Decimal('120000') * Decimal('1000000000') / Decimal('10') ** 18
    assert _conversions(data) == [] and _swaps(data) == [] and _bridges(data) == []
    assert data.get(JSF.ASSET_PAYMENTS, []) == []                  # nothing was earned, so nothing is booked as income
    assert fetcher.skipped() == {}
    # A transfer is all a custody movement can be recorded as, so the description says so: the untranslated tag makes
    # these findable in the ledger, the protocol name says which position the leg belongs to, and the counterparty
    # note is kept behind them.
    assert transfers[0]['description'].startswith(f"{TransferMark.CUSTODY} stake.link PriorityPool: ")
    assert f"{WALLET} → {pool}" in transfers[0]['description']


# ... and taking it back is a transfer in. This is the whole point of the category: the same asset returning from a
# custody contract is the wallet's own money, so it must not become a reward - and it must not halt the import either.
def test_custody_return_is_a_transfer_not_a_reward(eth_wallet, monkeypatch):
    pool = "0xddc796a66e8b83d0bccd97df33a6ccfba8fd60ea"
    c8 = "0xc8" + "0" * 62
    pages = {
        "txlist": [_tx(c8, 100, WALLET, pool, value=0, method='0xb61d27f6')],
        "tokentx": [_token_tx(c8, 100, pool, WALLET, 1000 * 10 ** 6)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    transfers = _transfers(data)
    assert len(transfers) == 1
    assert transfers[0]['account'] == [0, 1, 1] and transfers[0]['withdrawal'] == Decimal('1000')
    # The wallet signed the withdrawal, so its gas is charged - as a fee of the movement it paid for, and not as
    # an operation of its own. Nothing here is income either.
    assert data.get(JSF.ASSET_PAYMENTS, []) == []
    assert transfers[0]['fee'] > Decimal('0') and transfers[0]['account'][2] == 1
    assert fetcher.skipped() == {} and fetcher._new_cursor == '100'
    assert transfers[0]['description'].startswith(f"{TransferMark.CUSTODY} stake.link PriorityPool: ")


# A protocol reached through the token instead of being called: an ERC-677 transferAndCall() names the TOKEN as the
# contract the wallet interacted with, so the registry lookup on it finds nothing - while the coins went to a
# registered custody pool all the same. This is how LINK is queued into stake.link, and the wallet's own history had
# four such sends recorded as bare transfers while the withdrawals (which call the pool directly) carried the mark.
def test_protocol_reached_through_a_token_is_recognized(eth_wallet, monkeypatch):
    pool = "0xddc796a66e8b83d0bccd97df33a6ccfba8fd60ea"      # registered as ProtocolCategory.CUSTODY
    link = "0x514910771af9ca656af840dff83e8264ecf986ca"      # ... and the token is deliberately NOT registered
    ca = "0xca" + "0" * 62
    pages = {
        # The wallet calls the TOKEN (transferAndCall), and the token moves the coins on to the pool
        "txlist": [_tx(ca, 100, WALLET, link, value=0, method='0x4000aea0')],
        "tokentx": [_token_tx(ca, 100, WALLET, pool, 15 * 10 ** 18, contract=link, symbol='LINK',
                              name='ChainLink Token', decimals='18')],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    transfers = _transfers(data)
    assert len(transfers) == 1
    assert transfers[0]['account'] == [1, 0, 1] and transfers[0]['withdrawal'] == Decimal('15')
    assert transfers[0]['description'].startswith(f"{TransferMark.CUSTODY} stake.link PriorityPool: ")
    assert _conversions(data) == [] and _swaps(data) == [] and _bridges(data) == []
    assert fetcher.skipped() == {}


# A transaction that gives something back must not become custody: silently booking it so would record a purchase as
# a deposit into a box. Here the wallet sends a token to the custody pool and is paid another one in the same
# transaction; the pool is found, but no custody rule takes the shape, so the import halts.
def test_forwarding_deduction_ignores_a_transaction_that_pays_back(eth_wallet, monkeypatch):
    pool = "0xddc796a66e8b83d0bccd97df33a6ccfba8fd60ea"
    link = "0x514910771af9ca656af840dff83e8264ecf986ca"
    cb = "0xcb" + "0" * 62
    pages = {
        "txlist": [_tx(cb, 100, WALLET, link, value=0, method='0x4000aea0')],
        "tokentx": [_token_tx(cb, 100, WALLET, pool, 15 * 10 ** 18, contract=link, symbol='LINK',
                              name='ChainLink Token', decimals='18'),
                    _token_tx(cb, 100, pool, WALLET, 1000 * 10 ** 6)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _transfers(data) == [] and _conversions(data) == [] and _swaps(data) == []
    assert any('custody shape' in reason for reason in fetcher.skipped())


# A custody contract that hands something back in exchange isn't holding the asset any more - that shape is a
# conversion or a swap and must be classified as one, so it halts instead of being flattened into two transfers.
def test_custody_exchange_shape_halts(eth_wallet, monkeypatch):
    pool = "0xddc796a66e8b83d0bccd97df33a6ccfba8fd60ea"
    c9 = "0xc9" + "0" * 62
    pages = {
        "txlist": [_tx(c9, 100, WALLET, pool, value=10 ** 18)],
        "tokentx": [_token_tx(c9, 100, pool, WALLET, 1000 * 10 ** 6)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _transfers(data) == [] and _conversions(data) == [] and _swaps(data) == []
    assert any('custody' in reason for reason in fetcher.skipped())
    assert fetcher._new_cursor == ''


# ----------------------------------------------------------------------------------------------------------------------
# stake.link's PriorityPool when it has room: the LINK sent through transferAndCall() is staked at once and the pool
# hands stLINK back 1:1. Amounts are those of a real deposit and a real claim (December 2026).
_POOL = "0xddc796a66e8b83d0bccd97df33a6ccfba8fd60ea"
_LINK = "0x514910771af9ca656af840dff83e8264ecf986ca"
_STLINK = "0xb8b295df2cd735b15be5eb419517aa626fc43cd5"
_CLAIM_TOPIC = "0xfa5cffad6b3e2d8e2dcdfdfccd5c40d488ba4cd96eaa5d36d02a4ad558907e4a"


def _link_leg(tx_hash, frm, to, value):
    return _token_tx(tx_hash, 100, frm, to, value, contract=_LINK, symbol='LINK', name='ChainLink Token',
                     decimals='18')


def _stlink_leg(tx_hash, frm, to, value):
    return _token_tx(tx_hash, 100, frm, to, value, contract=_STLINK, symbol='stLINK', name='Staked LINK',
                     decimals='18')


def _claim_log(principal, paid):
    return {'address': _POOL, 'topics': [_CLAIM_TOPIC, '0x' + WALLET[2:].rjust(64, '0')],
            'data': '0x' + format(principal, '064x') + format(paid, '064x')}


def _stub_receipt(monkeypatch, logs):
    from jal.net.chain_fetchers.evm import EVMFetcher
    monkeypatch.setattr(EVMFetcher, "_receipt_logs", lambda self, tx_hash: logs)


def _payments(data, payment_type) -> list:
    return [p for p in data.get(JSF.ASSET_PAYMENTS, []) if p['type'] == payment_type]


def test_stakelink_deposit_staked_at_once_is_a_conversion(eth_wallet, monkeypatch):
    d1 = "0xd1" + "0" * 62
    amount = 34891985414643078424
    pages = {
        "txlist": [_tx(d1, 100, WALLET, _LINK, method='0x4000aea0', gas_used='150000')],
        "tokentx": [_link_leg(d1, WALLET, _POOL, amount), _stlink_leg(d1, _POOL, WALLET, amount)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    conversions = _conversions(data)
    assert len(conversions) == 1 and fetcher.skipped() == {}
    assert conversions[0]['out_qty'] == conversions[0]['in_qty'] == Decimal('34.891985414643078424')
    assert conversions[0]['description'] == 'stake.link PriorityPool' and conversions[0]['fee_qty'] > Decimal('0')
    assert _transfers(data) == [] and _swaps(data) == [] and data.get(JSF.ASSET_PAYMENTS, []) == []
    stlink = next(a for a in data[JSF.ASSETS] if a[JSF.SYMBOLS][0].get('address') == _STLINK)
    assert stlink['rebasing'] is True and stlink['protocol'] == 'stake.link'


# The pool stakes what it has room for and queues the rest, which stays in custody
def test_stakelink_deposit_staked_in_part_queues_the_rest(eth_wallet, monkeypatch):
    d2 = "0xd2" + "0" * 62
    pages = {
        "txlist": [_tx(d2, 100, WALLET, _LINK, method='0x4000aea0')],
        "tokentx": [_link_leg(d2, WALLET, _POOL, 50 * 10 ** 18), _stlink_leg(d2, _POOL, WALLET, 30 * 10 ** 18)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    conversions, transfers = _conversions(data), _transfers(data)
    assert len(conversions) == 1 and conversions[0]['out_qty'] == conversions[0]['in_qty'] == Decimal('30')
    assert len(transfers) == 1 and transfers[0]['withdrawal'] == Decimal('20')
    assert transfers[0]['account'] == [1, 0, 1] and transfers[0]['fee'] == Decimal('0')
    assert transfers[0]['description'].startswith(f"{TransferMark.CUSTODY} stake.link PriorityPool: ")
    assert fetcher.skipped() == {}


def test_stakelink_deposit_returning_more_than_it_took_halts(eth_wallet, monkeypatch):
    d3 = "0xd3" + "0" * 62
    pages = {
        "txlist": [_tx(d3, 100, WALLET, _LINK, method='0x4000aea0')],
        "tokentx": [_link_leg(d3, WALLET, _POOL, 30 * 10 ** 18), _stlink_leg(d3, _POOL, WALLET, 31 * 10 ** 18)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _conversions(data) == [] and _transfers(data) == []
    assert any('stake.link deposit' in reason for reason in fetcher.skipped())


# A claim pays stLINK for queued LINK the pool staked since: the LINK comes back from the box and is converted, and
# what the event reports above it is the staking reward
def test_stakelink_claim_returns_principal_and_books_the_yield(eth_wallet, monkeypatch):
    d4 = "0xd4" + "0" * 62
    principal, paid = 74928200220833483861, 76573318953615973915
    pages = {
        "txlist": [_tx(d4, 100, WALLET, _POOL, method='0x5d4e6fb9', gas_used='90000')],
        "tokentx": [_stlink_leg(d4, _POOL, WALLET, paid)],
        "txlistinternal": [],
    }
    _stub_receipt(monkeypatch, [{'address': _STLINK, 'topics': ['0xddf252ad'], 'data': '0x'},
                                _claim_log(principal, paid)])
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert fetcher.skipped() == {}
    transfers = _transfers(data)
    assert len(transfers) == 1 and transfers[0]['account'] == [0, 1, 1]
    assert transfers[0]['withdrawal'] == Decimal('74.928200220833483861')
    assert transfers[0]['description'].startswith(f"{TransferMark.CUSTODY} stake.link PriorityPool: ")
    conversions = _conversions(data)
    assert len(conversions) == 1
    assert conversions[0]['out_qty'] == conversions[0]['in_qty'] == Decimal('74.928200220833483861')
    assert transfers[0]['timestamp'] == conversions[0]['timestamp'] - 1        # the LINK is back before it converts
    rewards = _payments(data, JSF.PAYMENT_STAKING_REWARD)
    assert len(rewards) == 1 and rewards[0]['amount'] == Decimal('1.645118732782490054')
    assert rewards[0]['description'] == 'stake.link PriorityPool'


def test_stakelink_claim_without_its_event_halts(eth_wallet, monkeypatch):
    d5 = "0xd5" + "0" * 62
    pages = {
        "txlist": [_tx(d5, 100, WALLET, _POOL, method='0x5d4e6fb9')],
        "tokentx": [_stlink_leg(d5, _POOL, WALLET, 5 * 10 ** 18)],
        "txlistinternal": [],
    }
    _stub_receipt(monkeypatch, [])
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _transfers(data) == [] and _conversions(data) == []
    assert any('ClaimLSDTokens' in reason for reason in fetcher.skipped())


def test_stakelink_claim_disagreeing_with_its_event_halts(eth_wallet, monkeypatch):
    d6 = "0xd6" + "0" * 62
    pages = {
        "txlist": [_tx(d6, 100, WALLET, _POOL, method='0x5d4e6fb9')],
        "tokentx": [_stlink_leg(d6, _POOL, WALLET, 5 * 10 ** 18)],
        "txlistinternal": [],
    }
    _stub_receipt(monkeypatch, [_claim_log(4 * 10 ** 18, 6 * 10 ** 18)])
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _transfers(data) == [] and _conversions(data) == []
    assert any('ClaimLSDTokens' in reason for reason in fetcher.skipped())


def test_bridge_send_is_emitted_as_a_pending_send_half(eth_wallet, monkeypatch):
    lifi = "0x1231deb6f5749ef6ce6943a275a1d3e7486f4eae"     # registered AGGREGATOR; a single leg -> a bridge
    e5 = "0xe5" + "0" * 62
    pages = {
        "txlist": [_tx(e5, 100, WALLET, lifi, value=2 * 10 ** 18, gas_used='120000')],   # send 2 ETH into the bridge
        "tokentx": [],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _swaps(data) == [] and _transfers(data) == []     # not a swap, not a plain transfer
    halves = _bridges(data)
    assert len(halves) == 1
    half = halves[0]
    assert half['qty'] == Decimal('2')                                 # the sending leg only
    assert half['symbol'] in _eth_symbol_ids(data)
    assert half['fee_qty'] == Decimal('120000') * Decimal('1000000000') / Decimal('10') ** 18   # gas rides the send
    # A pending half is an operation of its own kind and needs no mark, but it names the protocol it went through -
    # that is what lets the user recognize its counterpart among the candidates the matcher offers
    assert half['description'] == 'LI.FI Diamond (Jumper)'


# The ARRIVING leg of a cross-chain move is never recognized as such: nothing in it says what was sent from the other
# chain (or even whether the asset changed on the way), so it is imported as a plain incoming transfer - the same way a
# relayer-delivered arrival is - and the user pairs it with its pending sending half by hand.
# A LayerZero OFT (USDT0 and its kind) charges for delivering the message in native coin, sent to the very contract
# the asset is bridged through, in the same transaction. On-chain that is two assets leaving at once - and one asset
# out is what a crossing is, so without recognizing the fee every such send would halt the import.
def test_a_bridge_messaging_fee_is_charged_and_does_not_break_the_shape(eth_wallet, monkeypatch):
    usdt0 = "0x6c96de32cea08842dcc4058c14d3aaad7fa41dee"      # USDT0 OFT Adapter, a registered BRIDGE
    m1 = "0xb1" + "0" * 62
    pages = {
        "txlist": [_tx(m1, 100, WALLET, usdt0, value=31344835695747, gas_used='120000')],   # the LZ messaging fee
        "tokentx": [_token_tx(m1, 100, WALLET, usdt0, 5553699)],                            # 5.553699 USDC bridged
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert not fetcher.skipped()               # it must not halt on "two assets out"
    bridges = _bridges(data)
    assert len(bridges) == 1
    assert bridges[0]['symbol'] in _usdc_symbol_ids(data)
    assert bridges[0]['qty'] == Decimal('5.553699')           # what crosses is the token, whole
    assert _transfers(data) == []                             # the fee is not a movement of its own
    # ... it is charged with the gas, in the native coin, exactly as gas itself is
    gas = Decimal('120000') * Decimal('1000000000') / Decimal('10') ** 18
    assert bridges[0]['fee_qty'] == gas + Decimal('31344835695747') / Decimal('10') ** 18
    assert bridges[0]['fee_symbol'] in _eth_symbol_ids(data)
    assert bridges[0]['description'] == 'USDT0 OFT Adapter'


# Only what went to the bridge contract itself is its fee; native coin to anyone else is a movement of its own, and a
# transaction doing both is a shape nothing here may guess at - whether or not the wallet ALSO paid the bridge itself
# in the same transaction.
@pytest.mark.parametrize("wallet_to_bridge_value", [0, 31344835695747])
def test_native_coin_sent_elsewhere_is_not_taken_as_a_messaging_fee(wallet_to_bridge_value, eth_wallet, monkeypatch):
    usdt0 = "0x6c96de32cea08842dcc4058c14d3aaad7fa41dee"
    stranger = "0x2222222222222222222222222222222222222222"
    m2 = "0xb2" + "0" * 62
    pages = {
        "txlist": [_tx(m2, 100, WALLET, usdt0, value=wallet_to_bridge_value)],
        "tokentx": [_token_tx(m2, 100, WALLET, usdt0, 5553699)],
        "txlistinternal": [_internal_tx(m2, 100, WALLET, stranger, 31344835695747)],
        }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _bridges(data) == []
    assert any('stopped' in reason for reason in fetcher.skipped())


# The fee is quoted before the transaction runs, so the wallet has to cover it in full and the protocol refunds
# whatever it did not spend - a LayerZero OFT out of its ENDPOINT, which is not the adapter the asset was bridged
# through. Two addresses then take part in the native delta, which is what clears its net counterparty
# (_merge_counterparty), and judging the fee by that counterparty refused the send outright - halting the import of
# the very shape this rule exists to accept, and telling a refunded send apart from an unrefunded one by nothing that
# concerns the user.
def test_a_refunded_messaging_fee_is_still_recognized(eth_wallet, monkeypatch):
    usdt0 = "0x6c96de32cea08842dcc4058c14d3aaad7fa41dee"      # USDT0 OFT Adapter, a registered BRIDGE
    endpoint = "0x1a44076050125825900e736c501f859c50fe728c"   # LayerZero EndpointV2, which pays the refund back
    m4 = "0xb4" + "0" * 62
    pages = {
        "txlist": [_tx(m4, 100, WALLET, usdt0, value=23358479028892, gas_used='120000')],   # the quoted fee
        "tokentx": [_token_tx(m4, 100, WALLET, usdt0, 5553699)],                            # 5.553699 USDC bridged
        "txlistinternal": [_internal_tx(m4, 100, endpoint, WALLET, 15320000000)],           # ... its unspent part
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert not fetcher.skipped()               # it must not halt on "two assets out"
    bridges = _bridges(data)
    assert len(bridges) == 1
    assert bridges[0]['symbol'] in _usdc_symbol_ids(data)
    assert bridges[0]['qty'] == Decimal('5.553699')           # what crosses is the token, whole
    assert _transfers(data) == []                             # neither the fee nor its refund is a movement of its own
    # What is charged is the fee that was really paid - the quote net of what came back - together with the gas
    gas = Decimal('120000') * Decimal('1000000000') / Decimal('10') ** 18
    paid = (Decimal('23358479028892') - Decimal('15320000000')) / Decimal('10') ** 18
    assert bridges[0]['fee_qty'] == gas + paid
    assert bridges[0]['fee_symbol'] in _eth_symbol_ids(data)


def test_a_bridge_send_of_the_native_coin_alone_still_crosses(eth_wallet, monkeypatch):
    # The guard that keeps the fee rule from eating the asset: when native coin is all that left, it IS what crosses
    usdt0 = "0x6c96de32cea08842dcc4058c14d3aaad7fa41dee"
    m3 = "0xb3" + "0" * 62
    pages = {
        "txlist": [_tx(m3, 100, WALLET, usdt0, value=2 * 10 ** 17, gas_used='120000')],
        "tokentx": [], "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    bridges = _bridges(data)
    assert len(bridges) == 1
    assert bridges[0]['symbol'] in _eth_symbol_ids(data) and bridges[0]['qty'] == Decimal('0.2')


def test_bridge_receive_via_own_tx_is_emitted_as_a_plain_transfer(eth_wallet, monkeypatch):
    lifi = "0x1231deb6f5749ef6ce6943a275a1d3e7486f4eae"
    f6 = "0xf6" + "0" * 62
    pages = {
        "txlist": [_tx(f6, 100, WALLET, lifi, value=0, gas_used='90000', method='0xb61d27f6')],   # claim on dest chain
        "tokentx": [_token_tx(f6, 100, lifi, WALLET, 900 * 10 ** 6)],                             # receive 900 USDC
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _bridges(data) == []                                        # no pending half is created by an arrival
    transfers = _transfers(data)
    assert len(transfers) == 1 and transfers[0]['withdrawal'] == Decimal('900')
    assert transfers[0]['account'][0] == 0                              # incoming: the source account is unknown
    assert data.get(JSF.ASSET_PAYMENTS, []) == []                       # its own claim gas rides the leg it paid for
    assert transfers[0]['fee'] > Decimal('0')
    # ... and the transfer says that this is what it is, so the pending half it belongs to can be found by hand
    assert transfers[0]['description'].startswith(f"{TransferMark.BRIDGE} LI.FI Diamond (Jumper): ")


def test_reward_claim_is_booked_as_a_staking_reward(eth_wallet, monkeypatch):
    merkl = "0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae"     # registered as ProtocolCategory.REWARD
    d4 = "0xd4" + "0" * 62
    pages = {
        "txlist": [_tx(d4, 100, WALLET, merkl, value=0, method='0xb61d27f6')],   # claim ...
        "tokentx": [_token_tx(d4, 100, merkl, WALLET, 50 * 10 ** 6)],            # ... 50 USDC reward
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    rewards = [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_STAKING_REWARD]
    assert len(rewards) == 1 and rewards[0]['amount'] == Decimal('50')
    assert len(data[JSF.ASSET_PAYMENTS]) == 1                  # the claim's gas is a fee of it, not a second record
    assert rewards[0]['fee'] > Decimal('0') and rewards[0]['fee_account'] == 1
    assert rewards[0]['description'] == 'Merkl Distributor'
    assert _transfers(data) == [] and _swaps(data) == []


# One claim can pay out in several assets at once - a real Merkl claim delivered stkGHO and aEthUSDG together - so
# each received asset becomes a reward of its own instead of the whole claim halting the import.
def test_reward_claim_of_several_assets_pays_each_one(eth_wallet, monkeypatch):
    merkl = "0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae"
    other = "0x8888888888888888888888888888888888888888"
    d5 = "0xd5" + "0" * 62
    pages = {
        "txlist": [_tx(d5, 100, WALLET, merkl, value=0, method='0xb61d27f6')],
        "tokentx": [_token_tx(d5, 100, merkl, WALLET, 46 * 10 ** 6),
                    _token_tx(d5, 100, merkl, WALLET, 23 * 10 ** 6, contract=other, symbol='OTHER', name='Other')],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    rewards = [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_STAKING_REWARD]
    assert sorted(p['amount'] for p in rewards) == [Decimal('23'), Decimal('46')]
    assert len({p['symbol'] for p in rewards}) == 2                     # one payment per received asset
    # One gas row, two owners: it goes to the FIRST asset by id and the rule is what makes a re-import reproduce it
    assert [p.get('fee', Decimal('0')) > Decimal('0') for p in rewards] == [True, False]
    assert fetcher.skipped() == {}


# A distributor lets anyone submit the claim on a recipient's behalf, so the wallet that EARNED the reward may sign
# nothing and pay no gas - it appears only in the token leg, and 'txlist' doesn't return the transaction for it at
# all. Booked as the reward it is: the payer is a registered REWARD contract, which pays what the recipient earned
# whoever pressed the button. Without this it fell through to a plain incoming transfer - a leg nothing can ever
# settle, opened at a zero cost basis, with the income unrecognized.
def test_reward_claimed_for_the_wallet_by_somebody_else_is_still_a_reward(eth_wallet, monkeypatch):
    merkl = "0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae"     # registered as ProtocolCategory.REWARD
    d6 = "0xd6" + "0" * 62
    pages = {
        "txlist": [],                                        # the wallet is neither 'from' nor 'to' of the claim
        "tokentx": [_token_tx(d6, 100, merkl, WALLET, 13 * 10 ** 6)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    rewards = [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_STAKING_REWARD]
    assert len(rewards) == 1 and rewards[0]['amount'] == Decimal('13')
    assert rewards[0]['description'] == 'Merkl Distributor'   # read off the payer, the only thing that names it
    assert _transfers(data) == [] and _swaps(data) == []
    # No gas: the wallet signed nothing, so whoever did pays it on their own account
    assert not [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_GAS_FEE]
    assert fetcher.skipped() == {}


# A Merkl "(wrapped)" reward passes through the wallet within its claim and only the token it unwraps into stays.
# The wrapper is used by no operation, so it isn't put into the statement and the import asks nothing about it.
MERKL_DISTRIBUTOR = "0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae"
USDG_CONTRACT = "0xe343167631d89b6ffc58b88d6b7fb0228795491d"
USDG_WRAPPER = "0xdf464440fc5e93b44998c0a7444e5211efdf2b1e"
ZERO_ADDRESS = "0x" + "0" * 40


def _wrapped_claim(tx_hash, block, burned):
    return {"txlist": [_tx(tx_hash, block, WALLET, MERKL_DISTRIBUTOR, method='0x71ee95c0')],
            "tokentx": [_token_tx(tx_hash, block, MERKL_DISTRIBUTOR, WALLET, 7500780, contract=USDG_WRAPPER,
                                  symbol='USDG', name='Global Dollar (wrapped)'),
                        _token_tx(tx_hash, block, WALLET, ZERO_ADDRESS, burned, contract=USDG_WRAPPER,
                                  symbol='USDG', name='Global Dollar (wrapped)'),
                        _token_tx(tx_hash, block, USDG_WRAPPER, WALLET, burned, contract=USDG_CONTRACT,
                                  symbol='USDG', name='Global Dollar')]}


def _usdg_asset() -> int:
    creator = JalAssetCreator(PredefinedAsset.Crypto, 'Global Dollar')
    symbol_id = creator.add_symbol('USDG', 2, AssetLocation.ETH_BLOCKCHAIN)
    creator.add_identifier(symbol_id, SymbolId.ETH_ADDRESS, USDG_CONTRACT)
    return creator.commit().id()


def test_a_wrapper_passing_through_a_claim_is_not_imported(eth_wallet, monkeypatch):
    usdg = _usdg_asset()
    fetcher, data = _drive(eth_wallet, monkeypatch, _wrapped_claim("0xe1" + "0" * 62, 100, 7500780))

    addresses = [s.get('address') for a in data[JSF.ASSETS] for s in a[JSF.SYMBOLS]]
    assert USDG_WRAPPER not in addresses and USDG_CONTRACT in addresses
    rewards = _payments(data, JSF.PAYMENT_STAKING_REWARD)
    assert [p['amount'] for p in rewards] == [Decimal('7.50078')]

    asked = []
    monkeypatch.setattr(fetcher, "select_token_action", lambda asset, addressed, candidates: asked.append(addressed))
    fetcher.import_fetched()
    assert asked == []
    assert JalSymbol.find_by_identifier(SymbolId.ETH_ADDRESS, USDG_WRAPPER).id() == 0
    usdg_symbol = JalSymbol.find_by_identifier(SymbolId.ETH_ADDRESS, USDG_CONTRACT)
    assert usdg_symbol.asset().id() == usdg
    assert usdg_symbol.identifiers() == {SymbolId.ETH_ADDRESS: USDG_CONTRACT}


# ... while a wrapper that stays in the wallet is a holding and is still asked about
def test_a_wrapper_kept_by_the_wallet_is_imported(eth_wallet, monkeypatch):
    _usdg_asset()
    fetcher, data = _drive(eth_wallet, monkeypatch, _wrapped_claim("0xe2" + "0" * 62, 100, 7000000))

    addresses = [s.get('address') for a in data[JSF.ASSETS] for s in a[JSF.SYMBOLS]]
    assert USDG_WRAPPER in addresses
    rewards = _payments(data, JSF.PAYMENT_STAKING_REWARD)
    assert sorted(p['amount'] for p in rewards) == [Decimal('0.50078'), Decimal('7')]


# ... but only when the payer is a registered REWARD contract. An unknown address pushing a token into the wallet is
# an ordinary receive (or an airdrop), and it must keep landing as the plain transfer it always was.
def test_an_unregistered_payer_is_still_a_plain_incoming_transfer(eth_wallet, monkeypatch):
    stranger = "0x7777777777777777777777777777777777777777"
    d7 = "0xd7" + "0" * 62
    pages = {
        "txlist": [],
        "tokentx": [_token_tx(d7, 100, stranger, WALLET, 13 * 10 ** 6)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert not [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_STAKING_REWARD]
    transfers = _transfers(data)
    assert len(transfers) == 1 and transfers[0]['withdrawal'] == Decimal('13')
    assert transfers[0]['account'][0] == 0                              # incoming: the source account is unknown


# One asset reaching the wallet from TWO senders in a single transaction nets into one delta whose counterparty is
# cleared (see _merge_counterparty), so nothing names the payer any more - and a claim whose payer can't be named is
# left as the transfer it was imported as rather than guessed at.
def test_a_cleared_counterparty_is_not_read_as_a_reward(eth_wallet, monkeypatch):
    merkl = "0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae"
    somebody = "0x6666666666666666666666666666666666666666"
    d8 = "0xd8" + "0" * 62
    pages = {
        "txlist": [],
        "tokentx": [_token_tx(d8, 100, merkl, WALLET, 13 * 10 ** 6),        # same token, two senders
                    _token_tx(d8, 100, somebody, WALLET, 7 * 10 ** 6)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert not [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_STAKING_REWARD]
    transfers = _transfers(data)
    assert len(transfers) == 1 and transfers[0]['withdrawal'] == Decimal('20')   # the netted arrival


# A reward token nobody has ever heard of must not be quarantined as spam when a REGISTERED distributor paid it: the
# wallet signed nothing, so signing can't be what vouches for it, and without this the claim imports as nothing at
# all. The same rule that keeps a gasless swap's thinly-priced leg out of the blacklist (see _token_leg).
def test_an_unknown_token_from_a_registered_distributor_is_not_quarantined(eth_wallet, monkeypatch):
    merkl = "0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae"
    obscure = "0x9999999999999999999999999999999999999999"
    d9 = "0xd9" + "0" * 62
    pages = {
        "txlist": [],
        "tokentx": [_token_tx(d9, 100, merkl, WALLET, 5 * 10 ** 6,
                              contract=obscure, symbol='OBSCURE', name='Obscure reward')],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    rewards = [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_STAKING_REWARD]
    assert len(rewards) == 1 and rewards[0]['amount'] == Decimal('5')


# ----------------------------------------------------------------------------------------------------------------------
def test_is_evm_address_accepts_valid_and_rejects_malformed():
    assert is_evm_address(WALLET)
    assert is_evm_address("0xA0b86991c6218B36c1d19D4a2e9Eb0cE3606eB48")   # checksummed casing is accepted
    assert not is_evm_address("")
    assert not is_evm_address("0x123")                                    # too short
    assert not is_evm_address("1111111111111111111111111111111111111111")  # missing 0x
    assert not is_evm_address("0xZZZ6991c6218b36c1d19d4a2e9eb0ce3606eb48")  # non-hex


def test_counterparty_note_only_for_unknown_addresses(fetcher, eth_wallet):
    fetcher._account = eth_wallet
    external = "0x2222222222222222222222222222222222222222"
    # An outside counterparty is recorded, sender first, so the user can identify it
    assert fetcher._counterparty_note({'from': WALLET, 'to': external}) == f"{WALLET} → {external}"
    assert fetcher._counterparty_note({'from': external, 'to': WALLET}) == f"{external} → {WALLET}"


def test_counterparty_note_empty_between_known_wallets(fetcher, eth_wallet):
    # A second wallet the user owns: a transfer between two known accounts needs no address note
    other = "0x5555555555555555555555555555555555555555"
    JalAccountCreator(currency_id=2, number='', name='ETH wallet 2', investing=1, organization=1,
                      account_type=PredefinedAccountType.Wallet, address=other,
                      chain=AssetLocation.ETH_BLOCKCHAIN).commit()
    fetcher._account = eth_wallet
    assert fetcher._counterparty_note({'from': WALLET, 'to': other}) == ''
    assert fetcher._counterparty_note({'from': other, 'to': WALLET}) == ''


# ----------------------------------------------------------------------------------------------------------------------
# A counterparty that is another wallet of the user's own is filled in as the far account of the transfer instead of
# being left unknown for the user to pick.
OTHER_WALLET = "0x5555555555555555555555555555555555555555"


def _own_wallet(address, name='ETH wallet 2', chain=AssetLocation.ETH_BLOCKCHAIN):
    return JalAccountCreator(currency_id=2, number='', name=name, investing=1, organization=1,
                             account_type=PredefinedAccountType.Wallet, address=address, chain=chain).commit()


def test_own_counterparty_is_resolved_into_the_transfer(eth_wallet, monkeypatch):
    other = _own_wallet(OTHER_WALLET)
    pages = {"txlist": [_tx('0x01', 100, WALLET, OTHER_WALLET, value=10 ** 18)]}
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)
    transfer = _transfers(data)[0]
    assert transfer['account'][0] == 1                                        # sent by the fetched wallet
    assert fetcher.mapped_id(JSF.ACCOUNTS, transfer['account'][1]) == other.id()   # ... to the wallet it went to
    assert transfer['account'].count(0) == 0
    assert transfer.get('description', '') == ''       # both ends are already known, the address note is noise


def test_counterparty_on_another_chain_is_not_resolved(eth_wallet, monkeypatch):
    # One EVM address is commonly registered once per chain. A transfer on Ethereum must never be booked onto the
    # Arbitrum account of the same address - the assets stay on the chain the transfer happened on.
    _own_wallet(OTHER_WALLET, name='ARB wallet', chain=AssetLocation.ARB_BLOCKCHAIN)
    pages = {"txlist": [_tx('0x01', 100, WALLET, OTHER_WALLET, value=10 ** 18)]}
    _fetcher, data = _drive(eth_wallet, monkeypatch, pages)
    assert _transfers(data)[0]['account'].count(0) == 1


def test_counterparty_of_a_netted_movement_is_left_unresolved(eth_wallet, monkeypatch):
    # The wallet's delta for an asset is a NET amount. When several addresses formed it, no single one of them
    # describes the transfer that is emitted, so none is put on it and the import asks as it always did.
    _own_wallet(OTHER_WALLET)
    external = "0x2222222222222222222222222222222222222222"
    pages = {"txlist": [_tx('0x01', 100, WALLET, OTHER_WALLET, value=3 * 10 ** 18)],
             "txlistinternal": [_internal_tx('0x01', 100, external, WALLET, 10 ** 18)]}
    _fetcher, data = _drive(eth_wallet, monkeypatch, pages)
    assert len(_transfers(data)) == 1                    # one netted ETH movement of 2 ETH
    assert _transfers(data)[0]['withdrawal'] == Decimal('2')
    assert _transfers(data)[0]['account'].count(0) == 1
    # ... and with no single counterparty there is no address to keep either
    assert 'counterparty_address' not in _transfers(data)[0]


# ----------------------------------------------------------------------------------------------------------------------
# An end with no account keeps the ADDRESS the transaction named for it. That address is what settles the leg later
# on - exactly, and without a second record of the movement having to exist at all.
def test_an_unresolved_counterparty_is_kept_as_an_address(eth_wallet, monkeypatch):
    external = "0x2222222222222222222222222222222222222222"
    pages = {"txlist": [_tx('0x01', 100, WALLET, external.upper(), value=10 ** 18)]}
    _fetcher, data = _drive(eth_wallet, monkeypatch, pages)
    transfer = _transfers(data)[0]
    assert transfer['account'][1] == 0                          # the destination is an address JAL has no account for
    assert transfer['counterparty_address'] == external         # ... kept as the chain stores it, case and all


def test_a_resolved_counterparty_leaves_no_address_to_settle(eth_wallet, monkeypatch):
    _own_wallet(OTHER_WALLET)
    pages = {"txlist": [_tx('0x01', 100, WALLET, OTHER_WALLET, value=10 ** 18)]}
    _fetcher, data = _drive(eth_wallet, monkeypatch, pages)
    assert 'counterparty_address' not in _transfers(data)[0]    # both ends are accounts, so no end is an address


def test_the_wallets_own_address_is_not_kept_as_a_counterparty(eth_wallet, monkeypatch):
    # A transaction paying the address it was sent from names no counterparty at all. Keeping that address would
    # leave a leg waiting to be settled with the very account it already stands on.
    pages = {"txlist": [_tx('0x01', 100, WALLET, WALLET, value=10 ** 18)]}
    _fetcher, data = _drive(eth_wallet, monkeypatch, pages)
    for transfer in _transfers(data):
        assert 'counterparty_address' not in transfer


# ----------------------------------------------------------------------------------------------------------------------
# The wallet-picker dialog that replaced the single-account selection: a checkbox per wallet plus an "all" checkbox
# that selects or clears the whole list, so any subset of a chain's wallets can be fetched in one run.
class _FakeWallet:
    def __init__(self, wid, name, address):
        self._id, self._name, self._address = wid, name, address
    def id(self):
        return self._id
    def name(self):
        return self._name
    def address(self):
        return self._address


def _wallet_dialog(prepare_db):
    from PySide6.QtCore import Qt
    from jal.net.chain_fetchers.fetchers import WalletSelectDialog
    wallets = [_FakeWallet(1, 'w1', '0xaaa'), _FakeWallet(2, 'w2', '0xbbb'), _FakeWallet(3, 'w3', '0xccc')]
    return WalletSelectDialog('Ethereum', wallets), Qt


def test_wallet_dialog_defaults_to_all_checked(prepare_db):
    dialog, Qt = _wallet_dialog(prepare_db)
    assert dialog.selected_ids() == [1, 2, 3]                 # everything is checked by default
    assert dialog.wallets.all.checkState() == Qt.Checked


def test_wallet_dialog_unchecking_one_partially_checks_all(prepare_db):
    dialog, Qt = _wallet_dialog(prepare_db)
    dialog.wallets.tree.topLevelItem(1).setCheckState(0, Qt.Unchecked)
    assert dialog.selected_ids() == [1, 3]
    assert dialog.wallets.all.checkState() == Qt.PartiallyChecked    # a mixed selection shows as partially checked


def _click_all(dialog):
    # Reproduces a real click: 'pressed' captures the pre-click state, then 'clicked' acts on it
    dialog.wallets._on_all_pressed()
    dialog.wallets._on_all_clicked(False)


def test_wallet_dialog_all_checkbox_clears_and_restores(prepare_db):
    dialog, Qt = _wallet_dialog(prepare_db)   # starts fully checked
    _click_all(dialog)                        # a click on a full selection clears everything
    assert dialog.selected_ids() == []
    _click_all(dialog)                        # and the next click checks everything again
    assert dialog.selected_ids() == [1, 2, 3]


def test_wallet_dialog_all_checkbox_from_partial_checks_everything(prepare_db):
    dialog, Qt = _wallet_dialog(prepare_db)
    dialog.wallets.tree.topLevelItem(0).setCheckState(0, Qt.Unchecked)   # partial selection
    assert dialog.wallets.all.checkState() == Qt.PartiallyChecked
    _click_all(dialog)                                 # clicking "all" from partial checks every wallet
    assert dialog.selected_ids() == [1, 2, 3]


# ----------------------------------------------------------------------------------------------------------------------
# The other direction of the same bridge, which is NOT the same contract. USD₮0 is the omnichain token itself on the
# L2, so the send BURNS it - the asset leg names the zero address and no protocol at all. What identifies the crossing
# is the transaction's own destination: the OFT contract the wallet called, which is also what it pays the LayerZero
# messaging fee to. (Being an L2 shares no addresses with L1 - and the registry is keyed by chain AND address anyway.)
def test_a_burn_send_on_the_l2_is_a_crossing_not_two_transfers(arb_wallet, monkeypatch):
    oft = "0x14e4a1b13bf7f943c8ff7c51fb60fa964a298d92"      # USDT0 OFT on Arbitrum, a registered BRIDGE
    zero = "0x0000000000000000000000000000000000000000"
    b1 = "0xc1" + "0" * 62
    pages = {
        "txlist": [_tx(b1, 100, ARB_WALLET, oft, value=193521415647447, gas_used='120000')],   # the LZ fee ...
        "tokentx": [_token_tx(b1, 100, ARB_WALLET, zero, 11365836072)],   # ... and the burn of what crosses
        "txlistinternal": [],
    }
    fetcher, data = _drive_arb(arb_wallet, monkeypatch, pages)

    assert not fetcher.skipped()
    halves = _bridges(data)
    assert len(halves) == 1
    assert halves[0]['qty'] == Decimal('11365.836072')      # the burnt amount is what crossed
    assert halves[0]['description'] == 'USDT0 OFT'
    assert _transfers(data) == []                            # neither leg is a transfer of its own
    # The fee went to the OFT contract, so it is charged with the gas rather than counted as a second asset leaving
    gas = Decimal('120000') * Decimal('1000000000') / Decimal('10') ** 18
    assert halves[0]['fee_qty'] == gas + Decimal('193521415647447') / Decimal('10') ** 18


# ----------------------------------------------------------------------------------------------------------------------
# Chainlink CCIP (what app.aave.com bridges GHO with) charges its fee IN THE TOKEN BEING BRIDGED, and pays it to the
# OnRamp rather than to the Router the wallet called - so one send moves the same token twice, to two addresses, and
# neither of them is the contract the transaction names. Both legs are the wallet's own outflow of ONE asset, so they
# net into the single asset out that a crossing is and no messaging-fee rule is needed here: what leaves stays
# slightly larger than what arrives, and a matched Bridge accounts for that difference as its in-kind fee.
def test_a_ccip_send_pays_its_fee_in_the_bridged_token_and_still_crosses(eth_wallet, monkeypatch):
    router = "0x80226fc0ee2b096224eeac085bb9a8cba1146f7d"    # Chainlink CCIP Router on Ethereum, a registered BRIDGE
    pool = "0x06179f7c1be40863405f374e7f5f8806c728660a"      # the token pool that takes what crosses ...
    onramp = "0x913814782144864e523c3fdb78e3ca25d2c2aeca"    # ... and the OnRamp that is paid the fee
    c1 = "0xcc" + "0" * 62
    pages = {
        "txlist": [_tx(c1, 100, WALLET, router, value=0, gas_used='120000', method='0x96f4e9f9')],   # ccipSend()
        "tokentx": [_token_tx(c1, 100, WALLET, pool, 48100476931),      # what crosses ...
                    _token_tx(c1, 100, WALLET, onramp, 523068)],        # ... and the CCIP fee, in the same token
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert not fetcher.skipped()                  # two legs of one token are not "two assets out"
    halves = _bridges(data)
    assert len(halves) == 1
    assert halves[0]['symbol'] in _usdc_symbol_ids(data)
    # The fee is part of what was sent - it is deducted on the way, not before - so the half carries both legs and
    # the arrival, when it is matched in, is what makes the difference an in-kind fee
    assert halves[0]['qty'] == Decimal('48100.476931') + Decimal('0.523068')
    assert halves[0]['fee_qty'] == Decimal('120000') * Decimal('1000000000') / Decimal('10') ** 18   # gas alone
    assert halves[0]['fee_symbol'] in _eth_symbol_ids(data)
    assert halves[0]['description'] == 'Chainlink CCIP Router'
    assert _transfers(data) == [] and _swaps(data) == []    # neither leg is a movement of its own


# The Arbitrum Router is a different address, and the same send shape goes through it - with the fee going to an
# OnRamp that CCIP has already replaced once (EVM2EVMOnRamp -> OnRamp) while the Router stayed put. That is why the
# registry names the Router the wallet calls rather than any contract the token actually reaches.
def test_the_ccip_routers_are_one_entry_per_chain(arb_wallet, monkeypatch):
    eth_router = "0x80226fc0ee2b096224eeac085bb9a8cba1146f7d"
    arb_router = "0x141fa059441e0ca23ce184b6a78bafd2a517dde8"
    assert protocol_category(AssetLocation.ETH_BLOCKCHAIN, eth_router) == ProtocolCategory.BRIDGE
    assert protocol_category(AssetLocation.ARB_BLOCKCHAIN, eth_router) is None
    assert protocol_category(AssetLocation.ARB_BLOCKCHAIN, arb_router) == ProtocolCategory.BRIDGE
    assert protocol_category(AssetLocation.ETH_BLOCKCHAIN, arb_router) is None
    # The Ethereum USDT0 adapter address must NOT be recognized on the L2 either - one address on the wrong chain is
    # a different contract, and classifying by it would book somebody else's contract as a bridge
    adapter = "0x6c96de32cea08842dcc4058c14d3aaad7fa41dee"
    assert protocol_category(AssetLocation.ETH_BLOCKCHAIN, adapter) == ProtocolCategory.BRIDGE
    assert protocol_category(AssetLocation.ARB_BLOCKCHAIN, adapter) is None
    oft = "0x14e4a1b13bf7f943c8ff7c51fb60fa964a298d92"
    assert protocol_category(AssetLocation.ARB_BLOCKCHAIN, oft) == ProtocolCategory.BRIDGE
    assert protocol_category(AssetLocation.ETH_BLOCKCHAIN, oft) is None

    pool = "0xb94ab28c6869466a46a42aba834ca2b3cecca5eb"      # the Arbitrum token pool ...
    onramp = "0x76a443768a5e3b8d1aed0105fc250877841deb40"    # ... and the lane's OnRamp of 2026
    c2 = "0xcd" + "0" * 62
    pages = {
        "txlist": [_tx(c2, 100, ARB_WALLET, arb_router, value=0, gas_used='120000', method='0x96f4e9f9')],
        "tokentx": [_token_tx(c2, 100, ARB_WALLET, pool, 48300778335),
                    _token_tx(c2, 100, ARB_WALLET, onramp, 1685806)],
        "txlistinternal": [],
    }
    fetcher, data = _drive_arb(arb_wallet, monkeypatch, pages)

    assert not fetcher.skipped()
    halves = _bridges(data)
    assert len(halves) == 1
    assert halves[0]['qty'] == Decimal('48300.778335') + Decimal('1.685806')
    assert halves[0]['description'] == 'Chainlink CCIP Router'
    assert _transfers(data) == []


# The arriving side of a CCIP crossing is not a registry case at all: the OffRamp submits that transaction, so the
# wallet is neither its 'from' nor its 'to' and there is no interacted-with contract to look up. It lands as a plain
# incoming transfer - unmarked, because nothing in it even says a bridge was involved - and the user pairs it with
# its pending half by hand.
def test_a_ccip_arrival_is_an_unmarked_incoming_transfer(eth_wallet, monkeypatch):
    pool = "0x06179f7c1be40863405f374e7f5f8806c728660a"
    c3 = "0xce" + "0" * 62
    pages = {
        "txlist": [],                                                    # the wallet signed nothing here
        "tokentx": [_token_tx(c3, 100, pool, WALLET, 48300778335)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _bridges(data) == [] and _swaps(data) == []
    transfers = _transfers(data)
    assert len(transfers) == 1 and transfers[0]['withdrawal'] == Decimal('48300.778335')
    assert transfers[0]['account'][0] == 0                               # incoming: the source account is unknown
    assert TransferMark.BRIDGE not in transfers[0]['description']


# ----------------------------------------------------------------------------------------------------------------------
# The block window every 'account' query asks for. This is the one part of the query the recorded-fixture tests above
# can never catch: they replace _get_pages outright, so the parameters it builds are never looked at - and a wrong
# 'endblock' does not fail, it returns an EMPTY answer that reads exactly like an exhausted history.
def _capture_query(monkeypatch, answer):
    from jal.net.chain_fetchers import evm as evm_module
    captured = []

    class _FakeRequest:
        GET = evm_module.WebRequest.GET
        json = evm_module.WebRequest.json

        def __init__(self, operation, url, params=None, **kwargs):
            captured.append(params)

        @staticmethod
        def data():
            return json.dumps(answer)

    monkeypatch.setattr(evm_module, "WebRequest", _FakeRequest)
    monkeypatch.setattr(evm_module.EVMFetcher, "_wait_for", staticmethod(lambda request: None))
    monkeypatch.setattr(evm_module.EVMFetcher, "_report_page", lambda self: None)
    return captured


# The window must reach above the height of every chain the fetcher reads
def test_block_window_reaches_above_every_supported_chain_height(eth_wallet, monkeypatch):
    captured = _capture_query(monkeypatch, {"status": "1", "message": "OK", "result": []})
    fetcher = EthereumFetcher()
    fetcher._account = eth_wallet
    fetcher._get_pages("txlist", 25000000)

    assert captured, "the query was never built"
    assert int(captured[0]["endblock"]) > 10 ** 11
    assert int(captured[0]["startblock"]) == 25000000


# 'latest' would be the honest way to say "no upper bound", and Etherscan does accept it - but Routescan, which serves
# Avalanche through the same code path, rejects the whole request with "Invalid querystring request". The bound is
# therefore numeric, and this pins that down so it is not "tidied up" into a string later.
def test_block_window_is_numeric_because_routescan_refuses_latest(eth_wallet, monkeypatch):
    captured = _capture_query(monkeypatch, {"status": "1", "message": "OK", "result": []})
    fetcher = EthereumFetcher()
    fetcher._account = eth_wallet
    fetcher._get_pages("txlist", 1)

    assert str(captured[0]["endblock"]).isdigit()


# An empty history is still a legitimate answer, and it has to stay distinguishable from an error: _get_pages returns
# no records and does NOT raise. What made the old bug so quiet is exactly this - the provider's answer was correct
# for the window it was asked about, and only the window was wrong.
def test_no_transactions_is_an_empty_history_and_not_an_error(eth_wallet, monkeypatch):
    _capture_query(monkeypatch, {"status": "0", "message": "No transactions found", "result": []})
    fetcher = EthereumFetcher()
    fetcher._account = eth_wallet

    assert fetcher._get_pages("txlist", 25000000) == []


# ----------------------------------------------------------------------------------------------------------------------
# WHAT AN OPERATION SAYS ABOUT WHERE IT HAPPENED.
#
# Every operation a registered contract produces is described by the protocol's BARE name and nothing around it. The
# name is data - it is a proper name, untranslated, and it is what a reader looks the venue up by (protocol_names(),
# JalAccount stake boxes, the pending-transfer report). A sentence around it would be localized, so the two ends of
# one movement would be filed under two different headings. The marks a transfer carries are the one exception: they
# state what the user still has to DO, and they carry the bare name inside themselves (see TransferMark).
def test_the_protocol_note_is_the_bare_name_in_every_shape(eth_wallet, monkeypatch):
    aave = "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2"       # LENDING
    lifi = "0x1231deb6f5749ef6ce6943a275a1d3e7486f4eae"       # AGGREGATOR
    n1, n2, n3 = ("0xe1" + "0" * 62), ("0xe2" + "0" * 62), ("0xe3" + "0" * 62)
    pages = {
        "txlist": [_tx(n1, 100, WALLET, aave, value=10 ** 18),        # supply 1 ETH -> a conversion
                   _tx(n2, 101, WALLET, lifi, value=2 * 10 ** 18),    # send 2 ETH into a bridge -> a pending half
                   _tx(n3, 102, WALLET, aave, value=0, method='0xb61d27f6')],   # a payout -> a reward
        "tokentx": [_token_tx(n1, 100, aave, WALLET, 1000 * 10 ** 6),
                    _token_tx(n3, 102, aave, WALLET, 7 * 10 ** 6)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    rewards = [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_STAKING_REWARD]
    assert _conversions(data)[0]['description'] == 'Aave v3 Pool'
    assert _bridges(data)[0]['description'] == 'LI.FI Diamond (Jumper)'
    assert rewards[0]['description'] == 'Aave v3 Pool'
    assert fetcher.skipped() == {}


# ----------------------------------------------------------------------------------------------------------------------
# WHAT A TRANSACTION THAT MOVED NOTHING SAYS ABOUT ITSELF.
#
# Its gas is the whole of what it cost, and the note is the CALL it paid for, written the way the chain states it.
# Untranslated: a method and a protocol are proper names, and what kind of event it was lives in the event field, not
# in the text. The contract is named after the '@' only where nothing else records it.
_APPROVE_SELECTOR = '0x095ea7b3'
_AAVE_POOL = "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2"
_SAFETY_MODULE = "0x1a88df1cfe15af22b3c4c783d4e6f7f9e0c1885d"
_CCIP_ROUTER = "0x80226fc0ee2b096224eeac085bb9a8cba1146f7d"
_UNKNOWN_TOKEN = "0x7777777777777777777777777777777777777777"


def _approve_data(spender: str) -> str:
    return _APPROVE_SELECTOR + '0' * 24 + spender[2:] + 'f' * 64     # approve(spender, 2^256-1)


# Makes the token an asset JAL holds, which is the condition _gas_subject() stores an approval's subject under
def _hold_token(address: str, symbol: str = 'USDC', name: str = 'USD Coin') -> None:
    creator = JalAssetCreator(PredefinedAsset.Crypto, name)
    symbol_id = creator.add_symbol(symbol, 2, AssetLocation.ETH_BLOCKCHAIN)
    creator.add_identifier(symbol_id, SymbolId.ETH_ADDRESS, address)
    creator.commit()


# Drives one gas-only transaction and returns the payment it produced.
def _gas_only(eth_wallet, monkeypatch, tx) -> dict:
    _fetcher, data = _drive(eth_wallet, monkeypatch, {"txlist": [tx], "tokentx": [], "txlistinternal": []})
    gas = [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_GAS_FEE]
    assert len(gas) == 1
    return gas[0]


# An approval names WHO was granted the right - the first argument of approve(), which no other field records. The
# token it was granted over is the subject, and is left out of the note exactly when the subject holds it.
def test_an_approval_names_the_spender(eth_wallet, monkeypatch):
    n = "0xf1" + "0" * 62
    _hold_token(USDC_CONTRACT)
    payment = _gas_only(eth_wallet, monkeypatch,
                        _tx(n, 100, WALLET, USDC_CONTRACT, method=_APPROVE_SELECTOR,
                            data=_approve_data(_CCIP_ROUTER)))
    assert payment['description'] == 'approve(Chainlink CCIP Router)'
    assert payment['event'] == JSF.EVENT_AUTHORIZATION


# A spender the registry doesn't hold is named by its address - it is still the fact of the matter
def test_an_approval_to_an_unregistered_spender_names_its_address(eth_wallet, monkeypatch):
    n = "0xf2" + "0" * 62
    stranger = "0x8888888888888888888888888888888888888888"
    _hold_token(USDC_CONTRACT)
    payment = _gas_only(eth_wallet, monkeypatch,
                        _tx(n, 100, WALLET, USDC_CONTRACT, method=_APPROVE_SELECTOR, data=_approve_data(stranger)))
    assert payment['description'] == f'approve({stranger})'


# ... and when the TOKEN is one JAL doesn't hold, no subject can be stored for it - so the note carries its address
# instead, and the record of what was approved stays complete without the token entering the asset list.
def test_an_approval_of_an_unknown_token_keeps_the_token_address_in_the_note(eth_wallet, monkeypatch):
    n = "0xf3" + "0" * 62
    payment = _gas_only(eth_wallet, monkeypatch,
                        _tx(n, 100, WALLET, _UNKNOWN_TOKEN, method=_APPROVE_SELECTOR,
                            data=_approve_data(_CCIP_ROUTER)))
    assert payment['description'] == f'approve(Chainlink CCIP Router) @ {_UNKNOWN_TOKEN}'
    assert 'subject' not in payment


# Any other call is named by its method and the contract it was made against
def test_a_contract_call_names_the_method_and_the_protocol(eth_wallet, monkeypatch):
    n = "0xf4" + "0" * 62
    payment = _gas_only(eth_wallet, monkeypatch,
                        _tx(n, 100, WALLET, _SAFETY_MODULE, method='0x69328dec', function='cooldown()'))
    assert payment['description'] == 'cooldown() @ Aave Safety Module (stkGHO)'


# A contract the provider has no ABI for decodes to no method name, and the bare selector is what is left to say
def test_a_call_with_no_decoded_name_keeps_the_selector(eth_wallet, monkeypatch):
    n = "0xf5" + "0" * 62
    payment = _gas_only(eth_wallet, monkeypatch, _tx(n, 100, WALLET, _AAVE_POOL, method='0x0193b9fc'))
    assert payment['description'] == '0x0193b9fc @ Aave v3 Pool'


# 'functionName' is free text from outside that lands in a note and decides an event, so only what a method name can
# actually be is taken from it
def test_a_method_name_that_is_not_one_is_refused(eth_wallet, monkeypatch):
    n = "0xf6" + "0" * 62
    payment = _gas_only(eth_wallet, monkeypatch,
                        _tx(n, 100, WALLET, _AAVE_POOL, method='0x0193b9fc', function='drop table x; --(uint256)'))
    assert payment['description'] == '0x0193b9fc @ Aave v3 Pool'


# A transaction carrying no call data at all has nothing but the address it went to
def test_a_call_with_no_data_names_only_where_it_went(eth_wallet, monkeypatch):
    n = "0xf7" + "0" * 62
    stranger = "0x8888888888888888888888888888888888888888"
    payment = _gas_only(eth_wallet, monkeypatch, _tx(n, 100, WALLET, stranger, gas_used='30000'))
    assert payment['description'] == stranger
    assert payment['event'] == JSF.EVENT_CONTRACT_CALL


# A reverted transaction is described by what it TRIED to do - that it failed is the event, not the sentence
def test_a_failed_transaction_still_says_what_it_tried(eth_wallet, monkeypatch):
    n = "0xf8" + "0" * 62
    payment = _gas_only(eth_wallet, monkeypatch,
                        _tx(n, 100, WALLET, _AAVE_POOL, method='0x617ba037', function='supply(address asset)',
                            is_error='1'))
    assert payment['description'] == 'supply() @ Aave v3 Pool'
    assert payment['event'] == JSF.EVENT_FAILED


# ----------------------------------------------------------------------------------------------------------------------
# ... AND WHAT KIND OF EVENT IT WAS.
#
# The event is the queryable half of the record - it becomes the chain action's subtype - so it is read from the
# method name through a curated table, never from the note. A name the table doesn't hold stays the generic value.
def test_an_operator_toggle_is_an_authorization(eth_wallet, monkeypatch):
    n = "0xf9" + "0" * 62     # a right granted by a call the approve() selector knows nothing about
    payment = _gas_only(eth_wallet, monkeypatch,
                        _tx(n, 100, WALLET, _AAVE_POOL, method='0x1a1e3a5d', function='toggleOperator(address,bool)'))
    assert payment['event'] == JSF.EVENT_AUTHORIZATION
    assert payment['description'] == 'toggleOperator() @ Aave v3 Pool'


# A lifecycle command on a position: it moves nothing by itself, it only starts a clock
def test_a_cooldown_is_a_position_command(eth_wallet, monkeypatch):
    n = "0xfa" + "0" * 62
    payment = _gas_only(eth_wallet, monkeypatch,
                        _tx(n, 100, WALLET, _SAFETY_MODULE, method='0x69328dec', function='cooldown()'))
    assert payment['event'] == JSF.EVENT_POSITION_COMMAND


# A claim that reached this branch moved nothing, which is what makes it a no-op: it claimed zero. (A claim that DID
# pay out never gets here - it is a reward, and its gas is a fee of that reward.)
def test_a_claim_that_moved_nothing_is_a_no_op(eth_wallet, monkeypatch):
    n = "0xfb" + "0" * 62
    merkl = "0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae"
    payment = _gas_only(eth_wallet, monkeypatch,
                        _tx(n, 100, WALLET, merkl, method='0x2f52ebb7', function='claim(address[],address[])'))
    assert payment['event'] == JSF.EVENT_NO_OP
    assert payment['description'] == 'claim() @ Merkl Distributor'


# A method the table doesn't hold is not guessed at
def test_an_unknown_method_stays_a_contract_call(eth_wallet, monkeypatch):
    n = "0xfc" + "0" * 62
    payment = _gas_only(eth_wallet, monkeypatch,
                        _tx(n, 100, WALLET, _AAVE_POOL, method='0xa415bcad', function='borrow(address,uint256)'))
    assert payment['event'] == JSF.EVENT_CONTRACT_CALL


# A revert is what the transaction IS, whatever the method it called says it was trying to do
def test_a_reverted_position_command_is_a_failed_transaction(eth_wallet, monkeypatch):
    n = "0xfd" + "0" * 62
    payment = _gas_only(eth_wallet, monkeypatch,
                        _tx(n, 100, WALLET, _SAFETY_MODULE, method='0x69328dec', function='cooldown()',
                            is_error='1'))
    assert payment['event'] == JSF.EVENT_FAILED


# ----------------------------------------------------------------------------------------------------------------------
# LENDING INTEREST SETTLED BY A TRANSFER. An aToken that is transferred mints what its holder accrued in an event of
# its own, in the same transaction. Netted with the movement it would hide in it - so it is taken out first and
# recorded as lending interest.
A_TOKEN = "0x23878914efe38d27c4d67ab83ed1b93a74d4086a"
ZERO = "0x0000000000000000000000000000000000000000"


def _a_token(rebasing=True):
    from jal.constants import AssetData
    from jal.db.db import JalDB
    creator = JalAssetCreator(PredefinedAsset.Crypto, 'Aave Ethereum USDT')
    symbol_id = creator.add_symbol('aEthUSDT', 2, AssetLocation.ETH_BLOCKCHAIN)
    creator.add_identifier(symbol_id, SymbolId.ETH_ADDRESS, A_TOKEN)
    asset = creator.commit()
    marks = {AssetData.Protocol: 'Aave v3'}
    if rebasing:
        marks[AssetData.Rebasing] = '1'
    for datatype, value in marks.items():
        JalDB()._exec("INSERT OR REPLACE INTO asset_data(asset_id, datatype, value) VALUES(:a, :dt, :v)",
                      [(":a", asset.id()), (":dt", datatype), (":v", value)], commit=True)
    asset.invalidate_cache()


def _a_token_tx(tx_hash, frm, to, value):
    return _token_tx(tx_hash, 100, frm, to, value, contract=A_TOKEN, symbol='aEthUSDT', name='Aave Ethereum USDT')


def _interest(data) -> list:
    return [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_LENDING_INTEREST]


def _a_token_symbol_ids(data) -> list:
    return [s['id'] for a in data[JSF.ASSETS] for s in a[JSF.SYMBOLS] if s['symbol'] == 'aEthUSDT']


# A reward claim paid in the aToken: the claim is the amount the distributor sent, the mint beside it is interest
def test_interest_minted_beside_a_reward_claim_is_not_part_of_the_reward(eth_wallet, monkeypatch):
    _a_token()
    merkl = "0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae"
    e1 = "0xe1" + "0" * 62
    pages = {
        "txlist": [_tx(e1, 100, WALLET, merkl, value=0, method='0xb61d27f6')],
        "tokentx": [_a_token_tx(e1, ZERO, WALLET, 1880422),            # 1.880422 accrued since the last touch ...
                    _a_token_tx(e1, merkl, WALLET, 21471142)],         # ... and the 21.471142 that was claimed
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    rewards = [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_STAKING_REWARD]
    assert [p['amount'] for p in rewards] == [Decimal('21.471142')]
    interest = _interest(data)
    assert len(interest) == 1
    assert interest[0]['amount'] == Decimal('1.880422') and interest[0]['symbol'] in _a_token_symbol_ids(data)
    assert interest[0]['timestamp'] == rewards[0]['timestamp'] - 1 and interest[0]['number'] == e1
    assert interest[0]['description'] == 'Aave v3'
    assert fetcher.skipped() == {}


# A swap of the aToken: what left the wallet is the whole amount sent, not the amount less the interest
def test_interest_minted_beside_a_swap_leaves_the_swapped_amount_whole(eth_wallet, monkeypatch):
    _a_token()
    router = "0x66a9893cc07d91d95644aedd05d03f95e1dba8af"     # registered as ProtocolCategory.SWAP
    e2 = "0xe2" + "0" * 62
    pages = {
        "txlist": [_tx(e2, 100, WALLET, router, value=0, method='0x3593564c')],
        "tokentx": [_a_token_tx(e2, ZERO, WALLET, 5 * 10 ** 6),
                    _a_token_tx(e2, WALLET, router, 1000 * 10 ** 6),
                    _token_tx(e2, 100, router, WALLET, 999 * 10 ** 6)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    swaps = _swaps(data)
    assert len(swaps) == 1
    assert swaps[0]['out_symbol'] in _a_token_symbol_ids(data) and swaps[0]['out_qty'] == Decimal('1000')
    assert swaps[0]['in_symbol'] in _usdc_symbol_ids(data) and swaps[0]['in_qty'] == Decimal('999')
    assert [p['amount'] for p in _interest(data)] == [Decimal('5')]


# A supply mints too, but with the interest welded into its one event - nothing is taken out of it here
# (split_welded_interest() reads it at import)
def test_a_supply_mint_is_left_to_the_conversion(eth_wallet, monkeypatch):
    _a_token()
    aave = "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2"
    e3 = "0xe3" + "0" * 62
    pages = {
        "txlist": [_tx(e3, 100, WALLET, aave, value=0, method='0x617ba037')],
        "tokentx": [_token_tx(e3, 100, WALLET, aave, 40 * 10 ** 6),     # 40 USDC supplied ...
                    _a_token_tx(e3, ZERO, WALLET, 43 * 10 ** 6)],       # ... 43 minted: 40 and 3 of interest
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    conversions = _conversions(data)
    assert len(conversions) == 1
    assert conversions[0]['out_qty'] == Decimal('40') and conversions[0]['in_qty'] == Decimal('43')
    assert _interest(data) == []


# The mark is the licence: a token not marked as rebasing keeps its mint in the movement
def test_a_mint_of_an_unmarked_token_stays_in_the_movement(eth_wallet, monkeypatch):
    _a_token(rebasing=False)
    merkl = "0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae"
    e4 = "0xe4" + "0" * 62
    pages = {
        "txlist": [_tx(e4, 100, WALLET, merkl, value=0, method='0xb61d27f6')],
        "tokentx": [_a_token_tx(e4, ZERO, WALLET, 1880422), _a_token_tx(e4, merkl, WALLET, 21471142)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _interest(data) == []
    rewards = [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_STAKING_REWARD]
    assert [p['amount'] for p in rewards] == [Decimal('23.351564')]


# A claim somebody else sent, with an interest mint worth less than the dust threshold: the spam filter would
# quarantine such a leg and blacklist the token with it. A token marked by hand is not asked.
def test_a_small_interest_mint_in_a_relayed_claim_does_not_blacklist_the_token(eth_wallet, monkeypatch):
    _a_token()
    merkl = "0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae"
    e5 = "0xe5" + "0" * 62
    pages = {
        "txlist": [],                                                   # the wallet did not sign it
        "tokentx": [_a_token_tx(e5, ZERO, WALLET, 19353),               # 0.019353 of interest
                    _a_token_tx(e5, merkl, WALLET, 24601465)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert [p['amount'] for p in _interest(data)] == [Decimal('0.019353')]
    rewards = [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_STAKING_REWARD]
    assert [p['amount'] for p in rewards] == [Decimal('24.601465')]
    assert not JalTokenBlacklist.is_blacklisted(AssetLocation.ETH_BLOCKCHAIN, A_TOKEN)
    assert fetcher.skipped() == {}


# A withdrawal smaller than the accrued interest: the aToken mints the difference instead of burning, so two assets
# arrive and none leaves. It is not a payout - all of it is interest, and part of it was converted.
def test_a_withdrawal_smaller_than_the_interest_is_interest_and_a_conversion(eth_wallet, monkeypatch):
    _a_token()
    aave = "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2"
    f1 = "0xf1" + "0" * 62
    pages = {
        "txlist": [_tx(f1, 100, WALLET, aave, value=0, method='0x69328dec', gas_used='120000')],
        "tokentx": [_a_token_tx(f1, ZERO, WALLET, 3 * 10 ** 6),         # accrued 5, withdrew 2: 3 are minted ...
                    _token_tx(f1, 100, aave, WALLET, 2 * 10 ** 6)],     # ... and 2 USDC come back
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    interest = _interest(data)
    assert len(interest) == 1 and len(data[JSF.ASSET_PAYMENTS]) == 1
    assert interest[0]['amount'] == Decimal('5') and interest[0]['symbol'] in _a_token_symbol_ids(data)
    assert interest[0]['description'] == 'Aave v3 Pool'
    conversions = _conversions(data)
    assert len(conversions) == 1
    assert conversions[0]['out_symbol'] in _a_token_symbol_ids(data) and conversions[0]['out_qty'] == Decimal('2')
    assert conversions[0]['in_symbol'] in _usdc_symbol_ids(data) and conversions[0]['in_qty'] == Decimal('2')
    assert interest[0]['timestamp'] == conversions[0]['timestamp'] - 1
    assert conversions[0]['fee_qty'] > Decimal('0')                      # the gas rides the conversion
    assert fetcher.skipped() == {}


# The interest exactly equal to the amount: the burn is of zero, and what comes back is still not a payout
def test_a_withdrawal_equal_to_the_interest_is_interest_and_a_conversion(eth_wallet, monkeypatch):
    _a_token()
    aave = "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2"
    f2 = "0xf2" + "0" * 62
    pages = {
        "txlist": [_tx(f2, 100, WALLET, aave, value=0, method='0x69328dec')],
        "tokentx": [_a_token_tx(f2, WALLET, ZERO, 0), _token_tx(f2, 100, aave, WALLET, 2 * 10 ** 6)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert [p['amount'] for p in _interest(data)] == [Decimal('2')]
    conversions = _conversions(data)
    assert [(c['out_qty'], c['in_qty']) for c in conversions] == [(Decimal('2'), Decimal('2'))]
    assert not [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_STAKING_REWARD]


# ----------------------------------------------------------------------------------------------------------------------
# Aave v4: the wallet calls a Spoke, the asset moves to the Hub and no receipt token comes back (a DEPOSIT protocol).
# The first test is the real supply of 2026-10-10 with the wallet anonymized.
V4_SPOKE = "0x94e7a5dcbe816e498b89ab752661904e2f56c485"
V4_HUB = "0xcca852bc40e560adc3b1cc58ca5b55638ce826c9"
_V4_KEY = f"{V4_HUB}:{USDC_CONTRACT}"


def _v4_supply(tx_hash, block, amount):
    return {"txlist": [_tx(tx_hash, block, WALLET, V4_SPOKE, method='0xac9650d8', gas_used='209292',
                           gas_price='80000000', function='multicall(bytes[] data)')],
            "tokentx": [_token_tx(tx_hash, block, WALLET, V4_HUB, amount)]}


def _v4_withdraw(tx_hash, block, amount):
    return {"txlist": [_tx(tx_hash, block, WALLET, V4_SPOKE, method='0x69328dec')],
            "tokentx": [_token_tx(tx_hash, block, V4_HUB, WALLET, amount)]}


def _joined(*histories):
    return {action: [r for history in histories for r in history.get(action, [])]
            for action in ("txlist", "tokentx", "txlistinternal")}


def _interest(data):
    return [x for x in data.get(JSF.ASSET_PAYMENTS, []) if x['type'] == JSF.PAYMENT_LENDING_INTEREST]


def test_aave_v4_supply_is_a_custody_transfer_to_the_hub(eth_wallet, monkeypatch):
    fetcher, data = _drive(eth_wallet, monkeypatch, _v4_supply("0xd1" + "0" * 62, 100, 7856891138))

    transfers = _transfers(data)
    assert len(transfers) == 1
    assert transfers[0]['account'] == [1, 0, 1] and transfers[0]['withdrawal'] == Decimal('7856.891138')
    assert transfers[0]['fee'] == Decimal('0.00001674336')
    assert transfers[0]['counterparty_address'] == V4_HUB          # what a staking box at the Hub settles by
    assert transfers[0]['description'].startswith(f"{TransferMark.CUSTODY} Aave v4 Main Spoke: ")
    assert data.get(JSF.ASSET_PAYMENTS, []) == [] and fetcher.skipped() == {}
    assert fetcher._supplied == {_V4_KEY: Decimal('7856.891138')}


def test_aave_v4_partial_withdrawal_is_all_principal(eth_wallet, monkeypatch):
    pages = _joined(_v4_supply("0xd1" + "0" * 62, 100, 1000 * 10 ** 6), _v4_withdraw("0xd2" + "0" * 62, 101, 400 * 10 ** 6))
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    transfers = _transfers(data)
    assert [x['account'] for x in transfers] == [[1, 0, 1], [0, 1, 1]]
    assert transfers[1]['withdrawal'] == Decimal('400')
    assert _interest(data) == []
    assert fetcher._supplied == {_V4_KEY: Decimal('600')}


def test_aave_v4_withdrawal_above_the_principal_splits_off_the_interest(eth_wallet, monkeypatch):
    pages = _joined(_v4_supply("0xd1" + "0" * 62, 100, 1000 * 10 ** 6),
                    _v4_withdraw("0xd2" + "0" * 62, 101, 400 * 10 ** 6),
                    _v4_withdraw("0xd3" + "0" * 62, 102, 612345678))
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    transfers = _transfers(data)
    assert [x['withdrawal'] for x in transfers] == [Decimal('1000'), Decimal('400'), Decimal('600')]
    interest = _interest(data)
    assert len(interest) == 1
    assert interest[0]['amount'] == Decimal('12.345678') and interest[0]['description'] == 'Aave v4 Main Spoke'
    assert interest[0]['number'] == "0xd3" + "0" * 62
    assert 'fee' not in interest[0] and transfers[2]['fee'] > Decimal('0')    # the gas rides the transfer
    assert fetcher._supplied == {_V4_KEY: Decimal('0')}


# Once the principal is back, whatever else the position pays out is interest - not a deposit JAL never saw
def test_aave_v4_withdrawal_after_the_principal_is_all_interest(eth_wallet, monkeypatch):
    pages = _joined(_v4_supply("0xd1" + "0" * 62, 100, 1000 * 10 ** 6),
                    _v4_withdraw("0xd2" + "0" * 62, 101, 1000 * 10 ** 6),
                    _v4_withdraw("0xd3" + "0" * 62, 102, 5 * 10 ** 6))
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert len(_transfers(data)) == 2
    interest = _interest(data)
    assert len(interest) == 1 and interest[0]['amount'] == Decimal('5')
    assert interest[0]['fee'] > Decimal('0')                       # no transfer is left to carry the gas
    assert fetcher.skipped() == {}


# Nothing to measure the interest against: all of it is returned principal, never income
def test_aave_v4_withdrawal_of_an_unseen_deposit_is_not_income(eth_wallet, monkeypatch):
    fetcher, data = _drive(eth_wallet, monkeypatch, _v4_withdraw("0xd2" + "0" * 62, 101, 400 * 10 ** 6))

    assert len(_transfers(data)) == 1 and _transfers(data)[0]['withdrawal'] == Decimal('400')
    assert _interest(data) == []
    assert any('interest not separated' in reason for reason in fetcher.skipped())


def test_aave_v4_principal_is_remembered_between_fetches(eth_wallet, monkeypatch):
    fetcher, _ = _drive(eth_wallet, monkeypatch, _v4_supply("0xd1" + "0" * 62, 100, 1000 * 10 ** 6))
    assert not JalAccount(eth_wallet.id()).get_data(AccountData.StakeAccounts)    # not before the import
    fetcher.import_fetched()
    assert json.loads(JalAccount(eth_wallet.id()).get_data(AccountData.StakeAccounts)) == {_V4_KEY: '1000'}

    fetcher, data = _drive(JalAccount(eth_wallet.id()), monkeypatch, _v4_withdraw("0xd3" + "0" * 62, 102, 1003 * 10 ** 6))
    assert _transfers(data)[0]['withdrawal'] == Decimal('1000')
    assert _interest(data)[0]['amount'] == Decimal('3')


# A halt rolls the block back, and the principal it counted goes with it
def test_aave_v4_principal_of_a_halted_block_is_not_remembered(eth_wallet, monkeypatch):
    unknown = "0x" + "7" * 40
    halting = {"txlist": [_tx("0xd4" + "0" * 62, 100, WALLET, unknown)],
               "tokentx": [_token_tx("0xd4" + "0" * 62, 100, WALLET, unknown, 10 ** 6),
                           _token_tx("0xd4" + "0" * 62, 100, unknown, WALLET, 10 ** 18, contract="0x" + "8" * 40,
                                     symbol='XYZ', name='Xyz', decimals='18')]}
    halting["txlist"][0]['transactionIndex'] = '5'
    fetcher, data = _drive(eth_wallet, monkeypatch, _joined(_v4_supply("0xd1" + "0" * 62, 100, 1000 * 10 ** 6), halting))

    assert _transfers(data) == [] and fetcher._new_cursor == ''
    assert fetcher._supplied == {}


# A Spoke JAL doesn't know: the position would be booked but never read, so the import stops and names the contract
def test_aave_v4_hub_reached_through_an_unregistered_spoke_halts(eth_wallet, monkeypatch):
    spoke = "0x" + "5" * 40
    pages = {"txlist": [_tx("0xd5" + "0" * 62, 100, WALLET, spoke, method='0xac9650d8')],
             "tokentx": [_token_tx("0xd5" + "0" * 62, 100, WALLET, V4_HUB, 1000 * 10 ** 6)]}
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _transfers(data) == [] and fetcher._new_cursor == '' and fetcher._supplied == {}
    assert any(f"Aave v4 Core Hub reached through an unregistered contract {spoke}" in reason
               for reason in fetcher.skipped())


# ... and the same for what the hub pays out in a transaction the wallet didn't sign
def test_aave_v4_hub_paying_out_in_a_foreign_transaction_halts(eth_wallet, monkeypatch):
    manager = "0x" + "6" * 40
    pages = {"txlist": [_tx("0xd6" + "0" * 62, 100, manager, "0x" + "5" * 40)],
             "tokentx": [_token_tx("0xd6" + "0" * 62, 100, V4_HUB, WALLET, 1000 * 10 ** 6)]}
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert _transfers(data) == [] and fetcher._new_cursor == ''
    assert any("Aave v4 Core Hub reached through an unregistered contract" in reason for reason in fetcher.skipped())


# ----------------------------------------------------------------------------------------------------------------------
# A token JAL doesn't hold yet is marked as rebasing when the Aave v3 Pool names it as its aToken
AAVE_POOL = "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2"
_UNDERLYING, _RESERVE_ATOKEN = '0xb16a19de', '0xcff027d9'


def _address_word(address: str) -> str:
    return '0' * 24 + address[2:]


# The chain as it answers for a real aToken: the token reports USDC as its underlying and the Pool names the token
@pytest.fixture
def pool_names_a_token():
    _chain_answers[(A_TOKEN, _UNDERLYING)] = '0x' + _address_word(USDC_CONTRACT)
    _chain_answers[(AAVE_POOL, _RESERVE_ATOKEN + _address_word(USDC_CONTRACT))] = '0x' + _address_word(A_TOKEN)
    _chain_calls.clear()
    yield
    _chain_answers.clear()
    _chain_calls.clear()


def _supply_then_swap() -> dict:
    router = "0x66a9893cc07d91d95644aedd05d03f95e1dba8af"     # registered as ProtocolCategory.SWAP
    f1, f2 = "0xf1" + "0" * 62, "0xf2" + "0" * 62
    return {
        "txlist": [_tx(f1, 100, WALLET, AAVE_POOL, value=0, method='0x617ba037'),
                   _tx(f2, 200, WALLET, router, value=0, method='0x3593564c')],
        "tokentx": [_token_tx(f1, 100, WALLET, AAVE_POOL, 1000 * 10 ** 6),     # 1000 USDC supplied ...
                    _a_token_tx(f1, ZERO, WALLET, 1000 * 10 ** 6),             # ... 1000 aToken minted
                    {**_a_token_tx(f2, ZERO, WALLET, 5 * 10 ** 6), 'blockNumber': '200'},      # 5 accrued ...
                    {**_a_token_tx(f2, WALLET, router, 1005 * 10 ** 6), 'blockNumber': '200'},  # ... all swapped
                    {**_token_tx(f2, 200, router, WALLET, 1004 * 10 ** 6)}],
        "txlistinternal": [],
    }


# The first fetch that meets an aToken already reads it as one: the asset is declared with both marks and the
# interest minted beside a later swap is taken out of the swap
def test_a_new_a_token_is_marked_by_the_pool(eth_wallet, monkeypatch, pool_names_a_token):
    fetcher, data = _drive(eth_wallet, monkeypatch, _supply_then_swap())

    a_token = [a for a in data[JSF.ASSETS] if a[JSF.SYMBOLS][0].get('address') == A_TOKEN]
    assert [(a.get('rebasing'), a.get('protocol')) for a in a_token] == [(True, 'Aave v3')]
    assert [a for a in data[JSF.ASSETS] if a.get('rebasing') and a not in a_token] == []
    swaps = data.get(JSF.SWAPS, [])
    assert len(swaps) == 1 and swaps[0]['out_qty'] == Decimal('1005') and swaps[0]['in_qty'] == Decimal('1004')
    assert [(p['amount'], p['description']) for p in _interest(data)] == [(Decimal('5'), 'Aave v3')]
    # each contract is asked once: the aToken and then the Pool about it, USDC, which has no such view, and the
    # Fluid factory once for the fetch
    assert sorted(_chain_calls) == sorted([(A_TOKEN, _UNDERLYING), (USDC_CONTRACT, _UNDERLYING),
                                           (AAVE_POOL, _RESERVE_ATOKEN + _address_word(USDC_CONTRACT)),
                                           (FLUID_FACTORY, fluid.SELECTOR_ALL_TOKENS)])


# The marks reach the stored asset, and from then on the token answers with them and the chain isn't asked again
def test_the_marks_of_a_new_a_token_are_stored_with_the_asset(eth_wallet, monkeypatch, pool_names_a_token):
    fetcher, data = _drive(eth_wallet, monkeypatch, _supply_then_swap())
    fetcher.match_db_ids()
    fetcher.import_into_db()

    asset = JalSymbol.find_by_identifier(SymbolId.ETH_ADDRESS, A_TOKEN).asset()
    assert asset.rebasing() and asset.protocol() == 'Aave v3'
    usdc = JalSymbol.find_by_identifier(SymbolId.ETH_ADDRESS, USDC_CONTRACT).asset()
    assert not usdc.rebasing() and usdc.protocol() == ''
    _chain_calls.clear()
    _drive(eth_wallet, monkeypatch, _supply_then_swap())
    assert _chain_calls == []


# A token that claims an underlying is not believed: the Pool names another token for it, so nothing is marked
def test_a_token_the_pool_does_not_name_is_not_marked(eth_wallet, monkeypatch, pool_names_a_token):
    other = "0x" + "ab" * 20
    _chain_answers[(AAVE_POOL, _RESERVE_ATOKEN + _address_word(USDC_CONTRACT))] = '0x' + _address_word(other)
    fetcher, data = _drive(eth_wallet, monkeypatch, _supply_then_swap())

    assert [a for a in data[JSF.ASSETS] if a.get('rebasing') or a.get('protocol')] == []
    assert _interest(data) == []


# A stored token keeps the mark it has, set or not, and the chain isn't asked about it
def test_a_stored_token_is_not_asked_about(eth_wallet, monkeypatch, pool_names_a_token):
    _a_token(rebasing=False)
    fetcher, data = _drive(eth_wallet, monkeypatch, _supply_then_swap())

    assert [a for a in data[JSF.ASSETS] if a.get('rebasing')] == []
    assert _interest(data) == []
    assert (A_TOKEN, _UNDERLYING) not in _chain_calls


# The call itself: an answer is returned, a revert is an empty answer, anything else stops the fetch
def test_eth_call_tells_a_revert_from_a_failure(eth_wallet, monkeypatch):
    from jal.data_import.statement import Statement_ImportError
    fetcher = EthereumFetcher()
    fetcher._account = eth_wallet
    word = '0x' + _address_word(USDC_CONTRACT)

    captured = _capture_query(monkeypatch, {"jsonrpc": "2.0", "id": 1, "result": word})
    assert fetcher._eth_call(A_TOKEN, _UNDERLYING) == word
    assert (captured[0]['module'], captured[0]['action'], captured[0]['to'], captured[0]['data']) == \
        ('proxy', 'eth_call', A_TOKEN, _UNDERLYING)
    _capture_query(monkeypatch, {"jsonrpc": "2.0", "id": 1, "error": {"code": 3, "message": "execution reverted"}})
    assert fetcher._eth_call(USDC_CONTRACT, _UNDERLYING) == ''
    _capture_query(monkeypatch, {"jsonrpc": "2.0", "id": 1, "result": "0x"})      # an address with no code
    assert fetcher._eth_call(WALLET, _UNDERLYING) == '0x'
    for failure in ({"status": "0", "message": "NOTOK", "result": "Max calls per sec rate limit reached (5/sec)"},
                    {"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "invalid argument"}}):
        _capture_query(monkeypatch, failure)
        with pytest.raises(Statement_ImportError):
            fetcher._eth_call(A_TOKEN, _UNDERLYING)


# ----------------------------------------------------------------------------------------------------------------------
# Lido: staking ETH mints stETH, a rebasing receipt token, and wrapping stETH mints wstETH, a share token
STETH = "0xae7ab96520de3a18e5e111b5eaab095312d7fe84"
WSTETH = "0x7f39c581f595b53c5cb19bd0b3f8da6c935e2ca0"


def _steth_tx(tx_hash, block, frm, to, value):
    return _token_tx(tx_hash, block, frm, to, value, contract=STETH, symbol='stETH', name='stETH', decimals='18')


# The shape of a real stake.lido.fi submit(): 0.29 ETH out, stETH minted back 2 wei short
def _lido_stake_and_wrap() -> dict:
    s1, s2 = "0x51" + "0" * 62, "0x52" + "0" * 62
    return {
        "txlist": [_tx(s1, 100, WALLET, STETH, value=29 * 10 ** 16, gas_used='94083', gas_price='150000000',
                       method='0xa1903eab', function='submit(address id)'),
                   _tx(s2, 200, WALLET, WSTETH, value=0, method='0xea598cb0', function='wrap(uint256 _stETHAmount)')],
        "tokentx": [_steth_tx(s1, 100, ZERO, WALLET, 289999999999999998),
                    _steth_tx(s2, 200, WALLET, WSTETH, 10 ** 17),
                    _token_tx(s2, 200, ZERO, WALLET, 8 * 10 ** 16, contract=WSTETH, symbol='wstETH',
                              name='Wrapped liquid staked Ether 2.0', decimals='18')],
        "txlistinternal": [],
    }


def _symbol_ids_of(data, contract) -> list:
    return [s['id'] for a in data[JSF.ASSETS] for s in a[JSF.SYMBOLS] if s.get('address') == contract]


# Staking keeps the position and only changes its shape, so it is a Conversion with the gas as its fee
def test_a_lido_stake_is_a_conversion_into_steth(eth_wallet, monkeypatch):
    fetcher, data = _drive(eth_wallet, monkeypatch, _lido_stake_and_wrap())

    assert fetcher.skipped() == {} and _transfers(data) == [] and _swaps(data) == []
    stake, wrap = _conversions(data)
    assert stake['out_symbol'] in _eth_symbol_ids(data) and stake['out_qty'] == Decimal('0.29')
    assert stake['in_symbol'] in _symbol_ids_of(data, STETH) and stake['in_qty'] == Decimal('0.289999999999999998')
    assert stake['fee_qty'] == Decimal('94083') * Decimal('150000000') / Decimal('10') ** 18
    assert stake['description'] == 'Lido stETH'
    assert wrap['out_symbol'] in _symbol_ids_of(data, STETH) and wrap['out_qty'] == Decimal('0.1')
    assert wrap['in_symbol'] in _symbol_ids_of(data, WSTETH) and wrap['in_qty'] == Decimal('0.08')
    assert wrap['description'] == 'Lido wstETH'
    assert _interest(data) == []


# stETH is marked rebasing and wstETH is not, both name Lido, and neither is asked about on the chain
def test_lido_tokens_are_marked_at_first_import(eth_wallet, monkeypatch):
    fetcher, data = _drive(eth_wallet, monkeypatch, _lido_stake_and_wrap())
    fetcher.match_db_ids()
    fetcher.import_into_db()

    steth = JalSymbol.find_by_identifier(SymbolId.ETH_ADDRESS, STETH).asset()
    assert steth.rebasing() and steth.protocol() == 'Lido'
    wsteth = JalSymbol.find_by_identifier(SymbolId.ETH_ADDRESS, WSTETH).asset()
    assert not wsteth.rebasing() and wsteth.protocol() == 'Lido'
    assert [c for c in _chain_calls if c[0] in (STETH, WSTETH)] == []


# Sending stETH calls the stETH contract, which is registered as Lido: a plain transfer() of it is still a transfer
def _steth_send(tx_hash="0x53" + "0" * 62) -> dict:
    return {"txlist": [_tx(tx_hash, 100, WALLET, STETH, value=0, gas_used='60000', method='0xa9059cbb',
                           function='transfer(address _recipient, uint256 _amount)')],
            "tokentx": [_steth_tx(tx_hash, 100, WALLET, OTHER_WALLET, 5 * 10 ** 14)],
            "txlistinternal": []}


def test_a_steth_send_is_a_transfer(eth_wallet, monkeypatch):
    other = _own_wallet(OTHER_WALLET)
    fetcher, data = _drive(eth_wallet, monkeypatch, _steth_send())

    assert fetcher.skipped() == {} and _conversions(data) == [] and _swaps(data) == []
    transfer, = _transfers(data)
    assert transfer['symbol'][0] in _symbol_ids_of(data, STETH) and transfer['withdrawal'] == Decimal('0.0005')
    assert transfer['account'][0] == 1 and fetcher.mapped_id(JSF.ACCOUNTS, transfer['account'][1]) == other.id()
    assert transfer['fee'] == Decimal('60000') * Decimal('1000000000') / Decimal('10') ** 18


# Any other one-way call to the stETH contract is still not taken for a transfer
def test_a_steth_outflow_by_another_method_still_halts(eth_wallet, monkeypatch):
    pages = _steth_send()
    pages["txlist"][0].update({'methodId': '0x12345678', 'input': '0x12345678', 'functionName': ''})
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)
    assert _transfers(data) == [] and fetcher.skipped() != {}


# The receiving wallet stores the move first; the sender's fetch then adds only its gas to it
def test_a_steth_send_seen_from_both_wallets_is_imported_once(eth_wallet, monkeypatch):
    other = _own_wallet(OTHER_WALLET)
    pages = _steth_send()
    receiver, _data = _drive(other, monkeypatch, {"tokentx": pages["tokentx"]})
    receiver.match_db_ids()
    receiver.import_into_db()
    assert len(JalAccount(other.id()).dump_transfers()) == 1
    assert not JalAccount(eth_wallet.id()).dump_fees()

    sender, _data = _drive(eth_wallet, monkeypatch, pages)
    sender.match_db_ids()
    sender.import_into_db()
    assert len(JalAccount(other.id()).dump_transfers()) == 1
    assert len(JalAccount(eth_wallet.id()).dump_transfers()) == 1
    fee, = JalAccount(eth_wallet.id()).dump_fees()
    assert Decimal(fee[5]) == Decimal('0.00006') and fee[3] == eth_wallet.id()


# ----------------------------------------------------------------------------------------------------------------------
# Lido withdrawal queue: a request parks stETH in the wallet's box, a claim converts it into the ETH paid
LIDO_QUEUE = "0x889edc2edab5f40e902b864ad4d7ade8e412f9b1"
_CLAIMED_TOPIC = "0x6ad26c5e238e7d002799f9a5db07e81ef14e37386ae03496d7a7ef04713e145b"
_REQUESTED = 3201542603280933040        # the stETH of a real full request, in wei
_REQUEST_ID = 144798


def _at(record, timestamp):
    record['timeStamp'] = str(timestamp)
    return record


def _queue_request(steth_wei=_REQUESTED, block=300, timestamp=1758800000) -> dict:
    r1 = "0x71" + "0" * 62
    return {"txlist": [_at(_tx(r1, block, WALLET, LIDO_QUEUE, gas_used='150000', method='0xacf41e4d',
                               function='requestWithdrawalsWithPermit(uint256[] _amounts, address _owner, '
                                        'tuple _permit)'), timestamp)],
            "tokentx": [_at(_steth_tx(r1, block, WALLET, LIDO_QUEUE, steth_wei), timestamp)],
            "txlistinternal": []}


def _queue_claim(eth_wei, block=400, timestamp=1759800000) -> dict:
    c1 = "0x72" + "0" * 62
    return {"txlist": [_at(_tx(c1, block, WALLET, LIDO_QUEUE, gas_used='80000', method='0xf8444436',
                               function='claimWithdrawal(uint256 _requestId)'), timestamp)],
            "tokentx": [],
            "txlistinternal": [_at(_internal_tx(c1, block, LIDO_QUEUE, WALLET, eth_wei), timestamp)]}


def _merged(*parts) -> dict:
    return {key: sum((x.get(key, []) for x in parts), []) for key in ("txlist", "tokentx", "txlistinternal")}


# The queue's own word on a claim: the WithdrawalClaimed event and the request's status
def _stub_claim(monkeypatch, eth_wei, logged_wei=None, steth_wei=_REQUESTED, owner=WALLET):
    from jal.net import lido
    word = lambda x: '0x' + format(x, '064x')
    _stub_receipt(monkeypatch, [{'address': LIDO_QUEUE, 'topics': [_CLAIMED_TOPIC, word(_REQUEST_ID),
                                                                   '0x' + _address_word(owner),
                                                                   '0x' + _address_word(WALLET)],
                                 'data': word(eth_wei if logged_wei is None else logged_wei)}])
    status = format(steth_wei, '064x') + format(0, '064x') + _address_word(owner) + format(1758800000, '064x') \
        + format(1, '064x') + format(1, '064x')
    monkeypatch.setitem(_chain_answers, (LIDO_QUEUE, lido.status_call([_REQUEST_ID])),
                        '0x' + format(32, '064x') + format(1, '064x') + status)


def _box_id(data) -> int:
    return next(a['id'] for a in data[JSF.ACCOUNTS] if a['name'] == 'ETH wallet: Lido withdrawals')


def test_a_lido_withdrawal_request_parks_steth_in_a_box(eth_wallet, monkeypatch):
    fetcher, data = _drive(eth_wallet, monkeypatch, _queue_request())

    assert fetcher.skipped() == {} and _conversions(data) == [] and _swaps(data) == []
    transfer, = _transfers(data)
    assert transfer['symbol'][0] in _symbol_ids_of(data, STETH)
    assert transfer['withdrawal'] == Decimal('3.20154260328093304')
    assert transfer['account'] == [1, _box_id(data), 1] and transfer['description'] == 'Lido withdrawal queue'
    assert transfer['fee'] == Decimal('150000') * Decimal('1000000000') / Decimal('10') ** 18


# The claimed stETH comes back from the box a second before it converts into the ETH paid, the gas on the conversion
def test_a_lido_claim_converts_the_requested_steth_into_eth(eth_wallet, monkeypatch):
    _stub_claim(monkeypatch, _REQUESTED)
    fetcher, data = _drive(eth_wallet, monkeypatch, _merged(_queue_request(), _queue_claim(_REQUESTED)))

    assert fetcher.skipped() == {}
    request, back = _transfers(data)
    assert back['account'] == [_box_id(data), 1, 1] and back['withdrawal'] == Decimal('3.20154260328093304')
    assert back['fee'] == Decimal('0') and back['timestamp'] == 1759800000 - 1
    conversion, = _conversions(data)
    assert conversion['out_symbol'] in _symbol_ids_of(data, STETH)
    assert conversion['out_qty'] == conversion['in_qty'] == Decimal('3.20154260328093304')
    assert conversion['in_symbol'] in _eth_symbol_ids(data) and conversion['timestamp'] == 1759800000
    assert conversion['fee_qty'] == Decimal('80000') * Decimal('1000000000') / Decimal('10') ** 18


# After a slashing the queue pays less ETH than the stETH requested: the conversion simply takes less in
def test_a_slashed_lido_claim_converts_into_less_eth(eth_wallet, monkeypatch):
    paid = _REQUESTED - 10 ** 15
    _stub_claim(monkeypatch, paid)
    fetcher, data = _drive(eth_wallet, monkeypatch, _merged(_queue_request(), _queue_claim(paid)))

    assert fetcher.skipped() == {}
    conversion, = _conversions(data)
    assert conversion['out_qty'] == Decimal('3.20154260328093304')
    assert conversion['in_qty'] == Decimal('3.20054260328093304')


@pytest.mark.parametrize("logged, owner", [(_REQUESTED + 1, WALLET), (_REQUESTED, OTHER_WALLET)])
def test_a_lido_claim_disagreeing_with_the_queue_halts(eth_wallet, monkeypatch, logged, owner):
    _stub_claim(monkeypatch, _REQUESTED, logged_wei=logged, owner=owner)
    fetcher, data = _drive(eth_wallet, monkeypatch, _merged(_queue_request(), _queue_claim(_REQUESTED)))
    assert _conversions(data) == [] and len(_transfers(data)) == 1
    assert any('Lido claim' in reason for reason in fetcher.skipped())


def test_a_lido_claim_whose_request_was_never_seen_halts(eth_wallet, monkeypatch):
    _stub_claim(monkeypatch, _REQUESTED)
    fetcher, data = _drive(eth_wallet, monkeypatch, _queue_claim(_REQUESTED))
    assert _conversions(data) == [] and _transfers(data) == []
    assert any('never saw' in reason for reason in fetcher.skipped())


def test_a_lido_request_of_wsteth_halts(eth_wallet, monkeypatch):
    pages = _queue_request()
    pages["tokentx"] = [_token_tx(pages["tokentx"][0]['hash'], 300, WALLET, LIDO_QUEUE, 10 ** 18, contract=WSTETH,
                                  symbol='wstETH', name='Wrapped liquid staked Ether 2.0', decimals='18')]
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)
    assert _transfers(data) == [] and any('anything but stETH' in reason for reason in fetcher.skipped())


# The whole exit through the ledger: the full request realizes the accrual measured before it, the claim ends with
# the ETH in the wallet and nothing left in the box
def test_a_full_lido_exit_realizes_the_accrual_at_the_request(eth_wallet, monkeypatch):
    from jal.db.chain_balance import JalChainBalance
    from jal.db.db import JalDB
    from jal.db.ledger import Ledger
    from jal.db.operations import AssetIncome
    eth_wallet.set_data(AccountData.Precision, 18)
    f0, s1 = "0x70" + "0" * 62, "0x73" + "0" * 62
    funding = {"txlist": [_at(_tx(f0, 50, OTHER_WALLET, WALLET, value=4 * 10 ** 18), 1758000000),
                          _at(_tx(s1, 100, WALLET, STETH, value=3 * 10 ** 18, method='0xa1903eab',
                                  function='submit(address id)'), 1758100000)],
               "tokentx": [_at(_steth_tx(s1, 100, ZERO, WALLET, 3 * 10 ** 18 - 2), 1758100000)]}
    requested = 3 * 10 ** 18 + 5 * 10 ** 14
    _stub_claim(monkeypatch, requested, steth_wei=requested)
    fetcher, data = _drive(eth_wallet, monkeypatch, _merged(funding, _queue_request(requested),
                                                            _queue_claim(requested)))
    assert fetcher.skipped() == {}
    fetcher.import_fetched()
    steth = JalSymbol.find_by_identifier(SymbolId.ETH_ADDRESS, STETH).asset()
    JalChainBalance().store(1758700000, eth_wallet.id(), steth.id(), Decimal('3.0005'))

    ledger = Ledger()
    assert ledger.absorb_residues() == 1 and ledger.stopped_by is None
    income = JalDB()._read_to_list("SELECT timestamp, type, amount FROM asset_incomes", named=True)
    assert [(int(x['timestamp']), int(x['type']), Decimal(x['amount'])) for x in income] == \
           [(1758800000 - 1, AssetIncome.StakingReward, Decimal('0.000500000000000002'))]
    box = next(x for x in JalAccount.get_all_accounts(include_hidden=True) if x.name() == 'ETH wallet: Lido withdrawals')
    assert eth_wallet.get_asset_amount(1759900000, steth.id()) == Decimal('0')
    assert box.get_asset_amount(1759900000, steth.id()) == Decimal('0')
    eth = JalDB()._read("SELECT asset_id FROM asset_symbol WHERE symbol='ETH' AND location_id=:l",
                        [(":l", AssetLocation.ETH_BLOCKCHAIN)])
    # 4 in, 3 staked, 3.0005 claimed back, gas 0.000021 + 0.00015 + 0.00008
    assert eth_wallet.get_asset_amount(1759900000, eth) == Decimal('4.000249')


# ----------------------------------------------------------------------------------------------------------------------
# Circle's Bridging Kit takes the USDC and burns it through CCTP V2, so the send is one asset out and nothing back
def test_a_cctp_bridging_kit_send_is_a_pending_send_half(eth_wallet, monkeypatch):
    kit = "0xb3fa262d0fb521cc93be83d87b322b8a23daf3f0"
    k1 = "0xcd" + "0" * 62
    pages = {
        "txlist": [_tx(k1, 100, WALLET, kit, value=0, gas_used='150000', method='0x513e1175')],
        "tokentx": [_token_tx(k1, 100, WALLET, kit, 3027 * 10 ** 6)],
        "txlistinternal": [],
    }
    fetcher, data = _drive(eth_wallet, monkeypatch, pages)

    assert fetcher.skipped() == {} and _transfers(data) == [] and _swaps(data) == []
    halves = _bridges(data)
    assert len(halves) == 1
    assert halves[0]['symbol'] in _usdc_symbol_ids(data) and halves[0]['qty'] == Decimal('3027')
    assert halves[0]['fee_qty'] == Decimal('150000') * Decimal('1000000000') / Decimal('10') ** 18
    assert halves[0]['description'] == 'Circle CCTP'


# ----------------------------------------------------------------------------------------------------------------------
# Fluid: an fToken is recognized because the chain's LendingFactory lists it in allTokens()
FLUID_FACTORY = "0x54b91a0d94cb471f37f949c60f7fa7935b551d03"
FUSDC = "0x9fb7b4477576fe5b32be4c1843afb1e55f251b33"
FLUID_LIQUIDITY = "0x52aa899454998be5b000ad077a46bbe360f4e497"


def _abi_addresses(addresses) -> str:
    return '0x' + format(32, '064x') + format(len(addresses), '064x') + ''.join(_address_word(a) for a in addresses)


def _abi_text(text: str) -> str:
    data = text.encode('utf-8')
    return '0x' + format(32, '064x') + format(len(data), '064x') + data.hex().ljust(-(-len(data) // 32) * 64, '0')


@pytest.fixture
def fluid_factory():
    _chain_answers.clear()
    _chain_calls.clear()
    _chain_answers[(FLUID_FACTORY, fluid.SELECTOR_ALL_TOKENS)] = _abi_addresses([STETH, FUSDC])
    _chain_answers[(FUSDC, fluid.SELECTOR_SYMBOL)] = _abi_text('fUSDC')
    yield
    _chain_answers.clear()
    _chain_calls.clear()


def _fusdc_tx(tx_hash, block, frm, to, value):
    return _token_tx(tx_hash, block, frm, to, value, contract=FUSDC, symbol='fUSDC', name='Fluid USD Coin', decimals='6')


# The real deposit: USDC goes to Fluid's liquidity layer and fUSDC shares are minted back; then a withdrawal
def _fluid_deposit_and_withdrawal() -> dict:
    f1, f2 = "0xf1" + "0" * 62, "0xf2" + "0" * 62
    return {
        "txlist": [_tx(f1, 100, WALLET, FUSDC, value=0, gas_used='123589', method='0x6e553f65'),
                   _tx(f2, 200, WALLET, FUSDC, value=0, method='0xba087652')],
        "tokentx": [_token_tx(f1, 100, WALLET, FLUID_LIQUIDITY, 6300271977),
                    _fusdc_tx(f1, 100, ZERO, WALLET, 5123336184),
                    _fusdc_tx(f2, 200, WALLET, ZERO, 1000 * 10 ** 6),
                    _token_tx(f2, 200, FLUID_LIQUIDITY, WALLET, 1230 * 10 ** 6)],
        "txlistinternal": [],
    }


def test_a_fluid_deposit_and_withdrawal_are_conversions(fluid_factory, eth_wallet, monkeypatch):
    fetcher, data = _drive(eth_wallet, monkeypatch, _fluid_deposit_and_withdrawal())

    assert fetcher.skipped() == {} and _transfers(data) == [] and _swaps(data) == []
    deposit, withdrawal = _conversions(data)
    assert deposit['out_symbol'] in _usdc_symbol_ids(data) and deposit['out_qty'] == Decimal('6300.271977')
    assert deposit['in_symbol'] in _symbol_ids_of(data, FUSDC) and deposit['in_qty'] == Decimal('5123.336184')
    assert withdrawal['out_symbol'] in _symbol_ids_of(data, FUSDC) and withdrawal['out_qty'] == Decimal('1000')
    assert withdrawal['in_symbol'] in _usdc_symbol_ids(data) and withdrawal['in_qty'] == Decimal('1230')
    assert deposit['description'] == withdrawal['description'] == 'Fluid fUSDC@ETH'
    # One factory read for the whole fetch and one symbol read per vault
    assert _chain_calls.count((FLUID_FACTORY, fluid.SELECTOR_ALL_TOKENS)) == 1
    assert _chain_calls.count((FUSDC, fluid.SELECTOR_SYMBOL)) == 1


def test_a_new_ftoken_is_marked_fluid_and_not_rebasing(fluid_factory, eth_wallet, monkeypatch):
    fetcher, data = _drive(eth_wallet, monkeypatch, _fluid_deposit_and_withdrawal())
    fetcher.match_db_ids()
    fetcher.import_into_db()

    fusdc = JalSymbol.find_by_identifier(SymbolId.ETH_ADDRESS, FUSDC).asset()
    assert fusdc.protocol() == 'Fluid' and not fusdc.rebasing()


def test_a_stored_ftoken_is_not_marked_again(fluid_factory, eth_wallet, monkeypatch):
    fetcher, data = _drive(eth_wallet, monkeypatch, _fluid_deposit_and_withdrawal())
    fetcher.match_db_ids()
    fetcher.import_into_db()

    fetcher, data = _drive(eth_wallet, monkeypatch, _fluid_deposit_and_withdrawal())
    assert all('protocol' not in a for a in data[JSF.ASSETS])


# The same shape through a contract the factory doesn't list is still an exchange through an unknown contract
def test_an_unlisted_vault_still_halts(fluid_factory, eth_wallet, monkeypatch):
    _chain_answers[(FLUID_FACTORY, fluid.SELECTOR_ALL_TOKENS)] = _abi_addresses([STETH])
    fetcher, data = _drive(eth_wallet, monkeypatch, _fluid_deposit_and_withdrawal())

    assert _conversions(data) == []
    assert any(FUSDC in reason for reason in fetcher.skipped())


def test_a_malformed_factory_answer_lists_no_tokens():
    good = _abi_addresses([FUSDC])
    assert fluid.tokens_answer(good) == {FUSDC}
    assert fluid.tokens_answer(_abi_addresses([])) == set()
    assert fluid.tokens_answer(good[:-2]) == set()                         # truncated
    assert fluid.tokens_answer('0x' + format(64, '064x') + good[66:]) == set()   # wrong offset
    assert fluid.tokens_answer('0x' + good[2:66] + format(2, '064x') + good[130:]) == set()   # length mismatch
    assert fluid.tokens_answer('0x' + good[2:130] + 'ff' + good[132:]) == set()   # not an address word
    assert fluid.tokens_answer('') == set() and fluid.tokens_answer('0xzz') == set()
    assert fluid.text_answer(_abi_text('fUSDC')) == 'fUSDC' and fluid.text_answer('0x') == ''


# Fluid is asked about only on a chain with a factory, and the gas note of an approval names the vault
def test_the_factory_is_not_asked_without_an_unregistered_contract(fluid_factory, eth_wallet, monkeypatch):
    lifi = "0x1231deb6f5749ef6ce6943a275a1d3e7486f4eae"
    e5 = "0xe5" + "0" * 62
    pages = {"txlist": [_tx(e5, 100, WALLET, lifi, value=2 * 10 ** 18)], "tokentx": [], "txlistinternal": []}
    _drive(eth_wallet, monkeypatch, pages)
    assert (FLUID_FACTORY, fluid.SELECTOR_ALL_TOKENS) not in _chain_calls


def test_an_approval_for_a_fluid_vault_names_it(fluid_factory, eth_wallet, monkeypatch):
    a1 = "0xa1" + "0" * 62
    approve = _tx(a1, 100, WALLET, USDC_CONTRACT, value=0, method='0x095ea7b3')
    approve['input'] = '0x095ea7b3' + _address_word(FUSDC) + 'f' * 64
    fetcher, data = _drive(eth_wallet, monkeypatch, {"txlist": [approve], "tokentx": [], "txlistinternal": []})
    payments = data[JSF.ASSET_PAYMENTS]
    assert len(payments) == 1 and 'approve(Fluid fUSDC@ETH)' in payments[0]['description']


# What the log says about skipped token transfers: the time, the token and both addresses
def test_skipped_token_transfers_are_described(fetcher, eth_wallet):
    fetcher.fetch(eth_wallet)
    records = fetcher.skipped_records()
    assert len(records) == sum(fetcher.skipped().values())
    assert all(x.timestamp and x.identifier and '→' in x.details for x in records)
    assert any('USDC' in x.details for x in records if 'dust/spam' in x.reason)
