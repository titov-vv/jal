import base64
import json
from decimal import Decimal

import pytest
from bip_utils import Base58Decoder, Base58Encoder

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_assets, create_trades, symbol_id_for
from tests.test_solana_fetcher import sol_wallet, WALLET, JUP_MINT
from jal.constants import AccountData, AssetLocation, PredefinedAccountType, PredefinedAsset
from jal.data_import.statement import JSF
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.chain_balance import JalChainBalance
from jal.db.ledger import Ledger
from jal.db.operations import LedgerTransaction
from jal.db.receivable import JalReceivable
from jal.db.settings import JalSettings
from jal.db.staking import JalStakingBox
from jal.db.symbol import JalSymbol
from jal.net import jupiter
from jal.net.chain_balances import ChainBalanceReader
from jal.net.chain_readers.reader import ChainReader
from jal.net.chain_fetchers.fetcher import TransferMark
from jal.net.chain_fetchers.solana import SolanaFetcher

# Real transactions of the program, anonymized onto WALLET; its escrow is derived the way the program derives it
ESCROW = jupiter.escrow_of(WALLET)


def _shapes(data_path) -> dict:
    with open(data_path + "sol_jup_staking.json", 'r', encoding='utf-8') as f:
        return {tx['_shape']: tx for tx in json.load(f)}


@pytest.fixture
def jup(sol_wallet, data_path, monkeypatch):
    shapes = _shapes(data_path)

    def fetch(*names, stakes=None):
        if stakes is not None:
            sol_wallet.set_data(AccountData.StakeAccounts, json.dumps(stakes))
        monkeypatch.setattr(SolanaFetcher, "_get_transactions", lambda self, until: [shapes[x] for x in names])
        fetcher = SolanaFetcher()
        return fetcher, fetcher.fetch(sol_wallet)
    fetch.shapes = shapes
    yield fetch


def _payments(data, kind) -> list:
    return [p for p in data.get(JSF.ASSET_PAYMENTS, []) if p['type'] == kind]


def _stakes(fetcher) -> dict:
    return {address: Decimal(amount) for address, amount in fetcher._stakes.items()}


# ----------------------------------------------------------------------------------------------------------------------
def test_escrow_is_a_program_derived_address():
    assert not jupiter._on_curve(Base58Decoder.Decode(ESCROW))
    assert jupiter.escrow_of(WALLET) == ESCROW


def test_instruction_names_are_decoded_for_notes():
    assert jupiter.instruction_name('') == ''
    assert jupiter.instruction_name('0OIl') == ''     # not base58


# The first stake creates the escrow: the JUP goes there as one transfer, and the SOL spent on the escrow's accounts
# is the fee of that transfer together with the gas - never a SOL transfer into the box.
def test_first_stake_is_one_transfer_with_the_rent_as_its_fee(jup):
    fetcher, data = jup('stake_new')
    [transfer] = data[JSF.TRANSFERS]
    assert transfer['account'][0] == 1 and transfer['withdrawal'] == Decimal('1642.18975')
    assert transfer['counterparty_address'] == ESCROW
    assert transfer['fee'] == Decimal('0.00377954')       # 0.0000051 gas + 0.00377444 escrow and token account rent
    assert transfer['description'].startswith(TransferMark.CUSTODY) and ESCROW in transfer['description']
    assert not data.get(JSF.ASSET_PAYMENTS)
    assert _stakes(fetcher) == {ESCROW: Decimal('1642.18975')}


def test_adding_to_the_stake_costs_only_gas(jup):
    fetcher, data = jup('stake_new', 'stake_more')
    assert [t['fee'] for t in data[JSF.TRANSFERS]] == [Decimal('0.00377954'), Decimal('0.0000051')]
    assert _stakes(fetcher) == {ESCROW: Decimal('1712.741892')}


