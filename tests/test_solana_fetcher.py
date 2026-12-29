import json
from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from jal.constants import PredefinedAccountType, AssetLocation, AccountData, PredefinedAsset, SymbolId, \
    TokenList, TokenListKind
from jal.data_import.statement import JSF, Statement_ImportError
from jal.db.account import JalAccountCreator, JalAccount
from jal.db.asset import JalAsset, JalAssetCreator
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.db.staking import JalStakingBox
from jal.db.symbol import JalSymbol
from jal.db.settings import JalSettings
from jal.db.token_blacklist import is_solana_address
from jal.net import jupiter
from jal.net.chain_fetchers.fetcher import TransferMark
from jal.net.chain_fetchers.solana import SolanaFetcher, _STAKE_PROGRAM
from jal.net.token_lists import TokenListProvider

# The wallet the recorded fixture was anonymized onto - deterministic, valid, and obviously not anyone's real
# address - an on-chain address can't be anonymized afterwards, so a real one is never committed. Program ids
# and token mints in the fixture are the real, public ones: they are the same for every user of the chain.
WALLET = "JALW6VdPLoxJYjMAhBo5BK897aYkEYUpE9aSPaETA7KF"
JUP_MINT = "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"


@pytest.fixture
def sol_wallet(prepare_db):
    JalSettings().setValue("ApiKey_Helius", "test-key")
    # Helius reports a token movement as a mint address with no ticker or name attached, so the allow-list is both
    # what saves a real token from the spam filter and where its name comes from.
    TokenListProvider()._store(TokenList.JUPITER_VERIFIED, TokenListKind.Allow, AssetLocation.SOL_BLOCKCHAIN,
                               [{'address': JUP_MINT, 'symbol': 'JUP', 'name': 'Jupiter'}])
    account = JalAccountCreator(currency_id=2, number='', name='SOL wallet', investing=1, organization=1,
                                account_type=PredefinedAccountType.Wallet, address=WALLET,
                                chain=AssetLocation.SOL_BLOCKCHAIN).commit()
    assert account.id() == 1
    yield account


# Replaces the network with the recorded Helius answer. Returns the fetcher plus the list of 'until' cursors that
# were requested, so a test may assert on the paging.
@pytest.fixture
def fetcher(sol_wallet, data_path, monkeypatch):
    calls = []

    def fake_transactions(self, until):
        calls.append(until)
        with open(data_path + "sol_transactions.json", 'r', encoding='utf-8') as f:
            records = json.load(f)          # already chronological, as _get_transactions returns it
        if until:      # the real API stops at this signature; the recorded answer is cut here instead
            signatures = [x['signature'] for x in records]
            if until in signatures:
                records = records[signatures.index(until) + 1:]
        return records

    monkeypatch.setattr(SolanaFetcher, "_get_transactions", fake_transactions)
    monkeypatch.setattr(SolanaFetcher, "_balances_after", lambda self, signature: {})  # recorded withdrawals leave nothing
    instance = SolanaFetcher()
    instance.calls = calls
    yield instance


def _transfers(data) -> list:
    return data[JSF.TRANSFERS]


def _payments(data, kind) -> list:
    return [p for p in data.get(JSF.ASSET_PAYMENTS, []) if p['type'] == kind]


def _symbols_of(data, ticker) -> list:
    return [s['id'] for a in data[JSF.ASSETS] for s in a[JSF.SYMBOLS] if s['symbol'] == ticker]


# ----------------------------------------------------------------------------------------------------------------------
def test_is_solana_address_accepts_valid_and_rejects_malformed():
    assert is_solana_address(WALLET)
    assert is_solana_address(JUP_MINT)
    assert is_solana_address(_STAKE_PROGRAM)
    assert not is_solana_address('')
    assert not is_solana_address('too-short')
    assert not is_solana_address('0x1111111111111111111111111111111111111111')   # an EVM address
    assert not is_solana_address(WALLET + 'AAAA')                                # decodes to more than 32 bytes
    assert not is_solana_address(WALLET.replace('J', '0', 1))                    # '0' is not in the base58 alphabet


def test_counterparty_note_only_for_unknown_addresses(fetcher, sol_wallet):
    fetcher._account = sol_wallet
    external = "2bSYn32SzmtywQQYSWbENCFWi7cCZjeTDJHMf8gsStm1"
    # An outside counterparty is recorded, sender first, so the user can identify it
    assert fetcher._counterparty_note(external, True) == f"{external} → {WALLET}"
    assert fetcher._counterparty_note(external, False) == f"{WALLET} → {external}"


def test_counterparty_note_empty_between_known_wallets(fetcher, sol_wallet):
    # A second wallet the user owns: a transfer between two known accounts needs no address note
    other = "2bSYn32SzmtywQQYSWbENCFWi7cCZjeTDJHMf8gsStm1"
    JalAccountCreator(currency_id=2, number='', name='SOL wallet 2', investing=1, organization=1,
                      account_type=PredefinedAccountType.Wallet, address=other,
                      chain=AssetLocation.SOL_BLOCKCHAIN).commit()
    fetcher._account = sol_wallet
    assert fetcher._counterparty_note(other, True) == ''
    assert fetcher._counterparty_note(other, False) == ''


def test_native_asset_is_sol_without_address(fetcher, sol_wallet):
    data = fetcher.fetch(sol_wallet)
    sol = [a for a in data[JSF.ASSETS] if a[JSF.SYMBOLS][0]['symbol'] == 'SOL']
    assert len(sol) == 1
    # The native coin has no contract behind it, so it carries no address and is matched by ticker - which is safe
    # only because a chain's own coin is guaranteed by the chain, unlike a token's attacker-chosen ticker.
    assert 'address' not in sol[0][JSF.SYMBOLS][0]
    assert sol[0][JSF.SYMBOLS][0]['location'] == AssetLocation.SOL_BLOCKCHAIN


def test_token_carries_mint_address_and_listed_name(fetcher, sol_wallet):
    data = fetcher.fetch(sol_wallet)
    jup = [a for a in data[JSF.ASSETS] if a[JSF.SYMBOLS][0].get('address') == JUP_MINT]
    assert len(jup) == 1
    # Helius returns the mint only; the ticker and the name come from the allow-list that vouched for the token
    assert jup[0][JSF.SYMBOLS][0]['symbol'] == 'JUP'
    assert jup[0]['name'] == 'Jupiter'
    assert jup[0][JSF.SYMBOLS][0]['location'] == AssetLocation.SOL_BLOCKCHAIN


# The label Helius puts on a transaction describes what the transaction did, not what it did to this wallet: the
# recorded history contains a Jupiter swap typed 'UNKNOWN' and a bridge delivery typed 'SETTLE', and the wallet's
# own balance change is what decides the operation. A transaction that moved nothing of the wallet's is skipped.
def test_transactions_that_dont_touch_the_wallet_are_skipped(fetcher, sol_wallet):
    data = fetcher.fetch(sol_wallet)
    assert any("didn't move any of the wallet's assets" in reason for reason in fetcher.skipped())
    # ...and no operation carries the signature of either routing transaction
    routed = [tx['signature'] for tx in _recorded(fetcher)
              if tx['type'] in ('FULFILL', 'UNKNOWN') and tx['feePayer'] != WALLET]
    assert routed, "the fixture must contain routing transactions to make this meaningful"
    booked = {t['number'] for t in _transfers(data)} | {p['number'] for p in data.get(JSF.ASSET_PAYMENTS, [])}
    assert not (set(routed) & booked)


# An arriving asset is imported as an ordinary incoming transfer even when it is the far leg of a cross-chain move:
# a fetcher cannot tell one from any other receipt, so the user pairs it with its sending half afterwards.
def test_bridge_arrival_is_a_plain_incoming_transfer(fetcher, sol_wallet):
    data = fetcher.fetch(sol_wallet)
    assert not data.get(JSF.BRIDGES)          # nothing is guessed to be a bridge leg
    assert not data.get(JSF.SWAPS)
    settle = [tx for tx in _recorded(fetcher) if tx['type'] == 'SETTLE'][0]
    arrival = [t for t in _transfers(data) if t['number'] == settle['signature']]
    assert len(arrival) == 1
    assert arrival[0]['account'][0] == 0      # incoming: the sending side is the one JAL doesn't know
    assert arrival[0]['fee'] == Decimal('0')  # the wallet didn't pay for it, the bridge relayer did


def test_gas_is_charged_only_when_the_wallet_paid_it(fetcher, sol_wallet):
    data = fetcher.fetch(sol_wallet)
    for transfer in _transfers(data):
        signature = transfer['number']
        payer = [tx['feePayer'] for tx in _recorded(fetcher) if tx['signature'] == signature][0]
        if payer != WALLET:
            assert transfer['fee'] == Decimal('0'), "somebody else's fee must never be charged to the wallet"


# ----------------------------------------------------------------------------------------------------------------------
# Native staking: a stake account holds the wallet's lamports while they earn, so both directions are plain
# transfers to an account JAL doesn't know (the container pattern).
def test_staking_deposit_is_an_outgoing_transfer(fetcher, sol_wallet):
    data = fetcher.fetch(sol_wallet)
    staked = [tx for tx in _recorded(fetcher) if tx['type'] == 'STAKE_SOL']
    assert len(staked) == 2
    for tx in staked:
        transfer = [t for t in _transfers(data) if t['number'] == tx['signature']]
        assert len(transfer) == 1
        assert transfer[0]['account'][0] == 1                  # outgoing, from the wallet
        assert transfer[0]['fee'] > Decimal('0')               # the wallet signed it, so it paid the gas
        # The transfer is all a movement into the container can be recorded as, so it says so: the tag makes these
        # findable in the ledger and the stake account it went to is kept behind it
        assert transfer[0]['description'].startswith(TransferMark.CUSTODY)
        assert 'Staked to' in transfer[0]['description']
        # ... and the stake account is recorded as the counterparty ADDRESS as well, which is what lets a staking
        # box holding it settle this leg without being asked. The note names it too, but nothing can match on text.
        assert transfer[0]['counterparty_address'] in transfer[0]['description']
    # The amounts are the gross movements, with the transaction fee excluded rather than folded in
    amounts = sorted(t['withdrawal'] for t in _transfers(data)
                     if t['number'] in {tx['signature'] for tx in staked})
    assert amounts == [Decimal('2.919753195'), Decimal('5.90228288')]


