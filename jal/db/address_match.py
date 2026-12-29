from math import ceil, floor, log

from jal.constants import AssetLocation, AccountStatus
from jal.db.account import JalAccount
from jal.db.token_blacklist import normalize_address
from jal.db.protocols import protocol_category, protocol_contracts


# ----------------------------------------------------------------------------------------------------------------------
# Recognizes an ADDRESS-POISONING counterparty: an address minted to look like one of the user's own.
#
# Wallets and explorers abbreviate an address to its ends ("0x6da6...7e63"). The attacker grinds an address with the
# same ends and sends a trivial amount from it, so that the victim copies it from the history instead of the real one.
#
# A match of N hex digits by chance has probability 16^-N, so the thresholds below exclude a coincidence: at least 3
# digits at each end and 7 in total. Other alphabets carry more per character, so their counts are derived from the hex
# ones to keep the probability and not the number of characters:
#
#   alphabet                each end          together
#   hex (EVM)               3  (1/4096)       7  (1 in 268 million)
#   base58 (SOL/BTC/TRX)    2  (1/3364)       5  (1 in 656 million)
#   bech32 (BTC bc1)        2  (1/1024)       6  (1 in 1.07 billion)
#
# The total is rounded UP, as it carries the whole claim of improbability. The count at each end is rounded DOWN, but
# never below two: it only demands that the resemblance is present at BOTH ends. Rounded up, it would miss real Solana
# attempts that agree on three leading and two trailing characters.
_HEX_AT_EACH_END = 3
_HEX_TOGETHER = 7
_HEX_ALPHABET = 16
_MIN_AT_EACH_END = 2         # a single agreeing character at an end is not a resemblance, however rich the alphabet
# The alphabet an address of each chain is written in. EVM addresses (and Hyperliquid's, which are EVM-shaped) are
# hex; Solana mints, Tron's 'T...' form and Bitcoin's legacy addresses are base58. A bech32 Bitcoin address is a
# 32-character alphabet and is told apart by its prefix, not by its chain - see _alphabet_of().
_BASE58 = 58
_BECH32 = 32
_HEX_CHAINS = [AssetLocation.ETH_BLOCKCHAIN, AssetLocation.ARB_BLOCKCHAIN,
               AssetLocation.HL_BLOCKCHAIN, AssetLocation.AVAX_BLOCKCHAIN]


# The size of the alphabet the given address is written in. Taken from the address itself where the chain doesn't
# settle it: Bitcoin writes both base58 ('1...', '3...') and bech32 ('bc1...') addresses, and the two are compared
# against each other only when they are the same kind anyway.
def _alphabet_of(location_id: int, address: str) -> int:
    if location_id in _HEX_CHAINS:
        return _HEX_ALPHABET
    if address[:3].lower() == 'bc1':
        return _BECH32
    return _BASE58


# The (at each end, together) thresholds for an address of the given chain - the hex pair above, restated in an
# alphabet that may carry more per character. The combined bar is never weaker than hex's; the per-end bar may be,
# and deliberately is, because the combined bar is what carries the claim (see the note above).
def _thresholds(location_id: int, address: str) -> tuple:
    alphabet = _alphabet_of(location_id, address)
    if alphabet == _HEX_ALPHABET:
        return _HEX_AT_EACH_END, _HEX_TOGETHER
    scale = log(_HEX_ALPHABET) / log(alphabet)
    return max(_MIN_AT_EACH_END, floor(_HEX_AT_EACH_END * scale)), ceil(_HEX_TOGETHER * scale)


# How many characters two addresses share at the start and at the end, as (leading, trailing).
#
# The chain prefix ('0x') is dropped first: every EVM address carries it, so counting it would credit two unrelated
# addresses with two digits of resemblance they didn't earn. Comparison is on the normalized form, since EIP-55
# capitalization is a checksum rather than part of the address, and one chain's address never resembles another's.
def address_resemblance(location_id: int, first: str, second: str) -> tuple:
    first, second = normalize_address(location_id, first), normalize_address(location_id, second)
    if first[:2] == '0x' and second[:2] == '0x':
        first, second = first[2:], second[2:]
    if not first or not second:
        return 0, 0
    shortest = min(len(first), len(second))
    leading = next((i for i in range(shortest) if first[i] != second[i]), shortest)
    trailing = next((i for i in range(shortest) if first[-1 - i] != second[-1 - i]), shortest)
    return leading, trailing


# True when 'address' is built to be mistaken for 'genuine' - see the thresholds above. An address that IS the genuine
# one is not a lookalike: it resembles itself completely, which is the one case that means nothing.
def is_lookalike(location_id: int, address: str, genuine: str) -> bool:
    if not address or not genuine:
        return False
    if normalize_address(location_id, address) == normalize_address(location_id, genuine):
        return False
    at_each_end, together = _thresholds(location_id, genuine)
    leading, trailing = address_resemblance(location_id, address, genuine)
    return leading >= at_each_end and trailing >= at_each_end and (leading + trailing) >= together


# What the given address was ground to be mistaken for, or None when it resembles nothing the user would recognize.
# Two sources are asked, in this order:
#   ACCOUNT  - the user's own addresses, of every chain: an EVM address copied from Ethereum is recognized on Arbitrum
#     too
#   PROTOCOL - contracts of the protocol registry, as nobody knows the address of a bridge by heart
#
# The counterparty addresses stored in 'transfers' are NOT a source: a settlement clears the address it resolved, so
# what is left there is mostly the poisoning addresses themselves, and a genuine arrival would be accused of imitating
# its fake.
ACCOUNT = 'account'          # kinds of thing an address may have been minted to imitate
PROTOCOL = 'protocol'


def impersonated_target(location_id: int, address: str):
    if not address:
        return None
    # An address that IS the user's own or IS a contract the registry knows is the genuine article. It resembles
    # every lookalike ground to imitate it exactly as closely as they resemble it, so without this the real one
    # would be accused of impersonating the fake as soon as the fake is a candidate.
    if _is_genuine(location_id, address):
        return None
    for account in JalAccount.get_all_accounts(min_status=AccountStatus.Closed):
        if account.address() and is_lookalike(location_id, address, account.address()):
            return {'kind': ACCOUNT, 'name': account.name(), 'account': account}
    for contract, name in protocol_contracts(location_id):
        if is_lookalike(location_id, address, contract):
            return {'kind': PROTOCOL, 'name': name, 'account': None}
    return None


# Whether the address is one JAL already knows to be real - the user's own, or a registered contract
def _is_genuine(location_id: int, address: str) -> bool:
    if protocol_category(location_id, address) is not None:
        return True
    normalized = normalize_address(location_id, address)
    return any(account.address() and normalize_address(location_id, account.address()) == normalized
               for account in JalAccount.get_all_accounts(min_status=AccountStatus.Closed))