# A claim pays the reward straight into the escrow: the wallet earns it and stakes it in the same moment
@pytest.mark.parametrize("shape, amount, fee", [
    ('claim', Decimal('19.975262'), Decimal('0.00147416')),            # claim status rent + gas
    ('claim_wrapped', Decimal('7.9948'), Decimal('0.001475694')),      # the distributor called by another program
    ('claim_relayed', Decimal('81.051198'), Decimal('0')),                   # somebody else paid for it
])
def test_a_claim_is_a_reward_staked_into_the_box(jup, shape, amount, fee):
    fetcher, data = jup(shape)
    [reward] = _payments(data, JSF.PAYMENT_STAKING_REWARD)
    assert reward['amount'] == amount
    [transfer] = data[JSF.TRANSFERS]
    assert transfer['account'][0] == 1 and transfer['withdrawal'] == amount
    assert transfer['counterparty_address'] == ESCROW
    assert transfer.get('fee') == fee
    assert _stakes(fetcher) == {ESCROW: amount}


def test_a_command_costs_gas_and_names_the_call(jup):
    _, data = jup('toggle')
    assert not data.get(JSF.TRANSFERS)
    [gas] = _payments(data, JSF.PAYMENT_GAS_FEE)
    assert gas['amount'] == Decimal('0.0000051')
    assert gas['event'] == JSF.EVENT_POSITION_COMMAND and gas['description'] == 'toggle_max_lock()'


def test_opening_a_partial_unstake_pays_rent_and_gas(jup):
    _, data = jup('open_partial')
    [gas] = _payments(data, JSF.PAYMENT_GAS_FEE)
    [rent] = _payments(data, JSF.PAYMENT_TOKEN_RENT)
    assert gas['amount'] == Decimal('0.0000101') and gas['description'] == 'open_partial_unstaking()'
    assert rent['amount'] == Decimal('0.00144272')


def test_rent_coming_back_carries_the_gas(jup):
    _, data = jup('merge_partial')
    assert not _payments(data, JSF.PAYMENT_GAS_FEE)
    [returned] = _payments(data, JSF.PAYMENT_TOKEN_RENT_RETURN)
    assert returned['amount'] == Decimal('0.00144272') and returned['fee'] == Decimal('0.0000051')


@pytest.mark.parametrize("shape, amount, rent", [('withdraw', Decimal('21.160198'), Decimal('0.00164356')),
                                                 ('withdraw_partial', Decimal('53'), Decimal('0.00144272'))])
def test_a_withdrawal_returns_the_principal_and_the_rent(jup, shape, amount, rent):
    fetcher, data = jup(shape, stakes={ESCROW: '100'})
    [transfer] = data[JSF.TRANSFERS]
    assert transfer['account'][0] == 0 and transfer['withdrawal'] == amount
    assert transfer['counterparty_address'] == ESCROW
    assert not _payments(data, JSF.PAYMENT_STAKING_REWARD)
    [returned] = _payments(data, JSF.PAYMENT_TOKEN_RENT_RETURN)
    assert returned['amount'] == rent and 'fee' not in returned
    assert _stakes(fetcher) == {ESCROW: Decimal('100') - amount}


def test_a_withdrawal_above_the_principal_splits_off_a_reward(jup):
    fetcher, data = jup('withdraw', stakes={ESCROW: '20'})
    [transfer] = data[JSF.TRANSFERS]
    assert transfer['withdrawal'] == Decimal('20')
    [reward] = _payments(data, JSF.PAYMENT_STAKING_REWARD)
    assert reward['amount'] == Decimal('1.160198')
    assert _stakes(fetcher) == {}


def test_a_withdrawal_without_a_known_stake_is_all_principal(jup):
    fetcher, data = jup('withdraw')
    assert data[JSF.TRANSFERS][0]['withdrawal'] == Decimal('21.160198')
    assert not _payments(data, JSF.PAYMENT_STAKING_REWARD)
    assert any("predates the sync cursor" in reason for reason in fetcher.skipped())


def _halts(fetcher, data) -> bool:
    return not data.get(JSF.TRANSFERS) and any("import stopped" in reason for reason in fetcher.skipped())


# JUP the wallet sends into an escrow that isn't its own is not a stake of this wallet
def test_a_stake_into_another_escrow_halts(jup):
    tx = jup.shapes['stake_more']
    for entry in tx['accountData']:
        for change in entry['tokenBalanceChanges']:
            if change['userAccount'] == ESCROW:
                change['userAccount'] = Base58Encoder.Encode(bytes(range(33, 65)))
    assert _halts(*jup('stake_more'))


