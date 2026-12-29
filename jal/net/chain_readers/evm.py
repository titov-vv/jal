import logging
from decimal import Decimal, DecimalException

from jal.constants import AssetLocation, PredefinedAsset
from jal.db.account import JalAccount
from jal.db.asset import JalAsset, JalAssetCreator
from jal.db.settings import JalSettings
from jal.db.staking import JalStakingBox
from jal.db.symbol import JalSymbol
from jal.db.token_blacklist import normalize_address
from jal.net.chain_fetchers.arbitrum import ArbitrumFetcher
from jal.net.chain_fetchers.avalanche import AvalancheFetcher
from jal.net.chain_fetchers.ethereum import EthereumFetcher
from jal.net.chain_readers.reader import ChainReader

# Call data of the ERC-20 views that take no arguments - the function selector alone. 'decimals()' is the only way to
# learn the scale of a balance, which is reported as a bare integer (see _token_decimals); 'name()' and 'symbol()' are
# asked only when an asset has to be created for a token JAL has never seen (see _reward_asset).
_ERC20_DECIMALS = '0x313ce567'
_ERC20_NAME = '0x06fdde03'
_ERC20_SYMBOL = '0x95d89b41'

# The cap exists because the length word of a dynamic string comes from the answer itself, and an answer that isn't
# a string would otherwise be read as a request to decode megabytes.
_MAX_TOKEN_NAME = 128

# Decimals is a uint8, but no real token is anywhere near that: 18 is the usual value and 36 leaves generous room.
# An answer beyond this is not a token with very many decimal places, it is a call that returned something else.
_MAX_TOKEN_DECIMALS = 36


