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

# Which venues accrue silently, and who reads each of them. The list is venue knowledge deliberately kept OUT
# of the storage: 'chain_balances' is keyed by (account, asset) and knows nothing about staking or rebasing, which
# is what lets the same table serve the box readers and the rebasing assets.
#
# A venue that is absent is absent on purpose, and most of them are absent for the same reason: what they pay is
# a RECEIVABLE rather than growth of the staked quantity, and this table measures a quantity. Tron's frozen TRX is
# a fixed amount whose rewards sit in a separate pot until an explicit claim; stake.link's SDL locking is the same
# shape and more so - `staked()` never moves and the yield arrives as claimable stLINK, stPOL and stESP, three
# assets the box does not hold, so its accrual measured in SDL is genuinely zero. Those belong in 'receivables'
# instead (see ChainReader.reward_sources(), which is where SDL slots in next). A CEX staking box has no API to ask
# at all. A box of an unlisted venue simply never gets a row, which is the correct outcome, not a gap.
_READERS = (HyperliquidReader, SolanaReader, NearReader, PolkadotReader, CardanoReader, StakelinkReader, MerklReader,
            AaveReader)


# ----------------------------------------------------------------------------------------------------------------------
# Reads what a chain really holds and records it in 'chain_balances'.
#
# This exists because a whole class of balance growth is INVISIBLE to a fetcher: a Solana stake account is credited
# its epoch rewards with no transaction behind it, a Hyperliquid delegation auto-compounds its rewards without ever
# touching the ledger feed, a stake.link position grows through the rebasing of an stLINK balance held inside the
# pool, and an Aave aToken grows through a reserve index that emits nothing at all. A fetcher can
# only book the movements a chain announces, so for these positions the ledger is structurally short of the real
# quantity, and the only way to learn the difference is to ask the chain what the balance IS.
#
# What is read is stored and displayed; it is never turned into an operation. The accrued quantity is an unrealized
# gain, and JAL books unrealized value as valuation data, not as income - income is recognized when it is realized,
# at withdrawal, which the fetchers already do by splitting a withdrawal into principal and reward.
#
# Only positions that CAN grow silently are read: the boxes of venues known to accrue and the assets marked as rebasing
# (AssetData.Rebasing). What is claimable but not paid yet is a third kind, stored apart from the balances.
class ChainBalanceReader:
    # 'cancelled' is the caller's Stop flag, checked while a request is waited for
    def __init__(self, cancelled=None):
        self._storage = JalChainBalance()
        self._tokens = EvmReader(cancelled)
        self._readers = [reader(cancelled) for reader in _READERS]

    # ------------------------------------------------------------------------------------------------------------------
    # REBASING ASSETS. The other half of what this module reads, and the one the whole design was built from: an Aave
    # aToken's balance is a scaled number times the reserve's liquidity index, and that index rises EVERY BLOCK with
    # no event and no transfer behind it. A fetcher that can only book what a chain announces is therefore short by
    # the entire accrued interest - 2.24% on the position this was measured against, and growing.
    #
    # Unlike a staking box, the trigger is the ASSET rather than the account: the flag says this token's quantity can
    # grow on its own (AssetData.Rebasing), and it is set per asset (see there) because inferring it from a ticker
    # prefix would eventually add invented quantity to a position that never grows. Share tokens must never carry it -
    # Fluid's fTokens and stkAAVE hold a fixed quantity whose PRICE accrues, which the quote source already reports.

    # Reads and records what every wallet really holds of every FLAGGED asset.
    #
    # Only flagged assets are asked about, and that is what keeps this cheap and keeps the table meaningful: a token
    # that cannot grow on its own would produce a row saying the chain and the books agree, which is worth nothing
    # and would bury the handful of rows that are worth something. In the author's database it is two requests.
    #
    # NOTE, and it cannot be worked around from here: a balance is only ever available for NOW. Asking with a past
    # block was tested at three different blocks and silently returned the latest value every time - the free proxy
    # is not archive-backed - so the interest that has already accrued cannot be back-filled and the series can only
    # start today. It is recognized as income at withdrawal, where the whole tracked delta is realized at once.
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
