from jal.db.account import JalAccount
from jal.db.chain_balance import JalChainBalance
from jal.db.staking import JalStakingBox
from jal.db.token_blacklist import normalize_address
from jal.net.chain_readers.aave import AaveReader
from jal.net.chain_readers.cardano import CardanoReader
from jal.net.chain_readers.evm import EvmReader
from jal.net.chain_readers.hyperliquid import HyperliquidReader
from jal.net.chain_readers.merkl import MerklReader
from jal.net.chain_readers.near import NearReader
from jal.net.chain_readers.polkadot import PolkadotReader
from jal.net.chain_readers.solana import SolanaReader
from jal.net.chain_readers.stakelink import StakelinkReader

# Which venues accrue silently, and who reads each of them. The storage knows nothing about venues: 'chain_balances' is
# keyed by (account, asset).
# A venue whose yield is a claim and doesn't grow the staked quantity is absent on purpose (Tron's frozen TRX,
# stake.link's SDL locking that pays in other assets): such yield belongs in 'receivables' (see
# ChainReader.reward_sources()). A CEX staking box has no API to ask. A box of an unlisted venue never gets a row.
_READERS = (HyperliquidReader, SolanaReader, NearReader, PolkadotReader, CardanoReader, StakelinkReader, MerklReader,
            AaveReader)


# ----------------------------------------------------------------------------------------------------------------------
# Reads what a chain really holds and records it in 'chain_balances'.
# Some balances grow with no transaction a fetcher could book: a Solana stake account is credited its epoch rewards, a
# Hyperliquid delegation compounds, a stake.link position and an Aave aToken rebase. The ledger is short of the real
# quantity there, and only the chain can say by how much.
# What is read is stored and displayed but never turned into an operation: it is an unrealized gain, and income is
# recognized at withdrawal.
# Only positions that CAN grow silently are read: the boxes of venues known to accrue and the assets marked as rebasing
# (AssetData.Rebasing). What is claimable but not paid yet is stored apart from the balances.
class ChainBalanceReader:
    # 'cancelled' is the caller's Stop flag, checked while a request is waited for
    def __init__(self, cancelled=None):
        self._storage = JalChainBalance()
        self._tokens = EvmReader(cancelled)
        self._readers = [reader(cancelled) for reader in _READERS]

    # ------------------------------------------------------------------------------------------------------------------
    # REBASING ASSETS. The balance of an Aave aToken is a scaled number times the reserve's liquidity index, which rises
    # EVERY BLOCK with no event behind it.
    # Unlike a staking box, the trigger is the ASSET and not the account: it is read if it is flagged as
    # AssetData.Rebasing (see there which tokens must not be).

    # Reads and records what every wallet really holds of every FLAGGED asset. For any other token the chain and the
    # books agree, so asking would only cost requests.
    # A balance is available for NOW only: the free proxy isn't archive-backed and silently returns the latest value for
    # a past block. So interest accrued before the first reading can't be restored.
    def read_rebasing_assets(self, timestamp: int, locations: list = None) -> int:
        chains = self._tokens.evm_chains()
        count = 0
        for account in JalAccount.get_all_accounts(investing_only=True, include_hidden=True):
            if account.chain() not in chains or not account.address():
                continue
            if locations is not None and account.chain() not in locations:
                continue
            for holding in account.assets_list(timestamp):
                if not holding['asset'].rebasing():
                    continue
                measurement = self._tokens.token_balance(account, holding['asset'])
                if measurement is None:
                    continue
                asset_id, amount = measurement
                self._storage.store(timestamp, account.id(), asset_id, amount)
                count += 1
        return count

    # What a staking box really holds, as (asset id, amount), or None if nobody reads it or it could not be read
    def box_balance(self, box: JalStakingBox, timestamp: int):
        for reader in self._readers:
            if reader.reads(box):
                return reader.box_balance(box, timestamp)
        return None

    # Reads and records the real balance of every staking box whose venue is known to accrue silently.
    #
    # 'locations' filters by chain, so the checkboxes of the quote-update dialog decide which venues are asked - they
    # already list every blockchain, and no new UI is needed for this.
    #
    # A box that is empty in the books is skipped: there is nothing for a measurement to be compared against, and a
    # container that was emptied has no accrual left to show. A box the reader can't resolve is skipped too, and said
    # so in the log - never guessed at.
    def read_staking_boxes(self, timestamp: int, locations: list = None) -> int:
        for reader in self._readers:
            reader.start_boxes()
        count = 0
        for box in JalStakingBox.get_boxes(timestamp):
            if locations is not None and box.chain() not in locations:
                continue
            measurement = self.box_balance(box, timestamp)
            if measurement is None:
                continue
            asset_id, amount = measurement
            self._storage.store(timestamp, box.id(), asset_id, amount)
            count += 1
        return count

    # ------------------------------------------------------------------------------------------------------------------
    # CLAIMABLE REWARDS. The other kind of unrealized value a chain holds, and the one the balances deliberately
    # refuse: not a position that grew, but a distributor that OWES the wallet something it has not paid yet.
    #
    # The trigger is the WALLET, like the rebasing-asset reader and unlike a box - a Merkl campaign has no container
    # behind it and Aave's Safety module is a token the wallet itself holds, so in both cases the reward is simply
    # owed to an address. What is read goes into 'receivables', which is keyed by the SOURCE as well as the asset,
    # because several distributors pay the same token to the same wallet.

    # Who may owe a wallet something on each chain, as {location: {source: reader}}
    def _reward_sources(self) -> dict:
        sources = {}
        for reader in self._readers:
            for location, readers in reader.reward_sources().items():
                sources.setdefault(location, {}).update(readers)
        return sources

    # Which sources may owe one wallet something, as {contract: (reader, {location: account})}.
    #
    # A source is asked ONCE about every chain the wallet is held on rather than once per chain, because that is
    # what Merkl's single request needs; a source deployed on one chain only gets a group of one and never notices.
    @staticmethod
    def _sources_of(readers: dict, accounts: dict) -> dict:
        sources = {}
        for location, account in accounts.items():
            for contract, reader in readers.get(location, {}).items():
                sources.setdefault(contract, (reader, {}))[1][location] = account
        return sources

    # Reads and records everything the known distributors owe every wallet.
    #
    # Wallets are grouped by ADDRESS rather than asked about one account at a time: JAL models one account per chain,
    # the same address is usually held on several of them, and Merkl answers about every chain in a single call. So a
    # wallet that exists on Ethereum and Arbitrum costs one request, not two.
    #
    # 'locations' filters by chain, exactly as the other two readers do - the checkboxes of the quote-update dialog
    # decide which chains are asked, and no new UI is needed.
    def read_receivables(self, timestamp: int, locations: list = None) -> int:
        readers = self._reward_sources()
        wallets = {}
        for account in JalAccount.get_all_accounts(investing_only=True, include_hidden=True):
            if account.chain() not in readers or not account.address():
                continue
            if locations is not None and account.chain() not in locations:
                continue
            wallets.setdefault(normalize_address(account.chain(), account.address()), {})[account.chain()] = account
        count = 0
        for address, accounts in wallets.items():
            for source, (reader, holders) in self._sources_of(readers, accounts).items():
                count += reader(timestamp, source, address, holders)
        return count
