import logging
from decimal import Decimal

from jal.constants import AssetLocation
from jal.net.chain_fetchers.cardano_keys import stake_address
from jal.net.chain_readers.reader import ChainReader

# Koios, keyless, the API CardanoFetcher reads the history from; 'account_info' reports the reward account
_KOIOS_ACCOUNT_INFO = "https://api.koios.rest/api/v1/account_info"
_LOVELACE = Decimal('10') ** 6
# The source of a Cardano reward: the wallet's own reward account, the same for every wallet; shown as is
_ADA_REWARD_SOURCE = "Cardano reward account"


# ----------------------------------------------------------------------------------------------------------------------
class CardanoReader(ChainReader):
    def reward_sources(self) -> dict:
        return {AssetLocation.ADA_BLOCKCHAIN: {_ADA_REWARD_SOURCE: self._account_rewards}}

    # Staking rewards accrue in the wallet's reward account and reach the wallet only by a withdrawal, which
    # the fetcher books as a StakingReward; what is read here is the part not yet withdrawn.
    def _account_rewards(self, timestamp: int, source: str, address: str, accounts: dict) -> int:
        account = accounts[AssetLocation.ADA_BLOCKCHAIN]
        try:
            stake = stake_address(account.address())
        except ValueError as error:
            logging.warning(self.tr("Claimable rewards not read: ") + f"{account.name()}: {error}")
            return 0
        answer = self._post(_KOIOS_ACCOUNT_INFO, {"_stake_addresses": [stake]})
        try:    # no record of the address is a failed reading too, never "nothing is owed"
            [info] = [x for x in answer if x.get('stake_address') == stake]
            owed = Decimal(int(info['rewards_available'])) / _LOVELACE
        except (TypeError, ValueError, AttributeError, KeyError):
            logging.warning(self.tr("Could not read the claimable rewards of ") + account.name())
            return 0
        asset = self._native_coin(account, timestamp, AssetLocation.ADA_BLOCKCHAIN, source)
        if owed == 0 or asset is None:
            if owed:
                logging.warning(self.tr("Claimable rewards not read - the wallet holds no ADA: ") + account.name())
            self._forget_unreported(timestamp, account, source, set())
            return 0
        self._receivables.store(timestamp, account.id(), asset.id(), source, owed)
        self._forget_unreported(timestamp, account, source, {asset.id()})
        return 1
