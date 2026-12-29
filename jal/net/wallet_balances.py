import json
import logging
from dataclasses import dataclass
from decimal import Decimal, DecimalException

from PySide6.QtWidgets import QApplication
from bip_utils import SS58Decoder

from jal.constants import AccountData, AssetLocation, Setup
from jal.db.account import JalAccount
from jal.db.asset import JalAsset
from jal.db.db import JalDB
from jal.db.helpers import now_ts, remove_exponent
from jal.db.settings import JalSettings
from jal.db.staking import JalStakingBox
from jal.db.symbol import JalSymbol
from jal.net.chain_balances import ChainBalanceReader
from jal.net.chain_fetchers.cardano_keys import stake_address
from jal.net.chain_fetchers.near import RPC_URL as NEAR_RPC_URL
from jal.net.chain_fetchers.polkadot import PolkadotFetcher, RPC_URL as DOT_RPC_URL, SYSTEM_ACCOUNT
from jal.net.web_request import WebRequest

NATIVE = ''     # stands for the address of a native coin, which has none

# Multicall3 has one address on every EVM chain: https://www.multicall3.com
_MULTICALL = '0xcA11bde05977b3631167028862bE2a173976CA11'
_AGGREGATE3 = '0x82ad56cb'          # aggregate3((address target, bool allowFailure, bytes callData)[])
_GET_ETH_BALANCE = '0x4d2301cc'     # getEthBalance(address)
_BALANCE_OF = '0x70a08231'          # balanceOf(address)
_CALLS_PER_REQUEST = 7              # the call travels in the URL, and Etherscan refuses a long one
_EVM_ATTEMPTS = 3                   # the rate limit is answered with a refusal, not with HTTP 429
_WORD = 32

_SOL_RPC_URL = "https://mainnet.helius-rpc.com/"
_SOL_TOKEN_PROGRAMS = ('TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA', 'TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb')
_TRON_API = "https://api.trongrid.io"
_ESPLORA_API = "https://mempool.space/api"
_KOIOS_ACCOUNT_INFO = "https://api.koios.rest/api/v1/account_info"
_HL_API_URL = "https://api.hyperliquid.xyz/info"
_DOT_FREE_BALANCE = slice(16, 32)   # AccountInfo: four u32 counters, then the free balance as u128


def _word(value: int) -> str:
    return f"{value:064x}"


