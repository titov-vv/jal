import json
import logging

from PySide6.QtWidgets import QApplication

from jal.constants import AssetLocation
from jal.db.token_blacklist import normalize_address
from jal.net.route import Confidence, Route, RouteLeg, RouteResolver
from jal.net.web_request import WebRequest

# Unit (hyperunit.xyz) bridges BTC, ETH, SOL and others to Hyperliquid: a withdrawal is a Hyperliquid send to a
# Unit-made address, after which Unit pays the asset out on the destination chain. Both APIs are keyless.
_API_OPERATIONS = "https://api.hyperunit.xyz/operations/"     # + Hyperliquid address of the user
_API_EXPLORER = "https://rpc.hyperliquid.xyz/explorer"        # 'txDetails' gives the nonce of a Hyperliquid hash

_CHAINS = {
    'bitcoin': AssetLocation.BTC_BLOCKCHAIN,
    'ethereum': AssetLocation.ETH_BLOCKCHAIN,
    'solana': AssetLocation.SOL_BLOCKCHAIN,
    'avalanche': AssetLocation.AVAX_BLOCKCHAIN
}
_HYPERLIQUID = 'hyperliquid'
_DONE = 'done'
_SOURCE = "Unit"


# ----------------------------------------------------------------------------------------------------------------------
# Names the arrival of a Hyperliquid withdrawal that went through Unit.
#
# Unit identifies a withdrawal as "<user>:<nonce>" rather than by its Hyperliquid hash, so the hash is turned into its
# nonce by the Hyperliquid explorer, and only for a send to an address Unit lists for the user - one Unit request per
# user and run, one explorer request per such send. Unit's amounts don't add up to what arrives on the chain, so it
# only pairs the two legs (PROPOSED) and both quantities come from the chains.
class UnitResolver(RouteResolver):
    name = _SOURCE
    confidence = Confidence.PROPOSED
    locations = (AssetLocation.HL_BLOCKCHAIN,)

    def __init__(self):
        super().__init__()
        self._operations_of = {}    # Hyperliquid address (lower case) -> Unit operations of it, [] if none

    def tr(self, text):
        return QApplication.translate("UnitResolver", text)

    def _request(self, tx_hash: str, sender: str = '', recipient: str = ''):
        if not sender or not recipient:
            return None
        sender, recipient = sender.lower(), recipient.lower()
        candidates = [x for x in self._operations(sender) if x.get('sourceChain') == _HYPERLIQUID
                      and str(x.get('protocolAddress', '')).lower() == recipient]
        if not candidates:
            return None
        nonce = self._nonce(tx_hash, sender, recipient)
        if nonce is None:
            return None
        operation = next((x for x in candidates if str(x.get('operationId', '')).lower() == f"{sender}:{nonce}"), None)
        if operation is None:
            return None
        if operation.get('state') != _DONE:
            logging.info(self.tr("Unit withdrawal is not completed: ") + f"{tx_hash} ({operation.get('state')})")
            return None
        return self._route(operation, tx_hash, sender)

    def _route(self, operation: dict, tx_hash: str, sender: str):
        chain = str(operation.get('destinationChain', ''))
        location_id = _CHAINS.get(chain, AssetLocation.UNDEFINED)
        arrival_hash = str(operation.get('destinationTxHash') or '').split(':')[0]   # Solana: "<signature>:<address>"
        if not arrival_hash:
            return None
        address = str(operation.get('destinationAddress') or '')
        if location_id != AssetLocation.UNDEFINED:
            address = normalize_address(location_id, address)
        symbol = str(operation.get('asset', '')).upper()
        return Route(_SOURCE, self.confidence,
                     RouteLeg(chain=_HYPERLIQUID, location_id=AssetLocation.HL_BLOCKCHAIN, tx_hash=tx_hash),
                     RouteLeg(chain=chain, location_id=location_id, tx_hash=arrival_hash, symbol=symbol),
                     status=_DONE, from_address=sender, to_address=address)

    # All Unit operations of the user, asked once per run
    def _operations(self, address: str) -> list:
        if address not in self._operations_of:
            answer = self._get_json(WebRequest.GET, _API_OPERATIONS + address)
            operations = answer.get('operations') if isinstance(answer, dict) else None
            self._operations_of[address] = operations if isinstance(operations, list) else []
        return self._operations_of[address]

    # The nonce of a Hyperliquid send, or None unless the explorer confirms its hash, sender and destination
    def _nonce(self, tx_hash: str, sender: str, recipient: str):
        answer = self._get_json(WebRequest.POST_JSON, _API_EXPLORER, {"type": "txDetails", "hash": tx_hash})
        tx = answer.get('tx') if isinstance(answer, dict) else None
        if not isinstance(tx, dict) or tx.get('error') is not None:
            return None
        action = tx.get('action') or {}
        if str(tx.get('hash', '')).lower() != tx_hash.lower() or str(tx.get('user', '')).lower() != sender \
                or str(action.get('destination', '')).lower() != recipient:
            logging.warning(self.tr("Hyperliquid explorer answered about another transaction: ") + tx_hash)
            return None
        try:
            return int(action['nonce'])
        except (KeyError, TypeError, ValueError):
            return None

    def _get_json(self, operation, url: str, params: dict = None):
        request = WebRequest(operation, url, params=params)
        while not request.wait():
            QApplication.processEvents()   # keeps the GUI alive, like ChainFetcher._wait_for()
        answer = request.data()
        if not answer:
            return None
        try:
            return json.loads(answer)
        except (json.JSONDecodeError, TypeError):
            logging.warning(self.tr("Unexpected answer from Unit route lookup: ") + f"{answer}")
            return None
