import hashlib

from bip_utils import Base58Decoder, Base58Encoder

# ----------------------------------------------------------------------------------------------------------------------
# Jupiter DAO staking (vote.jup.ag) on Solana: JUP locked in a per-wallet escrow of the locked-voter program. The
# module knows the protocol, not JAL's accounts. Addresses are quoted from real transactions of the program.
LOCKED_VOTER = 'voTpe3tHQ7AjQHMapgSue2HJFAh2cGsdokqN3XqmVSj'
LOCKER = 'CVMdMd79no569tjc5Sq7kzz8isbfCcFyBS5TLGsrZ5dN'          # the JUP DAO locker every escrow belongs to
DISTRIBUTOR = 'DiS3nNjFVMieMgmiQFm6wgJL7nevk4NrhXKLbtEH1Z2R'     # merkle distributor paying Active Staking Rewards
PROTOCOL = 'Jupiter staking'

# Limit orders of jup.ag (Trigger v2): the assets wait in a per-wallet vault, a plain address with no program of its own.
# This account is listed in every transaction that places or cancels an order.
ORDER_AUTHORITY = 'trfb53BmkHNeoqaa3REgqnrbwUZqAFYdjTkivkJ6aWg'
ORDERS_PROTOCOL = 'Jupiter orders'

# Escrow account layout: 8-byte discriminator, locker, owner, bump, token account, then the locked amount
ESCROW_OWNER = slice(40, 72)
ESCROW_TOKENS = slice(73, 105)

# Active Staking Rewards: keyless API of jup.ag's own rewards page; ASR campaigns are the 'asr-' slugs
REWARDS_API = "https://datapi.jup.ag/rewards/v1/campaigns"
ASR_PREFIX = 'asr-'
REWARD_SOURCE = "Jupiter Active Staking Rewards"

# Anchor instructions of both programs, by discriminator - used only to name a call in an operation's note
_INSTRUCTIONS = ['new_escrow', 'increase_locked_amount', 'extend_lock_duration', 'toggle_max_lock', 'withdraw',
                 'cast_vote', 'set_vote_delegate', 'open_partial_unstaking', 'merge_partial_unstaking',
                 'withdraw_partial_unstaking', 'new_claim_and_stake', 'new_claim', 'claim']
_DISCRIMINATORS = {hashlib.sha256(f"global:{name}".encode()).digest()[:8]: name for name in _INSTRUCTIONS}

_P = 2 ** 255 - 19                                  # field prime of ed25519
_D = -121665 * pow(121666, _P - 2, _P) % _P         # curve constant d


def instruction_name(data: str) -> str:
    try:
        return _DISCRIMINATORS.get(Base58Decoder.Decode(data)[:8], '')
    except ValueError:
        return ''


# Address of the wallet's escrow: a program-derived address from seeds ("Escrow", locker, owner)
def escrow_of(owner: str) -> str:
    seeds = b"Escrow" + Base58Decoder.Decode(LOCKER) + Base58Decoder.Decode(owner)
    program = Base58Decoder.Decode(LOCKED_VOTER)
    for bump in range(255, -1, -1):
        candidate = hashlib.sha256(seeds + bytes([bump]) + program + b"ProgramDerivedAddress").digest()
        if not _on_curve(candidate):
            return Base58Encoder.Encode(candidate)
    raise ValueError(owner)


# True if 32 bytes decode to an ed25519 point - a PDA is by definition the first bump that does not
def _on_curve(point: bytes) -> bool:
    y = int.from_bytes(point, 'little') & ((1 << 255) - 1)
    if y >= _P:
        return False
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    return x2 == 0 or pow(x2, (_P - 1) // 2, _P) == 1
