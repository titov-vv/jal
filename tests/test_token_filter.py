import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from jal.constants import AssetLocation, TokenVerdict
from jal.db.token_blacklist import JalTokenBlacklist, normalize_address, tron_address_from_hex, is_tron_address
from jal.net.token_lists import TokenListProvider
from jal.data_import.token_filter import TokenFilter, TokenCandidate
from jal.widgets.reference_dialogs import TokenBlacklistDialog


# Addresses of the tokens that the samples in tests/test_data actually contain. The samples are verbatim
# excerpts of the real downloads (captured 2026-07-18), so the parsers are tested against the real shapes -
# including the details that differ between sources: Jupiter keys the mint as 'id', DappRadar spells 'chainId'
# as a string, and MyEtherWallet names the chain in a 'network' field instead of a numeric chain id.
ONEINCH_ETH = "0x111111111117dC0aa78b770fA6A738034120C302"   # Uniswap list, chainId 1, checksum case
ARB_ON_ARB = None                                            # filled from the sample below
SWUSD_ETH = "0x77c6e4a580c0dce4e5c7a17d0bc077188a83a059"     # CoinGecko list, chainId 1
SCAM_ETH = "0x4527a3b4a8a150403090a99b87effc96f2195047"      # DappRadar block-list, chainId '1'
BSC_ONLY = "0x6258d49ca4035431575d997b096723e68d8c92f9"      # DappRadar, chainId '56' - a chain JAL doesn't know
WSOL = "So11111111111111111111111111111111111111112"         # Jupiter verified list
USDT_TRX = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"              # CoinGecko Tron list, 'chainId' is null there
BTTOLD_TRX = "1002000"                                       # CoinGecko Tron list, an internal id instead of an address
NEW_ETH = "0x2222222222222222222222222222222222222222"       # deliberately on no list at all


# A TokenListProvider fetcher that replays the captured samples instead of downloading.
# 'requests' records how many times the network would have been touched.
class SampleFetcher:
    def __init__(self, path, failing=False):
        self.path = path
        self.requests = []
        self.failing = failing

    def __call__(self, url: str) -> bytes:
        self.requests.append(url)
        if self.failing:
            raise ConnectionError("no network")
        # Mind the order: both CoinGecko lists live on the same host, so the Tron one must be matched first
        for key, sample in [("jup.ag", "jupiter"), ("tokens.uniswap.org", "uniswap"),
                            ("coingecko.com/tron", "coingecko_tron"), ("coingecko", "coingecko"),
                            ("dappradar", "dappradar"), ("MyEtherWallet", "mew")]:
            if key in url:
                return open(self.path + f"token_list_{sample}.json", 'rb').read()
        raise AssertionError(f"Unexpected URL requested: {url}")


@pytest.fixture
def lists(prepare_db, data_path):
    global ARB_ON_ARB
    fetcher = SampleFetcher(data_path)
    provider = TokenListProvider(fetcher=fetcher)
    provider.refresh()
    provider.fetcher = fetcher
    ARB_ON_ARB = [x['address'] for x in json.load(open(data_path + "token_list_uniswap.json", encoding='utf-8'))['tokens']
                  if x['chainId'] == 42161][0]
    yield provider


# ----------------------------------------------------------------------------------------------------------------------
def test_address_normalization():
    # EVM addresses are hex - the checksum case carries no information and must not affect matching
    assert normalize_address(AssetLocation.ETH_BLOCKCHAIN, ONEINCH_ETH) == ONEINCH_ETH.lower()
    assert normalize_address(AssetLocation.ARB_BLOCKCHAIN, "  " + ONEINCH_ETH + " ") == ONEINCH_ETH.lower()
    # Solana mint and Tron base58check addresses are base58 - the case is meaningful and must be kept as is
    assert normalize_address(AssetLocation.SOL_BLOCKCHAIN, WSOL) == WSOL
    assert normalize_address(AssetLocation.TRX_BLOCKCHAIN, "  " + USDT_TRX + " ") == USDT_TRX
    assert normalize_address(AssetLocation.TRX_BLOCKCHAIN, USDT_TRX.lower()) != USDT_TRX
    assert normalize_address(AssetLocation.ETH_BLOCKCHAIN, '') == ''