# Call data of aggregate3() for [(contract, call data)], every call being allowed to fail
def encode_multicall(calls: list) -> str:
    offsets, entries = '', ''
    for contract, data in calls:
        data = data.removeprefix('0x')
        offsets += _word(_WORD * len(calls) + len(entries) // 2)
        padding = '0' * (-len(data) % (2 * _WORD))
        entries += _word(int(contract, 16)) + _word(1) + _word(3 * _WORD) + _word(len(data) // 2) + data + padding
    return _AGGREGATE3 + _word(_WORD) + _word(len(calls)) + offsets + entries


# Numbers returned by the calls of aggregate3(), None for a call that failed. ValueError if the answer is malformed.
def decode_multicall(answer: str) -> list:
    data = bytes.fromhex(answer.removeprefix('0x'))

    def number(position: int) -> int:
        if position + _WORD > len(data):
            raise ValueError("Truncated answer")
        return int.from_bytes(data[position:position + _WORD], 'big')

    start = number(0)
    count = number(start)
    start += _WORD
    results = []
    for i in range(count):
        entry = start + number(start + i * _WORD)
        content = entry + number(entry + _WORD)
        results.append(number(content + _WORD) if number(entry) and number(content) == _WORD else None)
    return results


# ----------------------------------------------------------------------------------------------------------------------
# Reads what a wallet holds on its blockchain at this moment
class WalletBalanceReader(ChainBalanceReader):
    # No text is translated here: tr() of the base class looks it up in the base class' own context

    # Balances of a wallet as {address of the token: amount}, for the given {address of the token: JalAsset}.
    # A balance that couldn't be read is absent - it is never reported as zero.
    def read(self, account: JalAccount, assets: dict) -> dict:
        chain = account.chain()
        if chain in self._evm_chains():
            return self._evm(account, assets)
        reader = {AssetLocation.SOL_BLOCKCHAIN: self._solana, AssetLocation.TRX_BLOCKCHAIN: self._tron,
                  AssetLocation.BTC_BLOCKCHAIN: self._bitcoin, AssetLocation.ADA_BLOCKCHAIN: self._cardano,
                  AssetLocation.NEAR_BLOCKCHAIN: self._near, AssetLocation.DOT_BLOCKCHAIN: self._polkadot,
                  AssetLocation.HL_BLOCKCHAIN: self._hyperliquid}.get(chain)
        if reader is None:
            return {}
        try:
            balances = reader(account, assets)
        except (LookupError, TypeError, ValueError, AttributeError, DecimalException):   # not the expected answer
            logging.debug(f"Unreadable balance of account {account.id()}", exc_info=True)
            return {}
        return {x: balances[x] for x in assets if x in balances}

    def _evm(self, account: JalAccount, assets: dict) -> dict:
        chain = self._evm_chains()[account.chain()]
        key = JalSettings().getStr(chain.api_key_setting).strip()
        owner = _word(int(account.address(), 16))
        scales = {x: 18 if x == NATIVE else self._token_decimals(asset, chain, x, key) for x, asset in assets.items()}
        asked = [x for x in assets if scales[x] is not None]
        balances = {}
        for i in range(0, len(asked), _CALLS_PER_REQUEST):
            batch = asked[i:i + _CALLS_PER_REQUEST]
            data = encode_multicall([(_MULTICALL, _GET_ETH_BALANCE + owner) if x == NATIVE else (x, _BALANCE_OF + owner)
                                     for x in batch])
            for _ in range(_EVM_ATTEMPTS):
                answer = self._eth_call(chain, _MULTICALL, data, key)
                if answer:
                    break
            try:
                amounts = decode_multicall(answer)
            except ValueError:
                continue
            if len(amounts) == len(batch):
                balances.update({x: Decimal(amount).scaleb(-scales[x])
                                 for x, amount in zip(batch, amounts) if amount is not None})
        return balances

    def _solana(self, account: JalAccount, assets: dict) -> dict:
        url = f"{_SOL_RPC_URL}?api-key={JalSettings().getStr('ApiKey_Helius').strip()}"

        def ask(method: str, params: list):
            return self._post(url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})['result']['value']

        balances = {x: Decimal('0') for x in assets}
        balances[NATIVE] = Decimal(ask("getBalance", [account.address()])).scaleb(-9)
        if set(assets) == {NATIVE}:
            return balances
        for program in _SOL_TOKEN_PROGRAMS:
            for entry in ask("getTokenAccountsByOwner",
                             [account.address(), {"programId": program}, {"encoding": "jsonParsed"}]):
                token = entry['account']['data']['parsed']['info']
                amount = Decimal(token['tokenAmount']['uiAmountString'])
                balances[token['mint']] = balances.get(token['mint'], Decimal('0')) + amount
        return balances

    def _tron(self, account: JalAccount, assets: dict) -> dict:
        found = self._tron_request(WebRequest.GET, f"/v1/accounts/{account.address()}", {})['data']
        if not found:     # an address that never received TRX isn't listed, though it may hold tokens
            return {NATIVE: Decimal('0')}
        balances = {NATIVE: Decimal(found[0].get('balance', 0)).scaleb(-6)}
        amounts = {token: amount for entry in found[0].get('trc20', []) for token, amount in entry.items()}
        for token, asset in assets.items():
            if token == NATIVE:
                continue
            decimals = self._tron_decimals(asset, token, account.address())
            if decimals is not None:
                balances[token] = Decimal(amounts.get(token, 0)).scaleb(-decimals)
        return balances

    def _tron_request(self, method, endpoint: str, params: dict):
        key = JalSettings().getStr('ApiKey_TronGrid').strip()
        request = WebRequest(method, _TRON_API + endpoint, params=params, headers={"TRON-PRO-API-KEY": key})
        WebRequest.wait_for(request, self._cancelled)
        return json.loads(request.data(), parse_float=Decimal)

    def _tron_decimals(self, asset: JalAsset, token: str, address: str):
        if asset.decimals() is None:
            answer = self._tron_request(WebRequest.POST_JSON, "/wallet/triggerconstantcontract",
                                        {"owner_address": address, "contract_address": token,
                                         "function_selector": "decimals()", "visible": True})
            result = answer.get('constant_result') or ['']
            if len(result[0]) != 2 * _WORD or int(result[0], 16) > 36:
                return None
            asset.set_decimals(int(result[0], 16))
        return asset.decimals()

    # The addresses are those the fetch found in use: the extended key itself never leaves the computer
    def _bitcoin(self, account: JalAccount, _assets: dict) -> dict:
        addresses = json.loads(account.get_data(AccountData.SyncCursor))['addresses']
        satoshi = 0
        for address in addresses:
            stats = self._get(f"{_ESPLORA_API}/address/{address}", {})['chain_stats']   # confirmed only, as the fetch
            satoshi += int(stats['funded_txo_sum']) - int(stats['spent_txo_sum'])
        return {NATIVE: Decimal(satoshi).scaleb(-8)}

    def _cardano(self, account: JalAccount, _assets: dict) -> dict:
        address = stake_address(account.address())
        answer = self._post(_KOIOS_ACCOUNT_INFO, {"_stake_addresses": [address]})
        if answer == []:     # a stake address that was never used
            return {NATIVE: Decimal('0')}
        return {NATIVE: Decimal(answer[0]['utxo']).scaleb(-6)}

    def _near(self, account: JalAccount, _assets: dict) -> dict:
        answer = self._post(NEAR_RPC_URL, {"jsonrpc": "2.0", "id": "jal", "method": "query",
                                           "params": {"request_type": "view_account", "finality": "final",
                                                      "account_id": account.address()}})
        return {NATIVE: Decimal(answer['result']['amount']).scaleb(-24)}

    # The free balance only: a pool bond is held in 'reserved', and the fetch books it into the pool's box
    def _polkadot(self, account: JalAccount, _assets: dict) -> dict:
        public_key = SS58Decoder.Decode(account.address())[1]
        key = "0x" + SYSTEM_ACCOUNT + PolkadotFetcher._blake2_128_concat(public_key)
        answer = self._post(DOT_RPC_URL, {"jsonrpc": "2.0", "id": 1, "method": "state_getStorage",
                                          "params": [key]})['result']     # absent if the node reports an error
        if answer is None:    # the chain keeps no record of an empty account
            return {NATIVE: Decimal('0')}
        free = bytes.fromhex(answer.removeprefix('0x'))[_DOT_FREE_BALANCE]
        if len(free) != 16:
            return {}
        return {NATIVE: Decimal(int.from_bytes(free, 'little')).scaleb(-10)}

    # Tokens are matched by their id: a ticker isn't unique on Hyperliquid
    def _hyperliquid(self, account: JalAccount, assets: dict) -> dict:
        listed = {x['index']: x['tokenId'].lower() for x in self._post(_HL_API_URL, {"type": "spotMeta"})['tokens']}
        held = self._post(_HL_API_URL, {"type": "spotClearinghouseState", "user": account.address()})['balances']
        amounts = {listed[x['token']]: Decimal(str(x['total'])) for x in held}
        return {x: amounts.get(x.lower(), Decimal('0')) for x in assets if x != NATIVE}


# ----------------------------------------------------------------------------------------------------------------------
# One asset that JAL and the blockchain see differently
@dataclass
class BalanceMismatch:
    account: str
    symbol: str
    booked: Decimal
    chain: Decimal


# ----------------------------------------------------------------------------------------------------------------------
# Compares the wallets that were just fetched, and the staking boxes filled from them, with the blockchain. An account
# is reconciled if everything it holds agrees; otherwise the differences are kept with it, to be shown in Balances.
#
# Tokens that only the chain knows about are ignored: they are the spam that the import has filtered out.
class WalletBalanceCheck(JalDB):
    def __init__(self, cancelled=None):
        super().__init__()
        self._reader = WalletBalanceReader(cancelled)
        self._reader._idle_rewards = {}     # filled by the readers of staking boxes

    def tr(self, text):
        return QApplication.translate("WalletBalanceCheck", text)

    # Checks the wallets given as [(JalAccount, dust threshold of its native coin)] and returns the differences.
    # 'progress' is called with the number of wallets done and their total.
    def run(self, wallets: list, progress=None) -> list:
        mismatches = []
        for i, (wallet, dust) in enumerate(wallets):
            if progress is not None:
                progress(i, len(wallets))
            wallet = JalAccount(wallet.id())
            mismatches += self._check(wallet, lambda now: self._compare_wallet(wallet, dust, now))
            for box in JalStakingBox.get_boxes(now_ts()):
                source = self._reader._wallet_of_box(box)
                if source is not None and source.id() == wallet.id():
                    mismatches += self._check(box.account(), lambda now: self._compare_box(box, now))
        return mismatches

    # 'compare' returns the list of differences, or None if the balances couldn't be compared
    def _check(self, account: JalAccount, compare) -> list:
        now = now_ts()
        if not self._ledger_is_complete(account, now):
            logging.warning(self.tr("Balance isn't compared with the blockchain, the ledger isn't complete: ")
                            + account.name())
            return []
        mismatches = compare(now)
        if mismatches is None:
            return []
        if mismatches:
            assets = [[x.symbol, f"{remove_exponent(x.booked):f}", f"{remove_exponent(x.chain):f}"] for x in mismatches]
            account.set_data(AccountData.BalanceCheck, json.dumps({'timestamp': now, 'assets': assets}))
            return mismatches
        if account.get_data(AccountData.BalanceCheck) is not None:
            account.set_data(AccountData.BalanceCheck, None)
        account.reconcile(now)
        logging.info(self.tr("Balance agrees with the blockchain: ") + account.name())
        return []

    # A ledger that stopped at an operation it can't process knows nothing about the later ones
    def _ledger_is_complete(self, account: JalAccount, timestamp: int) -> bool:
        return not self._read("SELECT COUNT(*) FROM ledger_sequence WHERE account_id=:account_id AND timestamp<=:now "
                              "AND timestamp>(SELECT COALESCE(ledger_frontier, 0) FROM frontier)",
                              [(":account_id", account.id()), (":now", timestamp)])

    def _compare_wallet(self, wallet: JalAccount, dust: Decimal, now: int):
        assets, booked, unknown = {}, {}, []
        native = AssetLocation.native_ticker_of(wallet.chain())
        for holding in wallet.assets_list(now):
            address = self._address_of(wallet, holding['asset'])
            if address is None or address in assets:
                unknown.append(holding['asset'].symbol(wallet.currency()))
                continue
            assets[address] = holding['asset']
            booked[address] = holding['amount']
        if wallet.chain() != AssetLocation.HL_BLOCKCHAIN and NATIVE not in assets:   # HYPE is a token with an id
            assets[NATIVE], booked[NATIVE] = None, Decimal('0')
        chain = self._reader.read(wallet, assets)
        mismatches = []
        for address, asset in assets.items():
            symbol = native if address == NATIVE else asset.symbol(wallet.currency())
            if address not in chain:
                unknown.append(symbol)
                continue
            # The import leaves out the native coin received as dust, so that much may be missing from the books
            spare = dust if address == NATIVE else Decimal('0')
            if not self._agree(wallet, booked[address], chain[address], spare, asset is not None and asset.rebasing()):
                mismatches.append(BalanceMismatch(wallet.name(), symbol, booked[address], chain[address]))
        if unknown:
            logging.warning(self.tr("Balance on the blockchain couldn't be read: ")
                            + f"{wallet.name()} - {', '.join(unknown)}")
        return mismatches if mismatches or not unknown else None

    def _compare_box(self, box: JalStakingBox, now: int):
        reader = self._reader._box_readers().get(box.chain())
        measurement = reader(box, now) if reader is not None else None
        if measurement is None:
            return None
        asset_id, amount = measurement
        account = box.account()
        booked = account.get_asset_amount(now, asset_id)
        if self._agree(account, booked, amount, Decimal('0'), True):
            return []
        return [BalanceMismatch(account.name(), JalAsset(asset_id).symbol(account.currency()), booked, amount)]

    # Address of an asset on the chain of the wallet, NATIVE for the native coin, None if JAL doesn't know it
    def _address_of(self, wallet: JalAccount, asset: JalAsset):
        address = self._reader._contract_of(asset.id(), wallet.chain())
        if address:
            return address
        listing = JalSymbol(asset.listing_id(currency=wallet.currency(), location=wallet.chain()))
        if listing.location() == wallet.chain() and AssetLocation.is_native_coin(wallet.chain(), listing.symbol()):
            return NATIVE
        return None

    # The books are rounded to the precision of the account. The chain may hold up to 'spare' more, or any amount more
    # if the asset 'grows' by itself - and a crumb less, as transfers of such an asset are rounded.
    @staticmethod
    def _agree(account: JalAccount, booked: Decimal, chain: Decimal, spare: Decimal, grows: bool) -> bool:
        excess = chain - booked
        tolerance = Decimal('1').scaleb(-account.precision())
        if grows:
            return excess >= -max(tolerance, abs(booked) * Decimal(Setup.REBASE_RESIDUE_TOLERANCE))
        return -tolerance <= excess <= max(tolerance, spare)

    # A difference as a line of text
    def describe(self, mismatch: BalanceMismatch) -> str:
        return (f"{mismatch.account} / {mismatch.symbol}: {remove_exponent(mismatch.booked):f} " + self.tr("in JAL")
                + f", {remove_exponent(mismatch.chain):f} " + self.tr("on the blockchain"))