# Only the reward distributor explains JUP arriving in the escrow from outside the wallet
def test_an_unexplained_arrival_in_the_escrow_halts(jup):
    tx = jup.shapes['claim']
    for instruction in tx['instructions']:
        if instruction['programId'] == jupiter.DISTRIBUTOR:
            instruction['programId'] = jupiter.LOCKED_VOTER
    assert _halts(*jup('claim'))


# The claim reaches the books: the reward is income of the wallet and the box ends up holding it
def test_a_claim_reaches_the_box(jup):
    fetcher, _ = jup('claim_relayed')
    JalAccount(1).set_data(AccountData.Precision, 9)    # a real Solana wallet keeps token decimals
    box = JalStakingBox.create(JalAccount(1), "JUP @Jupiter", protocol=jupiter.PROTOCOL,
                               chain=AssetLocation.SOL_BLOCKCHAIN, address=ESCROW)
    fetcher.import_fetched()
    Ledger().rebuild(from_timestamp=0)
    now = d2t(300101)
    [held] = box.holdings(now)
    assert held['amount'] == Decimal('81.051198')
    assert not [x for x in JalAccount(1).assets_list(now) if x['asset'].id() == held['asset'].id()]
    assert json.loads(JalAccount(1).get_data(AccountData.StakeAccounts)) == {ESCROW: '81.051198'}


# ----------------------------------------------------------------------------------------------------------------------
# Readers: the box balance is the escrow's token account, the rewards owed come from jup.ag's rewards API
NOW = d2t(261209)
TOKENS = Base58Encoder.Encode(bytes(range(1, 33)))
STRANGER = Base58Encoder.Encode(bytes(range(33, 65)))


def _escrow_data(owner=WALLET, tokens=TOKENS) -> str:
    raw = bytes(8) + Base58Decoder.Decode(jupiter.LOCKER) + Base58Decoder.Decode(owner) + b'\xff' \
          + Base58Decoder.Decode(tokens) + bytes(217)
    return base64.b64encode(raw).decode()


@pytest.fixture
def jup_box(sol_wallet):
    create_assets([('JUP', 'Jupiter', '', 2, PredefinedAsset.Crypto, 0)])
    jup_asset = JalSymbol(symbol_id_for_ticker('JUP')).asset()
    JalSymbol(symbol_id_for_ticker("JUP")).add_identifier(AssetLocation.address_id_of(AssetLocation.SOL_BLOCKCHAIN),
                                                         JUP_MINT)
    create_trades(1, [(d2t(260101), d2t(260101), jup_asset.id(), Decimal('100'), Decimal('1'), Decimal('0'))])
    box = JalStakingBox.create(JalAccount(1), "JUP @Jupiter", protocol=jupiter.PROTOCOL,
                               chain=AssetLocation.SOL_BLOCKCHAIN, address=ESCROW)
    LedgerTransaction.create_new(LedgerTransaction.Transfer, {
        'withdrawal_timestamp': d2t(260201), 'withdrawal_account': 1, 'withdrawal': '60',
        'deposit_timestamp': d2t(260201), 'deposit_account': box.id(), 'deposit': '60',
        'number': '', 'note': '', 'symbol_id': symbol_id_for(jup_asset.id())})
    Ledger().rebuild(from_timestamp=0)
    yield box, jup_asset


def symbol_id_for_ticker(ticker) -> int:
    return JalSymbol._read("SELECT id FROM asset_symbol WHERE symbol=:ticker ORDER BY id LIMIT 1",
                           [(":ticker", ticker)])


def _fake_rpc(monkeypatch, escrow_owner=WALLET, balance='60.5'):
    asked = []

    def fake_post(self, url, request):
        asked.append((request['method'], request['params'][0]))
        if request['method'] == 'getAccountInfo':
            return {'result': {'value': {'owner': jupiter.LOCKED_VOTER, 'lamports': 3132000,
                                         'data': [_escrow_data(owner=escrow_owner), 'base64']}}}
        return {'result': {'value': {'amount': '60500000', 'decimals': 6, 'uiAmountString': balance}}}
    monkeypatch.setattr(ChainReader, "_post", fake_post)
    return asked


