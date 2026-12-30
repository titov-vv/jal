from jal.constants import AssetLocation
from jal.db.token_blacklist import normalize_address

# AssetData.Protocol of the receipt tokens whose growing balance is a staking reward and not interest
LIDO = 'Lido'                # stETH and wstETH
STAKE_LINK = 'stake.link'    # stLINK


# ----------------------------------------------------------------------------------------------------------------------
# Registry that maps a DeFi contract address (the "Interacted With / To" of a wallet-initiated transaction) to the kind
# of operation it performs. The leg shapes alone can't tell a swap from a lending deposit or a bridge.
# It is filled by hand and every address is verified before it lands, as a wrong entry would mis-book operations.
# Addresses are normalized (EVM = lower-case) and keyed per chain; one that is the same everywhere is listed under each
# chain it is used on.
class ProtocolCategory:
    SWAP = 'swap'             # same-chain DEX / swap router: one asset out, one in -> Swap operation
    AGGREGATOR = 'aggregator'  # does BOTH same-chain swaps and cross-chain bridges - the leg shape decides which
    LENDING = 'lending'       # deposit/withdraw into a lending, wrapping or staking protocol -> Conversion operation
    BRIDGE = 'bridge'         # cross-chain bridge - deferred to P5
    REWARD = 'reward'         # protocol that pays out a claimable reward - booked as a StakingReward
    CUSTODY = 'custody'       # holds the asset for the wallet and issues NO receipt token -> plain transfers
    DEPOSIT = 'deposit'       # CUSTODY that returns the asset with its interest -> transfers + LendingInterest
    HUB = 'hub'               # holds the assets of a protocol that is entered through OTHER contracts; an asset
                              # moving with it through a contract that isn't registered halts the import


# Limit orders of jup.ag (Trigger v2): the assets wait in a per-wallet vault, a plain address with no program of its own.
# This account is listed in every transaction that places or cancels an order.
JUPITER_ORDER_AUTHORITY = 'trfb53BmkHNeoqaa3REgqnrbwUZqAFYdjTkivkJ6aWg'
JUPITER_ORDERS = 'Jupiter orders'