def test_tron_address_conversion():
    # Reference pairs taken from live TronGrid answers (2026-07-19): the USDT contract and the wallet address
    # whose raw transaction data carried the hex form while the TRC-20 endpoint reported the base58check one.
    assert tron_address_from_hex('41a614f803b6fd780986a42c78ec9c7f77e6ded13c') == USDT_TRX
    assert tron_address_from_hex('4182dd6b9966724ae2fdc79b416c7588da67ff1b35') == "TMuA6YqfCeX8EhbfYEg5y7S4DqzSJireY9"
    # The '0x' prefix is optional and a bare 20-byte address gets the Tron prefix that its hex form omitted
    assert tron_address_from_hex('0x41a614f803b6fd780986a42c78ec9c7f77e6ded13c') == USDT_TRX
    assert tron_address_from_hex('a614f803b6fd780986a42c78ec9c7f77e6ded13c') == USDT_TRX
    # Anything that isn't a Tron address converts to an empty string instead of raising
    assert tron_address_from_hex(BTTOLD_TRX) == ''
    assert tron_address_from_hex('nonsense') == ''
    assert tron_address_from_hex('') == ''

    assert is_tron_address(USDT_TRX)
    assert not is_tron_address(USDT_TRX[:-1] + 'u')   # A single altered character breaks the checksum
    assert not is_tron_address(USDT_TRX[:-1])         # Too short
    assert not is_tron_address(ONEINCH_ETH)           # An EVM address is not a Tron one
    assert not is_tron_address(BTTOLD_TRX)
    assert not is_tron_address('')
    # '0' is not a base58 character at all, so a decoding error must be reported as 'not an address'
    assert not is_tron_address('T0' + USDT_TRX[2:])


def test_blacklist_roundtrip(prepare_db):
    assert not JalTokenBlacklist.is_blacklisted(AssetLocation.ETH_BLOCKCHAIN, SCAM_ETH)

    entry = JalTokenBlacklist.add(AssetLocation.ETH_BLOCKCHAIN, SCAM_ETH, name_hint="FAKE", auto=True)
    assert entry.blacklisted()
    assert entry.name_hint() == "FAKE"
    assert entry.is_auto()
    assert entry.added_timestamp() > 0
    assert JalTokenBlacklist.is_blacklisted(AssetLocation.ETH_BLOCKCHAIN, SCAM_ETH)
    # The same address in a different case and on another chain
    assert JalTokenBlacklist.is_blacklisted(AssetLocation.ETH_BLOCKCHAIN, SCAM_ETH.upper())
    assert not JalTokenBlacklist.is_blacklisted(AssetLocation.ARB_BLOCKCHAIN, SCAM_ETH)

    # Repeated blacklisting updates the record instead of creating a second one
    JalTokenBlacklist.add(AssetLocation.ETH_BLOCKCHAIN, SCAM_ETH, name_hint="FAKE2", auto=False)
    assert len(JalTokenBlacklist.get_all()) == 1
    assert JalTokenBlacklist(AssetLocation.ETH_BLOCKCHAIN, SCAM_ETH).name_hint() == "FAKE2"
    assert not JalTokenBlacklist(AssetLocation.ETH_BLOCKCHAIN, SCAM_ETH).is_auto()

    JalTokenBlacklist.remove(AssetLocation.ETH_BLOCKCHAIN, SCAM_ETH)
    assert not JalTokenBlacklist.is_blacklisted(AssetLocation.ETH_BLOCKCHAIN, SCAM_ETH)
    assert JalTokenBlacklist.get_all() == []

    with pytest.raises(ValueError):
        JalTokenBlacklist.add(AssetLocation.ETH_BLOCKCHAIN, '')


