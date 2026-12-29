from jal.constants import AssetLocation
from jal.net.lifi import LiFiResolver
from jal.net.route import Confidence
from jal.net.unit import UnitResolver


# ----------------------------------------------------------------------------------------------------------------------
# The sources JAL can ask "what arrived for this outgoing transaction?", asked best-informed first (see Confidence in
# jal/net/route.py). Each aggregator knows only the routes it executed itself. The first source that has an answer wins,
# so a weaker one can never override a stronger one.
# 'min_confidence' says what the answer is needed FOR: a comparison of quantities (the swap audit) is meaningless below
# REPORTED, so weaker sources aren't asked.
class RouteResolvers:
    def __init__(self, resolvers: list = None):
        if resolvers is None:
            resolvers = [LiFiResolver(), UnitResolver()]
        self._resolvers = sorted(resolvers, key=lambda resolver: resolver.confidence, reverse=True)

    # 'location_id' is the chain the transaction was sent on, a source that serves only some chains is asked only then
    def resolve(self, tx_hash: str, min_confidence: int = Confidence.PROPOSED,
                location_id: int = AssetLocation.UNDEFINED, sender: str = '', recipient: str = ''):
        for resolver in self._resolvers:
            if resolver.confidence < min_confidence:
                break     # sorted by confidence, so nothing below this one qualifies either
            if not resolver.serves(location_id):
                continue
            route = resolver.resolve(tx_hash, sender, recipient)
            if route is not None:
                return route
        return None
