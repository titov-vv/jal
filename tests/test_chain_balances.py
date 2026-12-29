import base64
import json
from types import SimpleNamespace
from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_assets, create_trades, symbol_id_for
from jal.constants import AccountData, PredefinedAsset, PredefinedAccountType, AssetLocation, SymbolId
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.asset import JalAsset, JalAssetCreator
from jal.db.chain_balance import JalChainBalance
from jal.db.ledger import Ledger
from jal.db.operations import LedgerTransaction
from jal.db.receivable import JalReceivable
from jal.db.settings import JalSettings
from jal.db.db import JalDB
from jal.db.staking import JalStakingBox
from jal.db.symbol import JalSymbol
from jal.net import aave, stakelink
from jal.net.chain_balances import ChainBalanceReader
from jal.net.chain_readers.evm import EvmReader
from jal.net.chain_readers.reader import ChainReader
from jal.net.chain_readers.solana import SolanaReader, _SOL_REWARD_SOURCE

HYPE = 4                       # the asset created by the fixture below
WALLET = 1
USD = 2
HL_ADDRESS = '0x' + 'c' * 40
NOW = d2t(260805)


# A Hyperliquid wallet holding HYPE, so a staking box has a real position to be filled from
@pytest.fixture
def hl_wallet(prepare_db):
    JalAccountCreator(currency_id=USD, number='', name='Hyperliquid', investing=1, organization=1, precision=18,
                      account_type=PredefinedAccountType.Wallet, address=HL_ADDRESS,
                      chain=AssetLocation.HL_BLOCKCHAIN).commit()
    create_assets([('HYPE', 'Hyperliquid', '', USD, PredefinedAsset.Crypto, 0)])
    create_trades(WALLET, [(d2t(260101), d2t(260101), HYPE, Decimal('20'), Decimal('30'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)
    yield


# Fills a box from a wallet - the transfer that both moves the coins and, since no column names it, RECORDS which
# wallet the box belongs to. That is what the readers resolve an address-less venue box through.
def _stake(from_account, box_id, amount, timestamp=d2t(260201)) -> int:
    oid = LedgerTransaction.create_new(LedgerTransaction.Transfer, {
        'withdrawal_timestamp': timestamp, 'withdrawal_account': from_account, 'withdrawal': str(amount),
        'deposit_timestamp': timestamp, 'deposit_account': box_id, 'deposit': str(amount),
        'number': '', 'note': '', 'symbol_id': symbol_id_for(HYPE)}).oid()
    Ledger().rebuild(from_timestamp=0)
    return oid


def _new_box(name) -> JalStakingBox:
    # Address-less on purpose: a venue's internal staking balance names nothing on a chain, which is exactly the case
    # that forces the wallet to be resolved through the transfers rather than looked up by address.
    return JalStakingBox.create(JalAccount(WALLET), name, protocol='Hyperliquid',
                                chain=AssetLocation.HL_BLOCKCHAIN, address='')


# Replaces the venue call, so no test here touches the network. The recorded answer is the real shape the account
# returned on 2026-08-04, with the whole position sitting in the withdrawal queue.
def _fake_venue(monkeypatch, answer):
    asked = []

    def fake_post(self, url, request):
        asked.append(request)
        return answer
    monkeypatch.setattr(ChainReader, "_post", fake_post)
    return asked


_SUMMARY_QUEUED = {'delegated': '0.0', 'undelegated': '0.0',
                   'totalPendingWithdrawal': '11.99462482', 'nPendingWithdrawals': 2}
_SUMMARY_DELEGATED = {'delegated': '11.99388771', 'undelegated': '0.0', 'totalPendingWithdrawal': '0.0'}


# ----------------------------------------------------------------------------------------------------------------------
# The balance of a Hyperliquid box is the SUM of three fields, and this is the case that makes it matter: the whole
# position has been undelegated and put into the ~7-day withdrawal queue, so 'delegated' is zero while the coins are
# still in the box and JAL's ledger still holds them. A reader watching 'delegated' would show the box at nothing.
# Both readings below are real ones taken from the validation account.
def test_a_queued_position_is_still_in_the_box(hl_wallet, monkeypatch):
    box = _new_box("Hyperliquid staking")
    _stake(WALLET, box.id(), Decimal('11.92275902'))
    _fake_venue(monkeypatch, _SUMMARY_QUEUED)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 1
    assert JalChainBalance().latest(box.id(), HYPE, NOW)['amount'] == Decimal('11.99462482')
    # The accrual this whole feature exists to show: the chain holds more than the ledger ever booked, because the
    # venue compounded the rewards into the delegation without emitting anything a fetcher could import.
    ledger = box.holdings(NOW)[0]['amount']
    assert JalChainBalance().latest(box.id(), HYPE, NOW)['amount'] - ledger == Decimal('0.07186580')


def test_a_delegated_position_is_read_the_same_way(hl_wallet, monkeypatch):
    box = _new_box("Hyperliquid staking")
    _stake(WALLET, box.id(), Decimal('11.92275902'))
    _fake_venue(monkeypatch, _SUMMARY_DELEGATED)

    ChainBalanceReader().read_staking_boxes(NOW)
    assert JalChainBalance().latest(box.id(), HYPE, NOW)['amount'] == Decimal('11.99388771')


# The venue reports ONE figure for the whole account, so it may only be attributed to a box that is alone in owning
# it. Nothing stops a second box being made for the same wallet - the new-box dialog rejects only a duplicate
# address, and a venue box has none - and then the account total would be written into both, each measured against
# its own partial ledger, multiplying the displayed accrual. The reader refuses instead of splitting what it cannot.
def test_an_account_total_is_refused_when_the_wallet_has_two_boxes(hl_wallet, monkeypatch):
    first = _new_box("Hyperliquid staking")
    second = _new_box("Hyperliquid staking #2")
    _stake(WALLET, first.id(), Decimal('6'))
    _stake(WALLET, second.id(), Decimal('5.92275902'))
    _fake_venue(monkeypatch, _SUMMARY_QUEUED)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 0
    assert JalChainBalance().latest(first.id(), HYPE, NOW) is None
    assert JalChainBalance().latest(second.id(), HYPE, NOW) is None


# ...but a second box that has been EMPTIED is not a conflict: a box is emptied by unstaking and re-used by staking
# again, so an old one lying around must not stop the live one from being measured.
def test_an_emptied_sibling_box_does_not_block_the_reading(hl_wallet, monkeypatch):
    old = _new_box("Hyperliquid staking")
    live = _new_box("Hyperliquid staking #2")
    _stake(WALLET, old.id(), Decimal('3'))
    _stake(old.id(), WALLET, Decimal('3'), timestamp=d2t(260202))     # unstaked again, the box is empty
    _stake(WALLET, live.id(), Decimal('11.92275902'), timestamp=d2t(260203))
    _fake_venue(monkeypatch, _SUMMARY_QUEUED)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 1
    assert JalChainBalance().latest(live.id(), HYPE, NOW)['amount'] == Decimal('11.99462482')


# A venue changing the shape of its answer must not be read as the position having shrunk. A missing field is not a
# zero - defaulting it would quietly report a smaller balance, which the reconciliation rule would then take for a
# missed withdrawal.
@pytest.mark.parametrize("answer", [
    {'delegated': '11.0', 'undelegated': '0.0'},                    # no 'totalPendingWithdrawal'
    {'delegated': '11.0', 'undelegated': '0.0', 'totalPendingWithdrawal': 'n/a'},
    [],                                                             # not a dict at all
])
def test_an_unreadable_answer_stores_nothing(hl_wallet, monkeypatch, answer):
    box = _new_box("Hyperliquid staking")
    _stake(WALLET, box.id(), Decimal('11.92275902'))
    _fake_venue(monkeypatch, answer)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 0
    assert JalChainBalance().latest(box.id(), HYPE, NOW) is None


# Venue knowledge lives in the readers, not in the table: a box on a chain that has no reader is passed over in
# silence. Tron's frozen TRX pays its rewards through an explicit claim and a CEX box has no API at all, so neither
# of them should ever get a row - an absent venue is a decision, not a gap.
def test_a_box_of_an_unread_venue_is_skipped(hl_wallet, monkeypatch):
    box = JalStakingBox.create(JalAccount(WALLET), "Tron staking", protocol='Tron',
                               chain=AssetLocation.TRX_BLOCKCHAIN, address='')
    _stake(WALLET, box.id(), Decimal('11.92275902'))
    asked = _fake_venue(monkeypatch, _SUMMARY_QUEUED)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 0
    assert asked == []          # the venue was not even contacted


# The chain checkboxes of the quote-update dialog are what selects the venues, so a chain the user did not tick is
# not asked. This is the whole reason the feature needs no UI of its own.
def test_locations_filter_selects_which_venues_are_asked(hl_wallet, monkeypatch):
    box = _new_box("Hyperliquid staking")
    _stake(WALLET, box.id(), Decimal('11.92275902'))
    asked = _fake_venue(monkeypatch, _SUMMARY_QUEUED)

    assert ChainBalanceReader().read_staking_boxes(NOW, locations=[AssetLocation.ETH_BLOCKCHAIN]) == 0
    assert asked == []
    assert ChainBalanceReader().read_staking_boxes(NOW, locations=[AssetLocation.HL_BLOCKCHAIN]) == 1


# The reader asks the venue about the WALLET, never about the box: a Hyperliquid staking balance is internal to the
# account and names no address of its own, so the address has to come from the wallet the box was filled from.
def test_the_venue_is_asked_about_the_wallet_address(hl_wallet, monkeypatch):
    box = _new_box("Hyperliquid staking")
    _stake(WALLET, box.id(), Decimal('11.92275902'))
    asked = _fake_venue(monkeypatch, _SUMMARY_QUEUED)
    ChainBalanceReader().read_staking_boxes(NOW)

    assert asked == [{"type": "delegatorSummary", "user": HL_ADDRESS}]


# ----------------------------------------------------------------------------------------------------------------------
# The store is append-only and answers "the latest reading AS OF a date". The date is not decoration: a snapshot is a
# "now" value, and letting today's reading into a report dated last January would rewrite history with a quantity
# that did not exist then.
def test_a_snapshot_is_invisible_to_a_report_dated_before_it(hl_wallet):
    storage = JalChainBalance()
    storage.store(d2t(260801), 1, HYPE, Decimal('10'))
    storage.store(d2t(260805), 1, HYPE, Decimal('11'))

    assert storage.latest(1, HYPE, d2t(260731)) is None
    assert storage.latest(1, HYPE, d2t(260803))['amount'] == Decimal('10')
    assert storage.latest(1, HYPE, d2t(260806))['amount'] == Decimal('11')


# Every reading is kept, so the series is the per-position yield history a growth chart needs - that is what the
# table being appended to rather than updated buys.
def test_the_series_is_kept_as_a_history(hl_wallet):
    storage = JalChainBalance()
    for day, amount in ((260801, '10'), (260802, '10.5'), (260803, '11')):
        storage.store(d2t(day), 1, HYPE, Decimal(amount))

    assert [x['amount'] for x in storage.history(1, HYPE)] == [Decimal('10'), Decimal('10.5'), Decimal('11')]


# Two readings of the very same second replace rather than duplicate - the second says nothing the first didn't.
def test_a_repeated_reading_of_one_second_replaces_it(hl_wallet):
    storage = JalChainBalance()
    storage.store(d2t(260801), 1, HYPE, Decimal('10'))
    storage.store(d2t(260801), 1, HYPE, Decimal('10.000001'))

    assert len(storage.history(1, HYPE)) == 1
    assert storage.history(1, HYPE)[0]['amount'] == Decimal('10.000001')


# Amounts survive as decimals to their last digit. A balance that passed through a float would come back wrong
# exactly in the range this feature measures - the accrual here is the 8th decimal.
def test_amounts_keep_every_decimal(hl_wallet):
    storage = JalChainBalance()
    storage.store(d2t(260801), 1, HYPE, Decimal('11.99462482'))

    assert storage.latest(1, HYPE, d2t(260801))['amount'] == Decimal('11.99462482')


# ----------------------------------------------------------------------------------------------------------------------
# Solana native staking - the same silent accrual as Hyperliquid's (epoch rewards are credited straight into the
# stake account, with no transaction and no event), read a completely different way because a stake account IS an
# address on the chain.
STAKE_A = 'StakeAcct1111111111111111111111111111111111'
VAULT_MINT = 'JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN'
STAKE_B = 'StakeAcct2222222222222222222222222222222222'
SOL_ADDRESS = 'SoLWaLLet2222222222222222222222222222222222'
STAKE_PROGRAM = 'Stake11111111111111111111111111111111111111'


# Ids are looked up rather than hardcoded: this fixture stacks on top of the Hyperliquid one, so both the account
# and the asset land on whatever number the previous fixture left free.
SOL_WALLET = 0
SOL = 0


@pytest.fixture
def sol_wallet(hl_wallet):
    global SOL_WALLET, SOL
    JalSettings().setValue("ApiKey_Helius", "test-key")
    SOL_WALLET = JalAccountCreator(currency_id=USD, number='', name='Solana wallet', investing=1, organization=1,
                                   precision=9, account_type=PredefinedAccountType.Wallet, address=SOL_ADDRESS,
                                   chain=AssetLocation.SOL_BLOCKCHAIN).commit().id()
    create_assets([('SOL', 'Solana', '', USD, PredefinedAsset.Crypto, 0)])
    SOL = JalSymbol(symbol_id_for_ticker('SOL')).asset().id()
    create_trades(SOL_WALLET, [(d2t(260101), d2t(260101), SOL, Decimal('50'), Decimal('100'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)
    yield


def symbol_id_for_ticker(ticker) -> int:
    return JalDB._read("SELECT id FROM asset_symbol WHERE symbol=:ticker ORDER BY id LIMIT 1", [(":ticker", ticker)])


def _sol_box(name, address) -> JalStakingBox:
    return JalStakingBox.create(JalAccount(SOL_WALLET), name, protocol='Solana staking',
                                chain=AssetLocation.SOL_BLOCKCHAIN, address=address)


def _stake_sol(box_id, amount, timestamp=d2t(260201)):
    LedgerTransaction.create_new(LedgerTransaction.Transfer, {
        'withdrawal_timestamp': timestamp, 'withdrawal_account': SOL_WALLET, 'withdrawal': str(amount),
        'deposit_timestamp': timestamp, 'deposit_account': box_id, 'deposit': str(amount),
        'number': '', 'note': '', 'symbol_id': symbol_id_for(SOL)}).oid()
    Ledger().rebuild(from_timestamp=0)


# Answers 'getAccountInfo' per address, so a test may describe a whole wallet's worth of stake accounts at once.
def _fake_rpc(monkeypatch, by_address):
    asked = []

    def fake_post(self, url, request):
        address = request['params'][0]
        asked.append(address)
        return by_address.get(address, {'jsonrpc': '2.0', 'id': 1, 'result': {'value': None}})
    monkeypatch.setattr(ChainReader, "_post", fake_post)
    return asked


STAKE_RESERVE = 2282880


# 'idle' lamports are neither delegated nor the reserve - what Jito paid and nobody has claimed yet
def _stake_value(lamports, owner=STAKE_PROGRAM, idle=0, state=2):
    data = bytearray(200)
    data[0:4] = state.to_bytes(4, 'little')
    data[4:12] = STAKE_RESERVE.to_bytes(8, 'little')
    data[156:164] = max(lamports - STAKE_RESERVE - idle, 0).to_bytes(8, 'little')
    return {'lamports': lamports, 'owner': owner, 'data': [base64.b64encode(data).decode(), 'base64']}


def _stake_account(lamports, owner=STAKE_PROGRAM, idle=0, state=2):
    return {'jsonrpc': '2.0', 'id': 1, 'result': {'value': _stake_value(lamports, owner, idle, state)}}


# The lamports of the stake account ARE the position, and the rent-exempt reserve inside them is deliberately NOT
# deducted: the fetcher books the whole native delta when the stake is made, so the recorded principal contains the
# reserve too. Subtracting it here would invent a shortfall on every Solana box. Figures are the real shape of the
# validation wallet - a stake of 5.90228288 SOL that the chain has grown to 6.053491451.
def test_stake_account_lamports_are_the_box_balance(sol_wallet, monkeypatch):
    box = _sol_box("SOL staking", STAKE_A)
    _stake_sol(box.id(), Decimal('5.90228288'))
    _fake_rpc(monkeypatch, {STAKE_A: _stake_account(6053491451)})

    assert ChainBalanceReader().read_staking_boxes(NOW) == 1
    assert JalChainBalance().latest(box.id(), SOL, NOW)['amount'] == Decimal('6.053491451')
    # The accrual is the difference between that snapshot and what the ledger holds.
    ledger = box.holdings(NOW)[0]['amount']
    assert JalChainBalance().latest(box.id(), SOL, NOW)['amount'] - ledger == Decimal('0.151208571')


# A Solana box is asked about ITS OWN address - a stake account is a real account on the chain, so unlike a venue's
# internal balance there is no wallet to resolve and nothing to disambiguate.
def test_a_solana_box_is_asked_about_its_own_stake_account(sol_wallet, monkeypatch):
    box = _sol_box("SOL staking", STAKE_A)
    _stake_sol(box.id(), Decimal('5.90228288'))
    asked = _fake_rpc(monkeypatch, {STAKE_A: _stake_account(6053491451)})
    ChainBalanceReader().read_staking_boxes(NOW)

    assert asked == [STAKE_A]


# The contrast with Hyperliquid, and the reason the "several boxes" guard must NOT be applied here: every stake
# account has its own address and its own balance, so a wallet staking to several validators is perfectly ordinary
# and each of its boxes is measured on its own. Applying the venue guard would silence all of them.
def test_several_solana_boxes_on_one_wallet_are_all_read(sol_wallet, monkeypatch):
    first = _sol_box("SOL staking A", STAKE_A)
    second = _sol_box("SOL staking B", STAKE_B)
    _stake_sol(first.id(), Decimal('5.90228288'))
    _stake_sol(second.id(), Decimal('2'))
    _fake_rpc(monkeypatch, {STAKE_A: _stake_account(6053491451), STAKE_B: _stake_account(2100000000)})

    assert ChainBalanceReader().read_staking_boxes(NOW) == 2
    assert JalChainBalance().latest(first.id(), SOL, NOW)['amount'] == Decimal('6.053491451')
    assert JalChainBalance().latest(second.id(), SOL, NOW)['amount'] == Decimal('2.1')


# A stake account is closed once it is emptied, and the chain then reports it as simply not existing. That is the
# ordinary end of a position, not a failure - so zero is recorded as the honest measurement rather than the box
# freezing at its last reading. It is also what lets the books be seen still holding what the chain no longer has.
def test_a_closed_stake_account_is_recorded_as_zero(sol_wallet, monkeypatch):
    box = _sol_box("SOL staking", STAKE_A)
    _stake_sol(box.id(), Decimal('5.90228288'))
    _fake_rpc(monkeypatch, {STAKE_A: {'jsonrpc': '2.0', 'id': 1, 'result': {'value': None}}})

    assert ChainBalanceReader().read_staking_boxes(NOW) == 1
    assert JalChainBalance().latest(box.id(), SOL, NOW)['amount'] == Decimal('0')


# The one check that makes reading a bare address safe. A box carries its container's address, and if that address
# were ever wrong - mistyped, or pointing at an ordinary wallet - the whole balance sitting there would be read as
# this position's staked amount. Only the stake program owning the account proves it is a stake account at all.
def test_an_address_that_is_not_a_stake_account_is_refused(sol_wallet, monkeypatch):
    box = _sol_box("SOL staking", STAKE_A)
    _stake_sol(box.id(), Decimal('5.90228288'))
    _fake_rpc(monkeypatch, {STAKE_A: _stake_account(900000000000, owner='11111111111111111111111111111111')})

    assert ChainBalanceReader().read_staking_boxes(NOW) == 0
    assert JalChainBalance().latest(box.id(), SOL, NOW) is None


# An RPC failure is an 'error' object and must never be confused with the null that means "no such account" - one is
# "we could not ask", the other is "it is genuinely gone", and only the second is a measurement.
@pytest.mark.parametrize("answer", [
    {'jsonrpc': '2.0', 'id': 1, 'error': {'code': -32603, 'message': 'Internal error'}},
    {'jsonrpc': '2.0', 'id': 1},                                       # no 'result' at all
    {'jsonrpc': '2.0', 'id': 1, 'result': {'value': {'owner': STAKE_PROGRAM}}},   # no 'lamports'
    [],                                                                # not a dict
])
def test_a_failed_stake_account_call_stores_nothing(sol_wallet, monkeypatch, answer):
    box = _sol_box("SOL staking", STAKE_A)
    _stake_sol(box.id(), Decimal('5.90228288'))
    _fake_rpc(monkeypatch, {STAKE_A: answer})

    assert ChainBalanceReader().read_staking_boxes(NOW) == 0
    assert JalChainBalance().latest(box.id(), SOL, NOW) is None


# The vault of jup.ag limit orders is a plain address: it needn't exist as an account, and the token accounts it owns are
# what the box holds.
@pytest.mark.parametrize("account", [None, {'lamports': 890880, 'owner': '11111111111111111111111111111111'}])
@pytest.mark.parametrize("tokens, expected", [(['529.821989'], '529.821989'), (['500', '29.5'], '529.5'), ([], '0')])
def test_a_box_at_a_plain_address_holds_its_tokens(sol_wallet, monkeypatch, account, tokens, expected):
    box, token = _token_box()
    _fake_vault(monkeypatch, account, {'result': {'value': [
        {'account': {'data': {'parsed': {'info': {'tokenAmount': {'uiAmountString': x}}}}}} for x in tokens]}})

    assert ChainBalanceReader().read_staking_boxes(NOW) == 1
    assert JalChainBalance().latest(box.id(), token, NOW)['amount'] == Decimal(expected)


def test_an_unreadable_token_balance_stores_nothing(sol_wallet, monkeypatch):
    box, token = _token_box()
    _fake_vault(monkeypatch, None, {'error': {'code': -32603, 'message': 'Internal error'}})

    assert ChainBalanceReader().read_staking_boxes(NOW) == 0
    assert JalChainBalance().latest(box.id(), token, NOW) is None


def _token_box() -> tuple:
    creator = JalAssetCreator(PredefinedAsset.Crypto, 'Vault token')
    symbol_id = creator.add_symbol('VTKN', USD, location_id=AssetLocation.SOL_BLOCKCHAIN)
    creator.add_identifier(symbol_id, SymbolId.SOL_ADDRESS, VAULT_MINT)
    creator.commit()
    symbol = JalSymbol.find_by_identifier(SymbolId.SOL_ADDRESS, VAULT_MINT)
    token = symbol.asset().id()
    create_trades(SOL_WALLET, [(d2t(260101), d2t(260101), token, Decimal('600'), Decimal('1'), Decimal('0'))])
    box = _sol_box("Jupiter orders", STAKE_A)
    LedgerTransaction.create_new(LedgerTransaction.Transfer, {
        'withdrawal_timestamp': d2t(260201), 'withdrawal_account': SOL_WALLET, 'withdrawal': '529.821989',
        'deposit_timestamp': d2t(260201), 'deposit_account': box.id(), 'deposit': '529.821989',
        'number': '', 'note': '', 'symbol_id': symbol.id()})
    Ledger().rebuild(from_timestamp=0)
    return box, token


def _fake_vault(monkeypatch, account, tokens):
    def fake_post(self, url, request):
        if request['method'] == 'getAccountInfo':
            return {'jsonrpc': '2.0', 'id': 1, 'result': {'value': account}}
        assert request['method'] == 'getTokenAccountsByOwner'
        assert request['params'][:2] == [STAKE_A, {'mint': VAULT_MINT}]
        return dict(tokens, jsonrpc='2.0', id=1)
    monkeypatch.setattr(ChainReader, "_post", fake_post)


# Without a key nothing can be asked, and that is a configuration problem to be reported rather than a balance of
# zero to be recorded.
def test_no_helius_key_reads_nothing(sol_wallet, monkeypatch):
    JalSettings().setValue("ApiKey_Helius", "")
    box = _sol_box("SOL staking", STAKE_A)
    _stake_sol(box.id(), Decimal('5.90228288'))
    asked = _fake_rpc(monkeypatch, {STAKE_A: _stake_account(6053491451)})

    assert ChainBalanceReader().read_staking_boxes(NOW) == 0
    assert asked == []


# ----------------------------------------------------------------------------------------------------------------------
# DISPLAY. Everything below is about the rule that turns a stored measurement into a quantity a report shows -
# JalChainBalance.accrual() and its three consumers. Each of these gets it wrong SILENTLY when it is wrong: a diluted
# cost basis, a back-dated quantity or a phantom profit all look like perfectly ordinary numbers on screen.
def _measure(box_id, asset_id, amount, timestamp=None):
    JalChainBalance().store(NOW if timestamp is None else timestamp, box_id, asset_id, Decimal(amount))


def _staked_box(amount='11.92275902'):
    box = _new_box("Hyperliquid staking")
    _stake(WALLET, box.id(), Decimal(amount))
    return box


def test_accrual_is_what_the_chain_holds_beyond_the_books(hl_wallet):
    box = _staked_box()
    _measure(box.id(), HYPE, '11.99462482')

    assert JalChainBalance().accrual(box.id(), HYPE, NOW)['delta'] == Decimal('0.07186580')


# A deposit or a withdrawal after the reading doesn't change what the reading measured
@pytest.mark.parametrize("moved, accrued", [('-5', '0.07186580'), ('3', '0.07186580')])
def test_a_movement_after_the_reading_leaves_the_accrual_alone(hl_wallet, moved, accrued):
    box = _staked_box()
    _measure(box.id(), HYPE, '11.99462482', timestamp=d2t(260701))
    if Decimal(moved) > 0:
        _stake(WALLET, box.id(), Decimal(moved), timestamp=d2t(260720))
    else:
        _stake(box.id(), WALLET, -Decimal(moved), timestamp=d2t(260720))

    assert JalChainBalance().accrual(box.id(), HYPE, NOW)['delta'] == Decimal(accrued)


# An asset nobody ever measured must behave exactly as it did before this feature existed
def test_an_unmeasured_position_accrues_nothing(hl_wallet):
    box = _staked_box()
    assert JalChainBalance().accrual(box.id(), HYPE, NOW)['delta'] == Decimal('0')


# A chain holding LESS than the books is never a correction to display. It means an outgoing movement was missed or a
# stake was slashed, and quietly subtracting it would hide the one discrepancy worth raising.
def test_a_chain_balance_below_the_ledger_is_never_subtracted(hl_wallet):
    box = _staked_box()
    _measure(box.id(), HYPE, '5.0')

    assert JalChainBalance().accrual(box.id(), HYPE, NOW)['delta'] == Decimal('0')


# The phantom-accrual case, measured on the real account: a staking deposit that has been imported but not yet
# ASSIGNED sits in neither the wallet nor the box, so the whole un-arrived quantity reads as unrealized profit - a
# number that scales with the DEPOSIT rather than with the yield, and looks plausible on screen.
def test_an_unassigned_leg_suppresses_the_accrual_entirely(hl_wallet):
    box = _new_box("Hyperliquid staking")
    _stake(WALLET, box.id(), Decimal('6.79524'))
    _measure(box.id(), HYPE, '11.99462482')
    # The far end is still unknown - what a fetcher leaves behind until the user picks the account
    LedgerTransaction.create_new(LedgerTransaction.Transfer, {
        'withdrawal_timestamp': d2t(260803), 'withdrawal_account': WALLET, 'withdrawal': '5.12751902',
        'deposit_timestamp': d2t(260803), 'deposit_account': None, 'deposit': '5.12751902',
        'number': '', 'note': '', 'symbol_id': symbol_id_for(HYPE)})
    Ledger().rebuild(from_timestamp=0)

    assert JalChainBalance().accrual(box.id(), HYPE, NOW)['delta'] == Decimal('0')


# ...and it heals itself the moment the leg is assigned, WITHOUT the stored snapshot having to be taken again - which
# is why the delta is suppressed rather than the snapshot skipped.
def test_assigning_the_leg_restores_the_accrual_without_a_new_measurement(hl_wallet):
    box = _staked_box()          # the leg is assigned, so the box holds the full 11.92275902
    _measure(box.id(), HYPE, '11.99462482')

    assert JalChainBalance().accrual(box.id(), HYPE, NOW)['delta'] == Decimal('0.07186580')


# ----------------------------------------------------------------------------------------------------------------------
# The Asset Portfolio. The accrual raises the QUANTITY and nothing else: 'value_i' is what the position cost, no part
# of that cost belongs to the accrued units, and a basis computed from the raised quantity would be diluted by the
# accrual on a position nobody traded.
# The prepared rows live in the report tree rather than in a list, so the leaves are collected back out of it.
def _portfolio_rows():
    from jal.models.holdings_model import HoldingsModel
    from PySide6.QtWidgets import QTreeView
    model = HoldingsModel(QTreeView())
    model._currency = USD
    model._date = NOW
    model.prepareData()
    rows = []

    def collect(item):
        if not item.childrenCount():
            rows.append(item.details())
        for i in range(item.childrenCount()):
            collect(item.getChild(i))
    collect(model._root)
    return rows


def test_the_portfolio_raises_quantity_but_never_the_cost_basis(hl_wallet):
    box = _staked_box()
    _measure(box.id(), HYPE, '11.99462482')

    rows = [x for x in _portfolio_rows() if x['account_id'] == box.id() and x['asset_id'] == HYPE]

    assert len(rows) == 1
    row = rows[0]
    assert row['qty'] == Decimal('11.99462482')                       # ledger + accrual
    assert row['value_i'] == Decimal('11.92275902') * Decimal('30')   # what it cost, untouched
    assert row['open_quote'] == Decimal('30')                         # basis per unit, NOT diluted
    assert row['chain_ts'] == NOW


# The tooltip says when a measured quantity was taken. It is not a warning like the stale-quote line - a chain
# balance is a "now" value with no history behind it, so its date is part of reading the row.
def test_the_tooltip_dates_a_measured_quantity(hl_wallet):
    from jal.models.holdings_model import HoldingsModel
    from PySide6.QtWidgets import QTreeView
    model = HoldingsModel(QTreeView())

    assert model.data_tooltip({'quote_age': 0, 'quote_ts': 0, 'chain_ts': NOW}) is not None
    assert 'On-chain balance as of' in model.data_tooltip({'quote_age': 0, 'quote_ts': 0, 'chain_ts': NOW})
    assert model.data_tooltip({'quote_age': 0, 'quote_ts': 0, 'chain_ts': 0}) is None
    # a group row carries no such field at all and must not raise
    assert model.data_tooltip({'quote_age': 0, 'quote_ts': 0}) is None


# ----------------------------------------------------------------------------------------------------------------------
# The Balances tree gets the accrual too, silently - it is a REVALUATION, exactly like a quote moving, and a Balances
# total already changes when a price does with nothing at that level to explain it.
def test_the_balances_tree_values_the_accrued_quantity(hl_wallet):
    from tests.helpers import create_quotes
    box = _staked_box()
    create_quotes(HYPE, USD, [(NOW, Decimal('30'))])

    before = JalAccount(box.id()).balance(NOW)
    _measure(box.id(), HYPE, '11.99462482')
    JalAccount(box.id()).invalidate_cache()

    assert before == Decimal('11.92275902') * Decimal('30')
    assert JalAccount(box.id()).balance(NOW) == Decimal('11.99462482') * Decimal('30')


# ----------------------------------------------------------------------------------------------------------------------
# The Staked positions report is the one place the accrual gets a column of its own, because there it is the subject
# rather than a rarity - it closes the limitation that JAL cannot say what a given box earned.
def test_the_staking_report_shows_the_accrual_beside_the_principal(hl_wallet):
    from jal.reports.staking import StakingListModel
    from tests.helpers import create_quotes
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QTableView
    box = _staked_box()
    create_quotes(HYPE, USD, [(NOW, Decimal('30'))])
    _measure(box.id(), HYPE, '11.99462482')

    model = StakingListModel(QTableView())
    model.updateView(timestamp=NOW, currency_id=USD, show_closed=False)
    rows = [x for x in model._data if x['box'].id() == box.id()]

    assert len(rows) == 1
    assert rows[0]['amount'] == Decimal('11.92275902')      # the principal, as booked
    assert rows[0]['accrued'] == Decimal('0.07186580')      # measured, not guessed
    assert rows[0]['value'] == Decimal('11.99462482') * Decimal('30')   # worth of both together
    assert rows[0]['accrued_value'] == Decimal('2.155974')              # 0.0718658 HYPE at 30
    assert model.footerData(7) == '2.16'
    assert model.headerData(6, Qt.Horizontal) == 'Value, USD'
    assert model.headerData(7, Qt.Horizontal) == 'Accrued value, USD'

    # Both coin columns are cut to one precision, so their decimal points line up
    index = model.index(model._data.index(rows[0]), 4)
    assert model._view.itemDelegateForColumn(4).displayText(model.data(index), None) == '11.922759'
    assert model._view.itemDelegateForColumn(5).displayText(model.data(index.siblingAtColumn(5)), None) == '0.071866'
    assert model._view.itemDelegateForColumn(5).displayText(Decimal('0'), None) == ''


# ----------------------------------------------------------------------------------------------------------------------
# REBASING ASSETS - the case the whole design was built from. An Aave aToken's balance is a scaled number times the
# reserve's liquidity index, and the index rises every block emitting NOTHING, so a fetcher is short by the entire
# accrued interest. Figures below are the real position: 7637.22561 booked against 7810.33702 on chain.
ATOKEN_CONTRACT = '0x7c0477d085ecb607cf8429f3ec91ae5e1e460f4f'
EVM_WALLET_ADDRESS = '0x' + 'd' * 40
EVM_WALLET = 0
ATOKEN = 0


@pytest.fixture
def evm_wallet(prepare_db):
    from jal.db.asset import JalAssetCreator
    from jal.constants import SymbolId
    global EVM_WALLET, ATOKEN
    JalSettings().setValue("ApiKey_Etherscan", "test-key")
    EVM_WALLET = JalAccountCreator(currency_id=USD, number='', name='ETH wallet', investing=1, organization=1,
                                   precision=18, account_type=PredefinedAccountType.Wallet,
                                   address=EVM_WALLET_ADDRESS, chain=AssetLocation.ETH_BLOCKCHAIN).commit().id()
    creator = JalAssetCreator(PredefinedAsset.Crypto, "Aave Ethereum USDG")
    symbol_id = creator.add_symbol('aEthUSDG', USD, AssetLocation.ETH_BLOCKCHAIN)
    creator.add_identifier(symbol_id, SymbolId.ETH_ADDRESS, ATOKEN_CONTRACT)
    ATOKEN = creator.commit().id()
    create_trades(EVM_WALLET, [(d2t(260101), d2t(260101), ATOKEN, Decimal('7637.22561'), Decimal('1'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)
    yield


def _flag_rebasing(asset_id):
    JalDB()._exec("INSERT OR REPLACE INTO asset_data(asset_id, datatype, value) VALUES(:a, 5, '1')",
                  [(":a", asset_id)], commit=True)
    JalAsset(asset_id).invalidate_cache()


# Answers the two GET calls a rebasing read makes - 'decimals()' once ever, 'tokenbalance' every time - and records
# which of them were actually asked, which is how the "asked once" property below is checked.
def _fake_evm(monkeypatch, decimals='0x' + '0' * 62 + '06', balance='7810337020', status='1'):
    asked = []

    def fake_get(self, url, params):
        asked.append(params['action'])
        if params['action'] == 'eth_call':
            return {'result': decimals} if decimals is not None else {}
        return {'status': status, 'result': balance}
    monkeypatch.setattr(ChainReader, "_get", fake_get)
    return asked


def test_a_rebasing_token_balance_is_scaled_by_its_decimals(evm_wallet, monkeypatch):
    _flag_rebasing(ATOKEN)
    _fake_evm(monkeypatch)

    assert ChainBalanceReader().read_rebasing_assets(NOW) == 1
    assert JalChainBalance().latest(EVM_WALLET, ATOKEN, NOW)['amount'] == Decimal('7810.337020')
    # ...and this is the interest no event ever announced, becoming the accrual.
    accrual = JalChainBalance().accrual(EVM_WALLET, ATOKEN, NOW)
    assert accrual['delta'] == Decimal('173.111410')


# Decimals are asked of the contract ONCE and remembered for good. Asking on demand rather than recording them at
# import is what makes a token JAL already holds readable at all: a value written only by new imports would leave
# every existing position unreadable until it happened to move again.
def test_decimals_are_asked_once_and_remembered(evm_wallet, monkeypatch):
    _flag_rebasing(ATOKEN)
    asked = _fake_evm(monkeypatch)

    ChainBalanceReader().read_rebasing_assets(NOW)
    assert asked == ['eth_call', 'tokenbalance']
    assert JalAsset(ATOKEN).decimals() == 6

    asked.clear()
    ChainBalanceReader().read_rebasing_assets(NOW + 1)
    assert asked == ['tokenbalance']          # the contract is not asked a second time


# 0 decimals is a real value and must survive as one - it is None that means "never asked", and confusing the two
# would read a raw integer as a whole quantity.
def test_zero_decimals_is_a_value_and_not_a_missing_one(evm_wallet, monkeypatch):
    _flag_rebasing(ATOKEN)
    asked = _fake_evm(monkeypatch, decimals='0x' + '0' * 64, balance='42')

    ChainBalanceReader().read_rebasing_assets(NOW)
    assert JalAsset(ATOKEN).decimals() == 0
    assert JalChainBalance().latest(EVM_WALLET, ATOKEN, NOW)['amount'] == Decimal('42')
    asked.clear()
    ChainBalanceReader().read_rebasing_assets(NOW + 1)
    assert asked == ['tokenbalance']


# The flag is the whole trigger. A token that cannot grow on its own gets no row - a row saying the chain and the
# books agree is worth nothing and would bury the handful of rows that are worth something.
def test_an_unflagged_asset_is_never_read(evm_wallet, monkeypatch):
    asked = _fake_evm(monkeypatch)

    assert ChainBalanceReader().read_rebasing_assets(NOW) == 0
    assert asked == []
    assert JalChainBalance().latest(EVM_WALLET, ATOKEN, NOW) is None


# An answer outside the plausible range is not a token with very many decimal places - it is a call that returned
# something else, and using it would divide the balance into nothing. It is refused, and NOT remembered. Nor can a
# raw integer be turned into a quantity at all without the scale, so a failed decimals call must store nothing
# rather than fall back to a guess - covering a missing call, a bare '0x', and outright garbage alongside it.
@pytest.mark.parametrize("decimals", [
    '0x' + '0' * 62 + 'ff',    # 255 - outside the plausible range
    None,                      # the call failed outright
    '0x',                      # empty result
    'nonsense',                # not hex at all
])
def test_no_decimals_means_no_balance(evm_wallet, monkeypatch, decimals):
    _flag_rebasing(ATOKEN)
    _fake_evm(monkeypatch, decimals=decimals)

    assert ChainBalanceReader().read_rebasing_assets(NOW) == 0
    assert JalAsset(ATOKEN).decimals() is None
    assert JalChainBalance().latest(EVM_WALLET, ATOKEN, NOW) is None


def test_a_failed_balance_call_stores_nothing(evm_wallet, monkeypatch, caplog):
    _flag_rebasing(ATOKEN)
    _fake_evm(monkeypatch, status='0', balance='Max rate limit reached')

    assert ChainBalanceReader().read_rebasing_assets(NOW) == 0
    assert JalChainBalance().latest(EVM_WALLET, ATOKEN, NOW) is None
    assert "Etherscan: Max rate limit reached" in caplog.text    # the provider's reason is logged


# An eth_call the provider refused logs its reason; a reverted call is an answer and logs none
@pytest.mark.parametrize("answer, logged", [
    ({'status': '0', 'message': 'NOTOK', 'result': 'Max calls per sec rate limit reached (3/sec)'}, True),
    ({'jsonrpc': '2.0', 'id': 1, 'error': {'code': 3, 'message': 'execution reverted'}}, False),
])
def test_a_refused_eth_call_logs_the_reason(prepare_db, monkeypatch, caplog, answer, logged):
    monkeypatch.setattr(ChainReader, "_get", lambda self, url, params: answer)
    chain = EvmReader.evm_chains()[AssetLocation.ETH_BLOCKCHAIN]
    assert EvmReader()._eth_call(chain, '0x' + '1' * 40, '0x99248ea7', 'key') == ''
    assert ("rate limit reached (3/sec)" in caplog.text) == logged


# An asset flagged but with no contract on the chain the wallet is on cannot be asked about, and is passed over
# rather than asked about with somebody else's address.
def test_an_asset_without_a_contract_on_this_chain_is_skipped(evm_wallet, monkeypatch):
    JalDB()._exec("DELETE FROM symbol_ids", commit=True)
    JalAsset(ATOKEN).invalidate_cache()
    _flag_rebasing(ATOKEN)
    asked = _fake_evm(monkeypatch)

    assert ChainBalanceReader().read_rebasing_assets(NOW) == 0
    assert asked == []


def test_chains_not_selected_are_not_asked(evm_wallet, monkeypatch):
    _flag_rebasing(ATOKEN)
    asked = _fake_evm(monkeypatch)

    assert ChainBalanceReader().read_rebasing_assets(NOW, locations=[AssetLocation.ARB_BLOCKCHAIN]) == 0
    assert asked == []
    assert ChainBalanceReader().read_rebasing_assets(NOW, locations=[AssetLocation.ETH_BLOCKCHAIN]) == 1


# ----------------------------------------------------------------------------------------------------------------------
# THE YIELD HISTORY. The append-only table IS the series, so it costs nothing beyond the row each refresh already
# leaves behind - and there is no API that would give it instead, since a balance is only ever available for NOW.
def test_the_history_is_measured_against_the_books_of_that_moment(hl_wallet):
    box = _new_box("Hyperliquid staking")
    _stake(WALLET, box.id(), Decimal('6.79524'), timestamp=d2t(260201))
    _measure(box.id(), HYPE, '6.80', timestamp=d2t(260301))
    # ...a top-up moves the books, and every reading after it has to be judged against the NEW quantity
    _stake(WALLET, box.id(), Decimal('5.12751902'), timestamp=d2t(260401))
    _measure(box.id(), HYPE, '11.99462482', timestamp=d2t(260501))

    series = JalChainBalance().accrual_history(box.id(), HYPE)
    assert [x['ledger'] for x in series] == [Decimal('6.79524'), Decimal('11.92275902')]
    assert [x['accrued'] for x in series] == [Decimal('0.00476'), Decimal('0.07186580')]


# A deposit raises both sides at once, so it must not show up as a jump in the yield - which is exactly what
# comparing old readings against today's quantity would produce.
def test_a_deposit_does_not_look_like_a_windfall(hl_wallet):
    box = _new_box("Hyperliquid staking")
    _stake(WALLET, box.id(), Decimal('6.79524'), timestamp=d2t(260201))
    _measure(box.id(), HYPE, '6.79524', timestamp=d2t(260301))
    _stake(WALLET, box.id(), Decimal('5.12751902'), timestamp=d2t(260401))
    _measure(box.id(), HYPE, '11.92275902', timestamp=d2t(260501))

    assert [x['accrued'] for x in JalChainBalance().accrual_history(box.id(), HYPE)] == [Decimal('0'), Decimal('0')]


def test_a_position_never_measured_has_no_history(hl_wallet):
    box = _new_box("Hyperliquid staking")
    _stake(WALLET, box.id(), Decimal('11.92275902'))

    assert JalChainBalance().accrual_history(box.id(), HYPE) == []


# The window builds, draws the series and says so plainly when there is not enough of one yet - an empty chart here
# means "not measured yet" and never "nothing was earned".
def test_the_accrual_chart_window_builds(hl_wallet):
    from jal.widgets.accrual_chart import AccrualChartWindow
    box = _new_box("Hyperliquid staking")
    _stake(WALLET, box.id(), Decimal('11.92275902'))
    for day, amount in ((260301, '11.93'), (260401, '11.96'), (260501, '11.99462482')):
        _measure(box.id(), HYPE, amount, timestamp=d2t(day))

    window = AccrualChartWindow(box.id(), HYPE)
    assert window.ready
    assert 'HYPE' in window.windowTitle()

    # ...and one measurement is not a line
    other = _new_box("Hyperliquid staking #2")
    _stake(WALLET, other.id(), Decimal('1'), timestamp=d2t(260202))
    _measure(other.id(), HYPE, '1.1', timestamp=d2t(260301))
    assert AccrualChartWindow(other.id(), HYPE).ready


# The vertical axis starts at zero, so a position that grew by a hundredth of a percent is not drawn as a dramatic
# climb - the size of the accrual relative to nothing is the whole point of the picture.
def test_the_accrual_axis_starts_at_zero(hl_wallet):
    from jal.widgets.accrual_chart import axis_range
    series = [{'timestamp': d2t(260301), 'chain': Decimal('11.93'), 'ledger': Decimal('11.92'),
               'accrued': Decimal('0.01')},
              {'timestamp': d2t(260501), 'chain': Decimal('11.99'), 'ledger': Decimal('11.92'),
               'accrued': Decimal('0.07')}]
    bounds = axis_range(series)

    assert bounds[2] == 0
    assert bounds[3] >= Decimal('0.07')


# ----------------------------------------------------------------------------------------------------------------------
# stake.link's LINK PriorityPool - the case where the chain alone does not hold the answer. The position is split
# between an on-chain queue and an off-chain merkle distribution the pool publishes to IPFS, keeping only the root
# of it on-chain, so the whole design rests on rebuilding that tree and refusing a payload that doesn't match.
#
# Every figure below is the real position on 2026-08-27: 64.093431589462644823 LINK booked, the whole of it
# distributed into 52.310156802488044315 stLINK shares that the pool had grown to 64.795746667946949683 LINK.
LINK_CONTRACT = '0x514910771af9ca656af840dff83e8264ecf986ca'
PRIORITY_POOL = '0xddc796a66e8b83d0bccd97df33a6ccfba8fd60ea'
ETH_WALLET_ADDRESS = '0x' + 'a' * 40
LINK_WALLET = 0
LINK = 0

# The merkle root of _DISTRIBUTION below, and of _DISTRIBUTION with only its first entry. Both were computed with a
# keccak implementation independent of the one jal/net/stakelink.py uses, so what the tests pin is the ALGORITHM -
# leaf = keccak(keccak(abi.encode(account, amount, shares))), leaves sorted, sorted-pair hashing - and not the
# module's agreement with itself. The same rebuild reproduced the live contract's merkleRoot() over all 3257
# accounts of the real distribution, which is the check that proves it against the chain rather than against a
# reference of my own.
_ROOT = '0xae9409d4b0efc0fecd947702299dd235ab98337bb6a5e9d3b61fed3fb9a8914f'
_SINGLE_ROOT = '0xbbdc7372f056ea8740b00c5f8858a50e14915e6a138dfe77ffcc97a91f7af4a6'    # of _DISTRIBUTION's second entry alone
_IPFS_DIGEST = '0xaf3480ae941c657b06eac569f0b4c452637136e8875379d9c32e09b8730f9096'
_IPFS_CID = 'Qma8aVPWqiWpK4fBR3CL7in7rkqBVH26CE28wjECLDYZBT'   # the CID that digest really served on 2026-08-27

_QUEUED_WEI = 64093431589462644823        # what the account queued in total, and what JAL's ledger booked
_SHARES_WEI = 52310156802488044315        # the stLINK shares the distribution credited it with
_STLINK_WEI = 64795746667946949683        # what those shares were worth in LINK when measured

_DISTRIBUTION = {'merkleRoot': _ROOT,
                 'data': {ETH_WALLET_ADDRESS: {'amount': str(_QUEUED_WEI), 'sharesAmount': str(_SHARES_WEI)},
                          '0x' + 'b' * 40: {'amount': '1000000000000000000', 'sharesAmount': '800000000000000000'},
                          '0x' + 'c' * 40: {'amount': '0', 'sharesAmount': '0'}}}


@pytest.fixture
def link_wallet(prepare_db):
    from jal.db.asset import JalAssetCreator
    from jal.constants import SymbolId
    global LINK_WALLET, LINK
    JalSettings().setValue("ApiKey_Etherscan", "test-key")
    LINK_WALLET = JalAccountCreator(currency_id=USD, number='', name='ETH wallet', investing=1, organization=1,
                                    precision=18, account_type=PredefinedAccountType.Wallet,
                                    address=ETH_WALLET_ADDRESS, chain=AssetLocation.ETH_BLOCKCHAIN).commit().id()
    creator = JalAssetCreator(PredefinedAsset.Crypto, "Chainlink")
    symbol_id = creator.add_symbol('LINK', USD, AssetLocation.ETH_BLOCKCHAIN)
    creator.add_identifier(symbol_id, SymbolId.ETH_ADDRESS, LINK_CONTRACT)
    LINK = creator.commit().id()
    create_trades(LINK_WALLET, [(d2t(260101), d2t(260101), LINK, Decimal('100'), Decimal('12'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)
    yield


def _link_box(name, address=PRIORITY_POOL, wallet=None) -> JalStakingBox:
    return JalStakingBox.create(JalAccount(wallet if wallet else LINK_WALLET), name, protocol='stake.link',
                                chain=AssetLocation.ETH_BLOCKCHAIN, address=address)


def _stake_link(box_id, amount, timestamp=d2t(260201)):
    LedgerTransaction.create_new(LedgerTransaction.Transfer, {
        'withdrawal_timestamp': timestamp, 'withdrawal_account': LINK_WALLET, 'withdrawal': str(amount),
        'deposit_timestamp': timestamp, 'deposit_account': box_id, 'deposit': str(amount),
        'number': '', 'note': '', 'symbol_id': symbol_id_for(LINK)}).oid()
    Ledger().rebuild(from_timestamp=0)


def _word(value: int) -> str:
    return '0x' + format(value, '064x')


# Answers everything a stake.link reading asks: five 'eth_call's dispatched on the selector, and the IPFS GET that
# the two views' arguments come from. Every answer is overridable, which is what the failure cases below vary.
def _fake_stakelink(monkeypatch, token=LINK_CONTRACT, digest=_IPFS_DIGEST, root=_ROOT, queued=0,
                    unclaimed=_STLINK_WEI, decimals=18, payload=None, gateways=None):
    from jal.net import stakelink
    payload = _DISTRIBUTION if payload is None else payload
    asked = []
    answers = {stakelink.SELECTOR_TOKEN: _word(int(token, 16)) if token else '',
               stakelink.SELECTOR_IPFS_HASH: digest, stakelink.SELECTOR_MERKLE_ROOT: root,
               stakelink.SELECTOR_QUEUED_TOKENS: _word(queued) if queued is not None else '',
               stakelink.SELECTOR_LSD_TOKENS: _word(unclaimed) if unclaimed is not None else '',
               '0x313ce567': _word(decimals)}

    def fake_get(self, url, params):
        if not params:                                    # an IPFS gateway is asked with a bare URL
            asked.append(url)
            if gateways is not None:
                return gateways.get(url)
            return json.dumps(payload) if payload is not None else None
        asked.append(params['data'][:10])
        answer = answers.get(params['data'][:10])
        return {'result': answer} if answer else {'error': {'code': -32000, 'message': 'execution reverted'}}
    monkeypatch.setattr(ChainReader, "_get", fake_get)
    return asked


# The reading this whole reader exists for: the ledger holds what was queued, the chain holds that plus the yield
# the pool's stLINK has rebased into, and nothing on the chain ever announced the difference.
def test_the_stakelink_position_is_the_queue_plus_the_unclaimed_stlink(link_wallet, monkeypatch):
    box = _link_box("stake.link PriorityPool")
    _stake_link(box.id(), Decimal('64.093431589462644823'))
    _fake_stakelink(monkeypatch)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 1
    assert JalChainBalance().latest(box.id(), LINK, NOW)['amount'] == Decimal('64.795746667946949683')
    accrual = JalChainBalance().accrual(box.id(), LINK, NOW)
    assert accrual['delta'] == Decimal('0.702315078484304860')


# Both halves are read and added: what a distribution hasn't covered yet is still in the queue, and dropping either
# half would show a position that has lost everything deposited since the last update of the tree.
def test_both_halves_of_the_position_are_added_up(link_wallet, monkeypatch):
    box = _link_box("stake.link PriorityPool")
    _stake_link(box.id(), Decimal('74.093431589462644823'))
    _fake_stakelink(monkeypatch, queued=10 * 10 ** 18)

    ChainBalanceReader().read_staking_boxes(NOW)
    assert JalChainBalance().latest(box.id(), LINK, NOW)['amount'] == Decimal('74.795746667946949683')


# The check that makes reading an off-chain file safe at all. The payload is served by a gateway nobody controls, so
# the tree is REBUILT from it and its root compared with the one the contract published - a single altered entry,
# anywhere in the file and for anyone, changes the root and the whole payload is thrown away.
def test_a_tampered_distribution_is_refused(link_wallet, monkeypatch):
    import copy
    box = _link_box("stake.link PriorityPool")
    _stake_link(box.id(), Decimal('64.093431589462644823'))
    tampered = copy.deepcopy(_DISTRIBUTION)
    tampered['data'][ETH_WALLET_ADDRESS]['sharesAmount'] = str(_SHARES_WEI * 2)
    _fake_stakelink(monkeypatch, payload=tampered)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 0
    assert JalChainBalance().latest(box.id(), LINK, NOW) is None


# ...and the root the payload CLAIMS is not what it is checked against - only the rebuilt one is. A payload that
# simply carries the right root beside wrong data must not pass.
def test_a_payload_that_only_claims_the_right_root_is_refused(link_wallet, monkeypatch):
    import copy
    box = _link_box("stake.link PriorityPool")
    _stake_link(box.id(), Decimal('64.093431589462644823'))
    forged = copy.deepcopy(_DISTRIBUTION)
    forged['data'] = {ETH_WALLET_ADDRESS: {'amount': str(_QUEUED_WEI), 'sharesAmount': str(_SHARES_WEI * 3)}}
    _fake_stakelink(monkeypatch, payload=forged)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 0


# An account the tree doesn't mention has queued LINK that no distribution has covered yet. That is an ordinary
# state and not a failure, so it reads as a zero entry - and the whole position is then the queue.
def test_an_account_absent_from_the_distribution_is_all_queue(link_wallet, monkeypatch):
    box = _link_box("stake.link PriorityPool")
    _stake_link(box.id(), Decimal('64.093431589462644823'))
    # A distribution of somebody else alone - the tree is a single leaf, so its root is that leaf.
    without_us = {'merkleRoot': _SINGLE_ROOT, 'data': {'0x' + 'b' * 40: _DISTRIBUTION['data']['0x' + 'b' * 40]}}
    _fake_stakelink(monkeypatch, root=_SINGLE_ROOT, payload=without_us, queued=_QUEUED_WEI, unclaimed=0)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 1
    assert JalChainBalance().latest(box.id(), LINK, NOW)['amount'] == Decimal('64.093431589462644823')


# A pool that has never made a distribution publishes a zero root, and then there is nothing to fetch: the account's
# whole position is in the queue and the gateway is never asked.
def test_an_empty_root_means_everything_is_still_queued(link_wallet, monkeypatch):
    box = _link_box("stake.link PriorityPool")
    _stake_link(box.id(), Decimal('64.093431589462644823'))
    asked = _fake_stakelink(monkeypatch, root='0x' + '0' * 64, queued=_QUEUED_WEI, unclaimed=0)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 1
    assert JalChainBalance().latest(box.id(), LINK, NOW)['amount'] == Decimal('64.093431589462644823')
    assert not [x for x in asked if x.startswith('http')]


# The check that makes reading a bare address safe, and the counterpart of the stake-program check on Solana: the
# pool itself says which token it takes, and a box pointed at a pool of some other token is refused rather than
# having that pool's whole answer booked as this position's quantity.
def test_a_pool_that_stakes_another_token_is_refused(link_wallet, monkeypatch):
    box = _link_box("stake.link PriorityPool")
    _stake_link(box.id(), Decimal('64.093431589462644823'))
    _fake_stakelink(monkeypatch, token='0x' + 'e' * 40)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 0
    assert JalChainBalance().latest(box.id(), LINK, NOW) is None


# A view that reverts answers with an error and no result, which is how the pool says the arguments it was given
# don't match the state it holds. It must never be read as a quantity of zero.
@pytest.mark.parametrize("call", ["queued", "unclaimed", "digest", "root"])
def test_a_reverting_view_stores_nothing(link_wallet, monkeypatch, call):
    box = _link_box("stake.link PriorityPool")
    _stake_link(box.id(), Decimal('64.093431589462644823'))
    _fake_stakelink(monkeypatch, **{call: None if call in ('queued', 'unclaimed') else ''})

    assert ChainBalanceReader().read_staking_boxes(NOW) == 0
    assert JalChainBalance().latest(box.id(), LINK, NOW) is None


# The distribution is pinned by its content hash, so ANY gateway that answers serves the same bytes - which is what
# lets a second one be tried when the first doesn't answer, with no loss of trust.
def test_the_next_gateway_is_tried_when_the_first_does_not_answer(link_wallet, monkeypatch):
    from jal.net import stakelink
    box = _link_box("stake.link PriorityPool")
    _stake_link(box.id(), Decimal('64.093431589462644823'))
    urls = {stakelink.IPFS_GATEWAYS[0] + _IPFS_CID: None,
            stakelink.IPFS_GATEWAYS[1] + _IPFS_CID: json.dumps(_DISTRIBUTION)}
    asked = _fake_stakelink(monkeypatch, gateways=urls)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 1
    assert JalChainBalance().latest(box.id(), LINK, NOW)['amount'] == Decimal('64.795746667946949683')
    assert [x for x in asked if x.startswith('http')] == list(urls)


# The pool figure is per ACCOUNT - the address a box carries is the contract every user of it shares - so it may
# only be attributed to a box that is alone in owning it, exactly as a Hyperliquid one may.
def test_two_boxes_on_the_same_pool_are_refused(link_wallet, monkeypatch):
    first = _link_box("stake.link PriorityPool")
    second = _link_box("stake.link PriorityPool #2")
    _stake_link(first.id(), Decimal('34'))
    _stake_link(second.id(), Decimal('30.093431589462644823'))
    _fake_stakelink(monkeypatch)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 0
    assert JalChainBalance().latest(first.id(), LINK, NOW) is None
    assert JalChainBalance().latest(second.id(), LINK, NOW) is None


# ...but a sibling box of a DIFFERENT protocol shares nothing with it, and must not silence it. One wallet holding
# both a stake.link LINK position and its SDL one is the ordinary shape - the guard asks about the venue a reading
# lands on, which is (chain, address), and not about staking boxes in general.
def test_a_box_of_another_protocol_does_not_block_the_reading(link_wallet, monkeypatch):
    box = _link_box("stake.link PriorityPool")
    other = _link_box("stake.link SDL staking", address='0x' + 'f' * 40)
    _stake_link(box.id(), Decimal('64.093431589462644823'))
    _stake_link(other.id(), Decimal('2.406573872940269419'))
    _fake_stakelink(monkeypatch)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 1
    assert JalChainBalance().latest(box.id(), LINK, NOW)['amount'] == Decimal('64.795746667946949683')
    assert JalChainBalance().latest(other.id(), LINK, NOW) is None    # nothing knows how to read that one


# A box pointing at a contract no reader knows is left alone, exactly as a box of an unlisted venue is. Ethereum
# carries as many staking protocols as anyone cares to deploy on it, so the chain alone decides nothing here.
def test_an_unknown_ethereum_contract_is_not_read(link_wallet, monkeypatch):
    box = _link_box("Some other pool", address='0x' + 'e' * 40)
    _stake_link(box.id(), Decimal('64.093431589462644823'))
    asked = _fake_stakelink(monkeypatch)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 0
    assert asked == []


# ----------------------------------------------------------------------------------------------------------------------
# The two pieces of protocol arithmetic, on their own. Both are pinned to values taken from outside the module: the
# CID is the one that really served the distribution, and the roots were computed with another keccak implementation.
def test_the_ipfs_cid_is_derived_from_the_published_digest():
    from jal.net import stakelink
    assert stakelink.ipfs_cid(bytes.fromhex(_IPFS_DIGEST[2:])) == _IPFS_CID
    assert stakelink.ipfs_cid(b'\0' * 31) == ''       # a digest of the wrong size names nothing


def test_the_merkle_root_is_rebuilt_as_the_contract_verifies_it():
    from jal.net import stakelink
    entry = stakelink.distribution_entry(json.dumps(_DISTRIBUTION), bytes.fromhex(_ROOT[2:]), ETH_WALLET_ADDRESS)

    assert entry == (_QUEUED_WEI, _SHARES_WEI)
    # ...the address is matched whatever case it is written in, and an unknown one is a zero entry rather than None
    assert stakelink.distribution_entry(json.dumps(_DISTRIBUTION), bytes.fromhex(_ROOT[2:]),
                                        ETH_WALLET_ADDRESS.upper()) == (_QUEUED_WEI, _SHARES_WEI)
    assert stakelink.distribution_entry(json.dumps(_DISTRIBUTION), bytes.fromhex(_ROOT[2:]),
                                        '0x' + 'd' * 40) == (0, 0)


@pytest.mark.parametrize("payload", ['', 'not json', '"{}"', json.dumps({'data': 'wrong shape'}),
                                     json.dumps({'data': {'0xabc': {'amount': 'x', 'sharesAmount': '1'}}}), None])
def test_an_unreadable_distribution_is_refused(payload):
    from jal.net import stakelink
    assert stakelink.distribution_entry(payload, bytes.fromhex(_ROOT[2:]), ETH_WALLET_ADDRESS) is None


# ----------------------------------------------------------------------------------------------------------------------
# AAVE V4. The box sits at the Core Hub and the position is read from the Main Spoke. The figures are the real
# reading of 2026-10-11 (asset 8 of the hub, reserve 11 of the spoke), scaled down to what the fixture's wallet
# holds: its LINK stands in for USDG, with 6 decimals.
def _fake_aave_v4(monkeypatch, asset_id=8, reserve_id=11, supplied=78569082):
    from jal.net import aave
    asked = []
    answers = {aave.SELECTOR_HUB_ASSET_ID: asset_id, aave.SELECTOR_SPOKE_RESERVE_ID: reserve_id,
               aave.SELECTOR_SPOKE_SUPPLIED: supplied, '0x313ce567': 6}

    def fake_get(self, url, params):
        asked.append((params['to'], params['data']))
        answer = answers.get(params['data'][:10])
        return {'result': _word(answer)} if answer is not None else \
            {'error': {'code': -32000, 'message': 'execution reverted'}}
    monkeypatch.setattr(ChainReader, "_get", fake_get)
    return asked


def _aave_v4_box():
    from jal.net import aave
    box = _link_box("USDG @Aave v4", address=aave.CORE_HUB)
    _stake_link(box.id(), Decimal('78.568911'))
    return box


def test_the_aave_v4_position_is_what_the_spoke_says_was_supplied(link_wallet, monkeypatch):
    from jal.net import aave
    box = _aave_v4_box()
    asked = _fake_aave_v4(monkeypatch)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 1
    assert JalChainBalance().latest(box.id(), LINK, NOW)['amount'] == Decimal('78.569082')
    accrual = JalChainBalance().accrual(box.id(), LINK, NOW)
    assert accrual['delta'] == Decimal('0.000171')
    # the hub is asked for the asset, the spoke for the reserve of that hub's asset and then for the wallet
    assert (aave.CORE_HUB, aave.SELECTOR_HUB_ASSET_ID + '0' * 24 + LINK_CONTRACT[2:]) in asked
    assert (aave.MAIN_SPOKE, aave.SELECTOR_SPOKE_RESERVE_ID + '0' * 24 + aave.CORE_HUB[2:] + format(8, '064x')) in asked
    assert (aave.MAIN_SPOKE, aave.SELECTOR_SPOKE_SUPPLIED + format(11, '064x') + '0' * 24 + 'a' * 40) in asked


# An emptied position is a real zero ...
def test_an_emptied_aave_v4_position_is_recorded_as_zero(link_wallet, monkeypatch):
    box = _aave_v4_box()
    _fake_aave_v4(monkeypatch, supplied=0)

    assert ChainBalanceReader().read_staking_boxes(NOW) == 1
    assert JalChainBalance().latest(box.id(), LINK, NOW)['amount'] == Decimal('0')


# ... while a view that reverted says nothing, and nothing is stored
@pytest.mark.parametrize("failing", ['asset_id', 'reserve_id', 'supplied'])
def test_an_aave_v4_view_that_reverts_stores_nothing(link_wallet, monkeypatch, failing):
    box = _aave_v4_box()
    _fake_aave_v4(monkeypatch, **{failing: None})

    assert ChainBalanceReader().read_staking_boxes(NOW) == 0
    assert JalChainBalance().latest(box.id(), LINK, NOW) is None


# ----------------------------------------------------------------------------------------------------------------------
# Several stakes of one wallet put into one box by hand: all of them are read, if the known amounts explain the box
STAKE_C = 'StakeAcct3333333333333333333333333333333333'


def _shared_box(monkeypatch, state, accounts):
    box = _sol_box("Validator", STAKE_A)
    for amount in ('24.3', '10.8'):
        _stake_sol(box.id(), Decimal(amount))
    JalAccount(SOL_WALLET).set_data(AccountData.StakeAccounts, json.dumps(state))
    asked = []

    def fake_post(self, url, request):
        asked.append((request['method'], request['params'][0]))
        if request['method'] == 'getMultipleAccounts':
            return {'result': {'value': [accounts.get(x) for x in request['params'][0]]}}
        return {'result': {'value': accounts.get(request['params'][0])}}
    monkeypatch.setattr(ChainReader, "_post", fake_post)
    return box, asked


def test_all_stakes_of_a_shared_box_are_read_together(sol_wallet, monkeypatch):
    box, asked = _shared_box(monkeypatch, {STAKE_A: '24.30000', STAKE_B: '10.80000', STAKE_C: '18.2'},
                             {STAKE_A: _stake_value(24416675702), STAKE_B: _stake_value(10827038845), STAKE_C: _stake_value(18233820027)})
    other = _sol_box("Another validator", STAKE_C)      # has a box of its own, so it isn't a part of the shared one
    _stake_sol(other.id(), Decimal('10'))
    JalAccount(SOL_WALLET).set_data(AccountData.StakeAccounts,
                                    json.dumps({STAKE_A: '24.30000', STAKE_B: '10.80000', STAKE_C: '10'}))
    assert ChainBalanceReader().read_staking_boxes(NOW) == 2
    assert asked == [('getMultipleAccounts', [STAKE_A, STAKE_B]), ('getAccountInfo', STAKE_C)]
    assert JalChainBalance().latest(box.id(), SOL, NOW)['amount'] == Decimal('35.243714547')
    assert JalChainBalance().accrual(box.id(), SOL, NOW)['delta'] == Decimal('0.143714547')


@pytest.mark.parametrize("state, accounts", [
    ({STAKE_A: '24.3', STAKE_B: '10'}, {}),                                                  # amounts don't add up
    ({STAKE_A: '24.3', STAKE_B: '10.8'}, {STAKE_A: _stake_value(24416675702), STAKE_B: _stake_value(1, owner='Other')})])
def test_a_shared_box_is_not_read_in_part(sol_wallet, monkeypatch, state, accounts):
    box, _ = _shared_box(monkeypatch, state, accounts)
    assert ChainBalanceReader().read_staking_boxes(NOW) == 0
    assert JalChainBalance().latest(box.id(), SOL, NOW) is None


# ----------------------------------------------------------------------------------------------------------------------
# MEV rewards of Jito lie idle in the stake account: they are a claim of the wallet and not a part of the position
JITO = _SOL_REWARD_SOURCE


def _read_all(timestamp=NOW):
    reader = ChainBalanceReader()
    reader.read_staking_boxes(timestamp, locations=[AssetLocation.SOL_BLOCKCHAIN])
    reader.read_receivables(timestamp, locations=[AssetLocation.SOL_BLOCKCHAIN])


@pytest.fixture
def no_jupiter(monkeypatch):
    monkeypatch.setattr(SolanaReader, "_jupiter_rewards", lambda *args: 0)


def _claim(timestamp=NOW):
    return JalReceivable().latest(SOL_WALLET, SOL, JITO, timestamp)


def test_idle_rewards_are_a_claim_of_the_wallet(sol_wallet, no_jupiter, monkeypatch):
    first, second = _sol_box("A", STAKE_A), _sol_box("B", STAKE_B)
    _stake_sol(first.id(), Decimal('24.3'))
    _stake_sol(second.id(), Decimal('18.2'))
    asked = _fake_rpc(monkeypatch, {STAKE_A: _stake_account(24421063744, idle=4388042),
                                    STAKE_B: _stake_account(18234711524, idle=891497)})
    _read_all()
    assert _claim()['amount'] == Decimal('0.005279539')
    assert JalChainBalance().latest(first.id(), SOL, NOW)['amount'] == Decimal('24.416675702')
    assert JalChainBalance().latest(second.id(), SOL, NOW)['amount'] == Decimal('18.233820027')
    assert asked == [STAKE_A, STAKE_B]       # nothing was requested for the claim itself

    # The rewards were claimed: the claim is written down as zero and the position stays as it was
    _fake_rpc(monkeypatch, {STAKE_A: _stake_account(24416675702), STAKE_B: _stake_account(18233820027)})
    _read_all(NOW + 60)
    assert _claim(NOW + 60)['amount'] == Decimal('0')
    assert JalReceivable().claims(SOL_WALLET, NOW + 60) == []
    assert JalChainBalance().latest(first.id(), SOL, NOW + 60)['amount'] == Decimal('24.416675702')


def test_idle_rewards_of_a_shared_box_are_added_up(sol_wallet, no_jupiter, monkeypatch):
    box, _ = _shared_box(monkeypatch, {STAKE_A: '24.3', STAKE_B: '10.8'},
                         {STAKE_A: _stake_value(24416675802, idle=100), STAKE_B: _stake_value(10827038865, idle=20)})
    _read_all()
    assert _claim()['amount'] == Decimal('0.00000012')
    assert JalChainBalance().latest(box.id(), SOL, NOW)['amount'] == Decimal('35.243714547')


# A box that wasn't read says nothing about its rewards, so the previous figure of the wallet stands
def test_a_failed_reading_keeps_the_claim(sol_wallet, no_jupiter, monkeypatch):
    first, second = _sol_box("A", STAKE_A), _sol_box("B", STAKE_B)
    _stake_sol(first.id(), Decimal('24.3'))
    _stake_sol(second.id(), Decimal('18.2'))
    _fake_rpc(monkeypatch, {STAKE_A: _stake_account(24416675702, idle=500), STAKE_B: _stake_account(18233820027, idle=70)})
    _read_all()
    unreadable = _stake_account(18233820027)
    unreadable['result']['value']['data'] = ['', 'base64']
    _fake_rpc(monkeypatch, {STAKE_A: _stake_account(24416675702), STAKE_B: unreadable})
    _read_all(NOW + 60)
    assert _claim(NOW + 60) == _claim()
    assert _claim()['amount'] == Decimal('0.00000057')
    assert JalChainBalance().latest(second.id(), SOL, NOW + 60)['timestamp'] == NOW


# A closed stake account, or one that isn't delegated, has no idle rewards: all its coins belong to the position
@pytest.mark.parametrize("answer, balance", [
    ({'result': {'value': None}}, '0'),
    (_stake_account(24416675702, idle=500, state=1), '24.416675702')])
def test_only_a_delegated_stake_has_idle_rewards(sol_wallet, no_jupiter, monkeypatch, answer, balance):
    box = _sol_box("A", STAKE_A)
    _stake_sol(box.id(), Decimal('24.3'))
    JalReceivable().store(NOW - 60, SOL_WALLET, SOL, JITO, Decimal('0.005'))
    _fake_rpc(monkeypatch, {STAKE_A: answer})
    _read_all()
    assert _claim()['amount'] == Decimal('0')
    assert JalChainBalance().latest(box.id(), SOL, NOW)['amount'] == Decimal(balance)


# Claims read on their own know nothing of the stakes and leave the figure alone
def test_claims_read_without_boxes_keep_the_figure(sol_wallet, no_jupiter):
    JalReceivable().store(NOW - 60, SOL_WALLET, SOL, JITO, Decimal('0.005'))
    ChainBalanceReader().read_receivables(NOW, locations=[AssetLocation.SOL_BLOCKCHAIN])
    assert _claim()['amount'] == Decimal('0.005')


# ----------------------------------------------------------------------------------------------------------------------
# A box is read by one reader at most: the chain chooses it, and on an EVM chain the contract the box stands at
@pytest.mark.parametrize("chain, address, expected", [
    (AssetLocation.HL_BLOCKCHAIN, '', 'HyperliquidReader'),
    (AssetLocation.SOL_BLOCKCHAIN, STAKE_A, 'SolanaReader'),
    (AssetLocation.NEAR_BLOCKCHAIN, 'pool.poolv1.near', 'NearReader'),
    (AssetLocation.DOT_BLOCKCHAIN, '', 'PolkadotReader'),
    (AssetLocation.ETH_BLOCKCHAIN, stakelink.PRIORITY_POOL, 'StakelinkReader'),
    (AssetLocation.ETH_BLOCKCHAIN, list(aave.V4_SPOKES)[0], 'AaveReader'),
    (AssetLocation.ETH_BLOCKCHAIN, '0x' + '1' * 40, None),
    (AssetLocation.ETH_BLOCKCHAIN, '', None),
    (AssetLocation.ARB_BLOCKCHAIN, stakelink.PRIORITY_POOL, None),
    (AssetLocation.ADA_BLOCKCHAIN, '', None)])
def test_a_box_has_one_reader(prepare_db, chain, address, expected):
    box = SimpleNamespace(chain=lambda: chain, address=lambda: address)
    readers = [type(x).__name__ for x in ChainBalanceReader()._readers if x.reads(box)]
    assert readers == ([expected] if expected else [])