def test_deactivation_moves_nothing_and_only_costs_gas(fetcher, sol_wallet):
    data = fetcher.fetch(sol_wallet)
    unstake = [tx for tx in _recorded(fetcher) if tx['type'] == 'UNSTAKE_SOL'][0]
    # The lamports stay in the stake account and change no hands - the stake merely stops earning
    assert not [t for t in _transfers(data) if t['number'] == unstake['signature']]
    gas = [p for p in _payments(data, JSF.PAYMENT_GAS_FEE) if p['number'] == unstake['signature']]
    assert len(gas) == 1
    assert gas[0]['amount'] == Decimal('0.000012755')
    # It is a command on the position, not a movement of it - stored as the event, with the instruction it called
    # named untranslated in the note the way every other chain names a call
    assert gas[0]['event'] == JSF.EVENT_POSITION_COMMAND
    assert gas[0]['description'] == 'deactivate()'


# The withdrawal returns more than was staked. The excess is the yield earned inside the container, so it is split
# off as a StakingReward while the principal returns as a transfer - which lands the box account back at zero.
def test_withdrawal_splits_principal_from_yield(fetcher, sol_wallet):
    data = fetcher.fetch(sol_wallet)
    withdrawal = [tx for tx in _recorded(fetcher) if tx['type'] == 'WITHDRAW'][0]
    transfer = [t for t in _transfers(data) if t['number'] == withdrawal['signature']]
    assert len(transfer) == 1
    assert transfer[0]['account'][0] == 0                          # incoming, back into the wallet
    assert transfer[0]['withdrawal'] == Decimal('2.919753195')     # exactly what had been staked
    reward = [p for p in _payments(data, JSF.PAYMENT_STAKING_REWARD) if p['number'] == withdrawal['signature']]
    assert len(reward) == 1
    assert reward[0]['amount'] == Decimal('0.001776114')           # 2.921529309 withdrawn - 2.919753195 staked
    assert transfer[0]['withdrawal'] + reward[0]['amount'] == Decimal('2.921529309')


# A withdrawal from a stake account JAL never saw filled has nothing to measure the yield against. Booking the
# unexplained excess as income would turn a returned deposit into earnings, which is the one error that must not
# happen here - so the whole amount comes back as principal and the user is told the yield wasn't separated.
def test_withdrawal_without_a_known_deposit_is_all_principal(fetcher, sol_wallet, monkeypatch):
    recorded = _recorded(fetcher)
    withdrawal = [tx for tx in recorded if tx['type'] == 'WITHDRAW'][0]
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [withdrawal])
    data = fetcher.fetch(sol_wallet)
    assert not _payments(data, JSF.PAYMENT_STAKING_REWARD)
    transfer = [t for t in _transfers(data) if t['number'] == withdrawal['signature']]
    assert transfer[0]['withdrawal'] == Decimal('2.921529309')     # the whole withdrawal, yield included
    assert any("predates the sync cursor" in reason for reason in fetcher.skipped())


# The staking state is what lets a later withdrawal be split, so it must survive between fetches - and, like the
# sync cursor, must never get ahead of the operations that justify it.
def test_staking_state_is_stored_only_after_import(fetcher, sol_wallet):
    staked = [tx for tx in _recorded(fetcher) if tx['type'] == 'STAKE_SOL'][:1]
    fetcher._get_transactions = lambda until: staked
    fetcher.fetch(sol_wallet)
    assert not JalAccount(1).get_data(AccountData.StakeAccounts)   # fetched, but not imported yet
    fetcher.import_fetched()
    stored = json.loads(JalAccount(1).get_data(AccountData.StakeAccounts))
    assert list(stored.values()) == ['2.919753195']


# ----------------------------------------------------------------------------------------------------------------------
def test_native_dust_is_recorded_as_dust_attack(fetcher, sol_wallet):
    data = fetcher.fetch(sol_wallet)
    sol_symbols = _symbols_of(data, 'SOL')
    incoming = [t for t in _transfers(data) if t['account'][0] == 0 and t['symbol'][0] in sol_symbols]
    # The recorded history has real incoming SOL alongside 1 lamport (1e-9 SOL) blasted at several addresses at
    # once - poisoning dust, well under the 0.001 SOL default threshold. The dust never becomes an ordinary
    # transfer...
    assert incoming, "the fixture has real incoming SOL too, not only dust"
    assert all(t['withdrawal'] >= Decimal('0.001') for t in incoming)
    # ...it is recorded as a DustAttack payment instead, so the balance it moved is still reconciled.
    dust = [p for p in data[JSF.ASSET_PAYMENTS] if p['type'] == JSF.PAYMENT_DUST_ATTACK]
    assert dust, "the fixture has 1-lamport dust blasted at several addresses"
    assert all(p['amount'] == Decimal('1E-9') for p in dust)


# The rule is judged on the RAW COIN AMOUNT against the chain's own threshold, never on a fiat value - unlike the
# old value-based rule, this needs no price data and so is never accidentally inert.
#
# The bounds are derived from the threshold in force instead of being written out as numbers. A literal here
# restates SolanaFetcher.native_dust_threshold, and goes on asserting the old figure once that default is retuned or
# the user edits the 'DustThreshold_SOL' setting - which is exactly how this test came to disagree with the code it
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


# A dust payment must reach the ledger even though the wallet's very first fetch has no SOL asset or quote of its
# own yet - the zero-basis fallback in AssetPayment.price() is what makes that safe (see the discussion that
# replaced the old value-based dust rule: requiring a quote is exactly what used to make dust detection inert).
def test_dust_attack_reaches_the_database_without_a_price(fetcher, sol_wallet):
    from jal.db.operations import AssetIncome
    fetcher.fetch(sol_wallet)
    fetcher.import_fetched()
    assert JalAsset.find({'symbol': 'SOL', 'type': PredefinedAsset.Crypto}).id() != 0   # created by the import itself
    dust = AssetIncome.get_list(sol_wallet.id(), subtype=AssetIncome.DustAttack)
    assert dust
    assert all(p.amount() == Decimal('1E-9') for p in dust)   # the raw SOL quantity is still recorded correctly
    assert all(p.price() == Decimal('0') for p in dust)       # ...but opened at a zero basis, having no quote to price it


# ----------------------------------------------------------------------------------------------------------------------
def test_cursor_is_used_and_advanced(fetcher, sol_wallet):
    fetcher.fetch(sol_wallet)
    assert fetcher.calls[0] == ''                    # nothing fetched before, so the whole history
    fetcher.import_fetched()
    cursor = JalAccount(1).get_data(AccountData.SyncCursor)
    assert is_solana_address(cursor) or len(cursor) > 40      # a signature, the only position the API accepts
    assert cursor == _recorded(fetcher)[-1]['signature']

    # A second run asks only for what happened after the stored position, and finds nothing new
    again = SolanaFetcher()
    again._get_transactions = fetcher._get_transactions
    data = again.fetch(JalAccount(1))
    assert not _transfers(data)


def test_halt_rolls_back_only_the_offending_transaction(fetcher, sol_wallet, monkeypatch):
    recorded = _recorded(fetcher)
    # A transaction the wallet paid for that both spends and receives goes through a program this fetcher has no
    # registry for. It must never be guessed at, so the import stops there and keeps everything before it.
    exchange = dict(recorded[1], signature='HaltingSignature', type='SWAP', instructions=[],
                    accountData=[{'account': WALLET, 'nativeBalanceChange': -1000000000,
                                  'tokenBalanceChanges': [{'userAccount': WALLET, 'mint': JUP_MINT,
                                                           'rawTokenAmount': {'tokenAmount': '5000000',
                                                                              'decimals': 6}}]}],
                    feePayer=WALLET, nativeTransfers=[], tokenTransfers=[])
    monkeypatch.setattr(SolanaFetcher, "_get_transactions",
                        lambda self, until: [recorded[0], exchange, recorded[1]])
    data = fetcher.fetch(sol_wallet)

    booked = {t['number'] for t in _transfers(data)}
    assert recorded[0]['signature'] in booked          # everything before the halt is kept
    assert 'HaltingSignature' not in booked            # the offending transaction is rolled back
    assert recorded[1]['signature'] not in booked      # and so is everything after it
    assert any("unrecognized program" in reason for reason in fetcher.skipped())
    assert not fetcher.complete()
    # The cursor parks on the last transaction that did import, so the halting one is retried next time
    fetcher.import_fetched()
    assert JalAccount(1).get_data(AccountData.SyncCursor) == recorded[0]['signature']


def test_import_creates_assets_and_is_idempotent(fetcher, sol_wallet):
    fetcher.fetch(sol_wallet)
    fetcher.import_fetched()
    assert JalAsset.find({'symbol': 'SOL', 'type': PredefinedAsset.Crypto}).id() > 0
    # The token is identified by its mint, never by the ticker the allow-list happens to give it
    jup = JalSymbol.find_by_identifier(SymbolId.SOL_ADDRESS, JUP_MINT)
    assert jup.id() and jup.symbol() == 'JUP'
    assert jup.location() == AssetLocation.SOL_BLOCKCHAIN
    assert jup.asset().type() == PredefinedAsset.Crypto
    first = len(JalAccount(1).dump_transfers())
    assert first > 0

    again = SolanaFetcher()
    again._get_transactions = fetcher._get_transactions
    again.fetch(JalAccount(1))
    again.import_fetched()
    # The cursor makes the second run see nothing, so no operation is duplicated
    assert len(JalAccount(1).dump_transfers()) == first



# ----------------------------------------------------------------------------------------------------------------------
# Sending a token to an address that has no account for it CREATES one, and the sender pays its rent-exempt minimum.
# The coin leaves the wallet but reaches nobody's balance: a token account is an account of its own, its lamports are
# not part of its owner's balance, and closing it later pays them to the OWNER rather than back to the sender. Left as
# a transfer it waits for a counterpart that does not exist - which is what leg 4596 of the real wallet did.
ATA = "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin"      # the token account created for the recipient
OTHER = "5tzFkiKscXHK5ZXCGbXZxdw7gTjjD1mBwuoFbhUvuAi9"    # an ordinary wallet address


