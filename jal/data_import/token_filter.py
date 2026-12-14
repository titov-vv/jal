import logging
from dataclasses import dataclass
from decimal import Decimal, DecimalException
from jal.constants import Setup, TokenVerdict
from jal.db.settings import JalSettings
from jal.db.token_blacklist import JalTokenBlacklist
from jal.net.token_lists import TokenListProvider


# ----------------------------------------------------------------------------------------------------------------------
# Describes one token that a blockchain fetcher has found in a wallet and is about to import.
# Everything except the chain and the address is a hint that helps to tell an unsolicited dust airdrop
# from a token the user really holds; a fetcher that can't tell should leave the defaults.
@dataclass
class TokenCandidate:
    location_id: int                        # blockchain, see AssetLocation.*_BLOCKCHAIN
    address: str                            # contract/mint address of the token
    symbol: str = ''                        # ticker as seen on-chain - never trust it, anyone may deploy 'USDC'
    name: str = ''                          # token name as seen on-chain - equally untrusted
    incoming: bool = True                   # True if the token was received, False if it was sent by the user
    from_swap: bool = False                 # True if the token was acquired by a swap/trade made by the user
    known_counterparty: bool = False        # True if the counterparty is one of the user's own wallets
    amount: Decimal = Decimal('0')          # amount of the transfer
    value: Decimal = None                   # value of the transfer in account currency, None if it can't be priced


# ----------------------------------------------------------------------------------------------------------------------
# Implements the unknown/spam token policy: wallets receive worthless or fraudulent tokens that nobody asked for,
# and importing them would fill the asset tables, the balances and the tax reports with garbage carrying
# attacker-controlled names. Tokens are classified in this order:
#  1. the user blacklisted the token by hand -> reject it;
#  2. the user's own action (a swap, a token the wallet sends, a token from one of the user's addresses) -> import it;
#  3. the token is on an allow-list -> import it;
#  4. the filter blacklisted the token automatically before -> reject it;
#  5. the token looks like a dust airdrop (came in from an unknown address, is worthless or unpriceable, or is on a
#     block-list) -> blacklist it: no asset, no symbol and no operation is created, but the token is recorded in
#     'token_blacklist' so the user may review the decision and undo it (the next fetch will then import the token).
#     Not while the chain's lists aren't loaded: without them the filter can't judge, so the token is imported;
#  6. anything else -> import it.
# A token imported by layer 2 or 3 loses its automatic blacklist record.
# The policy applies to data fetched from blockchains only - broker statements are trusted and are not filtered.
class TokenFilter:
    def __init__(self, lists: TokenListProvider = None, dust_threshold: Decimal = None):
        self._lists = lists if lists is not None else TokenListProvider()
        self._dust_threshold = self._configured_threshold() if dust_threshold is None else dust_threshold
        self._quarantined = []   # JalTokenBlacklist entries this filter has added itself

    # The threshold is user-editable in the preferences dialog ('TokenDustThreshold'). A value that isn't a
    # number is ignored in favour of the built-in default - a broken setting must not stop an import.
    @staticmethod
    def _configured_threshold() -> Decimal:
        value = JalSettings().getStr("TokenDustThreshold", Setup.TOKEN_DUST_THRESHOLD)
        try:
            return Decimal(value)
        except DecimalException:
            logging.warning(f"Invalid dust threshold setting '{value}', using default of {Setup.TOKEN_DUST_THRESHOLD}")
            return Decimal(Setup.TOKEN_DUST_THRESHOLD)

    # Returns TokenVerdict.Import or TokenVerdict.Blacklist for the given token without modifying anything
    def classify(self, candidate: TokenCandidate) -> int:
        entry = JalTokenBlacklist(candidate.location_id, candidate.address)
        if entry.blacklisted() and not entry.is_auto():                            # Layer 1
            return TokenVerdict.Blacklist
        if self._own_action(candidate):                                            # Layer 2
            return TokenVerdict.Import
        if self._lists.is_allowlisted(candidate.location_id, candidate.address):   # Layer 3
            return TokenVerdict.Import
        if entry.blacklisted():                                                    # Layer 4
            return TokenVerdict.Blacklist
        if self._can_judge(candidate.location_id) and self._is_dust(candidate):    # Layer 5
            return TokenVerdict.Blacklist
        return TokenVerdict.Import

    # Classifies the token and quarantines it if it was rejected. Returns True if the token may be imported.
    def accept(self, candidate: TokenCandidate) -> bool:
        verdict = self.classify(candidate)
        entry = JalTokenBlacklist(candidate.location_id, candidate.address)
        if verdict == TokenVerdict.Import:
            if entry.blacklisted():   # only an automatic record can be overridden
                self._unblock(entry)
            return True
        if not entry.blacklisted():
            self._quarantined.append(JalTokenBlacklist.add(
                candidate.location_id, candidate.address,
                name_hint=candidate.symbol if candidate.symbol else candidate.name, auto=True))
        return False

    def _unblock(self, entry: JalTokenBlacklist) -> None:
        JalTokenBlacklist.remove(entry.location(), entry.address())
        self._quarantined = [x for x in self._quarantined
                             if (x.location(), x.address()) != (entry.location(), entry.address())]
        logging.warning(f"Token {entry.name_hint()} ({entry.address()}) was removed from the automatic blacklist; "
                        f"its transfers fetched while it was blacklisted are not imported")

    @staticmethod
    def _own_action(candidate: TokenCandidate) -> bool:
        return candidate.from_swap or not candidate.incoming or candidate.known_counterparty

    # False if the chain has token lists but none is loaded; a chain with no list at all is judged by value alone
    def _can_judge(self, location_id: int) -> bool:
        return not (TokenListProvider.has_source(location_id) and self._lists.is_empty(location_id))

    # Tokens that were blacklisted by this filter (not the ones it found blacklisted already)
    def quarantined(self) -> list:
        return list(self._quarantined)

    # A dust airdrop is an incoming token from an address the user never dealt with, that is either known to be
    # fraudulent or carries no meaningful value (including a value that can't be established at all).
    def _is_dust(self, candidate: TokenCandidate) -> bool:
        if self._lists.is_blocklisted(candidate.location_id, candidate.address):
            return True
        return candidate.value is None or candidate.value < self._dust_threshold

    # Convenience wrapper for fetchers: returns the subset of candidates that may be imported, quarantining the rest
    def filter(self, candidates: list) -> list:
        accepted = [x for x in candidates if self.accept(x)]
        if len(accepted) != len(candidates):
            logging.info(f"{len(candidates) - len(accepted)} token(s) were blacklisted as unsolicited")
        return accepted
