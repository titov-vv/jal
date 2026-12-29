import base64
import json
import logging

from jal.constants import AssetLocation
from jal.db.staking import JalStakingBox
from jal.net.chain_fetchers.near import NearFetcher, POOL_SUFFIXES, RPC_URL
from jal.net.chain_readers.reader import ChainReader


# ----------------------------------------------------------------------------------------------------------------------
class NearReader(ChainReader):
    box_location = AssetLocation.NEAR_BLOCKCHAIN

    # NEAR native staking: the pool's 'get_account' view for the wallet the box was filled from. Staked and unstaked
    # (waiting to be withdrawn) are both still the wallet's coins inside the pool, so the position is their sum.
    def box_balance(self, box: JalStakingBox, timestamp: int):
        pool = box.address()
        wallet = self.wallet_of_box(box)
        if not pool.endswith(POOL_SUFFIXES) or wallet is None:
            logging.warning(self.tr("On-chain balance not read - the box is not one wallet's stake in a pool: ")
                            + box.name())
            return None
        asset = self._sole_asset_of(box, timestamp)
        if asset is None:
            return None
        args = base64.b64encode(json.dumps({"account_id": wallet.address()}).encode()).decode()
        answer = self._post(RPC_URL, {"jsonrpc": "2.0", "id": "jal", "method": "query",
                                      "params": {"request_type": "call_function", "finality": "final",
                                                 "account_id": pool, "method_name": "get_account",
                                                 "args_base64": args}})
        try:
            view = json.loads(bytes(answer['result']['result']).decode())
            yocto = int(view['staked_balance']) + int(view['unstaked_balance'])
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError, ValueError, KeyError):
            logging.warning(self.tr("Unreadable staking balance in pool ") + pool)
            return None
        return asset.id(), NearFetcher._near(yocto)