def _rent_tx(recorded, incoming=False, is_token_account=True):
    lamports = 2039280
    # fee=0 keeps the arithmetic readable: Helius reports 'nativeBalanceChange' NET of the fee and the fetcher adds
    # it back, so a non-zero fee here would make the delta the rent minus the fee rather than the rent
    return dict(recorded, signature='RentSignature', type='TRANSFER', instructions=[], feePayer=WALLET, fee=0,
                accountData=[{'account': WALLET, 'nativeBalanceChange': lamports if incoming else -lamports,
                              'tokenBalanceChanges': []},
                             {'account': ATA, 'nativeBalanceChange': -lamports if incoming else lamports,
                              # what marks it a TOKEN account: its own token balance changed here
                              'tokenBalanceChanges': ([{'userAccount': OTHER, 'mint': JUP_MINT,
                                                        'rawTokenAmount': {'tokenAmount': '1000000',
                                                                           'decimals': 6}}]
                                                      if is_token_account else [])}],
                nativeTransfers=[{'fromUserAccount': ATA if incoming else WALLET,
                                  'toUserAccount': WALLET if incoming else ATA, 'amount': lamports}],
                tokenTransfers=[])


def test_rent_paid_into_a_token_account_is_not_a_transfer(fetcher, sol_wallet, monkeypatch):
    recorded = _recorded(fetcher)
    rent = _rent_tx(recorded[0])
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [rent])
    data = fetcher.fetch(sol_wallet)

    assert _transfers(data) == []                     # nothing is left waiting for a counterpart
    paid = _payments(data, JSF.PAYMENT_TOKEN_RENT)
    assert len(paid) == 1
    assert paid[0]['amount'] == Decimal('0.00203928')     # the rent-exempt minimum of a standard token account
    assert ATA in paid[0]['description'] and JUP_MINT in paid[0]['description']


def test_rent_returned_when_the_token_account_is_closed(fetcher, sol_wallet, monkeypatch):
    recorded = _recorded(fetcher)
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [_rent_tx(recorded[0], incoming=True)])
    data = fetcher.fetch(sol_wallet)

    assert _transfers(data) == []
    returned = _payments(data, JSF.PAYMENT_TOKEN_RENT_RETURN)
    assert len(returned) == 1 and returned[0]['amount'] == Decimal('0.00203928')
    assert not _payments(data, JSF.PAYMENT_TOKEN_RENT)


# The gas of the transaction must not go missing when the rent is pulled out of the deltas: with nothing else of the
# wallet's moving, the fee falls through to the chain action that _emit_transfers() charges for a transaction that
# only paid. Without this the wallet quietly keeps the fee it really spent.
def test_the_gas_of_a_rent_payment_is_still_charged(fetcher, sol_wallet, monkeypatch):
    recorded = _recorded(fetcher)
    rent = _rent_tx(recorded[0])
    rent['fee'] = 5000                                     # lamports, paid by the wallet
    rent['accountData'][0]['nativeBalanceChange'] = -2039280 - 5000     # Helius reports the change NET of the fee
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [rent])
    data = fetcher.fetch(sol_wallet)

    paid = _payments(data, JSF.PAYMENT_TOKEN_RENT)
    assert len(paid) == 1 and paid[0]['amount'] == Decimal('0.00203928')   # the rent itself is the gross amount
    gas = _payments(data, JSF.PAYMENT_GAS_FEE)
    assert len(gas) == 1 and gas[0]['amount'] == Decimal('0.000005')
    # This fetcher decodes no program or instruction name, so a plain call has nothing to say that its own subtype
    # does not already say - and it says nothing rather than repeating it in translated text
    assert gas[0]['description'] == ''
    assert _transfers(data) == []


# The rule is "the address is a token account", not "the amount is 2039280" - the rent-exempt minimum differs for a
# Token-2022 account with extensions, so matching on the constant would recognize only the common case.
def test_the_same_amount_to_an_ordinary_address_stays_a_transfer(fetcher, sol_wallet, monkeypatch):
    recorded = _recorded(fetcher)
    plain = _rent_tx(recorded[0], is_token_account=False)
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [plain])
    data = fetcher.fetch(sol_wallet)

    assert _payments(data, JSF.PAYMENT_TOKEN_RENT) == []
    transfers = _transfers(data)
    assert len(transfers) == 1 and transfers[0]['withdrawal'] == Decimal('0.00203928')


# A rent-exempt minimum cut (2 039 280 -> 1 488 440 lamports for a token account) let wallets withdraw the excess of
# an account that stays open with its tokens. The real transaction's shape: no 'nativeTransfers', no token balance
# change, only a WithdrawExcessLamports instruction ('f') naming the token account and the wallet as destination.
OTHER_ATA = "8sLbNZoA1cfnvMJLPfp98ZLAnFSYCFApfJKMbiXNLwxj"


def _rent_release_tx(recorded, releases):
    fee = 5001
    returned = sum(lamports for _account, lamports, _data in releases)
    return dict(recorded, signature='ReleaseSignature', type='UNKNOWN', feePayer=WALLET, fee=fee,
                accountData=[{'account': WALLET, 'nativeBalanceChange': returned - fee, 'tokenBalanceChanges': []}]
                + [{'account': account, 'nativeBalanceChange': -lamports, 'tokenBalanceChanges': []}
                   for account, lamports, _data in releases],
                instructions=[{'programId': 'TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA', 'data': data,
                               'accounts': [account, WALLET, WALLET], 'innerInstructions': []}
                              for account, _lamports, data in releases],
                nativeTransfers=[], tokenTransfers=[])


def test_excess_rent_withdrawn_from_an_open_token_account(fetcher, sol_wallet, monkeypatch):
    recorded = _recorded(fetcher)
    tx = _rent_release_tx(recorded[0], [(ATA, 550841, 'f')])
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [tx])
    data = fetcher.fetch(sol_wallet)

    assert _transfers(data) == [] and not fetcher.skipped()     # neither a halt nor a transfer waiting for a pair
    returned = _payments(data, JSF.PAYMENT_TOKEN_RENT_RETURN)
    assert len(returned) == 1 and returned[0]['amount'] == Decimal('0.000550841')    # gross, the fee added back
    assert ATA in returned[0]['description']
    assert returned[0]['fee'] == Decimal('0.000005001') and returned[0]['fee_account'] == 1   # the gas of taking it
    assert _payments(data, JSF.PAYMENT_GAS_FEE) == []


def test_rent_of_several_closed_accounts_is_one_return(fetcher, sol_wallet, monkeypatch):
    recorded = _recorded(fetcher)
    tx = _rent_release_tx(recorded[0], [(ATA, 2039280, 'A'), (OTHER_ATA, 2039280, 'A')])
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [tx])
    data = fetcher.fetch(sol_wallet)

    returned = _payments(data, JSF.PAYMENT_TOKEN_RENT_RETURN)
    assert len(returned) == 1 and returned[0]['amount'] == Decimal('0.00407856')
    assert ATA in returned[0]['description'] and OTHER_ATA in returned[0]['description']


# Only an amount the released accounts fully explain is a rent return; anything else still halts for review
def test_rent_release_that_does_not_explain_the_amount_halts(fetcher, sol_wallet, monkeypatch):
    recorded = _recorded(fetcher)
    tx = _rent_release_tx(recorded[0], [(ATA, 550841, 'f')])
    tx['accountData'][0]['nativeBalanceChange'] += 1000000      # more SOL arrived than the account gave up
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [tx])
    data = fetcher.fetch(sol_wallet)

    assert _payments(data, JSF.PAYMENT_TOKEN_RENT_RETURN) == []
    assert any("no counterpart" in reason for reason in fetcher.skipped())


def test_rent_return_reaches_the_database_as_income(fetcher, sol_wallet, monkeypatch):
    from jal.db.operations import AssetIncome, FeeKind
    recorded = _recorded(fetcher)
    tx = _rent_release_tx(recorded[0], [(ATA, 550841, 'f')])
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [tx])
    sol_wallet.set_data(AccountData.Precision, 9)     # lamports; the default 2 digits would round it all away
    fetcher.fetch(sol_wallet)
    fetcher.import_fetched()
    Ledger().rebuild(from_timestamp=0)

    returned = AssetIncome.get_list(sol_wallet.id(), subtype=AssetIncome.TokenRentReturn)
    assert len(returned) == 1 and returned[0].amount() == Decimal('0.000550841')
    fees = returned[0].fees()
    assert len(fees) == 1 and fees[0].amount() == Decimal('0.000005001') and fees[0].kind() == FeeKind.Gas
    assert sol_wallet.get_asset_amount(2**31, returned[0].asset().id()) == Decimal('0.000545840')   # net of the gas


# ----------------------------------------------------------------------------------------------------------------------
# An RFQ fill (jup.ag): the market maker pays the fee, the wallet's SOL goes straight into the MAKER's wSOL account
# and is synced there, and the maker sends the token back. Shape and amounts of a real fill, addresses replaced.
MAKER = "Hx6LbkMHe69DYawhPyVNs8Apa6tyfogfzQV6a7XkwBUU"
MAKER_WSOL = "4kHDdvEuwYxbJhGzDtWjaWq8d4XuRYaEDvgh7d8zaRmD"
MAKER_JUP = "3Gq4YpAzJQ5yhFg6Xhm4iGqGQ7E5Fq9rEYG5LJ3YbWdK"
WALLET_JUP = "7Ym4qWbVqLMbJ2dh3S8tL6R3XcQVwM3kZr1N8gN4mQpB"
WSOL_MINT = "So11111111111111111111111111111111111111112"


