import logging
from decimal import Decimal

from jal.constants import AssetLocation
from jal.db.account import JalAccount
from jal.db.settings import JalSettings
from jal.db.staking import JalStakingBox
from jal.db.token_blacklist import normalize_address
from jal.net import aave
from jal.net.chain_readers.evm import EvmReader


# ----------------------------------------------------------------------------------------------------------------------
# Aave v4 deposits and the rewards of Aave's Safety module. An aToken of Aave v3 is a plain token that grows: it is read
# by EvmReader.token_balance().
class AaveReader(EvmReader):
    box_contracts = {AssetLocation.ETH_BLOCKCHAIN: tuple(aave.V4_SPOKES)}

    def reward_sources(self) -> dict:
        return {AssetLocation.ETH_BLOCKCHAIN: {module: self._safety_module_claims for module in aave.SAFETY_MODULES}}

    # AAVE V4. The box sits at the Hub (where the asset moved to), the position is kept by the Spokes: what the wallet
    # supplied of the box's asset is summed over the Hub's known Spokes (aave.V4_SPOKES).
    # The figure is per wallet, like stake.link's, hence the same guard. A box holding several assets is not read
    # (_sole_asset_of) - one asset per Hub box for now.
    def box_balance(self, box: JalStakingBox, timestamp: int):
        position = self._account_position(box, timestamp)
        if position is None:
            return None
        wallet, asset = position
        access = self._token_access(asset, box.chain())
        if access is None:
            return None
        chain, contract, api_key = access
        decimals = self._token_decimals(asset, chain, contract, api_key)
        if decimals is None:
            return None
        hub = normalize_address(box.chain(), box.address())
        supplied = self._v4_position(chain, hub, contract, wallet.address(), api_key)
        if supplied is None:
            logging.warning(self.tr("Could not read the Aave v4 position of ") + f"{asset.symbol()} @ {box.name()}")
            return None
        return asset.id(), Decimal(supplied) / (Decimal('10') ** decimals)

    # What one wallet supplied of one token through the known Spokes of a Hub, in the token's smallest unit.
    # None when any view didn't answer: a revert is never read as zero.
    def _v4_position(self, chain, hub: str, token: str, address: str, api_key: str):
        asset_id = aave.amount_answer(
            self._eth_call(chain, hub, aave.call_data(aave.SELECTOR_HUB_ASSET_ID, token), api_key))
        if asset_id is None:
            return None
        supplied = 0
        for spoke in aave.V4_SPOKES[hub]:
            reserve_id = aave.amount_answer(
                self._eth_call(chain, spoke, aave.call_data(aave.SELECTOR_SPOKE_RESERVE_ID, hub, asset_id), api_key))
            if reserve_id is None:
                return None
            amount = aave.amount_answer(self._eth_call(
                chain, spoke, aave.call_data(aave.SELECTOR_SPOKE_SUPPLIED, reserve_id, address), api_key))
            if amount is None:
                return None
            supplied += amount
        return supplied

    # AAVE'S SAFETY MODULE. Everything about the protocol is in jal/net/aave.py; what is here is the part that belongs
    # to JAL, which asset the answer is about and how a bare integer becomes a quantity.
    # What one Safety module owes one wallet. Returns how many claims were recorded.
    def _safety_module_claims(self, timestamp: int, source: str, address: str, accounts: dict) -> int:
        chains = self.evm_chains()
        count = 0
        for location, account in accounts.items():
            recorded = self._store_rewards(timestamp, chains[location], account, source, address)
            if recorded is None:
                continue
            count += recorded
        return count

    # One module's reward, stored. None when it could not be read at all, which is what stops a failed reading from
    # being mistaken for "nothing is owed" and zeroing what was recorded before.
    def _store_rewards(self, timestamp: int, chain, account: JalAccount, source: str, address: str):
        api_key = JalSettings().getStr(chain.api_key_setting).strip()
        if not api_key:
            logging.warning(self.tr("Claimable rewards not read - the API key isn't set: ") + chain.api_name)
            return None
        # Which token the module pays is asked of the module rather than assumed: both of them pay AAVE today, and a
        # reward booked against the wrong asset would be wrong in the one way nobody would ever notice.
        token = aave.address_answer(self._eth_call(chain, source, aave.SELECTOR_REWARD_TOKEN, api_key))
        if not token:
            logging.warning(self.tr("Could not read the reward token of ") + source)
            return None
        # The view and not the stored mapping - see the header of jal/net/aave.py. Reading 'stakerRewardsToClaim'
        # instead would have reported 0.003% of the truth on the position this was measured against.
        owed = aave.amount_answer(self._eth_call(chain, source, aave.rewards_call(address), api_key))
        if owed is None:
            logging.warning(self.tr("Could not read the claimable rewards of ") + f"{source} @ {account.name()}")
            return None
        if owed == 0:
            # Nothing is owed, and nothing is invented to say so: an asset is created only for a reward that exists,
            # and a wallet holding none of the staked token would otherwise be given one it will never hold. What
            # this module paid before still gets its zero, which is what keeps a figure that was paid off screen.
            self._forget_unreported(timestamp, account, source, set())
            return 0
        resolved = self._reward_asset(chain, account, token, api_key)
        if resolved is None:
            return None       # the token couldn't be read, which is not the same thing as nothing being owed
        asset, decimals = resolved
        # 'pending' stays at zero: a Safety module has no epoch and no unproven bucket - what it reports is
        # claimable this second.
        self._receivables.store(timestamp, account.id(), asset.id(), source,
                                Decimal(owed) / (Decimal('10') ** decimals))
        self._forget_unreported(timestamp, account, source, {asset.id()})
        return 1
