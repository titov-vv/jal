from jal.constants import AssetLocation

# ----------------------------------------------------------------------------------------------------------------------
# BENQI liquid staking on Avalanche C-chain, https://docs.benqi.fi/resources/contracts/liquid-staking-contracts
PROTOCOL = 'BENQI'    # AssetData.Protocol of sAVAX

# Share token, its price grows; the contract also runs the unstake queue: requestUnlock() burns sAVAX and fixes the AVAX
# owed for it, redeem() pays that AVAX after the cooldown
SAVAX = {AssetLocation.AVAX_BLOCKCHAIN: '0x2b2c81e08f1af8835a78bb2a90ae924ace0ea4be'}
# Redeem(address indexed user, uint256 unlockRequestedAt, uint256 shareAmount, uint256 avaxAmount)
TOPIC_REDEEM = '0xbd5034ffbd47e4e72a94baa2cdb74c6fad73cb3bcdc13036b72ec8306f5a7646'


# The marks of sAVAX as (rebasing, protocol), None for any other contract - the shape lido.receipt_marks() has
def receipt_marks(location_id: int, contract: str):
    if contract and contract == SAVAX.get(location_id):
        return False, PROTOCOL
    return None


# (sAVAX wei, AVAX wei) of the requests 'wallet' redeemed by the logs of a transaction, None if there are none readable
def redeemed(logs: list, contract: str, wallet: str):
    shares = paid = 0
    for log in logs:
        topics = log.get('topics') or []
        if str(log.get('address', '')).lower() != contract or not topics or topics[0].lower() != TOPIC_REDEEM:
            continue
        data = str(log.get('data', ''))
        if len(topics) != 2 or '0x' + topics[1][-40:].lower() != wallet or len(data) != 2 + 3 * 64:
            return None
        try:
            shares += int(data[66:130], 16)
            paid += int(data[130:194], 16)
        except ValueError:
            return None
    return (shares, paid) if shares else None