def _rfq_tx(recorded, wrapped='6150000000', sent=6150000000):
    return dict(recorded, signature='RfqSignature', type='INITIALIZE_ACCOUNT', feePayer=MAKER, fee=10315,
                instructions=[],
                accountData=[{'account': MAKER, 'nativeBalanceChange': -10315, 'tokenBalanceChanges': []},
                             {'account': WALLET, 'nativeBalanceChange': -sent, 'tokenBalanceChanges': []},
                             {'account': MAKER_WSOL, 'nativeBalanceChange': sent,
                              'tokenBalanceChanges': [{'userAccount': MAKER, 'mint': WSOL_MINT, 'tokenAccount': MAKER_WSOL,
                                                       'rawTokenAmount': {'tokenAmount': wrapped, 'decimals': 9}}]},
                             {'account': WALLET_JUP, 'nativeBalanceChange': 0,
                              'tokenBalanceChanges': [{'userAccount': WALLET, 'mint': JUP_MINT, 'tokenAccount': WALLET_JUP,
                                                       'rawTokenAmount': {'tokenAmount': '1842232262', 'decimals': 6}}]},
                             {'account': MAKER_JUP, 'nativeBalanceChange': 0,
                              'tokenBalanceChanges': [{'userAccount': MAKER, 'mint': JUP_MINT, 'tokenAccount': MAKER_JUP,
                                                       'rawTokenAmount': {'tokenAmount': '-1842232262', 'decimals': 6}}]}],
                nativeTransfers=[{'fromUserAccount': WALLET, 'toUserAccount': MAKER_WSOL, 'amount': sent}],
                tokenTransfers=[{'fromUserAccount': MAKER, 'toUserAccount': WALLET, 'fromTokenAccount': MAKER_JUP,
                                 'toTokenAccount': WALLET_JUP, 'tokenAmount': 1842.232262, 'mint': JUP_MINT}])


def test_sol_wrapped_into_the_makers_account_is_paid_to_the_maker_not_rent(fetcher, sol_wallet, monkeypatch):
    recorded = _recorded(fetcher)
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [_rfq_tx(recorded[0])])
    data = fetcher.fetch(sol_wallet)

    assert _payments(data, JSF.PAYMENT_TOKEN_RENT) == []
    sol = _symbols_of(data, 'SOL')[0]
    jup = _symbols_of(data, 'JUP')[0]
    legs = {t['symbol'][0]: t for t in _transfers(data)}
    assert set(legs) == {sol, jup}          # two legs for the user to convert into a swap
    assert legs[sol]['account'][:2] == [1, 0] and legs[sol]['withdrawal'] == Decimal('6.15')
    assert legs[jup]['account'][:2] == [0, 1] and legs[jup]['withdrawal'] == Decimal('1842.232262')
    assert legs[sol]['counterparty_address'] == MAKER and legs[jup]['counterparty_address'] == MAKER
    assert legs[sol]['fee'] == 0 and legs[jup]['fee'] == 0     # the maker paid the fee


# A wSOL account created in the same transaction also takes its rent-exempt minimum, which stays rent
def test_what_the_wrapped_sol_does_not_explain_stays_rent(fetcher, sol_wallet, monkeypatch):
    recorded = _recorded(fetcher)
    monkeypatch.setattr(SolanaFetcher, "_get_transactions",
                        lambda self, until: [_rfq_tx(recorded[0], sent=6150000000 + 2039280)])
    data = fetcher.fetch(sol_wallet)

    rent = _payments(data, JSF.PAYMENT_TOKEN_RENT)
    assert len(rent) == 1 and rent[0]['amount'] == Decimal('0.00203928')
    sol = _symbols_of(data, 'SOL')[0]
    assert [t['withdrawal'] for t in _transfers(data) if t['symbol'][0] == sol] == [Decimal('6.15')]


# The order engine of JupiterZ names the taker, which makes the fill a swap although the maker paid the fee
def _order_engine(taker=WALLET):
    return [{'programId': "61DFfeTKM7trxYcPQCM78bJ794ddZprZpAwAnLiwTpYH", 'data': '6eJf9oMKvMXiX5',
             'accounts': [taker, MAKER], 'innerInstructions': []}]


# The other direction: the maker's SOL is unwrapped and paid to the wallet. Shape and amounts of a real fill.
def _rfq_sale_tx(recorded, taker=WALLET):
    return dict(recorded, signature='RfqSignature', type='UNKNOWN', feePayer=MAKER, fee=10105,
                instructions=_order_engine(taker),
                accountData=[{'account': MAKER, 'nativeBalanceChange': -10105, 'tokenBalanceChanges': []},
                             {'account': WALLET, 'nativeBalanceChange': 87248053, 'tokenBalanceChanges': []},
                             {'account': MAKER_WSOL, 'nativeBalanceChange': -87248053, 'tokenBalanceChanges': [
                                 {'userAccount': MAKER, 'mint': WSOL_MINT,
                                  'rawTokenAmount': {'tokenAmount': '-87248053', 'decimals': 9}}]},
                             {'account': WALLET_JUP, 'nativeBalanceChange': 0, 'tokenBalanceChanges': [
                                 {'userAccount': WALLET, 'mint': JUP_MINT,
                                  'rawTokenAmount': {'tokenAmount': '-5000000', 'decimals': 6}}]}],
                nativeTransfers=[{'fromUserAccount': MAKER, 'toUserAccount': WALLET, 'amount': 87248053}],
                tokenTransfers=[{'fromUserAccount': WALLET, 'toUserAccount': MAKER, 'tokenAmount': 5, 'mint': JUP_MINT}])


def _check_rfq_swap(data, sold, bought):
    assert _transfers(data) == [] and len(data[JSF.SWAPS]) == 1
    swap = data[JSF.SWAPS][0]
    assert (swap['out_symbol'], swap['out_qty']) == (_symbols_of(data, sold[0])[0], Decimal(sold[1]))
    assert (swap['in_symbol'], swap['in_qty']) == (_symbols_of(data, bought[0])[0], Decimal(bought[1]))
    assert swap['description'] == 'JupiterZ' and 'fee_qty' not in swap      # the maker paid the fee


def test_token_sold_for_sol_through_jupiterz_is_a_swap(fetcher, sol_wallet, monkeypatch):
    tx = _rfq_sale_tx(_recorded(fetcher)[0])
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [tx])
    data = fetcher.fetch(sol_wallet)

    _check_rfq_swap(data, ('JUP', '5'), ('SOL', '0.087248053'))
    assert data.get(JSF.ASSET_PAYMENTS, []) == []       # the SOL isn't taken for a returned rent


@pytest.mark.parametrize("rent", [0, 2039280])
def test_token_bought_for_sol_through_jupiterz_is_a_swap(fetcher, sol_wallet, monkeypatch, rent):
    tx = dict(_rfq_tx(_recorded(fetcher)[0], sent=6150000000 + rent), instructions=_order_engine())
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [tx])
    data = fetcher.fetch(sol_wallet)

    _check_rfq_swap(data, ('SOL', '6.15'), ('JUP', '1842.232262'))
    assert sum(x['amount'] for x in _payments(data, JSF.PAYMENT_TOKEN_RENT)) == Decimal(rent) / 10 ** 9


# A fill of somebody else's order that moves the wallet's assets stays two transfers
def test_a_fill_with_another_taker_is_not_a_swap(fetcher, sol_wallet, monkeypatch):
    tx = _rfq_sale_tx(_recorded(fetcher)[0], taker=OTHER)
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [tx])
    data = fetcher.fetch(sol_wallet)

    assert data.get(JSF.SWAPS, []) == [] and len(_transfers(data)) == 2


# ----------------------------------------------------------------------------------------------------------------------
# A swap through an AMM route of jup.ag, paid for by the wallet: the SOL arrives by closing a wSOL account opened in the
# same transaction. Shape and amounts of a real swap, addresses replaced.
JUP_SWAP = "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4"
ATA_PROGRAM = "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"
TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TEMP_WSOL = OTHER_ATA
SWAP_FEE = 10407


def _amm_tx(recorded, jup=-10000000, sol=32549014, rent=0, program=JUP_SWAP):
    instructions = [{'programId': ATA_PROGRAM, 'data': '2', 'accounts': [WALLET, TEMP_WSOL, WALLET, WSOL_MINT],
                     'innerInstructions': []},
                    {'programId': program, 'data': '37MZM8vwf4KF', 'accounts': [WALLET, WALLET_JUP, TEMP_WSOL],
                     'innerInstructions': []},
                    {'programId': TOKEN_PROGRAM, 'data': 'A', 'accounts': [TEMP_WSOL, WALLET, WALLET],
                     'innerInstructions': []}]
    if rent > 0:
        instructions.insert(0, {'programId': ATA_PROGRAM, 'data': '2', 'innerInstructions': [],
                                'accounts': [WALLET, WALLET_JUP, WALLET, JUP_MINT]})
    if rent < 0:
        instructions.append({'programId': TOKEN_PROGRAM, 'data': 'A', 'innerInstructions': [],
                             'accounts': [WALLET_JUP, WALLET, WALLET]})
    return dict(recorded, signature='SwapSignature', type='SWAP', feePayer=WALLET, fee=SWAP_FEE,
                instructions=instructions, tokenTransfers=[],
                accountData=[{'account': WALLET, 'nativeBalanceChange': sol - rent - SWAP_FEE,
                              'tokenBalanceChanges': []},
                             {'account': TEMP_WSOL, 'nativeBalanceChange': 0, 'tokenBalanceChanges': []},
                             {'account': WALLET_JUP, 'nativeBalanceChange': rent,
                              'tokenBalanceChanges': [{'userAccount': WALLET, 'mint': JUP_MINT, 'tokenAccount': WALLET_JUP,
                                                       'rawTokenAmount': {'tokenAmount': str(jup), 'decimals': 6}}]}],
                nativeTransfers=[{'fromUserAccount': WALLET, 'toUserAccount': WALLET_JUP if rent > 0 else TEMP_WSOL,
                                  'amount': abs(rent) or 754475},
                                 {'fromUserAccount': TEMP_WSOL, 'toUserAccount': WALLET, 'amount': 33303489}])


def _fetch_amm(fetcher, sol_wallet, monkeypatch, **shape):
    tx = _amm_tx(_recorded(fetcher)[0], **shape)
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [tx])
    return fetcher.fetch(sol_wallet)


def test_token_sold_for_sol_through_jupiter_is_a_swap(fetcher, sol_wallet, monkeypatch):
    data = _fetch_amm(fetcher, sol_wallet, monkeypatch)
    sol, jup = _symbols_of(data, 'SOL')[0], _symbols_of(data, 'JUP')[0]

    assert _transfers(data) == [] and data.get(JSF.ASSET_PAYMENTS, []) == [] and not fetcher.skipped()
    assert len(data[JSF.SWAPS]) == 1
    swap = data[JSF.SWAPS][0]
    assert (swap['out_symbol'], swap['out_qty']) == (jup, Decimal('10'))
    assert (swap['in_symbol'], swap['in_qty']) == (sol, Decimal('0.032549014'))       # after the platform fee
    assert (swap['fee_symbol'], swap['fee_qty']) == (sol, Decimal('0.000010407'))
    assert swap['description'] == 'Jupiter Swap' and swap['tx_hash'] == 'SwapSignature'


