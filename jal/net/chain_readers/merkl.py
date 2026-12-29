import logging
from decimal import Decimal

from jal.constants import AssetLocation
from jal.db.account import JalAccount
from jal.db.settings import JalSettings
from jal.db.symbol import JalSymbol
from jal.db.token_blacklist import normalize_address
from jal.net import aave, merkl
from jal.net.chain_readers.evm import EvmReader


# ----------------------------------------------------------------------------------------------------------------------
# Rewards of Merkl campaigns, the only source with a merkle distribution behind it
class MerklReader(EvmReader):
    # Merkl is asked about every EVM chain JAL reads rather than about a list of its own: its Distributor is deployed
    # at one address everywhere it serves, and a list here would quietly stop asking on a chain added later.
    def reward_sources(self) -> dict:
        return {location: {merkl.DISTRIBUTOR: self._claims} for location in self.evm_chains()}

    # What Merkl owes one wallet, across every chain that wallet is held on. Returns how many claims were recorded.
    def _claims(self, timestamp: int, source: str, address: str, accounts: dict) -> int:
        chains = self.evm_chains()
        answer = self._get(merkl.API_URL.format(address=address),
                           {"chainId": ",".join(str(chains[x].chain_id) for x in accounts)})
        if answer is None:
            logging.warning(self.tr("Could not read the claimable rewards of ")
                            + f"{list(accounts.values())[0].name()}")
            return 0
        count = 0
        for location, account in accounts.items():
            chain = chains[location]
            rewards = merkl.chain_rewards(answer, chain.chain_id)
            if rewards is None:
                logging.warning(self.tr("Unexpected answer from Merkl for account ") + account.name())
                continue
            recorded = self._store_chain(timestamp, chain, account, source, rewards)
            if recorded is None:
                continue
            count += recorded
        return count

    # One chain's worth of claims, stored. None when the chain could not be read at all, which is what stops a
    # failed reading from being mistaken for "nothing is owed" and zeroing what was recorded before.
    def _store_chain(self, timestamp: int, chain, account: JalAccount, source: str, rewards: list):
        api_key = JalSettings().getStr(chain.api_key_setting).strip()
        if not api_key:
            logging.warning(self.tr("Claimable rewards not read - the API key isn't set: ") + chain.api_name)
            return None
        # The root the CONTRACT published, never the one the API reports beside the proof: while a dispute period is
        # open the two disagree, and the contract's is the one a claim would be verified against.
        root = self._eth_call(chain, source, merkl.SELECTOR_MERKLE_ROOT, api_key)
        try:
            root = bytes.fromhex(root[2:]) if root else b''
        except ValueError:
            root = b''
        if len(root) != 32:
            logging.warning(self.tr("Could not read the Merkl distribution root on ") + chain.api_name)
            return None
        entries, complete = [], True
        for reward in rewards:
            entry = merkl.reward_entry(reward)
            if entry is None:
                logging.warning(self.tr("Unreadable claimable reward for account ") + account.name())
                continue
            entry['payout'] = self._payout(chain, entry, api_key)
            if not entry['payout']:
                complete = False      # its asset is unknown, so nothing may be written down as no longer reported
                continue
            entries.append(entry)
        # Lines paying out one asset (a wrapper and the plain token, or two wrappers of it) are one claim: store()
        # keeps a single row per second, so storing them one by one would keep only the last.
        claims = {}
        for entry in entries:
            claim = self._claim(chain, account, source, entry, root, api_key)
            if claim is None:
                continue
            asset_id, amount, pending = claim
            owed, accruing = claims.get(asset_id, (Decimal('0'), Decimal('0')))
            claims[asset_id] = (owed + amount, accruing + pending)
        for asset_id, (amount, pending) in claims.items():
            self._receivables.store(timestamp, account.id(), asset_id, source, amount, pending)
        # Everything Merkl has stopped reporting is written down as zero - see _forget_unreported(). What decides it
        # is what the ANSWER still mentions, not what was successfully stored above.
        if complete:
            self._forget_unreported(timestamp, account, source, self._reported_assets(account, entries))
        return len(claims)

    # The assets the source named in this answer, whether or not each of them could be read. Only assets JAL already
    # knows are looked up: a token it has never seen cannot be one of the claims it recorded before.
    def _reported_assets(self, account: JalAccount, entries: list) -> set:
        id_type = AssetLocation.address_id_of(account.chain())
        if id_type is None:
            return set()
        reported = set()
        for entry in entries:
            symbol = JalSymbol.find_by_identifier(id_type, normalize_address(account.chain(), entry['payout']))
            if symbol.id():
                reported.add(symbol.asset().id())
        return reported

    # The token a claim of this line delivers, or '' when a wrapper won't say: a wrapper pays out its token() 1:1,
    # which may itself be a receipt token (aEthUSDG) and is never unwrapped further.
    def _payout(self, chain, entry: dict, api_key: str) -> str:
        if not entry['wrapped']:
            return entry['address']
        token = aave.address_answer(self._eth_call(chain, entry['address'], merkl.SELECTOR_TOKEN, api_key))
        if not token or not int(token, 16):
            logging.warning(self.tr("Could not read the token a claimable reward pays out: ")
                            + f"{entry['symbol']} ({entry['address']})")
            return ''
        return token

    # One reward line as (asset_id, claimable, pending), or None when it can't be read or can't be trusted.
    def _claim(self, chain, account: JalAccount, source: str, entry: dict, root: bytes, api_key: str):
        # The proof is walked before anything else is done with the line. An amount that doesn't reach the published
        # root is not a small discrepancy to log and carry on with - it is a number the distributor would not honour.
        if merkl.verified_amount(account.address(), entry['address'], entry['amount'], entry['proofs'], root) is None:
            logging.warning(self.tr("Claimable reward didn't match the published root: ")
                            + f"{entry['symbol']} @ {account.name()}")
            return None
        claimed = merkl.claimed_amount(
            self._eth_call(chain, source, merkl.claimed_call(account.address(), entry['address']), api_key))
        if claimed is None:
            logging.warning(self.tr("Could not read what has already been claimed of ")
                            + f"{entry['symbol']} @ {account.name()}")
            return None
        # What the tree awards MINUS what the contract has already paid. The floor matters: a claim that lands
        # between the API's snapshot and this call leaves 'claimed' ahead of 'amount', and a negative receivable
        # would be displayed as a debt the account owes.
        unclaimed = max(entry['amount'] - claimed, 0)
        # The subtraction comes BEFORE the asset is resolved so that nothing is invented to record a nothing. A
        # campaign that has been claimed to zero is the ordinary state of most streams - Merkl reports them for as
        # long as they existed - and creating a quote-less asset for each of them would fill the asset list with
        # tokens the account has never held and never will. A stream JAL already knows still gets its zero written,
        # because that zero is what stops a stale figure from lingering on screen.
        if entry['wrapped']:      # a wrapper's ticker and scale are its own, so the paid-out token is asked for both
            resolved = self._reward_asset(chain, account, entry['payout'], api_key, create=unclaimed > 0)
        else:
            resolved = self._reward_asset(chain, account, entry['address'], api_key, symbol=entry['symbol'],
                                         decimals=entry['decimals'], create=unclaimed > 0)
        if resolved is None:
            return None
        asset, decimals = resolved
        if decimals != entry['decimals']:      # a 1:1 payout at another scale is not 1:1
            logging.warning(self.tr("A claimable reward pays out a token of other decimals: ")
                            + f"{entry['symbol']} ({entry['address']})")
            return None
        return asset.id(), merkl.quantity(unclaimed, decimals), merkl.quantity(entry['pending'], decimals)
