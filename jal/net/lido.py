from jal.constants import AssetLocation

# ----------------------------------------------------------------------------------------------------------------------
# Lido liquid staking on Ethereum mainnet, addresses from https://docs.lido.fi/deployed-contracts/
PROTOCOL = 'Lido'    # AssetData.Protocol of stETH and wstETH

STETH = {AssetLocation.ETH_BLOCKCHAIN: '0xae7ab96520de3a18e5e111b5eaab095312d7fe84'}    # rebasing: quantity grows
WSTETH = {AssetLocation.ETH_BLOCKCHAIN: '0x7f39c581f595b53c5cb19bd0b3f8da6c935e2ca0'}   # share token: price grows


# The marks of a Lido receipt token as (rebasing, protocol), or None for any other contract
def receipt_marks(location_id: int, contract: str):
    if contract and contract == STETH.get(location_id):
        return True, PROTOCOL
    if contract and contract == WSTETH.get(location_id):
        return False, PROTOCOL
    return None

# Withdrawal queue: takes stETH (or wstETH) for an unstETH NFT, pays ETH 1:1 on a claim once finalized
WITHDRAWAL_QUEUE = {AssetLocation.ETH_BLOCKCHAIN: '0x889edc2edab5f40e902b864ad4d7ade8e412f9b1'}
# WithdrawalClaimed(uint256 indexed requestId, address indexed owner, address indexed receiver, uint256 amountOfETH)
TOPIC_WITHDRAWAL_CLAIMED = '0x6ad26c5e238e7d002799f9a5db07e81ef14e37386ae03496d7a7ef04713e145b'
SELECTOR_WITHDRAWAL_STATUS = '0xb8c4b85a'    # getWithdrawalStatus(uint256[])
_STATUS_WORDS = 6    # amountOfStETH, amountOfShares, owner, timestamp, isFinalized, isClaimed


def _word_address(word: str) -> str:
    return '0x' + word[-40:].lower()


# {request id: ETH wei} paid to 'wallet' for its own requests by the queue's logs of a claim, or None if any differs
def claimed_requests(logs: list, queue: str, wallet: str):
    claimed = {}
    for log in logs:
        topics = log.get('topics') or []
        if str(log.get('address', '')).lower() != queue or not topics or topics[0].lower() != TOPIC_WITHDRAWAL_CLAIMED:
            continue
        try:
            if len(topics) != 4 or _word_address(topics[2]) != wallet or _word_address(topics[3]) != wallet:
                return None
            claimed[int(topics[1], 16)] = int(log.get('data', ''), 16)
        except (ValueError, TypeError):
            return None
    return claimed


# Call data of getWithdrawalStatus() for 'ids'
def status_call(ids: list) -> str:
    return SELECTOR_WITHDRAWAL_STATUS + format(32, '064x') + format(len(ids), '064x') \
        + ''.join(format(x, '064x') for x in ids)


# stETH wei of each request in the answer of status_call(), or None when it isn't the answer for 'count' requests
# all owned by 'wallet'
def requested_steth(answer: str, count: int, wallet: str):
    words = [answer[2 + 64 * i: 2 + 64 * (i + 1)] for i in range((len(answer) - 2) // 64)]
    if not answer.startswith('0x') or len(words) != 2 + count * _STATUS_WORDS:
        return None
    try:
        if int(words[1], 16) != count:
            return None
        statuses = [words[2 + i * _STATUS_WORDS: 2 + (i + 1) * _STATUS_WORDS] for i in range(count)]
        if any(_word_address(x[2]) != wallet for x in statuses):
            return None
        return [int(x[0], 16) for x in statuses]
    except ValueError:
        return None