# The rent of the token account opened for the bought token is neither a part of the price nor lost
def test_rent_of_an_account_opened_by_a_swap_is_not_a_part_of_the_price(fetcher, sol_wallet, monkeypatch):
    data = _fetch_amm(fetcher, sol_wallet, monkeypatch, jup=1842232262, sol=-6150000000, rent=2039280)
    sol, jup = _symbols_of(data, 'SOL')[0], _symbols_of(data, 'JUP')[0]

    swap = data[JSF.SWAPS][0]
    assert (swap['out_symbol'], swap['out_qty']) == (sol, Decimal('6.15'))
    assert (swap['in_symbol'], swap['in_qty']) == (jup, Decimal('1842.232262'))
    rent = _payments(data, JSF.PAYMENT_TOKEN_RENT)
    assert [x['amount'] for x in rent] == [Decimal('0.00203928')] and WALLET_JUP in rent[0]['description']
    assert _transfers(data) == [] and _payments(data, JSF.PAYMENT_TOKEN_RENT_RETURN) == []


def test_rent_of_an_account_closed_by_a_swap_is_not_a_part_of_the_proceeds(fetcher, sol_wallet, monkeypatch):
    data = _fetch_amm(fetcher, sol_wallet, monkeypatch, rent=-2039280)

    assert data[JSF.SWAPS][0]['in_qty'] == Decimal('0.032549014')
    assert [x['amount'] for x in _payments(data, JSF.PAYMENT_TOKEN_RENT_RETURN)] == [Decimal('0.00203928')]


def test_the_same_swap_through_an_unknown_program_halts(fetcher, sol_wallet, monkeypatch):
    data = _fetch_amm(fetcher, sol_wallet, monkeypatch, program=OTHER)

    assert data.get(JSF.SWAPS, []) == [] and _transfers(data) == []
    assert any("unrecognized program" in reason for reason in fetcher.skipped())


# Two assets paid for one: a registered program doesn't make that shape a swap
def test_a_swap_program_moving_more_than_two_assets_halts(fetcher, sol_wallet, monkeypatch):
    tx = _amm_tx(_recorded(fetcher)[0])
    tx['accountData'].append({'account': ATA, 'nativeBalanceChange': 0, 'tokenBalanceChanges': [
        {'userAccount': WALLET, 'mint': OTHER, 'rawTokenAmount': {'tokenAmount': '-5000000', 'decimals': 6}}]})
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [tx])
    data = fetcher.fetch(sol_wallet)

    assert data.get(JSF.SWAPS, []) == []
    assert any("unrecognized program" in reason for reason in fetcher.skipped())


# ----------------------------------------------------------------------------------------------------------------------
# A jup.ag limit order: placing it moves the token to the wallet's own vault, a plain address, and pays the rent of two
# accounts of the vault; cancelling moves it back and returns one of them. Real shapes, addresses replaced.
VAULT, ORDER_ACCOUNT, VAULT_ATA = MAKER, MAKER_JUP, MAKER_WSOL
ORDER_RENT = 1488440


def _order_tx(recorded, cancel=False, extra=0):
    sign, fee = (1, 15148) if cancel else (-1, 28392)
    ata = 0 if cancel else ORDER_RENT
    sender, receiver = (VAULT, WALLET) if cancel else (WALLET, VAULT)
    instructions = [{'programId': TOKEN_PROGRAM, 'data': 'A', 'accounts': [ORDER_ACCOUNT, WALLET, VAULT],
                     'innerInstructions': []}] if cancel else \
        [{'programId': ATA_PROGRAM, 'data': '2', 'accounts': [WALLET, VAULT_ATA, VAULT, OTHER], 'innerInstructions': []}]
    return dict(recorded, signature='CancelSignature' if cancel else 'OrderSignature', type='TRANSFER', feePayer=WALLET,
                fee=fee, instructions=instructions,
                accountData=[{'account': WALLET, 'nativeBalanceChange': sign * ORDER_RENT - ata - extra - fee,
                              'tokenBalanceChanges': []},
                             {'account': ORDER_ACCOUNT, 'nativeBalanceChange': -sign * ORDER_RENT, 'tokenBalanceChanges': [
                                 {'userAccount': VAULT, 'mint': JUP_MINT,
                                  'rawTokenAmount': {'tokenAmount': str(-sign * 529821989), 'decimals': 6}}]},
                             {'account': WALLET_JUP, 'nativeBalanceChange': 0, 'tokenBalanceChanges': [
                                 {'userAccount': WALLET, 'mint': JUP_MINT,
                                  'rawTokenAmount': {'tokenAmount': str(sign * 529821989), 'decimals': 6}}]},
                             {'account': VAULT_ATA, 'nativeBalanceChange': ata, 'tokenBalanceChanges': []}],
                nativeTransfers=[{'fromUserAccount': ORDER_ACCOUNT, 'toUserAccount': WALLET, 'amount': ORDER_RENT}] if cancel
                else [{'fromUserAccount': WALLET, 'toUserAccount': VAULT_ATA, 'amount': ORDER_RENT},
                      {'fromUserAccount': WALLET, 'toUserAccount': ORDER_ACCOUNT, 'amount': ORDER_RENT}],
                tokenTransfers=[{'fromUserAccount': sender, 'toUserAccount': receiver, 'mint': JUP_MINT,
                                 'tokenAmount': 529.821989}])


def _vault_box(sol_wallet):
    return JalStakingBox.create(sol_wallet, "Jupiter orders", protocol="Jupiter orders",
                                chain=AssetLocation.SOL_BLOCKCHAIN, address=VAULT)


def test_placing_a_limit_order_is_a_transfer_and_rent(fetcher, sol_wallet, monkeypatch):
    tx = _order_tx(_recorded(fetcher)[0])
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [tx])
    data = fetcher.fetch(sol_wallet)

    assert len(_transfers(data)) == 1       # the order may be placed before its box exists
    leg = _transfers(data)[0]
    assert leg['account'][:2] == [1, 0] and leg['withdrawal'] == Decimal('529.821989')
    assert leg['counterparty_address'] == VAULT and leg['fee'] == Decimal('0.000028392')
    rent = _payments(data, JSF.PAYMENT_TOKEN_RENT)
    assert [x['amount'] for x in rent] == [Decimal('0.00297688')]      # one record, equal ones look like duplicates
    assert VAULT_ATA in rent[0]['description'] and ORDER_ACCOUNT in rent[0]['description']
    fetcher.import_fetched()
    assert Decimal(JalDB._read("SELECT amount FROM fees WHERE kind=2", check_unique=True)) == Decimal('0.00297688')


def test_sol_the_opened_accounts_do_not_explain_stays_a_transfer(fetcher, sol_wallet, monkeypatch):
    tx = _order_tx(_recorded(fetcher)[0], extra=1000000)
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [tx])
    data = fetcher.fetch(sol_wallet)

    assert _payments(data, JSF.PAYMENT_TOKEN_RENT) == []
    sol = _symbols_of(data, 'SOL')[0]
    assert [t['withdrawal'] for t in _transfers(data) if t['symbol'][0] == sol] == [Decimal('0.00397688')]


def test_a_cancelled_limit_order_empties_its_box(fetcher, sol_wallet, monkeypatch):
    recorded = _recorded(fetcher)[0]
    box = _vault_box(sol_wallet)
    sol_wallet.set_data(AccountData.Precision, 9)
    order, cancel = _order_tx(recorded), _order_tx(recorded, cancel=True)
    cancel['timestamp'] = order['timestamp'] + 1000
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [order, cancel])
    monkeypatch.setattr(SolanaFetcher, "_history_of", lambda self, address, until: [order, cancel])   # of the vault
    data = fetcher.fetch(sol_wallet)

    assert not fetcher.skipped() and len(_transfers(data)) == 2
    returned = _payments(data, JSF.PAYMENT_TOKEN_RENT_RETURN)
    assert [x['amount'] for x in returned] == [Decimal('0.00148844')]
    assert _transfers(data)[1]['fee'] == Decimal('0.000015148')
    fetcher.import_fetched()
    legs = JalAccount(1).dump_transfers()
    assert len(legs) == 2
    ends = JalDB._read("SELECT COUNT(*) FROM transfers WHERE withdrawal_account IS NULL OR deposit_account IS NULL")
    assert ends == 0        # both settled into the box by its address
    moved = JalDB._read("SELECT COUNT(DISTINCT withdrawal) FROM transfers WHERE :box IN (withdrawal_account, deposit_account)",
                        [(":box", box.id())])
    assert moved == 1       # the same amount went in and came out


# The wallet had closed its account of the token, so the cancel opens a new one and pays its rent
def test_a_cancel_into_a_new_token_account_books_both_rents(fetcher, sol_wallet, monkeypatch):
    _vault_box(sol_wallet)
    cancel = _order_tx(_recorded(fetcher)[0], cancel=True)
    cancel['instructions'].append({'programId': ATA_PROGRAM, 'data': '2', 'accounts': [WALLET, WALLET_JUP, WALLET, JUP_MINT],
                                   'innerInstructions': []})
    cancel['accountData'][0]['nativeBalanceChange'] -= 790525
    cancel['accountData'][2]['nativeBalanceChange'] = 790525
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [cancel])
    monkeypatch.setattr(SolanaFetcher, "_history_of", lambda self, address, until: [cancel])
    data = fetcher.fetch(sol_wallet)

    assert not fetcher.skipped() and len(_transfers(data)) == 1
    assert [x['amount'] for x in _payments(data, JSF.PAYMENT_TOKEN_RENT)] == [Decimal('0.000790525')]
    assert [x['amount'] for x in _payments(data, JSF.PAYMENT_TOKEN_RENT_RETURN)] == [Decimal('0.00148844')]


def test_a_cancelled_order_without_a_box_halts_and_names_the_vault(fetcher, sol_wallet, monkeypatch):
    tx = _order_tx(_recorded(fetcher)[0], cancel=True)
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [tx])
    data = fetcher.fetch(sol_wallet)

    assert _transfers(data) == [] and _payments(data, JSF.PAYMENT_TOKEN_RENT_RETURN) == []
    assert any("no counterpart" in reason and VAULT in reason for reason in fetcher.skipped())


