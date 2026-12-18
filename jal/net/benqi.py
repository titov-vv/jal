from jal.constants import AssetLocation

# ----------------------------------------------------------------------------------------------------------------------
# BENQI liquid staking on Avalanche C-chain, https://docs.benqi.fi/resources/contracts/liquid-staking-contracts
PROTOCOL = 'BENQI'    # AssetData.Protocol of sAVAX

# Share token, its price grows; the contract also holds the unstake queue (requestUnlock -> redeem)
SAVAX = {AssetLocation.AVAX_BLOCKCHAIN: '0x2b2c81e08f1af8835a78bb2a90ae924ace0ea4be'}


# The marks of sAVAX as (rebasing, protocol), None for any other contract - the shape lido.receipt_marks() has
def receipt_marks(location_id: int, contract: str):
    if contract and contract == SAVAX.get(location_id):
        return False, PROTOCOL
    return None
