import logging

from bip_utils import SS58Decoder

from jal.constants import AssetLocation, PredefinedAccountType
from jal.db.account import JalAccount
from jal.db.staking import JalStakingBox
from jal.db.token_blacklist import is_polkadot_address
from jal.net.chain_fetchers.polkadot import PolkadotFetcher, RPC_URL
from jal.net.chain_readers.reader import ChainReader

_DOT_REWARD_SOURCE = "Polkadot nomination pool"


# ----------------------------------------------------------------------------------------------------------------------
class PolkadotReader(ChainReader):
    box_location = AssetLocation.DOT_BLOCKCHAIN

    def reward_sources(self) -> dict:
        return {AssetLocation.DOT_BLOCKCHAIN: {_DOT_REWARD_SOURCE: self._pool_rewards}}

    # Polkadot nomination pool: the wallet's bond in the pool whose bonded account the box stands at, unbonding
    # included. The bond is held in the wallet's own account (delegated staking), so it is asked about the wallet.
    def box_balance(self, box: JalStakingBox, timestamp: int):
        pool_id = PolkadotFetcher.bonded_pool_id(box.address())
        wallet = self.wallet_of_box(box)
        if pool_id is None or wallet is None or not is_polkadot_address(wallet.address()):
            logging.warning(self.tr("On-chain balance not read - the box is not one wallet's stake in a pool: ")
                            + box.name())
            return None
        asset = self._sole_asset_of(box, timestamp)
        if asset is None:
            return None
        key = PolkadotFetcher.pool_member_key(SS58Decoder.Decode(wallet.address())[1])
        value = self._rpc("state_getStorage", ["0x" + key])
        if value is not None:
            try:
                member = PolkadotFetcher.decode_pool_member(bytes.fromhex(value[2:]))
            except (TypeError, ValueError):
                member = None
            if member is None or member[0] != pool_id:
                logging.warning(self.tr("On-chain balance not read - the wallet is not a member of the pool: ")
                                + box.name())
                return None
        planck = self._u128("NominationPoolsApi_member_total_balance", wallet)
        if planck is None:
            logging.warning(self.tr("Unreadable staking balance in pool ") + box.address())
            return None
        return asset.id(), PolkadotFetcher._dot(planck)

    # A nomination pool's reward waits in the pool's reward account until a claim pays it into the wallet,
    # which the fetcher books as a StakingReward; what is read here is the part not yet claimed.
    def _pool_rewards(self, timestamp: int, source: str, address: str, accounts: dict) -> int:
        account = accounts[AssetLocation.DOT_BLOCKCHAIN]
        if account.account_type() != PredefinedAccountType.Wallet:    # a box stands at the pool's own account
            return 0
        planck = self._u128("NominationPoolsApi_pending_rewards", account)
        if planck is None:    # a failed reading, never "nothing is owed"
            logging.warning(self.tr("Could not read the claimable rewards of ") + account.name())
            return 0
        owed = PolkadotFetcher._dot(planck)
        asset = self._native_coin(account, timestamp, AssetLocation.DOT_BLOCKCHAIN, source)
        if owed == 0 or asset is None:
            if owed:
                logging.warning(self.tr("Claimable rewards not read - the wallet holds no DOT: ") + account.name())
            self._forget_unreported(timestamp, account, source, set())
            return 0
        self._receivables.store(timestamp, account.id(), asset.id(), source, owed)
        self._forget_unreported(timestamp, account, source, {asset.id()})
        return 1

    # A Polkadot RPC result, None on any failure
    def _rpc(self, method: str, params: list):
        answer = self._post(RPC_URL, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        return answer.get('result') if isinstance(answer, dict) else None

    # A wallet-keyed runtime API call answering a u128 (Balance), at the latest block; None if it can't be read
    def _u128(self, call: str, wallet: JalAccount):
        if not is_polkadot_address(wallet.address()):
            return None
        account_id = SS58Decoder.Decode(wallet.address())[1]
        value = self._rpc("state_call", [call, "0x" + account_id.hex()])
        try:
            data = bytes.fromhex(value[2:])
        except (TypeError, ValueError):
            return None
        return int.from_bytes(data, 'little') if len(data) == 16 else None