# A filled order: the keeper pays the fee, the vault gives the sold token and the bought one goes to 'receiver' in the same
# transaction. Shapes of real fills, addresses replaced. Amounts are {(owner, mint): raw amount}, SOL is paid natively.
KEEPER, KEEPER_FEE = OTHER, 16782
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
HOP_MINT = "So11111111111111111111111111111111111111112"


def _fill_tx(recorded, amounts, sol=0, program=JUP_SWAP, listed=True, signature='FillSignature', sent=(), after=1000):
    accounts = [{'account': f"account{i}", 'nativeBalanceChange': 0, 'tokenBalanceChanges': [
                    {'userAccount': owner, 'mint': mint, 'rawTokenAmount': {'tokenAmount': str(amount),
                                                                            'decimals': 9 if mint == HOP_MINT else 6}}]}
                for i, ((owner, mint), amount) in enumerate(amounts.items())]
    if listed:
        accounts.append({'account': WALLET, 'nativeBalanceChange': sol, 'tokenBalanceChanges': []})
    return dict(recorded, signature=signature, type='UNKNOWN', feePayer=KEEPER, fee=KEEPER_FEE, nativeTransfers=[],
                timestamp=recorded['timestamp'] + after, accountData=accounts,
                instructions=[{'programId': program, 'data': '37MZM8vwf4KF', 'accounts': [], 'innerInstructions': []}],
                tokenTransfers=[{'fromUserAccount': VAULT, 'toUserAccount': OTHER, 'mint': mint, 'tokenAmount': 1}
                                for mint in sent])


# Fetches the placed order followed by 'txs'; only those that list the wallet are in the wallet's own history
def _fetch_orders(fetcher, monkeypatch, wallet, txs, order=True):
    TokenListProvider()._store(TokenList.JUPITER_VERIFIED, TokenListKind.Allow, AssetLocation.SOL_BLOCKCHAIN,
                               [{'address': JUP_MINT, 'symbol': 'JUP', 'name': 'Jupiter'},
                                {'address': USDC_MINT, 'symbol': 'USDC', 'name': 'USD Coin'}])
    wallet.set_data(AccountData.Precision, 9)
    history = ([_order_tx(_recorded(fetcher)[0])] if order else []) + txs

    def read(self, address, until):
        found = [x for x in history if any(y['account'] == address for y in x['accountData'])] if address == WALLET \
            else history
        signatures = [x['signature'] for x in found]
        return found[signatures.index(until) + 1:] if until in signatures else found
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: read(self, WALLET, until))
    monkeypatch.setattr(SolanaFetcher, "_history_of", read)
    return fetcher.fetch(wallet)


SOLD = {(VAULT, JUP_MINT): -529821989}


@pytest.mark.parametrize("program", [JUP_SWAP, "61DFfeTKM7trxYcPQCM78bJ794ddZprZpAwAnLiwTpYH"])
@pytest.mark.parametrize("bought, sol, ticker, qty", [({(WALLET, USDC_MINT): 212000000}, 0, 'USDC', '212'),
                                                      ({}, 2500000000, 'SOL', '2.5')])
def test_a_filled_order_is_a_swap_from_its_box_to_the_wallet(fetcher, sol_wallet, monkeypatch, program, bought, sol,
                                                             ticker, qty):
    box = _vault_box(sol_wallet)
    data = _fetch_orders(fetcher, monkeypatch, sol_wallet,
                         [_fill_tx(_recorded(fetcher)[0], SOLD | bought, sol=sol, program=program)])

    assert not fetcher.skipped() and len(_transfers(data)) == 1 and len(data[JSF.SWAPS]) == 1
    swap = data[JSF.SWAPS][0]
    assert (swap['out_symbol'], swap['out_qty']) == (_symbols_of(data, 'JUP')[0], Decimal('529.821989'))
    assert (swap['in_symbol'], swap['in_qty']) == (_symbols_of(data, ticker)[0], Decimal(qty))
    assert 'fee_qty' not in swap      # the keeper paid it
    fetcher.import_fetched()
    stored = JalDB._read("SELECT account_id, in_account_id, tx_hash, in_tx_hash, timestamp=in_timestamp AS same FROM swaps",
                         named=True)
    assert stored == {'account_id': box.id(), 'in_account_id': 1, 'tx_hash': 'FillSignature',
                      'in_tx_hash': 'FillSignature', 'same': 1}


def test_partial_fills_and_the_cancelled_rest_empty_the_box(fetcher, sol_wallet, monkeypatch):
    box = _vault_box(sol_wallet)
    recorded = _recorded(fetcher)[0]
    fills = [_fill_tx(recorded, {(VAULT, JUP_MINT): -sold, (WALLET, USDC_MINT): bought}, signature=f"Fill{i}", after=i)
             for i, (sold, bought) in enumerate([(200000000, 80000000), (300000000, 126000000)], start=1)]
    rest = _fill_tx(recorded, {(VAULT, JUP_MINT): -29821989, (WALLET, JUP_MINT): 29821989}, program=TOKEN_PROGRAM,
                    signature='Rest', after=10)
    rest['tokenTransfers'] = [{'fromUserAccount': VAULT, 'toUserAccount': WALLET, 'mint': JUP_MINT, 'tokenAmount': 29.8}]
    data = _fetch_orders(fetcher, monkeypatch, sol_wallet, fills + [rest])

    assert [x['out_qty'] for x in data[JSF.SWAPS]] == [Decimal('200'), Decimal('300')]
    fetcher.import_fetched()
    assert _box_quantities(box) == {'JUP': Decimal('0')}


# Balance of the box as its stored operations make it
def _box_quantities(box) -> dict:
    balance = {}
    for sql in ("SELECT symbol_id, withdrawal, deposit_account=:box, 1 FROM transfers "
                "WHERE :box IN (withdrawal_account, deposit_account)",
                "SELECT out_symbol_id, out_qty, 0, 1 FROM swaps WHERE account_id=:box",
                "SELECT in_symbol_id, in_qty, 1, 1 FROM swaps WHERE COALESCE(in_account_id, account_id)=:box"):
        query = JalDB._exec(sql, [(":box", box.id())])
        while query.next():
            symbol, qty, incoming, _ = JalDB._read_record(query, cast=[int, Decimal, int, int])
            name = JalSymbol(symbol).symbol()
            balance[name] = balance.get(name, Decimal('0')) + (qty if incoming else -qty)
    return balance


# With a take-profit or stop-loss attached the bought token waits in the vault until that order sells it
def test_a_fill_kept_for_an_attached_order_is_a_swap_inside_the_box(fetcher, sol_wallet, monkeypatch):
    box = _vault_box(sol_wallet)
    recorded = _recorded(fetcher)[0]
    entry = _fill_tx(recorded, SOLD | {(VAULT, USDC_MINT): 212000000, (VAULT, HOP_MINT): 37}, signature='Entry', after=1,
                     sent=(JUP_MINT, HOP_MINT))
    data = _fetch_orders(fetcher, monkeypatch, sol_wallet, [entry])
    assert len(data[JSF.SWAPS]) == 1 and 'in_account' not in data[JSF.SWAPS][0]
    assert any("intermediate token" in x for x in fetcher.skipped())
    fetcher.import_fetched()
    assert _box_quantities(box) == {'JUP': Decimal('0'), 'USDC': Decimal('212')}

    take_profit = _fill_tx(recorded, {(VAULT, USDC_MINT): -212000000}, sol=2500000000, signature='Exit', after=2)
    data = _fetch_orders(fetcher, monkeypatch, sol_wallet, [entry, take_profit])
    assert len(data[JSF.SWAPS]) == 1 and data[JSF.SWAPS][0]['in_account'] == 1
    fetcher.import_fetched()
    assert _box_quantities(box) == {'JUP': Decimal('0'), 'USDC': Decimal('0')}


# The refund of an expired order may leave the wallet out, then only the history of the vault has it - and it is read once
def test_a_refund_missing_from_the_wallet_history_is_read_from_the_vault(fetcher, sol_wallet, monkeypatch):
    box = _vault_box(sol_wallet)
    refund = _fill_tx(_recorded(fetcher)[0], SOLD | {(WALLET, JUP_MINT): 529821989}, program=TOKEN_PROGRAM, listed=False,
                      signature='Refund')
    refund['tokenTransfers'] = [{'fromUserAccount': VAULT, 'toUserAccount': WALLET, 'mint': JUP_MINT, 'tokenAmount': 529.8}]
    data = _fetch_orders(fetcher, monkeypatch, sol_wallet, [refund])
    assert len(_transfers(data)) == 2
    fetcher.import_fetched()
    assert _box_quantities(box) == {'JUP': Decimal('0')}
    assert sol_wallet.get_data(AccountData.SyncCursor) == 'OrderSignature'
    assert JalAccount(box.id()).get_data(AccountData.SyncCursor) == 'Refund'

    assert _transfers(_fetch_orders(fetcher, monkeypatch, sol_wallet, [refund])) == []


def test_an_unlisted_transaction_after_a_halt_is_left_for_the_next_fetch(fetcher, sol_wallet, monkeypatch):
    box = _vault_box(sol_wallet)
    recorded = _recorded(fetcher)[0]
    unknown = _fill_tx(recorded, SOLD, signature='Unknown', after=1)
    refund = _fill_tx(recorded, SOLD | {(WALLET, JUP_MINT): 529821989}, program=TOKEN_PROGRAM, listed=False,
                      signature='Refund', after=2)
    data = _fetch_orders(fetcher, monkeypatch, sol_wallet, [unknown, refund])

    assert len(_transfers(data)) == 1 and any("order vault" in x and VAULT in x for x in fetcher.skipped())
    fetcher.import_fetched()
    assert not JalAccount(box.id()).get_data(AccountData.SyncCursor)


def test_a_fill_halts_until_the_vault_has_a_box(fetcher, sol_wallet, monkeypatch):
    JalStakingBox.create(sol_wallet, "Jupiter orders [SOL wallet]")     # the name is taken, so no box is created
    order = _order_tx(_recorded(fetcher)[0])
    order['accountData'].append({'account': jupiter.ORDER_AUTHORITY, 'nativeBalanceChange': 0, 'tokenBalanceChanges': []})
    fill = _fill_tx(_recorded(fetcher)[0], SOLD | {(WALLET, USDC_MINT): 212000000})
    for history in ([order, fill], [fill]):      # the order in the same fetch, then one stored before
        data = _fetch_orders(fetcher, monkeypatch, sol_wallet, history, order=False)
        assert data.get(JSF.SWAPS, []) == [] and any(VAULT in x for x in fetcher.skipped())
        if order in history:
            assert jupiter.ORDERS_PROTOCOL in _transfers(data)[0]['description']
            fetcher.import_fetched()


