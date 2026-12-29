import logging
from decimal import Decimal

from jal.data_import.statement import Statement_ImportError
from jal.db.helpers import remove_exponent
from jal.db.settings import JalSettings
from jal.db.token_blacklist import normalize_address
from jal.net.chain_fetchers.fetcher import ChainFetcher
from jal.net.web_request import WebRequest

# Etherscan moved to a single V2 endpoint that serves every chain it supports through one 'chainid' parameter and
# one API key. So every chain Etherscan serves shares this root and the same 'ApiKey_Etherscan' key; a chain it
# doesn't (Avalanche, which it serves on a paid tier only) is read from another provider offering the same
# 'module'/'action' surface - see the api_* class attributes below and avalanche.py.
_ETHERSCAN_API_ROOT = "https://api.etherscan.io/v2/api"
_WEI = Decimal('10') ** 18        # 1 coin = 10^18 wei, the unit every native amount is returned in
_NO_TRANSACTIONS = "No transactions found"   # status=0 message that means "empty history", not an error

# Upper end of the block window every 'account' query asks for - i.e. "no upper end at all". It has to stay above the
# height of EVERY chain this fetcher reads, and that is not a formality: the provider enforces 'endblock', and a value
# a chain has already passed closes the window BELOW the sync cursor. The query then answers
# _NO_TRANSACTIONS, which is indistinguishable from an exhausted history - so the fetch reports success, imports
# nothing and leaves the cursor where it was, silently, for as long as the account exists.
_MAX_BLOCK = 999999999999

_EXECUTION_REVERTED = 3            # JSON-RPC error code of an 'eth_call' the contract reverted