def test_the_escrow_token_account_is_the_box_balance(jup_box, monkeypatch):
    box, jup_asset = jup_box
    asked = _fake_rpc(monkeypatch)
    assert ChainBalanceReader().read_staking_boxes(NOW) == 1
    assert asked == [('getAccountInfo', ESCROW), ('getTokenAccountBalance', TOKENS)]
    assert JalChainBalance().latest(box.id(), jup_asset.id(), NOW)['amount'] == Decimal('60.5')


def test_an_escrow_of_another_owner_is_refused(jup_box, monkeypatch):
    box, jup_asset = jup_box
    _fake_rpc(monkeypatch, escrow_owner=STRANGER)
    assert ChainBalanceReader().read_staking_boxes(NOW) == 0
    assert JalChainBalance().latest(box.id(), jup_asset.id(), NOW) is None


CAMPAIGNS = {'campaigns': [
    {'slug': 'asr-2026-q3', 'claimStartsAt': '2026-10-12T14:00:00.000Z', 'claimEndsAt': '2027-01-12T14:00:00.000Z'},
    {'slug': 'asr-2026-q2', 'claimStartsAt': '2026-07-08T14:00:00.000Z', 'claimEndsAt': '2026-10-08T14:00:00.000Z'},
    {'slug': 'watch-grails', 'claimStartsAt': '2026-08-18T15:00:00.000Z', 'claimEndsAt': '2027-08-30T02:28:14.000Z'}]}


def _fake_rewards(monkeypatch, unclaimed=Decimal('46.953209'), stats=None):
    asked = []

    def fake_get(self, url, params):
        asked.append(url)
        if url == jupiter.REWARDS_API:
            return CAMPAIGNS
        return stats if stats is not None else {'type': 'authed', 'rewardType': 'retroactive', 'assetId': JUP_MINT,
                                                'unclaimedAmount': unclaimed, 'claimedAmount': 0}
    monkeypatch.setattr(ChainReader, "_get", fake_get)
    return asked


def _owed(asset_id):
    return JalReceivable().latest(1, asset_id, jupiter.REWARD_SOURCE, NOW)


def test_only_open_asr_campaigns_are_asked_about_the_wallet(jup_box, monkeypatch):
    _, jup_asset = jup_box
    asked = _fake_rewards(monkeypatch)
    assert ChainBalanceReader().read_receivables(NOW, [AssetLocation.SOL_BLOCKCHAIN]) == 1
    assert asked == [jupiter.REWARDS_API, f"{jupiter.REWARDS_API}/asr-2026-q3/stats/{WALLET}"]
    assert _owed(jup_asset.id())['amount'] == Decimal('46.953209')


def test_a_claimed_reward_is_written_down_as_zero(jup_box, monkeypatch):
    _, jup_asset = jup_box
    _fake_rewards(monkeypatch)
    ChainBalanceReader().read_receivables(NOW - 60, [AssetLocation.SOL_BLOCKCHAIN])
    _fake_rewards(monkeypatch, unclaimed=0)
    assert ChainBalanceReader().read_receivables(NOW, [AssetLocation.SOL_BLOCKCHAIN]) == 0
    assert _owed(jup_asset.id())['amount'] == Decimal('0')


def test_an_unreadable_answer_leaves_the_last_reading_alone(jup_box, monkeypatch):
    _, jup_asset = jup_box
    _fake_rewards(monkeypatch)
    ChainBalanceReader().read_receivables(NOW - 60, [AssetLocation.SOL_BLOCKCHAIN])
    _fake_rewards(monkeypatch, stats={'status': 400, 'message': 'Not supported'})
    assert ChainBalanceReader().read_receivables(NOW, [AssetLocation.SOL_BLOCKCHAIN]) == 0
    assert _owed(jup_asset.id())['amount'] == Decimal('46.953209')