# ----------------------------------------------------------------------------------------------------------------------
def test_list_download_and_cache(lists):
    # Allow-lists: the standard 'tokenlists' schema (Uniswap/CoinGecko), Jupiter's own schema and MEW's 'network' one
    assert lists.is_allowlisted(AssetLocation.ETH_BLOCKCHAIN, ONEINCH_ETH)
    assert lists.is_allowlisted(AssetLocation.ETH_BLOCKCHAIN, ONEINCH_ETH.lower())   # checksum case is irrelevant
    assert lists.is_allowlisted(AssetLocation.ETH_BLOCKCHAIN, SWUSD_ETH)
    assert lists.is_allowlisted(AssetLocation.ARB_BLOCKCHAIN, ARB_ON_ARB)            # chainId 42161 lands on Arbitrum
    assert lists.is_allowlisted(AssetLocation.SOL_BLOCKCHAIN, WSOL)
    assert lists.is_allowlisted(AssetLocation.TRX_BLOCKCHAIN, USDT_TRX)              # null chainId, chain implied by URL
    assert not lists.is_allowlisted(AssetLocation.TRX_BLOCKCHAIN, BTTOLD_TRX)        # not a base58check address

    # A token of one chain is never allow-listed on another one
    assert not lists.is_allowlisted(AssetLocation.ARB_BLOCKCHAIN, ONEINCH_ETH)
    assert not lists.is_allowlisted(AssetLocation.SOL_BLOCKCHAIN, ONEINCH_ETH)
    assert not lists.is_allowlisted(AssetLocation.ETH_BLOCKCHAIN, USDT_TRX)
    assert not lists.is_allowlisted(AssetLocation.TRX_BLOCKCHAIN, ONEINCH_ETH)
    assert not lists.is_allowlisted(AssetLocation.ETH_BLOCKCHAIN, WSOL)
    assert not lists.is_allowlisted(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH)

    # Block-list, and the entries of chains that JAL doesn't support are dropped
    assert lists.is_blocklisted(AssetLocation.ETH_BLOCKCHAIN, SCAM_ETH)
    assert not lists.is_blocklisted(AssetLocation.ETH_BLOCKCHAIN, BSC_ONLY)          # BSC entry of the same list
    assert not lists.is_blocklisted(AssetLocation.ETH_BLOCKCHAIN, ONEINCH_ETH)


def test_list_refresh_interval(lists):
    downloads = len(lists.fetcher.requests)
    lists.refresh()                       # Nothing is stale yet, so no request is made
    assert len(lists.fetcher.requests) == downloads
    lists.refresh(force=True)
    assert len(lists.fetcher.requests) > downloads


def test_list_download_failure_keeps_cache(lists, data_path):
    broken = TokenListProvider(fetcher=SampleFetcher(data_path, failing=True))
    broken.refresh(force=True)            # Must not raise
    assert broken.is_allowlisted(AssetLocation.ETH_BLOCKCHAIN, ONEINCH_ETH)   # previously cached content survived


# ----------------------------------------------------------------------------------------------------------------------
# Layer 1: an allow-listed token is imported even if it arrived as a worthless unsolicited transfer
def test_allowlisted_token_is_imported(lists):
    token_filter = TokenFilter(lists=lists)
    candidate = TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, ONEINCH_ETH, symbol="1INCH",
                               incoming=True, value=Decimal('0'))
    assert token_filter.classify(candidate) == TokenVerdict.Import
    assert token_filter.accept(candidate)
    assert not JalTokenBlacklist.is_blacklisted(AssetLocation.ETH_BLOCKCHAIN, ONEINCH_ETH)


# Layer 2: the `_is_dust` condition (value is None or value < threshold) blacklists both an unknown worthless
# token received from a stranger and one that can't be priced at all
@pytest.mark.parametrize('value', [Decimal('0.01'), None], ids=['below_threshold', 'unpriceable'])
def test_dust_or_unpriceable_token_is_blacklisted(lists, value):
    token_filter = TokenFilter(lists=lists)
    candidate = TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, symbol="USDC",   # a fake 'USDC'
                               incoming=True, value=value)
    assert token_filter.classify(candidate) == TokenVerdict.Blacklist
    assert not token_filter.accept(candidate)
    entry = JalTokenBlacklist(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH)
    assert entry.blacklisted()
    assert entry.is_auto()
    assert entry.name_hint() == "USDC"


# Layer 2: a block-listed token is quarantined even if its transfer looks valuable
def test_blocklisted_token_is_blacklisted(lists):
    token_filter = TokenFilter(lists=lists)
    candidate = TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, SCAM_ETH, incoming=True, value=Decimal('1000'))
    assert token_filter.classify(candidate) == TokenVerdict.Blacklist


