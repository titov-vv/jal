import base64
import json
import logging
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, DecimalException

from bip_utils import Base58Encoder

from jal.constants import AccountData, AssetLocation, PredefinedAccountType
from jal.db.asset import JalAsset
from jal.db.settings import JalSettings
from jal.db.staking import JalStakingBox
from jal.db.symbol import JalSymbol
from jal.net import jupiter
from jal.net.chain_readers.reader import ChainReader

# Solana's JSON-RPC, which is a different endpoint from the 'Enhanced Transactions' REST API the fetcher reads its
# history from - 'getAccountInfo' is a plain node method and is not part of that enriched surface. Same Helius key.
_SOL_RPC_URL = "https://mainnet.helius-rpc.com/"
_LAMPORTS = Decimal('10') ** 9      # 1 SOL = 10^9 lamports, the unit a stake account's balance is reported in

# Owner of every native stake account. Checking it is what makes the reading safe: a staking box carries its
# container's address, and if that address were ever wrong - mistyped, or pointing at an ordinary wallet - the whole
# balance sitting there would be read as this position's staked amount. The stake program is the one thing that
# proves the address really is a stake account, and it costs nothing to ask for.
_SOL_STAKE_PROGRAM = 'Stake11111111111111111111111111111111111111'
_SOL_SYSTEM_PROGRAM = '11111111111111111111111111111111'     # owner of an ordinary address
# Jito pays its MEV tips into the stake account itself, where they lie idle until withdrawn: https://www.jito.network/harvest
_SOL_REWARD_SOURCE = "Jito MEV rewards"
# Layout of a stake account: https://docs.rs/solana-stake-interface - state, meta, then the delegation
_STAKE_ACCOUNT_SIZE = 200
_STAKE_STATE, _STAKE_RESERVE, _STAKE_DELEGATED = slice(0, 4), slice(4, 12), slice(156, 164)
_STAKE_IS_DELEGATED = 2


