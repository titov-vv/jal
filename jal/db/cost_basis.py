from decimal import Decimal
from jal.db.asset import JalAsset, STALE_RATE_LIMIT
from jal.db.lots import LotEngine


# ----------------------------------------------------------------------------------------------------------------------
# What 'qty' of 'asset' cost the account that holds it, and what that cost amounts to in 'target_currency'.
# It is LotEngine.basis(): the FIFO of the ledger rebuild, walked read-only. The answer is what an operation WOULD
# consume if it were recorded at 'timestamp', and it is exact as long as the ledger is built past that moment.
# Nothing is stored or refused here: a missing rate and lots too small to cover the quantity are reported in the answer.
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
