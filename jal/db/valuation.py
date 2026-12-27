from __future__ import annotations


# ----------------------------------------------------------------------------------------------------------------------
# What a valuation at some moment was short of: assets and currencies without any quote (they count as zero) and those
# valued by a quote that was old at that moment. An old quote of an asset marked "don't load quotes" isn't a gap.
class ValuationGaps:
    MAX_AGE = 14 * 86400   # longer than any holidays of an exchange

    def __init__(self):
        self._missing = {}   # {asset_id: name}
        self._old = {}       # {asset_id: (name, timestamp of the oldest quote used)}

    # 'quote_ts' is what JalAsset.quote() returned for 'asset' in 'currency_id' at 'timestamp', 0 if there was no quote
    def add(self, asset, currency_id: int, quote_ts: int, timestamp: int) -> None:
        name = asset.symbol(currency_id) or asset.symbol() or asset.name()
        if not quote_ts:
            self._missing[asset.id()] = name
        elif timestamp - quote_ts > self.MAX_AGE and not asset.no_quotes():
            self._old[asset.id()] = min(self._old.get(asset.id(), (name, quote_ts)), (name, quote_ts), key=lambda x: x[1])

    def missing(self) -> list:
        return sorted(self._missing.values())

    # [(name, timestamp of the quote)]
    def old(self) -> list:
        return sorted(self._old.values())