# ----------------------------------------------------------------------------------------------------------------------
class SolanaReader(ChainReader):
    box_location = AssetLocation.SOL_BLOCKCHAIN

    def __init__(self, cancelled=None):
        super().__init__(cancelled)
        # What may be withdrawn from the stakes of each box, {wallet: {box: (asset, amount)}}: collected while boxes are
        # read, None for a box that wasn't read. It is None itself until the boxes are read.
        self._idle_rewards = None

    def start_boxes(self) -> None:
        self._idle_rewards = {}

    def reward_sources(self) -> dict:
        return {AssetLocation.SOL_BLOCKCHAIN: {jupiter.REWARD_SOURCE: self._jupiter_rewards,
                                               _SOL_REWARD_SOURCE: self._jito_rewards}}

    # Solana native staking: one 'getAccountInfo' on the stake account, whose lamports ARE the position.
    #
    # This is the same mechanic as Hyperliquid's and the reader is a great deal simpler, because a Solana box knows
    # its own address - a stake account is a real account on the chain, unlike a venue's internal balance. Three
    # consequences follow, and each is the opposite of the Hyperliquid case:
    #  - no wallet has to be resolved: the box's own address is what is asked about;
    #  - no "several boxes share one figure" guard is needed or wanted. Every stake account has its own address and
    #    its own balance, so several Solana boxes on one wallet are perfectly normal - a wallet may stake to as many
    #    validators as it likes, and the new-box dialog already refuses a duplicate address;
    #  - the validator is visible in the answer but is not read: it is an attribute of the position, not a place the
    #    assets live, and the box balance is the whole account either way.
    #
    # The rent-exempt reserve inside those lamports is deliberately NOT deducted. It looks like something that should
    # be corrected for, and correcting it would be a bug: the fetcher books the whole native delta when the stake is
    # made (solana.py, _process_stake), so the recorded principal contains the reserve too and the two figures are
    # already comparable. Subtracting it here would invent a shortfall of ~0.00228 SOL on every Solana box.
    def box_balance(self, box: JalStakingBox, timestamp: int):
        address = box.address()
        if not address:
            return None
        asset = self._sole_asset_of(box, timestamp)
        if asset is None:
            return None
        mint = self.contract_of(asset.id(), AssetLocation.SOL_BLOCKCHAIN)
        if not mint:
            self._note_idle_rewards(box, None)
        key = JalSettings().getStr("ApiKey_Helius").strip()
        if not key:
            logging.warning(self.tr("On-chain balance not read - the Helius API key isn't set"))
            return None
        stakes = [address] if mint else self._stakes_in_box(box, asset, timestamp)
        if stakes != [address]:
            return self._stakes_balance(box, stakes, asset, key)
        answer = self._post(f"{_SOL_RPC_URL}?api-key={key}",
                            {"jsonrpc": "2.0", "id": 1, "method": "getAccountInfo",
                             "params": [address, {"encoding": "base64"}]})
        if not isinstance(answer, dict) or 'error' in answer or 'result' not in answer:
            logging.warning(self.tr("Unexpected answer from Helius for stake account ") + address)
            return None
        account = answer['result'].get('value') if isinstance(answer['result'], dict) else None
        if mint and (account is None or account.get('owner') == _SOL_SYSTEM_PROGRAM):
            return self._tokens_of(address, mint, asset, key)
        if account is None:
            # JSON-RPC says a null value for an existing call means the account is genuinely NOT on the chain - a
            # stake account is closed once it is emptied, so this is the ordinary end of a position's life rather
            # than a failure. Zero is the honest measurement and is recorded as one: it is what lets the books be
            # seen still holding something the chain no longer has, instead of the position quietly freezing at its
            # last reading. (An RPC failure is an 'error' object, handled above, and never reaches here.)
            logging.info(self.tr("Stake account no longer exists on chain: ") + address)
            self._note_idle_rewards(box, (asset.id(), Decimal('0')))
            return asset.id(), Decimal('0')
        if account.get('owner') == jupiter.LOCKED_VOTER:
            return self._jupiter_escrow_balance(box, account, asset, key)
        if account.get('owner') != _SOL_STAKE_PROGRAM:
            logging.warning(self.tr("On-chain balance not read - the address is not a stake account: ") + address)
            return None
        try:
            return asset.id(), self._stake_without_idle_rewards(box, asset, [account])
        except (DecimalException, ValueError, KeyError, TypeError, IndexError):
            logging.warning(self.tr("Unreadable balance of stake account ") + address)
            return None

    # Lamports of a stake account that are neither delegated nor its rent reserve
    @staticmethod
    def _idle_lamports(account: dict) -> int:
        data = base64.b64decode(account['data'][0])
        if len(data) < _STAKE_ACCOUNT_SIZE:
            raise ValueError
        state, reserve, delegated = (int.from_bytes(data[x], 'little')
                                     for x in (_STAKE_STATE, _STAKE_RESERVE, _STAKE_DELEGATED))
        return max(account['lamports'] - reserve - delegated, 0) if state == _STAKE_IS_DELEGATED else 0

    # Balance of the box's stake accounts without what may be claimed from them, which is noted for _jito_rewards().
    # Without a wallet to list it for, it stays in the balance of the box.
    def _stake_without_idle_rewards(self, box: JalStakingBox, asset: JalAsset, accounts: list) -> Decimal:
        balance = sum((Decimal(str(x['lamports'])) for x in accounts), Decimal('0')) / _LAMPORTS
        idle = Decimal(sum(self._idle_lamports(x) for x in accounts)) / _LAMPORTS
        return balance - idle if self._note_idle_rewards(box, (asset.id(), idle)) else balance

    # Returns False if the box has no wallet the rewards could be listed for
    def _note_idle_rewards(self, box: JalStakingBox, reward) -> bool:
        wallet = self.wallet_of_box(box)
        if wallet is None or wallet.account_type() != PredefinedAccountType.Wallet or not wallet.address():
            return False
        if self._idle_rewards is not None:
            self._idle_rewards.setdefault(wallet.id(), {})[box.id()] = reward
        return True

    # Stake accounts a box holds: usually its own address only, but the user may put several stakes of one wallet into one
    # box. These are known from the staking state of the wallet, and taken only if they add up to what the box holds.
    # Returns an empty list when the box holds something else than its own stake and they don't.
    def _stakes_in_box(self, box: JalStakingBox, asset: JalAsset, timestamp: int) -> list:
        wallet = self.wallet_of_box(box)
        try:
            state = json.loads(wallet.get_data(AccountData.StakeAccounts) or '{}') if wallet is not None else {}
            precision = box.account().precision()      # the ledger rounded every stake to it
            stakes = {x: round(Decimal(amount), precision) for x, amount in state.items()}
        except (json.JSONDecodeError, DecimalException, TypeError, AttributeError):
            stakes = {}
        held = box.account().get_asset_amount(timestamp, asset.id())
        if stakes.get(box.address(), held) == held:
            return [box.address()]
        others = {x.address() for x in JalStakingBox.all_boxes() if x.id() != box.id() and x.chain() == box.chain()}
        stakes = {x: amount for x, amount in stakes.items() if x not in others}
        return list(stakes) if sum(stakes.values()) == held else []

    # Sum of several stake accounts, read in one request
    def _stakes_balance(self, box: JalStakingBox, stakes: list, asset: JalAsset, key: str):
        if not stakes:
            logging.warning(self.tr("On-chain balance not read - the known stakes don't add up to the balance of ") + box.name())
            return None
        answer = self._post(f"{_SOL_RPC_URL}?api-key={key}",
                            {"jsonrpc": "2.0", "id": 1, "method": "getMultipleAccounts",
                             "params": [stakes, {"encoding": "base64"}]})
        try:
            accounts = [x for x in answer['result']['value'] if x is not None]     # an emptied stake account is closed
            if len(answer['result']['value']) != len(stakes) or any(x['owner'] != _SOL_STAKE_PROGRAM for x in accounts):
                raise ValueError
            return asset.id(), self._stake_without_idle_rewards(box, asset, accounts)
        except (DecimalException, ValueError, KeyError, TypeError, IndexError):
            logging.warning(self.tr("Unreadable balance of the stake accounts of ") + box.name())
            return None

    # A box whose address is a plain one holding tokens, as the vault of jup.ag limit orders is. Such an address needn't
    # exist as an account itself, so the box holds what its token accounts of that mint do.
    def _tokens_of(self, address: str, mint: str, asset: JalAsset, key: str):
        answer = self._post(f"{_SOL_RPC_URL}?api-key={key}",
                            {"jsonrpc": "2.0", "id": 1, "method": "getTokenAccountsByOwner",
                             "params": [address, {"mint": mint}, {"encoding": "jsonParsed"}]})
        try:
            return asset.id(), sum((Decimal(x['account']['data']['parsed']['info']['tokenAmount']['uiAmountString'])
                                    for x in answer['result']['value']), Decimal('0'))
        except (DecimalException, KeyError, TypeError):
            logging.warning(self.tr("Unreadable token balance of ") + address)
            return None

    # Jupiter DAO staking: the JUP in the escrow's token account, partial unstakes not yet withdrawn included. The
    # escrow must belong to the wallet the box was filled from.
    def _jupiter_escrow_balance(self, box: JalStakingBox, account: dict, asset: JalAsset, key: str):
        wallet = self.wallet_of_box(box)
        try:
            data = base64.b64decode(account['data'][0])
            owner = Base58Encoder.Encode(data[jupiter.ESCROW_OWNER])
            tokens = Base58Encoder.Encode(data[jupiter.ESCROW_TOKENS])
        except (KeyError, IndexError, TypeError, ValueError):
            logging.warning(self.tr("Unreadable Jupiter staking escrow ") + box.address())
            return None
        if wallet is None or owner != wallet.address():
            logging.warning(self.tr("On-chain balance not read - the escrow is not the wallet's own: ") + box.name())
            return None
        answer = self._post(f"{_SOL_RPC_URL}?api-key={key}",
                            {"jsonrpc": "2.0", "id": 1, "method": "getTokenAccountBalance", "params": [tokens]})
        try:
            return asset.id(), Decimal(answer['result']['value']['uiAmountString'])
        except (DecimalException, KeyError, TypeError):
            logging.warning(self.tr("Unreadable balance of Jupiter staking escrow ") + box.address())
            return None

    # Rewards lying idle in the wallet's stake accounts, as box_balance() has just found them: no request of its own.
    # If any of the boxes wasn't read, the previous figure stands.
    def _jito_rewards(self, timestamp: int, source: str, address: str, accounts: dict) -> int:
        account = accounts[AssetLocation.SOL_BLOCKCHAIN]
        if self._idle_rewards is None or account.account_type() != PredefinedAccountType.Wallet:
            return 0
        rewards = self._idle_rewards.get(account.id(), {}).values()
        if None in rewards:
            return 0
        owed = defaultdict(Decimal)
        for asset_id, amount in rewards:
            owed[asset_id] += amount
        reported = {x for x, amount in owed.items() if amount > Decimal('0')}
        for asset_id in reported:
            self._receivables.store(timestamp, account.id(), asset_id, source, owed[asset_id])
        self._forget_unreported(timestamp, account, source, reported)
        return len(reported)

    # ------------------------------------------------------------------------------------------------------------------
    # JUPITER. Active Staking Rewards are allocated per quarter and wait in a distributor until a claim stakes them
    # into the escrow, which the fetcher books as a StakingReward; what is read here is the part not yet claimed.
    def _jupiter_rewards(self, timestamp: int, source: str, address: str, accounts: dict) -> int:
        account = accounts[AssetLocation.SOL_BLOCKCHAIN]
        if account.account_type() != PredefinedAccountType.Wallet:    # a box stands at the escrow
            return 0
        owed = defaultdict(Decimal)
        try:
            for campaign in self._jupiter_open_campaigns(timestamp):
                stats = self._get(f"{jupiter.REWARDS_API}/{campaign}/stats/{account.address()}", {})
                owed[stats['assetId']] += Decimal(str(stats['unclaimedAmount']))
        except (DecimalException, KeyError, TypeError, ValueError, AttributeError):   # never "nothing is owed"
            logging.warning(self.tr("Could not read the claimable rewards of ") + account.name())
            return 0
        reported = set()
        for mint, amount in owed.items():
            if not amount:
                continue
            symbol = JalSymbol.find_by_identifier(AssetLocation.address_id_of(AssetLocation.SOL_BLOCKCHAIN), mint)
            if not symbol.id():
                logging.warning(self.tr("Claimable rewards not read - unknown token ") + f"{mint}: {account.name()}")
                continue
            self._receivables.store(timestamp, account.id(), symbol.asset().id(), source, amount)
            reported.add(symbol.asset().id())
        self._forget_unreported(timestamp, account, source, reported)
        return len(reported)

    # Slugs of the ASR campaigns whose claim window is open at the given moment
    def _jupiter_open_campaigns(self, timestamp: int) -> list:
        moment = datetime.fromtimestamp(timestamp, tz=timezone.utc)
        slugs = []
        for campaign in self._get(jupiter.REWARDS_API, {})['campaigns']:
            if not campaign['slug'].startswith(jupiter.ASR_PREFIX) or not campaign.get('claimStartsAt'):
                continue
            starts, ends = (datetime.fromisoformat(campaign[x].replace('Z', '+00:00'))
                            for x in ('claimStartsAt', 'claimEndsAt'))
            if starts <= moment < ends:
                slugs.append(campaign['slug'])
        return slugs