# {location_id: {normalized_address: (ProtocolCategory, name)}}. Every address below is marked with the protocol it
# belongs to.
#
# The name is the protocol as a human calls it, and it is NOT decoration: an operation the fetcher can only record
# partially (a custody transfer, an arriving bridge leg) carries it into the description of what it books, so the
# ledger says which protocol the movement has to be reconciled with rather than just quoting a contract address.
# It is deliberately not translated - a protocol is a proper name and reads the same in every language.
_REGISTRY = {
    AssetLocation.ETH_BLOCKCHAIN: {
        '0x66a9893cc07d91d95644aedd05d03f95e1dba8af': (ProtocolCategory.SWAP, 'Uniswap Universal Router (V4)'),
        '0x9008d19f58aabd9ed0d60971565aa8510560ab41': (ProtocolCategory.SWAP, 'CoW Protocol GPv2Settlement'),
        '0xc92e8bdf79f0507f65a392b0ab4667716bfe0110': (ProtocolCategory.SWAP, 'CoW Protocol GPv2VaultRelayer'),
        '0x000000000022d473030f116ddee9f6b43ac78ba3': (ProtocolCategory.SWAP, 'Uniswap Permit2'),
        '0x0000000000001ff3684f28c67538d4d072c22734': (ProtocolCategory.SWAP, '0x Protocol AllowanceHolder'),
        '0x1231deb6f5749ef6ce6943a275a1d3e7486f4eae': (ProtocolCategory.AGGREGATOR, 'LI.FI Diamond (Jumper)'),
        '0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2': (ProtocolCategory.LENDING, 'Aave v3 Pool'),
        '0xd01607c3c5ecaba394d8be377a08590149325722': (ProtocolCategory.LENDING, 'Aave WrappedTokenGateway'),
        '0xce6ced23118edeb23054e06118a702797b13fc2f': (ProtocolCategory.LENDING, 'Aave Umbrella'),
        '0xa484ab92fe32b143aee7019fc1502b1daa522d31': (ProtocolCategory.LENDING, 'Aave Umbrella (stkwaEthUSDT)'),
        '0x1a88df1cfe15af22b3c4c783d4e6f7f9e0c1885d': (ProtocolCategory.LENDING, 'Aave Safety Module (stkGHO)'),
        '0x89c6340b1a1f4b25d36cd8b063d49045caf3f818': (ProtocolCategory.AGGREGATOR, 'LI.FI Permit2Proxy'),
        '0x4da27a545c0c5b758a6ba100e3a049001de870f5': (ProtocolCategory.LENDING, 'Staked Aave (stkAAVE)'),
        '0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae': (ProtocolCategory.REWARD, 'Merkl Distributor'),
        '0x4655ce3d625a63d30ba704087e52b4c31e38188b': (ProtocolCategory.REWARD, 'Aave rewards distributor'),
        '0xddc796a66e8b83d0bccd97df33a6ccfba8fd60ea': (ProtocolCategory.CUSTODY, 'stake.link PriorityPool'),
        '0x7060fe0dd3e31be01efac6b28c8d38018fd163b0': (ProtocolCategory.REWARD, 'FluidMerkleDistributor'),
        '0x6c96de32cea08842dcc4058c14d3aaad7fa41dee': (ProtocolCategory.BRIDGE, 'USDT0 OFT Adapter'),
        '0x80226fc0ee2b096224eeac085bb9a8cba1146f7d': (ProtocolCategory.BRIDGE, 'Chainlink CCIP Router'),
        '0xa95c5ebb86e0de73b4fb8c47a45b792cfea28c23': (ProtocolCategory.CUSTODY, 'stake.link SDL staking'),
        '0xf398e66b1273a34558aebbec550dccaf4acc7714': (ProtocolCategory.REWARD, 'FluidMerkleDistributor'),
        '0xd833484b198d3d05707832cc1c2d62b520d95b8a': (ProtocolCategory.REWARD, 'FluidMerkleDistributor'),
        '0x94e7a5dcbe816e498b89ab752661904e2f56c485': (ProtocolCategory.DEPOSIT, 'Aave v4 Main Spoke'),
        '0xcca852bc40e560adc3b1cc58ca5b55638ce826c9': (ProtocolCategory.HUB, 'Aave v4 Core Hub'),
        '0xae7ab96520de3a18e5e111b5eaab095312d7fe84': (ProtocolCategory.LENDING, 'Lido stETH'),
        '0x7f39c581f595b53c5cb19bd0b3f8da6c935e2ca0': (ProtocolCategory.LENDING, 'Lido wstETH'),
        '0x889edc2edab5f40e902b864ad4d7ade8e412f9b1': (ProtocolCategory.CUSTODY, 'Lido withdrawal queue'),
        '0xb3fa262d0fb521cc93be83d87b322b8a23daf3f0': (ProtocolCategory.BRIDGE, 'Circle CCTP'),  # Bridging Kit
    },
    AssetLocation.ARB_BLOCKCHAIN: {
        '0xa51afafe0263b40edaef0df8781ea9aa03e381a3': (ProtocolCategory.SWAP, 'Uniswap Universal Router (V4)'),
        '0x4c60051384bd2d3c01bfc845cf5f4b44bcbe9de5': (ProtocolCategory.SWAP, 'Uniswap Universal Router (v1)'),
        '0x9008d19f58aabd9ed0d60971565aa8510560ab41': (ProtocolCategory.SWAP, 'CoW Protocol GPv2Settlement'),
        '0xc92e8bdf79f0507f65a392b0ab4667716bfe0110': (ProtocolCategory.SWAP, 'CoW Protocol GPv2VaultRelayer'),
        '0x000000000022d473030f116ddee9f6b43ac78ba3': (ProtocolCategory.SWAP, 'Uniswap Permit2'),
        '0x1231deb6f5749ef6ce6943a275a1d3e7486f4eae': (ProtocolCategory.AGGREGATOR, 'LI.FI Diamond (Jumper)'),
        '0x794a61358d6845594f94dc1db02a252b5b4814ad': (ProtocolCategory.LENDING, 'Aave v3 Pool'),
        '0x2df1c51e09aecf9cacb7bc98cb1742757f163df7': (ProtocolCategory.BRIDGE, 'Hyperliquid Bridge2'),
        '0x89c6340b1a1f4b25d36cd8b063d49045caf3f818': (ProtocolCategory.AGGREGATOR, 'LI.FI Permit2Proxy'),
        '0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae': (ProtocolCategory.REWARD, 'Merkl Distributor'),
        '0xf36029358a684cddd5103a4b84dc8a832c6e5b40': (ProtocolCategory.REWARD, 'FluidMerkleDistributor'),
        '0x94312a608246cecfce6811db84b3ef4b2619054e': (ProtocolCategory.REWARD, 'FluidMerkleDistributor'),
        '0x14e4a1b13bf7f943c8ff7c51fb60fa964a298d92': (ProtocolCategory.BRIDGE, 'USDT0 OFT'),
        '0x141fa059441e0ca23ce184b6a78bafd2a517dde8': (ProtocolCategory.BRIDGE, 'Chainlink CCIP Router'),
        '0xa95d9c1f655341597c94393fddc30cf3c08e4fce': (ProtocolCategory.BRIDGE, 'Circle CCTP'),
        '0x69460570c93f9de5e2edbc3052bf10125f0ca22d': (ProtocolCategory.AGGREGATOR, 'Rango Diamond'),
        '0xc6868edf1d2a7a8b759856cb8afa333210dfeda6': (ProtocolCategory.AGGREGATOR, 'Aori'),
        '0x4cd00e387622c35bddb9b4c962c136462338bc31': (ProtocolCategory.BRIDGE, 'Relay Depository'),
    },
    AssetLocation.AVAX_BLOCKCHAIN: {
        '0x2b2c81e08f1af8835a78bb2a90ae924ace0ea4be': (ProtocolCategory.LENDING, 'BENQI sAVAX'),
    },
    AssetLocation.SOL_BLOCKCHAIN: {     # program ids, base58 is case-sensitive
        # Not plain 'Jupiter': protocol_names() would find that in the notes of Jupiter staking too
        'JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4': (ProtocolCategory.SWAP, 'Jupiter Swap'),
        '61DFfeTKM7trxYcPQCM78bJ794ddZprZpAwAnLiwTpYH': (ProtocolCategory.SWAP, 'JupiterZ'),    # RFQ order engine
        JUPITER_ORDER_AUTHORITY: (ProtocolCategory.CUSTODY, JUPITER_ORDERS),    # an account, not a program
    },
}

