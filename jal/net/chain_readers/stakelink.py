import logging
from decimal import DecimalException

from jal.constants import AssetLocation
from jal.db.staking import JalStakingBox
from jal.db.token_blacklist import normalize_address
from jal.net import stakelink
from jal.net.chain_readers.evm import EvmReader


# ----------------------------------------------------------------------------------------------------------------------
class StakelinkReader(EvmReader):
    box_contracts = {AssetLocation.ETH_BLOCKCHAIN: (stakelink.PRIORITY_POOL,)}

    # stake.link's LINK PriorityPool - the first staking container whose size cannot be read from the chain alone.
    #
    # Everything about the protocol itself is in jal/net/stakelink.py; what is here is the part that belongs to JAL:
    # which box may be measured, against which asset, and how the answer is turned into a quantity. In short, the
    # position is the LINK still waiting in the pool's queue plus the unclaimed stLINK the pool holds for the
    # account, the second half carrying all of the yield because stLINK rebases. Both halves need the account's entry
    # in a merkle distribution the pool publishes to IPFS and keeps only the root of on-chain, so the payload is
    # verified against that root before a single figure from it is used.
    #
    # Like Hyperliquid and unlike Solana, the figure is per ACCOUNT: the address a box carries is the pool contract,
    # which every one of its users shares, so what identifies the position is the wallet. Hence the same guard.
    def box_balance(self, box: JalStakingBox, timestamp: int):
        position = self._account_position(box, timestamp)
        if position is None:
            return None
        wallet, asset = position
        access = self._token_access(asset, box.chain())
        if access is None:
            return None
        chain, contract, api_key = access
        pool = box.address()
        # The pool says which token it takes, and it must be the one the box is recorded as holding. This is the
        # check that makes reading a bare address safe, the same way the stake program is for Solana: were the box
        # ever pointed at another pool, its whole LINK-shaped answer would be booked as this position's quantity.
        staked_token = self._eth_call(chain, pool, stakelink.SELECTOR_TOKEN, api_key)
        if not staked_token or staked_token[-40:].lower() != normalize_address(box.chain(), contract)[-40:]:
            logging.warning(self.tr("On-chain balance not read - the pool does not stake this asset: ")
                            + f"{asset.symbol()} @ {box.name()}")
            return None
        decimals = self._token_decimals(asset, chain, contract, api_key)
        if decimals is None:
            return None
        distribution = self._distribution(chain, pool, wallet.address(), api_key)
        if distribution is None:
            return None
        amount, shares = distribution
        # Two calls and neither may be dropped: the first is what has NOT been distributed yet (everything deposited
        # since the last update of the tree is in it), the second is what has, with its accrued yield. Both take the
        # account's entry as their argument and subtract it from what the pool recorded, so a stale or wrong entry
        # makes them revert rather than answer - which is why an empty answer is refused instead of read as zero.
        queued = self._eth_call(chain, pool, stakelink.call_data(stakelink.SELECTOR_QUEUED_TOKENS,
                                                                 wallet.address(), amount), api_key)
        unclaimed = self._eth_call(chain, pool, stakelink.call_data(stakelink.SELECTOR_LSD_TOKENS,
                                                                    wallet.address(), shares), api_key)
        if not queued or not unclaimed:
            logging.warning(self.tr("Could not read the stake.link position of ") + wallet.name())
            return None
        try:
            return asset.id(), stakelink.position(int(queued, 16), int(unclaimed, 16), decimals)
        except (DecimalException, ValueError, TypeError):
            logging.warning(self.tr("Unreadable stake.link position of ") + wallet.name())
            return None

    # The wallet's entry in the distribution the pool has published, as (amount, sharesAmount) in wei.
    #
    # The pool publishes the tree to IPFS and keeps only its root and the content hash on-chain, so this is the one
    # reading that leaves the chain - and the one place where trusting the answer would be a mistake.
    # It isn't trusted: the tree is rebuilt from whatever a gateway serves and its root compared with the on-chain
    # one, so an altered entry anywhere in the file is thrown away with the rest of it. What survives is a pair the
    # contract itself would honour.
    def _distribution(self, chain, pool: str, address: str, api_key: str):
        digest = self._eth_call(chain, pool, stakelink.SELECTOR_IPFS_HASH, api_key)
        root = self._eth_call(chain, pool, stakelink.SELECTOR_MERKLE_ROOT, api_key)
        if not digest or not root:
            logging.warning(self.tr("Could not read the stake.link distribution of ") + pool)
            return None
        try:
            digest, root = bytes.fromhex(digest[2:]), bytes.fromhex(root[2:])
        except ValueError:
            logging.warning(self.tr("Unreadable stake.link distribution of ") + pool)
            return None
        if not any(root):
            # Nothing has been distributed yet, which is the ordinary state of a pool whose queue has never been
            # drained. A zero entry is the honest answer: the account's whole position is still in the queue.
            return 0, 0
        cid = stakelink.ipfs_cid(digest)
        if not cid:
            logging.warning(self.tr("Unreadable stake.link distribution of ") + pool)
            return None
        # The whole tree is fetched to read one line of it - there is no per-account endpoint, and the root can only
        # be checked against the whole file anyway. It is a few hundred KB and is asked for once per update.
        for gateway in stakelink.IPFS_GATEWAYS:
            entry = stakelink.distribution_entry(self._get(gateway + cid, {}), root, address)
            if entry is not None:
                return entry
        logging.warning(self.tr("stake.link distribution didn't match the published root, or couldn't be read: ")
                        + cid)
        return None
