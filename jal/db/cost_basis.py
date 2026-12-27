from decimal import Decimal
from jal.db.asset import JalAsset, STALE_RATE_LIMIT
from jal.db.lots import LotEngine


# ----------------------------------------------------------------------------------------------------------------------
# What 'qty' of 'asset' cost the account that holds it, and what that cost amounts to in 'target_currency'.
#
# It is LotEngine.basis(): the FIFO the rebuild matches lots with, walked read-only - it writes nothing, closes no deal
# and moves no quantity. It answers what an operation WOULD consume if it were recorded at 'timestamp', which is what
# lets a cost basis be shown, and corrected, before anything is committed.
#
# It is exact rather than an estimate, as long as the ledger is built past 'timestamp': LotEngine.lots() rebuilds
# the lots as they stood at that moment, which is the state the rebuild will meet when it reaches the operation.
#
# Everything it returns is a statement about what is already recorded, and nothing here is stored anywhere - the
# caller decides what to write, and the user may overrule the number entirely (which is the point of showing it).
# Nothing is refused either: a missing rate and lots too small to cover the quantity are reported, not corrected,
# because both are things only the user can settle.
#
# Returns a dict of:
#   'qty'            quantity the open lots could cover - less than asked when the account doesn't hold enough
#   'short'          quantity they could NOT cover; non-zero means recording the operation would break the ledger
#   'lots'           how many lots the quantity was taken from
#   'basis'          what that quantity cost, in the currency of 'account'
#   'currency'       the currency 'basis' is measured in (the account's own)
#   'rate'           'currency' -> 'target_currency' as of 'timestamp' (0 when there is no rate at all)
#   'rate_timestamp' the moment that rate was published (0 when there is none) - how old the answer really is
#   'stale'          the rate is older than STALE_RATE_LIMIT, so it doesn't describe the day it was asked about
#   'value'          'basis' converted into 'target_currency'
#   'complete'       every part of the answer is present and current, so it may be offered as a default
def carried_basis(account, asset, qty: Decimal, timestamp: int, target_currency: int) -> dict:
    matched, basis, lots = LotEngine().basis(account, asset, qty, timestamp)
    return restated_basis(basis, account.currency(), timestamp, target_currency, matched, qty - matched, lots)


# A known 'basis' in 'currency' restated in 'target_currency' as of 'timestamp' - the dict carried_basis() returns,
# for a caller that has the basis from elsewhere (see TransferSettlement.sent_basis)
def restated_basis(basis: Decimal, currency: int, timestamp: int, target_currency: int, qty: Decimal, short: Decimal,
                   lots: int) -> dict:
    rate_timestamp, rate = JalAsset(currency).quote(timestamp, target_currency)
    if not rate:
        rate_timestamp = 0    # a rate stored as zero is no rate
    stale = bool(rate_timestamp) and (timestamp - rate_timestamp) > STALE_RATE_LIMIT
    return {
        'qty': qty,
        'short': short,
        'lots': lots,
        'basis': basis,
        'currency': currency,
        'rate': rate,
        'rate_timestamp': rate_timestamp,
        'stale': stale,
        'value': basis * rate,
        'complete': short <= Decimal('0') and bool(rate_timestamp) and not stale
    }