# Layer 3: a token acquired by a swap was chosen by the user and is never dust
def test_swap_acquired_token_is_imported(lists):
    token_filter = TokenFilter(lists=lists)
    candidate = TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, from_swap=True, value=None)
    assert token_filter.classify(candidate) == TokenVerdict.Import


# Layer 3: a valuable transfer, or one from a known counterparty, is imported
def test_valuable_and_known_transfers_are_imported(lists):
    token_filter = TokenFilter(lists=lists)
    valuable = TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, incoming=True, value=Decimal('100'))
    assert token_filter.classify(valuable) == TokenVerdict.Import
    known = TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, incoming=True, value=None, known_counterparty=True)
    assert token_filter.classify(known) == TokenVerdict.Import
    outgoing = TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, incoming=False, value=None)
    assert token_filter.classify(outgoing) == TokenVerdict.Import


# An existing blacklist record overrides everything, and removing it lets the token in again
def test_blacklist_record_is_final_and_reversible(lists):
    token_filter = TokenFilter(lists=lists)
    JalTokenBlacklist.add(AssetLocation.ETH_BLOCKCHAIN, ONEINCH_ETH, name_hint="USDC", auto=False)
    allowlisted = TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, ONEINCH_ETH, value=Decimal('100'))
    assert token_filter.classify(allowlisted) == TokenVerdict.Blacklist   # user's decision wins over the allow-list

    JalTokenBlacklist.remove(AssetLocation.ETH_BLOCKCHAIN, ONEINCH_ETH)
    assert token_filter.classify(allowlisted) == TokenVerdict.Import

    # The same for a token that was quarantined automatically - un-blacklisting makes it importable
    dust = TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, incoming=True, value=Decimal('0'))
    assert not token_filter.accept(dust)
    JalTokenBlacklist.remove(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH)
    assert token_filter.classify(dust) == TokenVerdict.Blacklist   # the heuristic still rejects it...
    swapped = TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, from_swap=True)
    assert token_filter.classify(swapped) == TokenVerdict.Import   # ...but a swap of it is imported


# The user's own action and the allow-list override an automatic record and remove it; a manual one stands
@pytest.mark.parametrize('candidate', [
    TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, from_swap=True),
    TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, incoming=False),
    TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, incoming=True, known_counterparty=True)],
    ids=['swap', 'outgoing', 'own_wallet'])
def test_own_action_lifts_an_automatic_block(lists, candidate):
    JalTokenBlacklist.add(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, "NEW", auto=True)
    token_filter = TokenFilter(lists=lists)
    assert token_filter.accept(candidate)
    assert not JalTokenBlacklist.is_blacklisted(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH)
    JalTokenBlacklist.add(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, "NEW", auto=False)
    assert not token_filter.accept(candidate)
    assert JalTokenBlacklist.is_blacklisted(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH)


def test_allowlist_lifts_an_automatic_block(lists):
    token_filter = TokenFilter(lists=lists)
    dust = TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, ONEINCH_ETH, symbol="1INCH", incoming=True, value=None)
    JalTokenBlacklist.add(AssetLocation.ETH_BLOCKCHAIN, ONEINCH_ETH, "1INCH", auto=True)
    assert token_filter.accept(dust)
    assert not JalTokenBlacklist.is_blacklisted(AssetLocation.ETH_BLOCKCHAIN, ONEINCH_ETH)


# A token the filter blocked and lifted in the same run is not reported as hidden
def test_lifted_token_is_not_reported_as_quarantined(lists):
    token_filter = TokenFilter(lists=lists)
    assert not token_filter.accept(TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, incoming=True, value=None))
    assert len(token_filter.quarantined()) == 1
    assert token_filter.accept(TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, from_swap=True))
    assert token_filter.quarantined() == []


# An automatic record still rejects an unsolicited transfer that isn't on an allow-list, whatever its value
def test_automatic_block_rejects_a_stranger(lists):
    JalTokenBlacklist.add(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, "NEW", auto=True)
    valuable = TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, incoming=True, value=Decimal('1000'))
    assert TokenFilter(lists=lists).classify(valuable) == TokenVerdict.Blacklist