# ----------------------------------------------------------------------------------------------------------------------
# What an Etherscan-compatible API tells about an EVM wallet: reads its history, groups the records by transaction,
# answers calls to contracts and takes the values out of the records. Knows nothing of what a transaction means.
class EvmApi(ChainFetcher):
    chain_id = 0                  # Etherscan V2 'chainid' of this chain
    # Where the history is read from, and under which name a failure is reported. Etherscan's V2 API is the default
    # because it serves most of the chains JAL supports through one root and one key; a chain read from a different
    # provider overrides these three, and that provider's quirks belong to the subclass and must not leak back here.
    api_root = _ETHERSCAN_API_ROOT
    api_name = "Etherscan"
    api_key_setting = "ApiKey_Etherscan"
    # Result paging. 'page_size' is the 'offset' asked for and 'max_pages' bounds a runaway loop on an address with a
    # very long history - but their PRODUCT matters too: a provider may cap how deep a single query may be paged
    # (Routescan refuses page x offset above 10000), so a chain with such a cap sets both together. Running the
    # budget out costs no data, only another fetch - see _note_window_limit().
    page_size = 10000
    max_pages = 20

    def __init__(self):
        super().__init__()
        # Block from which this fetch could no longer read the history, see _note_window_limit(). None = it read
        # everything the chain had.
        self._window_limit = None

    def _api_key(self) -> str:
        key = JalSettings().getStr(self.api_key_setting).strip()
        if not key:
            raise Statement_ImportError(
                self.tr("API key isn't set - fill it in Settings/Preferences/Blockchain: ") + self.api_name)
        return key

    # The wallet address, lower-cased the way every EVM address is stored and the way Etherscan returns 'from'/'to',
    # so a direct string comparison decides the direction of a transfer.
    def _address(self) -> str:
        return normalize_address(self.location_id, self._account.address())

    def _norm(self, address: str) -> str:
        return normalize_address(self.location_id, address)

    # Executes one paged GET against an 'account' action and returns the 'result' list. Paging is by page number
    # (the API caps 'offset' at page_size), and a short page means the history is exhausted.
    def _get_pages(self, action: str, start_block: int) -> list:
        records = []
        for page in range(1, self.max_pages + 1):
            params = {"chainid": self.chain_id, "module": "account", "action": action,
                      "address": self._account.address(), "startblock": start_block, "endblock": _MAX_BLOCK,
                      "page": page, "offset": self.page_size, "sort": "asc", "apikey": self._api_key()}
            request = WebRequest(WebRequest.GET, self.api_root, params=params)
            self._wait_for(request)
            answer = request.json()
            if answer is None:
                raise Statement_ImportError(self.tr("Unexpected answer from the blockchain API: ")
                                            + f"{self.api_name}: {request.data()}")
            result = answer.get('result', [])
            # status=0 is both "no transactions" (an ordinary empty history) and a real error (a bad key, a rate
            # limit); the two are told apart by the message, since only the error carries a string result.
            if str(answer.get('status', '0')) != '1':
                if answer.get('message', '') == _NO_TRANSACTIONS:
                    break
                raise Statement_ImportError(self.tr("Blockchain API request failed: ")
                                            + f"{self.api_name}: {result or answer}")
            records += result
            self._report_page()
            if len(result) < self.page_size:
                break
        else:
            self._note_window_limit(action, records)
        return records

    # Called when an endpoint used up its whole page budget while its pages were still full: whatever comes after the
    # last record it returned could not be read in THIS fetch, because the provider caps how deep one query may be
    # paged and/or because max_pages stopped the loop.
    #
    # Nothing is lost by that - the cap is per query and 'startblock' opens a fresh window, so the next fetch reads on
    # from where this one stopped. What WOULD lose data is letting the cursor past the point where reading stopped:
    # the three endpoints are paged independently and run out at different blocks, and a cursor taken from the one
    # that reached furthest would jump over records another one never delivered, never to be asked for again. So the
    # lowest block at which any endpoint stopped is remembered and _fetch() imports strictly below it.
    #
    # That block is itself the limit rather than the one after it: reading stopped in the middle of it, so part of it
    # may be missing. (A single block holding a whole budget's worth of records for one address would therefore make
    # no progress at all - it is logged as the incomplete fetch it is, and no cursor is stored.)
    def _note_window_limit(self, action: str, records: list) -> None:
        logging.warning(self.tr("Too many pages returned, the rest is left for the next fetch: ")
                        + f"{self.api_name}/{action}")
        if not records:
            return
        block = self._block_of(records[-1])
        self._window_limit = block if self._window_limit is None else min(self._window_limit, block)

    # Drops the transactions at or above the block where reading stopped (see _note_window_limit), so that the cursor
    # this fetch returns can never point past a transaction it hasn't seen. They are reported as skipped rather than
    # dropped silently, and the next fetch starts at exactly that block.
    def _within_window(self, transactions: list) -> list:
        if self._window_limit is None:
            return transactions
        kept = []
        for tx in transactions:
            if tx['block'] < self._window_limit:
                kept.append(tx)
            else:
                self._skip(self.tr("beyond what one fetch can read - it will be fetched next time"), tx['hash'],
                           tx['timestamp'], self._transaction_details(tx))
        return kept

    # Groups the three endpoints' records by transaction hash and returns them ordered by (block, position-in-block),
    # so classification sees whole transactions in the exact order they were mined.
    def _group_by_transaction(self, native: list, tokens: list, internal: list) -> list:
        transactions = {}

        def bucket(record: dict, leg: str) -> None:
            tx_hash = record.get('hash', '')
            tx = transactions.get(tx_hash)
            if tx is None:
                tx = {'hash': tx_hash, 'block': self._block_of(record), 'order': self._index_of(record),
                      'timestamp': self._timestamp_of(record), 'native': [], 'tokens': [], 'internal': []}
                transactions[tx_hash] = tx
            tx[leg].append(record)

        for record in native:
            bucket(record, 'native')
        for record in tokens:
            bucket(record, 'tokens')
        for record in internal:
            bucket(record, 'internal')
        return sorted(transactions.values(), key=lambda t: (t['block'], t['order'], t['hash']))

    # One 'eth_call' on a contract: the hex it answered with, '' when the call reverted. Any other answer (a rate
    # limit, a bad key) stops the fetch - read as "no" it would leave an aToken unmarked in silence.
    def _eth_call(self, contract: str, data: str) -> str:
        params = {"chainid": self.chain_id, "module": "proxy", "action": "eth_call", "to": contract, "data": data,
                  "tag": "latest", "apikey": self._api_key()}
        request = WebRequest(WebRequest.GET, self.api_root, params=params)
        self._wait_for(request)
        answer = request.json()
        if isinstance(answer, dict):
            result, error = answer.get('result'), answer.get('error')
            if isinstance(result, str) and result.startswith('0x'):
                return result
            if isinstance(error, dict) and error.get('code') == _EXECUTION_REVERTED:
                return ''
        raise Statement_ImportError(self.tr("Blockchain API request failed: ") + f"{self.api_name}: {answer}")

    # Logs of a transaction's receipt; an unreadable answer stops the fetch, as a failed 'eth_call' does
    def _receipt_logs(self, tx_hash: str) -> list:
        params = {"chainid": self.chain_id, "module": "proxy", "action": "eth_getTransactionReceipt",
                  "txhash": tx_hash, "apikey": self._api_key()}
        request = WebRequest(WebRequest.GET, self.api_root, params=params)
        self._wait_for(request)
        answer = request.json()
        result = answer.get('result') if isinstance(answer, dict) else None
        if isinstance(result, dict) and isinstance(result.get('logs'), list):
            return result['logs']
        raise Statement_ImportError(self.tr("Blockchain API request failed: ") + f"{self.api_name}: {answer}")

    # The wallet's own top-level record of the transaction (from == wallet), or None when the wallet only received or
    # was merely named by an event it never signed. Its presence is what "the wallet initiated this" means, and it
    # carries the gas, the interacted-with contract ('to') and the method selector.
    def _own_record(self, tx: dict):
        for record in tx['native']:
            if self._norm(record.get('from', '')) == self._address():
                return record
        return None

    # Gas the wallet paid for a transaction it initiated: gasUsed * gasPrice, in the native coin.
    def _gas_of(self, record: dict) -> Decimal:
        try:
            return Decimal(record.get('gasUsed', '0')) * Decimal(record.get('gasPrice', '0')) / _WEI
        except (ArithmeticError, TypeError):
            return Decimal('0')

    def _wei(self, value) -> Decimal:
        try:
            return Decimal(value) / _WEI
        except (ArithmeticError, TypeError):
            return Decimal('0')

    # Signed native amount of a single txlist/internal record for the wallet (+ received, - sent, 0 if unrelated or
    # reverted). Dust is not judged per record - several tiny legs of one transaction could net into a real amount,
    # or vice versa - the net total _wallet_deltas() builds from these is what _extract_native_dust() judges.
    def _native_signed_amount(self, record: dict) -> Decimal:
        if record.get('isError', '0') == '1':
            return Decimal('0')
        amount = self._wei(record.get('value', '0'))
        if amount <= Decimal('0'):
            return Decimal('0')
        address = self._address()
        if self._norm(record.get('to', '')) == address:
            return amount
        if self._norm(record.get('from', '')) == address:
            return -amount
        return Decimal('0')

    # The quantity a token record moved, or None (and a skip noted) when it states none that can be used
    def _token_amount(self, record: dict):
        tx_hash = record.get('hash', '')
        try:
            decimals = int(record.get('tokenDecimal', '0'))
            amount = Decimal(record.get('value', '0')) / (Decimal('10') ** decimals)
        except (ValueError, ArithmeticError):
            self._skip(self.tr("token transfer with an unreadable amount"), tx_hash,
                       self._timestamp_of(record), self._token_details(record))
            return None
        if amount <= Decimal('0'):
            self._skip(self.tr("zero-amount token transfer"), tx_hash, self._timestamp_of(record),
                       self._token_details(record))
            return None
        return amount

    def _index_of(self, record: dict) -> int:
        try:
            return int(record.get('transactionIndex', 0))
        except (TypeError, ValueError):
            return 0

    def _block_of(self, record: dict) -> int:
        try:
            return int(record.get('blockNumber', 0))
        except (TypeError, ValueError):
            return 0

    def _timestamp_of(self, record: dict) -> int:
        try:
            return int(record.get('timeStamp', 0))    # Etherscan reports the seconds of true UTC that JAL stores
        except (TypeError, ValueError):
            return 0

    # The method name out of the signature the provider decoded from the contract's ABI ("supply(address asset, ...)"
    # -> "supply"), or '' when the contract isn't verified. Accepted only as the identifier it has to be: the field
    # is free text from outside, and it goes into a note and decides an event.
    def _method_name(self, record: dict) -> str:
        name = (record.get('functionName') or '').split('(')[0].strip()
        return name if name.isascii() and name.isidentifier() else ''

    # The far side of a record: whichever of its two addresses is not the wallet being fetched
    def _counterparty_of(self, record: dict) -> str:
        sender, receiver = record.get('from', ''), record.get('to', '')
        return sender if self._norm(receiver) == self._address() else receiver

    # What a skipped token record was, for the log: "<amount> <symbol>, <sender> → <receiver>"
    @staticmethod
    def _token_details(record: dict, amount: Decimal = None) -> str:
        token = record.get('tokenSymbol', '')
        if amount is not None:
            token = f"{remove_exponent(amount)} {token}"
        return f"{token}, {record.get('from', '')} → {record.get('to', '')}"

    # The same for a whole transaction: the called function, if any, and the addresses of its first record
    def _transaction_details(self, tx: dict) -> str:
        record = self._own_record(tx) or (tx['native'] + tx['tokens'] + tx['internal'])[0]
        called = (record.get('functionName') or '').split('(')[0]
        return ', '.join(filter(None, [called, f"{record.get('from', '')} → {record.get('to', '')}"]))