def test_sol_of_a_cancelled_order_is_told_from_the_rent(fetcher, sol_wallet, monkeypatch):
    _vault_box(sol_wallet)
    cancel = dict(_fill_tx(_recorded(fetcher)[0], {(VAULT, HOP_MINT): -56250000000}, sol=56250738005), feePayer=WALLET, fee=16470)
    data = _fetch_orders(fetcher, monkeypatch, sol_wallet, [cancel], order=False)

    assert [(x['withdrawal'], x['fee']) for x in _transfers(data)] == [(Decimal('56.25'), Decimal('0.00001647'))]
    assert _transfers(data)[0]['account'][1] == 1 and _transfers(data)[0]['account'][0] > 1
    assert [x['amount'] for x in _payments(data, JSF.PAYMENT_TOKEN_RENT_RETURN)] == [Decimal('0.000754475')]


def test_sol_sent_to_the_vault_by_others_does_not_come_from_the_box(fetcher, sol_wallet, monkeypatch):
    _vault_box(sol_wallet)
    tx = _fill_tx(_recorded(fetcher)[0], {}, sol=24790497, program="11111111111111111111111111111111")
    tx['accountData'].append({'account': VAULT, 'nativeBalanceChange': -24790497, 'tokenBalanceChanges': []})
    tx['nativeTransfers'] = [{'fromUserAccount': VAULT, 'toUserAccount': WALLET, 'amount': 24790497}]
    data = _fetch_orders(fetcher, monkeypatch, sol_wallet, [tx], order=False)

    assert _transfers(data)[0]['account'][:2] == [0, 1] and 'counterparty_address' not in _transfers(data)[0]
    assert VAULT in _transfers(data)[0]['description']


# ----------------------------------------------------------------------------------------------------------------------
# The recorded fixture, read through the fetcher's own (monkeypatched) accessor so a test never re-opens the file
def _recorded(fetcher) -> list:
    return fetcher._get_transactions('')


# What the log says about a skipped transaction: when it happened, what Helius calls it and who started it
def test_a_skipped_transaction_is_described(fetcher, sol_wallet):
    fetcher.fetch(sol_wallet)
    records = [x for x in fetcher.skipped_records() if "didn't move any" in x.reason]
    assert len(records) == fetcher.skipped()["transaction that didn't move any of the wallet's assets"]
    recorded = {tx['signature']: tx for tx in _recorded(fetcher)}
    for record in records:
        tx = recorded[record.identifier]
        assert record.timestamp == tx['timestamp']
        assert record.details.count(tx['feePayer']) == 1
    assert any(x.details.startswith("FULFILL / MAYAN_SWIFT_BRIDGE, ") for x in records)


# ----------------------------------------------------------------------------------------------------------------------
# Failed transactions: the history of Helius omits them, a node lists them and the parse endpoint has their details
FAILED_GAS = 44308
# The real methods, which the 'fetcher' fixture replaces
_GET_TRANSACTIONS = SolanaFetcher._get_transactions
_BALANCES_AFTER = SolanaFetcher._balances_after


def _failed_tx(recorded, signature='Failed', after=1, payer=WALLET, **changes):
    return dict(recorded, signature=signature, type='UNKNOWN', feePayer=payer, fee=FAILED_GAS, nativeTransfers=[],
                tokenTransfers=[], timestamp=recorded['timestamp'] + after, slot=recorded.get('slot', 0) + after,
                transactionError={'InstructionError': [1, {'Custom': 6001}]}, description='',
                accountData=[{'account': payer, 'nativeBalanceChange': -FAILED_GAS, 'tokenBalanceChanges': []}],
                instructions=[]) | changes


# Serves 'history' as Helius does and 'failed' as the node and the parse endpoint do. Returns the list of POST bodies.
def _serve(monkeypatch, history, failed, successful=(), rpc_error=None, parsed=None):
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", _GET_TRANSACTIONS)
    posted = []
    listed = [{'signature': x['signature'], 'err': x['transactionError']} for x in reversed(failed)] \
        + [{'signature': x, 'err': None} for x in successful]

    def read(self, address, until):
        signatures = [x['signature'] for x in history]
        return history[signatures.index(until) + 1:] if until in signatures else list(history)

    def post(self, url, body):
        posted.append(body)
        if 'transactions' in body:
            return [x for x in failed if x['signature'] in body['transactions']] if parsed is None else parsed
        if rpc_error is not None:
            return rpc_error
        options = body['params'][1]
        signatures = [x['signature'] for x in listed]
        start = signatures.index(options['before']) + 1 if 'before' in options else 0
        return {'result': listed[start:start + options['limit']]}
    monkeypatch.setattr(SolanaFetcher, "_history_of", read)
    monkeypatch.setattr(SolanaFetcher, "_post", post)
    return posted


def test_a_failed_transaction_costs_its_gas_once(fetcher, sol_wallet, monkeypatch):
    recorded = _recorded(fetcher)[0]
    _serve(monkeypatch, [recorded], [_failed_tx(recorded)])
    expected = len(_transfers(SolanaFetcher().fetch(sol_wallet)))
    for attempt in range(2):      # nothing succeeded after the failure, so the second fetch reads it again
        again = SolanaFetcher()
        data = again.fetch(JalAccount(1))
        gas = _payments(data, JSF.PAYMENT_GAS_FEE)
        assert [(x['amount'], x['number'], x['event']) for x in gas] == [(Decimal('0.000044308'), 'Failed', JSF.EVENT_FAILED)]
        assert len(_transfers(data)) == (0 if attempt else expected) and not data.get(JSF.SWAPS)
        again.import_fetched()
        assert JalAccount(1).get_data(AccountData.SyncCursor) == recorded['signature']
        assert JalDB._read("SELECT COUNT(*) FROM chain_actions WHERE number='Failed'") == 1
        assert JalDB._read("SELECT f.amount FROM fees f JOIN chain_actions c ON c.oid=f.operation_id "
                           "WHERE c.number='Failed'") == '0.000044308'


def test_a_failure_is_booked_between_the_transactions_around_it(fetcher, sol_wallet, monkeypatch):
    first = _recorded(fetcher)[0]
    last = dict(first, signature='Last', timestamp=first['timestamp'] + 2, slot=first.get('slot', 0) + 2)
    _serve(monkeypatch, [first, last], [_failed_tx(first)])
    instance = SolanaFetcher()
    instance._account = sol_wallet
    assert [x['signature'] for x in instance._get_transactions('')] == [first['signature'], 'Failed', 'Last']
    instance.fetch(sol_wallet)
    instance.import_fetched()
    assert sol_wallet.get_data(AccountData.SyncCursor) == 'Last'


@pytest.mark.parametrize("program", [_STAKE_PROGRAM, jupiter.LOCKED_VOTER])
def test_a_failed_staking_call_does_not_halt(fetcher, sol_wallet, monkeypatch, program):
    call = [{'programId': program, 'data': '', 'accounts': [], 'innerInstructions': []}]
    _serve(monkeypatch, [], [_failed_tx(_recorded(fetcher)[0], type='STAKE_SOL', instructions=call)])
    instance = SolanaFetcher()
    data = instance.fetch(sol_wallet)
    assert len(_payments(data, JSF.PAYMENT_GAS_FEE)) == 1 and not instance.skipped() and not _transfers(data)


def test_a_failure_paid_by_another_address_is_ignored(fetcher, sol_wallet, monkeypatch):
    _serve(monkeypatch, [], [_failed_tx(_recorded(fetcher)[0], payer=OTHER)])
    instance = SolanaFetcher()
    data = instance.fetch(sol_wallet)
    assert not data[JSF.ASSET_PAYMENTS] and not instance.skipped()


def test_failures_are_looked_for_through_all_pages(fetcher, sol_wallet, monkeypatch):
    recorded = _recorded(fetcher)[0]
    failed = [_failed_tx(recorded, signature=f"Failed{i}", after=i) for i in range(1, 1102)]
    posted = _serve(monkeypatch, [], failed, successful=[f"Good{i}" for i in range(950)])
    assert len(_payments(SolanaFetcher().fetch(sol_wallet), JSF.PAYMENT_GAS_FEE)) == 1101
    assert [x['params'][1].get('before') for x in posted if 'params' in x] == [None, 'Failed102', 'Good898']
    assert [len(x['transactions']) for x in posted if 'transactions' in x] == [100] * 11 + [1]


def test_nothing_failed_costs_one_request_from_the_cursor(fetcher, sol_wallet, monkeypatch):
    sol_wallet.set_data(AccountData.SyncCursor, 'Cursor')
    posted = _serve(monkeypatch, [], [])
    SolanaFetcher().fetch(sol_wallet)
    assert len(posted) == 1 and posted[0]['params'][0] == WALLET and posted[0]['params'][1]['until'] == 'Cursor'


@pytest.mark.parametrize("answers", [{'rpc_error': {'error': {'message': 'busy'}}}, {'rpc_error': []}, {'parsed': []},
                                     {'parsed': {'error': 'busy'}}])
def test_unreadable_failures_stop_the_fetch(fetcher, sol_wallet, monkeypatch, answers):
    recorded = _recorded(fetcher)[0]
    _serve(monkeypatch, [recorded], [_failed_tx(recorded)], **answers)
    with pytest.raises(Statement_ImportError):
        SolanaFetcher().fetch(sol_wallet)
    assert not sol_wallet.get_data(AccountData.SyncCursor)


# ----------------------------------------------------------------------------------------------------------------------
# MEV rewards are claimed from several stake accounts at once while the stakes stay in place; modelled on a real claim
STAKES = ["9PWJXP1FxHfYMWBaphNjYeXJdKEVgf8eW9vUiV5tQzsz", "7nNx2yBeiLvqzPWbXrcqFe8GpBRh9o1BCUmaq4Rrj7k8",
          "2bSYn32SzmtywQQYSWbENCFWi7cCZjeTDJHMf8gsStm1"]