# Without the chain's lists the filter can't judge: the unpriceable Tron USDT of 20 Jul 2026 is imported
def test_no_lists_loaded_blocks_nothing(prepare_db):
    token_filter = TokenFilter(lists=TokenListProvider(fetcher=lambda url: b''))
    usdt = TokenCandidate(AssetLocation.TRX_BLOCKCHAIN, USDT_TRX, symbol="USDT", incoming=True, value=None)
    assert token_filter.accept(usdt)
    assert not JalTokenBlacklist.is_blacklisted(AssetLocation.TRX_BLOCKCHAIN, USDT_TRX)


# A chain that has no list at all (Hyperliquid) is still judged by value
def test_chain_without_lists_is_judged_by_value(prepare_db):
    assert not TokenListProvider.has_source(AssetLocation.HL_BLOCKCHAIN)
    token_filter = TokenFilter(lists=TokenListProvider(fetcher=lambda url: b''))
    dust = TokenCandidate(AssetLocation.HL_BLOCKCHAIN, "0x6781b92b6ea5d8ed37d275eb201f64af", symbol="MAX",
                          incoming=True, value=Decimal('0'))
    assert not token_filter.accept(dust)


def test_filter_of_a_batch(lists):
    token_filter = TokenFilter(lists=lists)
    candidates = [
        TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, ONEINCH_ETH, symbol="USDC", value=Decimal('50')),
        TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, SCAM_ETH, symbol="FAKE", incoming=True, value=None),
        TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, symbol="NEW", from_swap=True)
    ]
    accepted = token_filter.filter(candidates)
    assert [x.address for x in accepted] == [ONEINCH_ETH, NEW_ETH]
    assert JalTokenBlacklist.is_blacklisted(AssetLocation.ETH_BLOCKCHAIN, SCAM_ETH)
    assert len(JalTokenBlacklist.get_all()) == 1


# A filter names what it has hidden itself, once - a token that was blacklisted before is not its doing
def test_filter_remembers_what_it_quarantined(lists):
    JalTokenBlacklist.add(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, "OLD", auto=False)
    token_filter = TokenFilter(lists=lists)
    assert token_filter.quarantined() == []
    fake = TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, SCAM_ETH, symbol="FAKE", incoming=True, value=None)
    assert not token_filter.accept(fake)
    assert not token_filter.accept(fake)
    assert not token_filter.accept(TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, symbol="OLD"))
    assert token_filter.accept(TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, ONEINCH_ETH, symbol="USDC"))
    hidden = token_filter.quarantined()
    assert [(x.name_hint(), x.address(), x.is_auto()) for x in hidden] == [
        ("FAKE", normalize_address(AssetLocation.ETH_BLOCKCHAIN, SCAM_ETH), True)]


def test_dust_threshold_is_configurable(lists):
    candidate = TokenCandidate(AssetLocation.ETH_BLOCKCHAIN, NEW_ETH, incoming=True, value=Decimal('5'))
    assert TokenFilter(lists=lists).classify(candidate) == TokenVerdict.Import   # default threshold is 1
    assert TokenFilter(lists=lists, dust_threshold=Decimal('10')).classify(candidate) == TokenVerdict.Blacklist


# ----------------------------------------------------------------------------------------------------------------------
# The review dialog is the only way for the user to undo an automatic quarantine
def test_dialog_lists_and_removes(prepare_db):
    JalTokenBlacklist.add(AssetLocation.ETH_BLOCKCHAIN, "0xAbC1111111111111111111111111111111111111", "FAKE")
    JalTokenBlacklist.add(AssetLocation.SOL_BLOCKCHAIN, "SoLmint111111111111111111111111111111111111", "SPAM")
    dialog = TokenBlacklistDialog()
    model = dialog.model
    assert model.rowCount() == 2
    # Chain column is rendered as the enum name by the delegate installed on that column
    column = model.fieldIndex('location_id')
    delegate = dialog.ui.DataView.itemDelegateForColumn(column)
    assert delegate.displayText(model.data(model.index(0, column)), None) in ("Ethereum", "Solana")
    # Deleting a row un-blacklists the token
    dialog.ui.DataView.selectRow(0)
    address = model.data(model.index(0, model.fieldIndex('address')))
    location = model.record(0).value('location_id')
    dialog.OnRemove()
    dialog.OnCommit()
    assert model.rowCount() == 1
    assert not JalTokenBlacklist.is_blacklisted(location, address)