# ----------------------------------------------------------------------------------------------------------------------
# What every reading of an EVM chain needs before it can ask anything: which provider serves the chain, which contract
# an asset is on it, how to call a view and how to scale the bare integer that comes back.
# The protocols deployed on these chains are descendants of this class, each knows its own contracts.
class EvmReader(ChainReader):
    # The staking contracts whose boxes are read, as {location: addresses}. The address of an EVM box IS the contract
    # holding the position, and each protocol reports it in its own way, so the contract chooses the reader.
    box_contracts = {}

    def reads(self, box: JalStakingBox) -> bool:
        contracts = self.box_contracts.get(box.chain(), ())
        return bool(contracts and box.address()) and normalize_address(box.chain(), box.address()) in contracts

    # {location_id: EVM fetcher class}. The endpoint configuration is read off the fetchers rather than repeated here,
    # so a chain served by a different provider (Avalanche, on Routescan, with its own root and its own key) is
    # already right and cannot drift out of step with the fetcher that shares it.
    @staticmethod
    def evm_chains() -> dict:
        return {x.location_id: x for x in (EthereumFetcher, ArbitrumFetcher, AvalancheFetcher)}

    # What it takes to ask about a token on one chain, as (chain, contract, API key), or None if something is missing
    def _token_access(self, asset: JalAsset, location: int):
        chain = self.evm_chains().get(location)
        contract = self.contract_of(asset.id(), location)
        if chain is None or not contract:
            return None
        api_key = JalSettings().getStr(chain.api_key_setting).strip()
        if not api_key:
            logging.warning(self.tr("On-chain balance not read - the API key isn't set: ") + chain.api_name)
            return None
        return chain, contract, api_key

    # One 'eth_call' on a contract, as the hex word it answered with, or '' when it answered with anything else.
    #
    # A view that REVERTS answers with an 'error' object and no result at all, and telling that apart from a number
    # is not a formality here: an arithmetic underflow is how a stake.link view says the arguments it was given
    # don't match the state it holds, and reading such an answer as a quantity would invent one.
    def _eth_call(self, chain, contract: str, data: str, api_key: str) -> str:
        answer = self._get(chain.api_root, {"chainid": chain.chain_id, "module": "proxy", "action": "eth_call",
                                            "to": contract, "data": data, "tag": "latest", "apikey": api_key})
        self._log_refusal(chain, answer)
        result = answer.get('result') if isinstance(answer, dict) else None
        if not isinstance(result, str) or not result.startswith('0x') or len(result) < 3:
            return ''
        return result

    # Logs the provider's own reason when it refused a request (a rate limit, a bad key) instead of answering it
    def _log_refusal(self, chain, answer) -> None:
        if isinstance(answer, dict) and str(answer.get('status', '')) == '0' and isinstance(answer.get('result'), str):
            logging.warning(self.tr("Blockchain API refused the request: ") + f"{chain.api_name}: {answer['result']}")

    # Decimals of a token, asked of the contract once and remembered for good (AssetData.Decimals).
    #
    # A history endpoint reports the decimals beside every amount, which is why importing transfers never needed
    # this; a BALANCE answers with a bare integer and nothing else, so the scale has to come from somewhere and the
    # contract is the only authority on it. Asking on demand rather than recording it at import time is what makes
    # tokens JAL already holds work: a value written only by new imports would leave every existing position unable
    # to be read until it happened to move again.
    #
    # A value outside the plausible range is refused rather than stored. Decimals is a uint8 and an answer of, say,
    # 200 would not be a token with 200 decimal places - it would be a call that returned something else entirely,
    # and using it would divide a balance into nothing.
    def _token_decimals(self, asset: JalAsset, chain, contract: str, api_key: str):
        known = asset.decimals()
        if known is not None:
            return known
        decimals = self._contract_decimals(chain, contract, api_key, asset.symbol())
        if decimals is None:
            return None
        asset.set_decimals(decimals)
        return decimals

    # The same question asked of a token JAL has no asset for yet, which is the state every reward token starts in -
    # nothing can be remembered against an asset that doesn't exist, and the scale is needed before it is created.
    def _contract_decimals(self, chain, contract: str, api_key: str, symbol: str = ''):
        token = f"{symbol} ({contract})" if symbol else contract
        result = self._eth_call(chain, contract, _ERC20_DECIMALS, api_key)
        if not result:
            logging.warning(self.tr("Could not read the decimals of token ") + token)
            return None
        try:
            decimals = int(result, 16)
        except ValueError:
            logging.warning(self.tr("Unreadable decimals of token ") + token)
            return None
        if not 0 <= decimals <= _MAX_TOKEN_DECIMALS:
            logging.warning(self.tr("Implausible decimals of token ") + f"{token}: {decimals}")
            return None
        return decimals

    # The name a token calls itself, or '' when it won't say.
    #
    # It is asked once, when an asset has to be created for a token that has never been seen, and it earns its call:
    # a symbol is not unique and two different contracts sharing one are not a corner case. Aave's USDG receipt is
    # exactly that - '0x7c0477d0...' is "Aave Ethereum USDG" and '0xb0217f23...' is "Aave Ethereum USDG (wrapped)",
    # both answering 'aEthUSDG' - so an asset named after the symbol alone would be indistinguishable from the one
    # already in the database, while the two really are different tokens with different prices.
    def _token_name(self, chain, contract: str, api_key: str) -> str:
        return self._token_string(chain, contract, _ERC20_NAME, api_key)

    # The ticker a token calls itself by. Asked only where the source doesn't report one: an API answer carries the
    # symbol beside every reward, while a contract view answers with a bare integer and says nothing at all.
    def _token_symbol(self, chain, contract: str, api_key: str) -> str:
        return self._token_string(chain, contract, _ERC20_SYMBOL, api_key)

    # One of the string views of a token, decoded. Both are read the same way and both have the same two forms.
    def _token_string(self, chain, contract: str, selector: str, api_key: str) -> str:
        result = self._eth_call(chain, contract, selector, api_key)
        try:
            data = bytes.fromhex(result[2:]) if result else b''
        except ValueError:
            return ''
        # Old tokens answer with a bare bytes32 instead of a dynamic string, and both forms are in circulation
        if len(data) == 32:
            return data.rstrip(b'\0').decode('utf-8', 'ignore').strip()
        if len(data) < 64:
            return ''
        length = int.from_bytes(data[32:64], 'big')
        if not 0 < length <= _MAX_TOKEN_NAME or len(data) < 64 + length:
            return ''
        return data[64:64 + length].decode('utf-8', 'ignore').strip()

    # What one wallet really holds of one rebasing token, as (asset id, quantity), or None when it could not be read.
    def token_balance(self, account: JalAccount, asset: JalAsset):
        access = self._token_access(asset, account.chain())
        if access is None:
            return None
        chain, contract, api_key = access
        decimals = self._token_decimals(asset, chain, contract, api_key)
        if decimals is None:
            return None
        answer = self._get(chain.api_root, {"chainid": chain.chain_id, "module": "account", "action": "tokenbalance",
                                            "contractaddress": contract, "address": account.address(),
                                            "tag": "latest", "apikey": api_key})
        if not isinstance(answer, dict) or str(answer.get('status', '0')) != '1':
            self._log_refusal(chain, answer)
            logging.warning(self.tr("Could not read the balance of ") + f"{asset.symbol()} @ {account.name()}")
            return None
        try:
            return asset.id(), Decimal(str(answer['result'])) / (Decimal('10') ** decimals)
        except (DecimalException, ValueError, KeyError, TypeError):
            logging.warning(self.tr("Unreadable balance of ") + f"{asset.symbol()} @ {account.name()}")
            return None

    # The asset a reward is paid in and the scale of its amounts, as (asset, decimals) - created if JAL has never
    # seen the token and there is something to record. None when the token can't be read, or when nothing is owed in
    # a token JAL doesn't know.
    #
    # Creating it is the deliberate choice here, and it is the opposite of what the balance readers do - they
    # start from an asset the account already holds and refuse to invent one. A reward is different precisely because
    # the account holds NONE of it: refusing an unknown token would make the whole feature silent for exactly the
    # campaigns it exists to catch, which is a reward in a coin that has never arrived. What is left behind if the
    # campaign is never claimed is an asset with no operations and no quote - visible, harmless and removable.
    #
    # 'symbol' and 'decimals' are what the SOURCE said about the token, for a source that says anything at all: an
    # API reports both beside every reward, while a contract view answers with a bare integer. What is missing is
    # asked of the token itself, and only where it is really needed - a token JAL already knows carries its own
    # decimals, and a ticker is needed only to create one.
    def _reward_asset(self, chain, account: JalAccount, contract: str, api_key: str, symbol: str = '',
                      decimals: int = None, create: bool = True):
        location = account.chain()
        id_type = AssetLocation.address_id_of(location)
        if id_type is None:
            return None
        # A reported value is refused BEFORE anything is created: it would divide the reward into nothing, or into a
        # fortune, and an asset invented for a reward that is then thrown away would be left behind for no reason.
        if decimals is not None and not 0 <= decimals <= _MAX_TOKEN_DECIMALS:
            logging.warning(self.tr("Implausible decimals of token ") + f"{symbol}: {decimals}")
            return None
        address = normalize_address(location, contract)
        listing = JalSymbol.find_by_identifier(id_type, address)
        if listing.id():
            asset = listing.asset()
            if decimals is None:
                decimals = self._token_decimals(asset, chain, address, api_key)
                return (asset, decimals) if decimals is not None else None
            asset.set_decimals(decimals)   # a no-op when the token already has them - see set_decimals()
            return asset, decimals
        if not create:
            return None
        if decimals is None:
            decimals = self._contract_decimals(chain, address, api_key)
            if decimals is None:
                return None
        symbol = symbol or self._token_symbol(chain, address, api_key)
        if not symbol:
            logging.warning(self.tr("Couldn't read the ticker of a claimable reward token: ") + address)
            return None
        # The name comes from the contract rather than from the API, which reports only a ticker. Two different
        # tokens sharing a ticker is not a corner case - see _token_name() - and an asset named after the ticker
        # alone would be impossible to tell from the one already in the database.
        name = self._token_name(chain, address, api_key) or symbol
        logging.info(self.tr("New asset created for a claimable reward: ") + f"{name} ({address})")
        currency_id = JalAsset.listing_currency(account.currency(), location)
        if not currency_id:
            logging.warning(self.tr("The ledger has no currency this venue is quoted in: ") + symbol)
            return None
        creator = JalAssetCreator(PredefinedAsset.Crypto, name)
        if not creator.id():
            logging.warning(self.tr("Couldn't create an asset for a claimable reward: ") + symbol)
            return None
        symbol_id = creator.add_symbol(symbol, currency_id, location_id=location)
        creator.add_identifier(symbol_id, id_type, address)
        asset = creator.commit()
        asset.set_decimals(decimals)
        return asset, decimals