STAKED = ['24.3', '18.2', '10.8']
LEFT = [24416675702, 18233820027, 10827038845]
REWARDS = [4388042, 891497, 477529]
TIP = 1036


def _withdrawal_tx(recorded, amounts, tip=TIP, received=None):
    received = sum(amounts) - tip if received is None else received
    changes = {WALLET: received - 8000, OTHER: tip} | {x: -y for x, y in zip(STAKES, amounts)}
    return dict(recorded, signature='Claim', type='WITHDRAW', feePayer=WALLET, fee=8000, tokenTransfers=[],
                nativeTransfers=[{'fromUserAccount': WALLET, 'toUserAccount': OTHER, 'amount': tip}],
                accountData=[{'account': x, 'nativeBalanceChange': y, 'tokenBalanceChanges': []}
                             for x, y in changes.items()],
                instructions=[{'programId': _STAKE_PROGRAM, 'data': '', 'accounts': [x, WALLET], 'innerInstructions': []}
                              for x, _ in zip(STAKES, amounts)])


# Fetches one withdrawal from stakes of STAKED, 'left' being the lamports each stake account holds after it
def _fetch_withdrawal(fetcher, monkeypatch, wallet, tx, left, known=True, answer=None):
    if known:
        wallet.set_data(AccountData.StakeAccounts, json.dumps(dict(zip(STAKES, STAKED))))
    balances = {WALLET: 1} | dict(zip(STAKES, left))
    result = {'result': {'transaction': {'message': {'accountKeys': [{'pubkey': x} for x in balances]}},
                         'meta': {'postBalances': list(balances.values())}}} if answer is None else answer
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [tx])
    monkeypatch.setattr(SolanaFetcher, "_balances_after", _BALANCES_AFTER)
    monkeypatch.setattr(SolanaFetcher, "_post", lambda self, url, body: result)
    return fetcher.fetch(wallet)


def _stored_stakes() -> dict:
    return json.loads(JalAccount(1).get_data(AccountData.StakeAccounts))


def test_rewards_claimed_from_several_stakes_leave_the_stakes_alone(fetcher, sol_wallet, monkeypatch):
    tx = _withdrawal_tx(_recorded(fetcher)[0], REWARDS)
    data = _fetch_withdrawal(fetcher, monkeypatch, sol_wallet, tx, LEFT)
    rewards = _payments(data, JSF.PAYMENT_STAKING_REWARD)
    assert [x['amount'] for x in rewards] == [Decimal('0.004388042'), Decimal('0.000891497'), Decimal('0.000477529')]
    assert all(stake in x['description'] for stake, x in zip(STAKES, rewards))
    assert [x.get('fee') for x in rewards] == [Decimal('0.000009036'), None, None]     # gas and tip
    assert not _transfers(data) and not fetcher.skipped()
    assert sum(x['amount'] for x in rewards) - rewards[0]['fee'] == Decimal('0.005748032')    # the wallet's own change
    fetcher.import_fetched()
    assert _stored_stakes() == dict(zip(STAKES, STAKED))


def test_equal_rewards_of_one_claim_are_all_stored_once(fetcher, sol_wallet, monkeypatch):
    tx = _withdrawal_tx(_recorded(fetcher)[0], [500000, 500000])
    for _ in range(2):
        _fetch_withdrawal(fetcher, monkeypatch, sol_wallet, tx, LEFT)
        fetcher.import_fetched()
        assert JalDB._read("SELECT COUNT(*) FROM asset_incomes WHERE number='Claim'") == 2


def test_a_reward_claimed_from_one_stake(fetcher, sol_wallet, monkeypatch):
    tx = _withdrawal_tx(_recorded(fetcher)[0], REWARDS[:1], tip=0)
    data = _fetch_withdrawal(fetcher, monkeypatch, sol_wallet, tx, LEFT)
    assert [(x['amount'], x['fee']) for x in _payments(data, JSF.PAYMENT_STAKING_REWARD)] \
        == [(Decimal('0.004388042'), Decimal('0.000008'))]
    assert not _transfers(data)


@pytest.mark.parametrize("withdrawn, left, principal, reward, stake", [
    (10000000000, 14416675702, '9.883324298', '0.116675702', '14.416675702'),    # a part of an ended stake
    (24416675702, 0, '24.3', '0.116675702', None)])                              # all of it
def test_a_withdrawal_returns_only_what_it_takes_below_the_stake(fetcher, sol_wallet, monkeypatch, withdrawn, left,
                                                                 principal, reward, stake):
    tx = _withdrawal_tx(_recorded(fetcher)[0], [withdrawn], tip=0)
    data = _fetch_withdrawal(fetcher, monkeypatch, sol_wallet, tx, [left])
    assert [(x['withdrawal'], x['fee']) for x in _transfers(data)] == [(Decimal(principal), Decimal('0.000008'))]
    rewards = _payments(data, JSF.PAYMENT_STAKING_REWARD)
    assert [x['amount'] for x in rewards] == [Decimal(reward)] and 'fee' not in rewards[0]
    fetcher.import_fetched()
    assert _stored_stakes().get(STAKES[0]) == stake


def test_withdrawals_from_unknown_stakes_are_never_income(fetcher, sol_wallet, monkeypatch):
    tx = _withdrawal_tx(_recorded(fetcher)[0], REWARDS)
    data = _fetch_withdrawal(fetcher, monkeypatch, sol_wallet, tx, LEFT, known=False)
    assert [x['withdrawal'] for x in _transfers(data)] == [Decimal('0.004388042'), Decimal('0.000891497'),
                                                           Decimal('0.000477529')]
    assert not _payments(data, JSF.PAYMENT_STAKING_REWARD)


@pytest.mark.parametrize("shape, reason", [({'tip': 100000}, "sends SOL to another address"),
                                           ({'received': 5000000}, "no matching stake account")])
def test_a_claim_with_an_unexplained_amount_halts(fetcher, sol_wallet, monkeypatch, shape, reason):
    tx = _withdrawal_tx(_recorded(fetcher)[0], REWARDS, **shape)
    data = _fetch_withdrawal(fetcher, monkeypatch, sol_wallet, tx, LEFT)
    assert not data[JSF.ASSET_PAYMENTS] and not _transfers(data)
    assert any(reason in x for x in fetcher.skipped())


@pytest.mark.parametrize("answer", [{'error': 'busy'}, {'result': None}, []])
def test_an_unreadable_stake_balance_stops_the_fetch(fetcher, sol_wallet, monkeypatch, answer):
    tx = _withdrawal_tx(_recorded(fetcher)[0], REWARDS)
    with pytest.raises(Statement_ImportError):
        _fetch_withdrawal(fetcher, monkeypatch, sol_wallet, tx, LEFT, answer=answer)


# ----------------------------------------------------------------------------------------------------------------------
# The first order placed into a vault creates its box, as the transaction names both the vault and the order service
def _listing_authority(order) -> dict:
    order['accountData'].append({'account': jupiter.ORDER_AUTHORITY, 'nativeBalanceChange': 0, 'tokenBalanceChanges': []})
    return order


def _box_names() -> list:
    return [x.name() for x in JalStakingBox.all_boxes()]


def test_the_first_order_creates_the_box_of_its_vault(fetcher, sol_wallet, monkeypatch):
    JalStakingBox.create(sol_wallet, "Jupiter orders", protocol="Jupiter orders", chain=AssetLocation.SOL_BLOCKCHAIN,
                         address=OTHER)      # the vault of another wallet
    order = _listing_authority(_order_tx(_recorded(fetcher)[0]))
    monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [order])
    monkeypatch.setattr(SolanaFetcher, "_history_of", lambda self, address, until: [order])   # of the vault
    data = fetcher.fetch(sol_wallet)
    assert 'counterparty_address' not in _transfers(data)[0] and TransferMark.CUSTODY not in _transfers(data)[0]['description']
    assert _box_names() == ["Jupiter orders"]       # nothing is created before the import
    fetcher.import_fetched()
    assert _box_names() == ["Jupiter orders", "Jupiter orders [SOL wallet]"]
    box = JalStakingBox.all_boxes()[-1]
    assert (box.protocol(), box.chain(), box.address()) == ("Jupiter orders", AssetLocation.SOL_BLOCKCHAIN, VAULT)
    assert JalDB._read("SELECT deposit_account FROM transfers") == box.id()

    fetcher.fetch(sol_wallet)      # the same order again finds the box
    fetcher.import_fetched()
    assert len(_box_names()) == 2 and JalDB._read("SELECT COUNT(*) FROM transfers") == 1


@pytest.mark.parametrize("end", ['fill', 'cancel'])
def test_an_order_placed_and_closed_between_fetches_empties_its_new_box(fetcher, sol_wallet, monkeypatch, end):
    recorded = _recorded(fetcher)[0]
    order = _listing_authority(_order_tx(recorded))
    close = _fill_tx(recorded, SOLD | {(WALLET, USDC_MINT): 212000000}) if end == 'fill' \
        else dict(_order_tx(recorded, cancel=True), timestamp=recorded['timestamp'] + 1000)
    data = _fetch_orders(fetcher, monkeypatch, sol_wallet, [order, close], order=False)
    assert not fetcher.skipped()
    assert (len(_transfers(data)), len(data.get(JSF.SWAPS, []))) == ((1, 1) if end == 'fill' else (2, 0))
    fetcher.import_fetched()
    assert _box_names() == ["Jupiter orders [SOL wallet]"]
    assert _box_quantities(JalStakingBox.all_boxes()[0])['JUP'] == Decimal('0')


def test_a_vault_gets_no_box_when_its_name_is_taken_or_the_asset_was_shared(fetcher, sol_wallet, monkeypatch):
    order = _listing_authority(_order_tx(_recorded(fetcher)[0]))
    shared = json.loads(json.dumps(order))
    shared['accountData'][1]['tokenBalanceChanges'].append(
        {'userAccount': OTHER, 'mint': JUP_MINT, 'rawTokenAmount': {'tokenAmount': '1000', 'decimals': 6}})
    for tx in (shared, order):
        if tx is order:
            JalStakingBox.create(sol_wallet, "Jupiter orders [SOL wallet]")
        monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until, tx=tx: [tx])
        leg = _transfers(fetcher.fetch(sol_wallet))[0]
        assert leg['counterparty_address'] == VAULT and leg['description'].startswith(TransferMark.CUSTODY)
