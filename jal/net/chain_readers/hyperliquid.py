import logging
from decimal import Decimal, DecimalException

from jal.constants import AssetLocation
from jal.db.staking import JalStakingBox
from jal.net.chain_readers.reader import ChainReader

# The keyless 'info' endpoint of HyperCore, the same one HyperliquidFetcher reads its history from
_HL_API_URL = "https://api.hyperliquid.xyz/info"

# The three pots a Hyperliquid staking balance is spread over, and the balance of the box is their SUM.
#
# Reading 'delegated' alone would be wrong in a way that only shows up at the worst moment: undelegating moves HYPE
# to 'undelegated', and withdrawing from the staking balance puts it into a ~7-day queue as 'totalPendingWithdrawal'.
# In both states the coins are still in the box and JAL's ledger still holds them - so a reader that watched
# 'delegated' would show the box collapsing to nothing the instant an unstake began.
# Measured against the real account twice: for ~110 seconds on 2026-08-03 the whole position sat in 'undelegated',
# and on 2026-08-04 it moved wholly into 'totalPendingWithdrawal' with 'delegated' and 'delegations[]' both empty.
# Only the three-field sum read either of them correctly.
_HL_BALANCE_FIELDS = ('delegated', 'undelegated', 'totalPendingWithdrawal')

# Hyperliquid stakes one coin and only one. The reader refuses a box holding anything else rather than attributing
# an account-level HYPE figure to some other asset - see box_balance().
_HL_STAKED_SYMBOL = 'HYPE'


# ----------------------------------------------------------------------------------------------------------------------
class HyperliquidReader(ChainReader):
    box_location = AssetLocation.HL_BLOCKCHAIN

    # Hyperliquid: one 'delegatorSummary' call per box, one number out. There is no decimals problem here - every
    # amount HyperCore reports is a decimal string in human units - and the call is keyless, so this is by far the
    # cheapest of the balance readers.
    def box_balance(self, box: JalStakingBox, timestamp: int):
        position = self._account_position(box, timestamp)
        if position is None:
            return None
        wallet, asset = position
        # Hyperliquid stakes HYPE and nothing else, so a box holding something else is not a case this reader
        # understands - and 'delegatorSummary' would happily answer with a HYPE figure regardless.
        if _HL_STAKED_SYMBOL not in [x.upper() for x in asset.tickers()]:
            logging.warning(self.tr("On-chain balance not read - unexpected asset in a Hyperliquid staking box: ")
                            + f"{box.name()}")
            return None
        answer = self._post(_HL_API_URL, {"type": "delegatorSummary", "user": wallet.address()})
        if not isinstance(answer, dict):
            logging.warning(self.tr("Unexpected answer from Hyperliquid for account ") + wallet.name())
            return None
        total = Decimal('0')
        for field in _HL_BALANCE_FIELDS:
            if field not in answer:
                # A missing field is not a zero: the venue changing the shape of this answer must not be read as the
                # position having shrunk, which is what a silent default would produce.
                logging.warning(self.tr("Hyperliquid staking balance is missing a field: ") + field)
                return None
            try:
                total += Decimal(str(answer[field]))
            except (DecimalException, ValueError):
                logging.warning(self.tr("Unreadable Hyperliquid staking balance in field: ") + field)
                return None
        return asset.id(), total