# Why stake.link's PriorityPool is CUSTODY and not LENDING or REWARD (verified on-chain, 2026-07-22):
#   0xddc796a6... is an ERC1967Proxy over `PriorityPool`. It takes LINK into a queue for Chainlink's native staking
#     pool. When the queued LINK is staked, the pool sends no receipt token: it credits the account a number of SHARES
#     through a merkle tree published to IPFS (`merkleRoot()` / `ipfsHash()`) and holds the stLINK inside itself until
#     the account calls `claimLSDTokens(amount, shares, proof)`. So a wallet with everything staked has no stLINK
#     balance and no stLINK transfer.
#   As LENDING every deposit would halt (one asset out, none in), and as REWARD the LINK that `unqueueTokens` returns
#     unstaked would be booked as income. As CUSTODY both directions are plain transfers to an account of the user, and
#     the yield inside the pool stays unrecognized until it is claimed.

# The registry entry of a contract on the given chain as a (category, name) tuple, or None when the address is not a
# known protocol. The address is normalized before the lookup, so the caller may pass it in whatever case the chain
# reported.
def _protocol_entry(location_id: int, address: str):
    if not address:
        return None
    normalized = normalize_address(location_id, address)
    return _REGISTRY.get(location_id, {}).get(normalized)


# Returns the ProtocolCategory a contract belongs to on the given chain, or None when the address is not a known
# protocol.
def protocol_category(location_id: int, address: str):
    entry = _protocol_entry(location_id, address)
    return entry[0] if entry else None


# Returns the human name of a known protocol, or an empty string for an address the registry doesn't hold. Used to
# name the protocol in the description of an operation that has to be reconciled by hand later on.
def protocol_name(location_id: int, address: str) -> str:
    entry = _protocol_entry(location_id, address)
    return entry[1] if entry else ''


# Every name the registry knows, longest first.
# An import writes the name into the operation's description and records nothing else about the contract - the address
# in a transfer is the one the asset moved with - so a reader finds the protocol by looking for these names there. The
# names aren't translated, unlike the text around them.
# Longest first because the names overlap ('USDT0 OFT' and 'USDT0 OFT Adapter'), and the first match found must be the
# more specific one.
def protocol_names() -> list:
    names = {name for protocols in _REGISTRY.values() for _, name in protocols.values()}
    return sorted(names, key=len, reverse=True)


# Every contract the registry holds for one chain, as (address, name) pairs.
#
# The addresses are stored normalized, so they come out ready to be compared with one the chain reported. It exists
# for the reader that needs the whole set rather than one lookup - address_match.impersonated_target(), which asks
# which KNOWN address a poisoning lookalike was ground to imitate, and for which these contracts are the addresses a
# wallet meets most often and recognizes least well.
def protocol_contracts(location_id: int) -> list:
    return [(address, name) for address, (_, name) in _REGISTRY.get(location_id, {}).items()]
