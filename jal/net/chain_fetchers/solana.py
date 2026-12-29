import json
import logging
from decimal import Decimal
from collections import defaultdict

from PySide6.QtCore import QT_TRANSLATE_NOOP

from jal.constants import AssetLocation, AccountData
from jal.data_import.statement import Statement_ImportError, JSF
from jal.data_import.token_filter import TokenCandidate
from jal.db.helpers import remove_exponent
from jal.db.db import JalDB
from jal.db.settings import JalSettings
from jal.db.settings_registry import SettingsRegistry, SettingDescriptor
from jal.db.staking import JalStakingBox
from jal.db.symbol import JalSymbol
from jal.db.token_blacklist import is_solana_address
from jal.net import jupiter
from jal.net.chain_fetchers.fetcher import ChainFetcher
from jal.db.protocols import ProtocolCategory, protocol_category, protocol_name
from jal.net.token_lists import TokenListProvider
from jal.net.web_request import WebRequest

JAL_FETCHER_CLASS = "SolanaFetcher"

# Helius 'Enhanced Transactions' returns whole transactions already parsed and enriched, unlike the raw JSON-RPC of a
# plain Solana node - one record per transaction, with every account's balance change resolved. The free plan covers
# 1M credits a month, far beyond what a personal wallet needs.
_API_ROOT = "https://api.helius.xyz/v0/addresses"
_PAGE_SIZE = 100                   # Maximum 'limit' the API accepts
_PARSE_URL = "https://api.helius.xyz/v0/transactions"     # the same records by signature, up to _PAGE_SIZE at once
_RPC_URL = "https://mainnet.helius-rpc.com/"              # plain node methods, under the same key
_RPC_PAGE_SIZE = 1000              # Maximum 'limit' of getSignaturesForAddress
_MAX_PAGES = 100                   # Stops a runaway paging loop on an address with a very long history
_LAMPORTS = Decimal('10') ** 9     # 1 SOL = 10^9 lamports, the unit every native amount is returned in

# The native staking program. Its address is quoted from this project's own fetched history rather than from memory,
# the way every registry address is.
_STAKE_PROGRAM = 'Stake11111111111111111111111111111111111111'

# Helius' semantic labels for what the stake program did. They are used ONLY inside a transaction already proven to
# invoke the stake program, and only to tell its three shapes apart - never to decide what an operation is. The
# transaction's own balance changes decide that; see the note on _classify_transaction.
_STAKE_DEPOSIT = 'STAKE_SOL'         # lamports move from the wallet into a stake account
_STAKE_DEACTIVATE = 'UNSTAKE_SOL'    # the stake stops earning; nothing moves
# The stake program instruction that is, named untranslated the way every other chain's calls are noted
_STAKE_DEACTIVATE_CALL = 'deactivate()'
_STAKE_WITHDRAW = 'WITHDRAW'         # lamports move from a stake account back to the wallet

# SPL Token and Token-2022 programs, and the base58 'data' of the two one-byte instructions that pay a token account's
# lamports out to a destination: CloseAccount (9) and WithdrawExcessLamports (38)
_TOKEN_PROGRAMS = ('TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA', 'TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb')
_RENT_RELEASES = ('A', 'f')
_ATA_PROGRAM = 'ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL'   # creates token accounts: [payer, account, ...]
# Settles jup.ag RFQ fills (JupiterZ), usually paid for by the market maker: accounts = [taker, maker, ...]
_ORDER_ENGINE = '61DFfeTKM7trxYcPQCM78bJ794ddZprZpAwAnLiwTpYH'
_WRAPPED_SOL = 'So11111111111111111111111111111111111111112'   # the mint of wrapped SOL (wSOL)


# Raised for a transaction whose shape this fetcher does not (yet) support. It stops the import at that transaction
# instead of guessing - see _fetch for the halt-and-checkpoint that keeps every earlier transaction and re-tries
# this one on the next fetch. Mirrors evm.py's _HaltImport.
class _HaltImport(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# ----------------------------------------------------------------------------------------------------------------------
# Fetches the transaction history of a Solana wallet from Helius and turns it into JSF.
#
# Helius labels every transaction with a semantic 'type' (TRANSFER, SWAP, STAKE_SOL, ...) and a 'source' (JUPITER,
# MAYAN_SWIFT_BRIDGE, ...). Those labels are NOT what this fetcher classifies on, because they describe what the
# transaction did as a whole and not what it did to this wallet - a Jupiter swap routed past the wallet arrives as
# type 'UNKNOWN', a token that lands in a newly created account as 'INITIALIZE_ACCOUNT', and a bridge delivery as
# 'SETTLE'. What is authoritative is the same thing evm.py classifies on: the wallet's own NET BALANCE CHANGE across
# the transaction, taken from 'accountData' (its native balance, plus every token account it owns). A transaction
# that moves nothing of the wallet's is skipped no matter how interesting its label is.
#
# Solana makes two things easier than EVM does. The fee is charged to a named 'feePayer', so gas is attributed to the
# wallet only when the wallet really paid it; and one API record is one complete transaction, so a halt rolls back a
# single transaction rather than a whole block.
class SolanaFetcher(ChainFetcher):
    location_id = AssetLocation.SOL_BLOCKCHAIN
    native_symbol = 'SOL'
    native_name = "Solana"
    display_symbol = 'SOL'
    icon_name = 'solana.png'
    native_dust_threshold = '0.00001'

    def __init__(self):
        super().__init__()
        self.name = self.tr("&Solana")
        self._lists = TokenListProvider()
        self._new_cursor = ''
        self._boxes = {}         # {address: JalStakingBox} of this chain, loaded by _fetch
        self._new_vault = ''     # address of the order vault whose box is created by this import, see _box_new_vault()
        self._vaults = {}        # {address: cursor} of the order vaults whose own history was read by this fetch
        self._stakes = None      # {stake account address: amount staked}, loaded by _fetch - see _process_stake

    # ------------------------------------------------------------------------------------------------------------------
    def _api_key(self) -> str:
        key = JalSettings().getStr("ApiKey_Helius").strip()
        if not key:
            raise Statement_ImportError(
                self.tr("Helius API key isn't set - fill it in Settings/Preferences/Blockchain"))
        return key

    # Reads the wallet's history newest-first and returns it in chronological order. Paging is by 'before' (the
    # signature to continue from), and 'until' stops at the last transaction of the previous fetch, so only what is
    # new is downloaded. Solana has no block-number cursor to compare against - a signature is the only position the
    # API accepts - which is why the cursor is a signature.
    def _get_transactions(self, until: str) -> list:
        records = self._history_of(self._account.address(), until)
        failed = self._failed_transactions(until)
        if failed:
            records = sorted(records + failed, key=lambda tx: (tx.get('timestamp', 0), tx.get('slot', 0)))
        return records

    # Failed transactions the wallet paid for: they burn gas, but the history of Helius omits them. An unreadable answer
    # stops the fetch, otherwise the cursor would pass them and their gas would be lost silently.
    def _failed_transactions(self, until: str) -> list:
        failed = self._failed_signatures(until)
        records = []
        for i in range(0, len(failed), _PAGE_SIZE):
            batch = failed[i:i + _PAGE_SIZE]
            answer = self._post(_PARSE_URL, {"transactions": batch})
            if not isinstance(answer, list) or {x.get('signature', '') for x in answer} != set(batch):
                raise Statement_ImportError(self.tr("Can't read failed transactions from Helius: ") + f"{answer}")
            records += answer
        return [x for x in records if x.get('feePayer', '') == self._account.address()]

    def _failed_signatures(self, until: str) -> list:
        failed = []
        # 'confirmed': a finalized list may lag behind the history and miss a failure that the cursor then passes
        options = {"limit": _RPC_PAGE_SIZE, "commitment": "confirmed"}
        if until:
            options['until'] = until
        for _ in range(_MAX_PAGES):
            answer = self._rpc("getSignaturesForAddress", [self._account.address(), options])
            page = answer.get('result') if isinstance(answer, dict) else None
            if not isinstance(page, list):
                raise Statement_ImportError(self.tr("Can't read failed transactions from Helius: ") + f"{answer}")
            failed += [x['signature'] for x in page if x.get('err')]
            if len(page) < _RPC_PAGE_SIZE:
                break
            options = options | {'before': page[-1]['signature']}
        else:
            logging.warning(self.tr("Too many pages returned by Helius, the history may be incomplete"))
        return failed

    # SOL balance of every account of the transaction right after it, as {address: amount}
    def _balances_after(self, signature: str) -> dict:
        answer = self._rpc("getTransaction", [signature, {"encoding": "jsonParsed", "commitment": "confirmed",
                                                          "maxSupportedTransactionVersion": 1}])
        try:
            keys = [x['pubkey'] for x in answer['result']['transaction']['message']['accountKeys']]
            return {key: self._lamports(x) for key, x in zip(keys, answer['result']['meta']['postBalances'], strict=True)}
        except (KeyError, TypeError, ValueError):
            raise Statement_ImportError(self.tr("Can't read a staking transaction from Helius: ") + f"{answer}")

    def _rpc(self, method: str, params: list):
        return self._post(_RPC_URL, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})

    # JSON answer of a Helius POST request, None if it is unreadable
    def _post(self, url: str, body: dict):
        request = WebRequest(WebRequest.POST_JSON, f"{url}?api-key={self._api_key()}", params=body)
        self._wait_for(request)
        return request.json()

    def _history_of(self, address: str, until: str) -> list:
        records = []
        before = ''
        for _ in range(_MAX_PAGES):
            params = {"api-key": self._api_key(), "limit": _PAGE_SIZE}
            if before:
                params['before'] = before
            if until:
                params['until'] = until
            request = WebRequest(WebRequest.GET, f"{_API_ROOT}/{address}/transactions", params=params)
            self._wait_for(request)
            answer = request.json()
            if answer is None:
                raise Statement_ImportError(self.tr("Unexpected answer from Helius: ") + f"{request.data()}")
            # An error is reported as an object with a message, a successful call always returns a list
            if isinstance(answer, dict):
                raise Statement_ImportError(self.tr("Helius request failed: ")
                                            + f"{answer.get('error', answer.get('message', answer))}")
            if not answer:
                break
            records += answer
            self._report_page()
            before = answer[-1].get('signature', '')
            if len(answer) < _PAGE_SIZE or not before:
                break
        else:
            logging.warning(self.tr("Too many pages returned by Helius, the history may be incomplete"))
        records.reverse()      # the API returns newest first; everything below works in chronological order
        return records

    # ------------------------------------------------------------------------------------------------------------------
    def _fetch(self) -> str:
        address = self._account.address()
        if not is_solana_address(address):
            raise Statement_ImportError(self.tr("Not a valid Solana address: ") + address)
        cursor = self._cursor()
        self._new_vault = ''
        self._stakes = self._load_stakes()
        self._boxes = {x.address(): x for x in JalStakingBox.all_boxes() if x.chain() == self.location_id and x.address()}
        transactions = self._get_transactions(cursor)
        self._vaults = {}
        origin = {}     # {signature: vault address} of the transactions that only the vault's history has
        for vault in self._order_vaults(transactions):
            self._vaults[vault] = self._boxes[vault].account().get_data(AccountData.SyncCursor) or ''
            unlisted = [tx for tx in self._history_of(vault, self._vaults[vault]) if not self._lists_wallet(tx)]
            origin.update({tx.get('signature', ''): vault for tx in unlisted})
            transactions = transactions + unlisted
        if origin:
            transactions.sort(key=lambda tx: (tx.get('timestamp', 0), tx.get('slot', 0)))

        # Transactions are imported in the order they were confirmed. When the classifier meets a shape it can't
        # support it raises _HaltImport: that transaction is rolled back, the import stops there keeping every
        # earlier one, and the cursor is parked on the last transaction that did import. The next fetch resumes from
        # it and re-tries the halting transaction on its own, so nothing needs a manual replay once this fetcher
        # learns the shape. Unlike EVM there is no block to roll back - a Solana transaction is atomic by itself.
        last_safe = cursor
        for tx in transactions:
            checkpoint = self._checkpoint()
            stakes = dict(self._stakes)
            try:
                self._classify_transaction(tx)
            except _HaltImport as halt:
                self._complete = False
                self._restore(checkpoint)
                self._stakes = stakes
                self._skip(self.tr("import stopped at an unsupported transaction (") + halt.reason
                           + self.tr("); it will be retried next time"), tx.get('signature', ''),
                           self._timestamp_of(tx), self._transaction_details(tx))
                return last_safe
            signature = tx.get('signature', '')
            if signature in origin:
                self._vaults[origin[signature]] = signature
            elif not tx.get('transactionError'):     # Helius' history has no failed transactions to continue from
                last_safe = signature or last_safe
        return last_safe

    # The wallet's jup.ag order vaults to read the history of: a refund of an expired order may leave the wallet out of
    # the transaction, so its own history misses it. A box of another protocol is never read, it may be a shared contract.
    def _order_vaults(self, transactions: list) -> list:
        touched = {entry.get('userAccount', '') for tx in transactions for account in tx.get('accountData', [])
                   for entry in account.get('tokenBalanceChanges', [])}
        return [address for address, box in self._boxes.items() if box.protocol() == jupiter.ORDERS_PROTOCOL
                and (address in touched or self._account.id() in [x.id() for x in box.source_accounts()])]

    def _lists_wallet(self, tx: dict) -> bool:
        return any(x.get('account', '') == self._account.address() for x in tx.get('accountData', []))

    # Snapshot of how many operations (and assets) each JSF section holds, used to roll a partial transaction back
    def _checkpoint(self) -> dict:
        return {section: len(self._data.get(section, [])) for section in
                (JSF.ASSETS, JSF.TRANSFERS, JSF.ASSET_PAYMENTS, JSF.SWAPS, JSF.BRIDGES, JSF.CONVERSIONS)}

    def _restore(self, checkpoint: dict) -> None:
        for section, length in checkpoint.items():
            if section in self._data:
                del self._data[section][length:]

    # ------------------------------------------------------------------------------------------------------------------
    # Turns one transaction into one operation, from what it did to this wallet's balances. Each step books the
    # transaction and returns True, leaves it to the next one or halts the import. The order matters: a step relies on
    # what the steps before it have taken or refused, and the last one takes whatever is left.
    def _classify_transaction(self, tx: dict) -> None:
        gas = self._fee_of(tx) if self._is_payer(tx) else Decimal('0')
        for step in (self._process_failed, self._process_stake, self._process_jupiter_staking, self._process_order,
                     self._process_swap, self._process_movements):
            if step(tx, self._timestamp_of(tx), tx.get('signature', ''), gas):
                return

    def _is_payer(self, tx: dict) -> bool:
        return tx.get('feePayer', '') == self._account.address()

    # Nothing that a failed transaction called took effect, only the fee was charged
    def _process_failed(self, tx: dict, timestamp: int, signature: str, gas: Decimal) -> bool:
        if not tx.get('transactionError'):
            return False
        if gas > Decimal('0'):
            self._add_payment(JSF.PAYMENT_GAS_FEE, timestamp, self._native_asset_id(), gas, signature,
                              event=JSF.EVENT_FAILED)
        return True

    # Books what is left as plain transfers of what the wallet gained or lost
    def _process_movements(self, tx: dict, timestamp: int, signature: str, gas: Decimal) -> bool:
        own = self._is_payer(tx)
        deltas, returned = self._wallet_deltas(tx)
        if not deltas:
            self._nothing_moved(tx, timestamp, signature, gas, returned)
            return True
        if own:
            self._check_not_an_exchange(deltas)
        # What is left is a plain transfer: assets sent out, or received from the outside world. An arriving asset is
        # deliberately imported as an ordinary incoming transfer even when it is the far leg of a cross-chain move
        # (this wallet's Mayan bridge deliveries are exactly that) - a fetcher cannot tell one from an ordinary
        # receipt, so the user pairs it with its sending half in the matcher instead.
        if returned:   # the gas rides a transfer leg
            self._add_rent_return(timestamp, signature, returned, Decimal('0'))
        if own:
            self._mark_order(tx, deltas)
        self._emit_transfers(timestamp, deltas, signature, gas, own)
        return True

    # Nothing of the wallet's moved. On Solana this is common and mostly not about the wallet at all: an aggregator's
    # routing transaction touches the accounts around it, and the wallet is listed merely because one of its token
    # accounts was read. Only a transaction the wallet itself paid for leaves anything to record - the gas it burned.
    def _nothing_moved(self, tx: dict, timestamp: int, signature: str, gas: Decimal, returned) -> None:
        if returned:   # only rent came back: the gas of taking it is a fee of the return, as a claim's gas is
            self._add_rent_return(timestamp, signature, returned, gas)
        elif gas > Decimal('0'):
            # No note: this fetcher decodes no program or instruction name, and the operation's own subtype already says
            # "a contract call, nothing finer known" - see EVMFetcher._call_note for what a note is
            self._add_payment(JSF.PAYMENT_GAS_FEE, timestamp, self._native_asset_id(), gas, signature)
        else:
            self._skip(self.tr("transaction that didn't move any of the wallet's assets"), signature, timestamp,
                       self._transaction_details(tx))

    # A transaction the wallet signed that both spends and receives is a swap, a deposit into a protocol or a bridge -
    # through an unregistered program, or in a shape _process_swap() doesn't take. It must never be guessed at (the rule
    # evm.py follows for an unregistered contract), so it halts and waits until this fetcher learns the shape.
    def _check_not_an_exchange(self, deltas: dict) -> None:
        incoming = [data for data in deltas.values() if data['amount'] > Decimal('0')]
        if not incoming:
            return
        if len(incoming) < len(deltas):
            raise _HaltImport(self.tr("asset exchange through an unrecognized program"))
        # The exception is an asset coming back from a box or wallet of the user's, e.g. a cancelled jup.ag order
        senders = sorted({data['counterparty'] or '' for data in incoming})
        if any(self._own_wallet(sender) is None and not self._is_order_vault(sender) for sender in senders):
            raise _HaltImport(self.tr("incoming asset with no counterpart in a transaction the wallet paid for")
                              + f": {', '.join(filter(None, senders)) or '?'}")

    # Books what a jup.ag order did with the assets of its vault. A fill is one transaction that takes the sold asset from
    # the vault and pays the bought one to the wallet - or leaves it in the vault, when another order is attached to sell
    # it. Returns False, with nothing booked, for any other transaction; returned tokens are left to the plain transfers.
    def _process_order(self, tx: dict, timestamp: int, signature: str, gas: Decimal) -> bool:
        vault, moved = self._paying_vault(tx)
        if not vault:
            return self._process_forwarded_sol(tx, timestamp, signature, gas)
        sold = [mint for mint, amount in moved.items() if amount < Decimal('0')]
        if len(sold) != 1:
            raise _HaltImport(self.tr("several assets left the order vault ") + vault)
        sold, qty = sold[0], -moved[sold[0]]
        received = {mint: x for mint, x in self._token_totals(tx, self._account.address()).items() if x > Decimal('0')}
        if sold in received:
            if received[sold] != qty:
                logging.warning(self.tr("A token charged a fee for its return from the order vault, the fee isn't recorded: ")
                                + signature)
            return False
        native = self._native_delta(tx)
        if sold == _WRAPPED_SOL and native >= qty and not received:
            self._return_order_sol(tx, timestamp, signature, gas, vault, qty, native - qty)
            return True
        if native > Decimal('0'):
            received[''] = native     # no mint = the native coin
        bought = received | self._kept_in_vault(tx, timestamp, signature, vault, moved, bool(received))
        if len(bought) != 1 or not self._is_exchange(tx):
            raise _HaltImport(self.tr("unrecognized movement of assets from the order vault ") + vault)
        mint, amount = next(iter(bought.items()))
        out_asset = self._order_asset(tx, sold, -qty, timestamp)
        in_asset = self._order_asset(tx, mint, amount, timestamp)
        if out_asset is None or in_asset is None:
            raise _HaltImport(self.tr("swap of a quarantined token"))
        box = self._counterparty_account(vault) or self._statement_account(self._boxes[vault].account())
        self._add_swap(timestamp, out_asset, qty, in_asset, amount, signature, note=jupiter.ORDERS_PROTOCOL, fee=gas,
                       fee_asset_id=self._native_asset_id() if gas > Decimal('0') else None,
                       account=box, in_account=1 if received else box)
        return True

    # The order vault that paid tokens out and what every token of it changed by, or an empty address
    def _paying_vault(self, tx: dict) -> tuple:
        vault, moved = '', {}
        for owner in self._token_senders(tx):
            if self._is_order_vault(owner) or (owner in self._boxes
                                               and owner != jupiter.escrow_of(self._account.address())):
                vault, moved = owner, self._token_totals(tx, owner)
            elif self._is_unboxed_vault(owner) and self._is_exchange(tx):
                raise _HaltImport(self.tr("filled order of a vault that has no account, assign one to the transfer to ")
                                  + owner)
        return vault, moved

    # What the vault bought and keeps, as {mint: amount}. Left out is what a route left of a token it only passed through,
    # too little to swap further.
    def _kept_in_vault(self, tx: dict, timestamp: int, signature: str, vault: str, moved: dict, wallet_paid: bool) -> dict:
        kept = {mint: x for mint, x in moved.items() if x > Decimal('0')}
        leftovers = [mint for mint in kept if (wallet_paid or len(kept) > 1) and self._sent_by(tx, vault, mint)]
        for mint in leftovers:
            self._skip(self.tr("remainder of an intermediate token of the route, left in the order vault"), signature,
                       timestamp, mint)
            del kept[mint]
        return kept

    # SOL that others sent to an order vault is passed on to the wallet. The box never held it, so its sender is left unknown
    def _process_forwarded_sol(self, tx: dict, timestamp: int, signature: str, gas: Decimal) -> bool:
        amount = self._native_delta(tx)
        vault = self._native_counterparty(tx, True)
        paid = any(x.get('account', '') == vault and self._lamports(x.get('nativeBalanceChange', 0)) == -amount
                   for x in tx.get('accountData', []))
        if amount <= Decimal('0') or not paid or not self._is_order_vault(vault) \
                or self._token_totals(tx, self._account.address()):
            return False
        self._add_transfer(timestamp, self._native_asset_id(), amount, True, signature,
                           note=self.tr("SOL that others sent to the order vault ") + vault, fee=gas,
                           fee_asset_id=self._native_asset_id() if gas > Decimal('0') else None)
        return True

    # SOL of a cancelled or expired order comes back unwrapped, in one sum with the rent of the accounts that held it
    def _return_order_sol(self, tx: dict, timestamp: int, signature: str, gas: Decimal, vault: str, qty: Decimal,
                          rent: Decimal) -> None:
        if rent > Decimal('0'):
            holder = next((x.get('account', '') for x in tx.get('accountData', [])
                           if any(y.get('userAccount', '') == vault for y in x.get('tokenBalanceChanges', []))), '')
            self._add_rent_return(timestamp, signature, {'amount': rent, 'note': self._rent_note(tx, holder, True)},
                                  Decimal('0'))
        self._add_transfer(timestamp, self._native_asset_id(), qty, True, signature,
                           note=self._counterparty_note(vault, True), fee=gas,
                           fee_asset_id=self._native_asset_id() if gas > Decimal('0') else None, counterparty=vault)

    # Asset of one leg of a filled order; wrapped SOL is the native coin to the user
    def _order_asset(self, tx: dict, mint: str, amount: Decimal, timestamp: int):
        if mint in ('', _WRAPPED_SOL):
            return self._native_asset_id()
        return self._token_leg(tx, mint, amount, '', timestamp, from_swap=True)

    # Owners whose token balance decreased, apart from the wallet itself
    def _token_senders(self, tx: dict) -> list:
        owners = {x.get('userAccount', '') for entry in tx.get('accountData', []) for x in entry.get('tokenBalanceChanges', [])
                  if str(x.get('rawTokenAmount', {}).get('tokenAmount', '')).startswith('-')}
        return sorted(owners - {'', self._account.address()})

    # True if the wallet placed an order into this address, but no account was assigned to that transfer yet
    def _is_unboxed_vault(self, address: str) -> bool:
        if any(x.get('counterparty_address', '') == address and jupiter.ORDERS_PROTOCOL in x.get('description', '')
               for x in self._data[JSF.TRANSFERS]):
            return True
        return bool(JalDB._read("SELECT COUNT(*) FROM transfers WHERE withdrawal_account=:account AND deposit_account IS NULL "
                               "AND counterparty_address=:address AND note LIKE :protocol",
                               [(":account", self._account.id()), (":address", address),
                                (":protocol", f"%{jupiter.ORDERS_PROTOCOL}%")]))

    # True if the transaction goes through a registered swap program, whoever paid for it
    def _is_exchange(self, tx: dict) -> bool:
        return any(protocol_category(self.location_id, x.get('programId', '')) == ProtocolCategory.SWAP
                   for x in tx.get('instructions', []))

    @staticmethod
    def _sent_by(tx: dict, address: str, mint: str) -> bool:
        return any(x.get('fromUserAccount', '') == address and x.get('mint', '') == mint
                   for x in tx.get('tokenTransfers', []))

    def _is_order_vault(self, address: str) -> bool:
        if not address:
            return False
        return address == self._new_vault \
            or (address in self._boxes and self._boxes[address].protocol() == jupiter.ORDERS_PROTOCOL)

    # The box of a new order vault exists in the statement only until the import creates it
    def _counterparty_account(self, address: str) -> int:
        if address and address == self._new_vault:
            return self._box_account
        return super()._counterparty_account(address)

    # Gives the vault an order was placed into a box of its own, if the placed asset went nowhere else. Every wallet has
    # its own vault. Returns False if there is no box to use, then the user assigns one to the transfer.
    def _box_new_vault(self, tx: dict, vault: str) -> bool:
        if self._new_vault or not is_solana_address(vault):
            return False
        owners = {x.get('userAccount', '') for entry in tx.get('accountData', []) for x in entry.get('tokenBalanceChanges', [])}
        receivers = [x for x in owners if x != self._account.address()
                     and any(amount > Decimal('0') for amount in self._token_totals(tx, x).values())]
        name = f"{jupiter.ORDERS_PROTOCOL} [{self._account.name()}]"
        if receivers != [vault] or not self._wallet_box_account(jupiter.ORDERS_PROTOCOL, name, True, address=vault):
            return False
        self._new_vault = vault
        return True

    # Prepares the legs that place an order: a new vault gets its box, and a leg left without one names the protocol for
    # the account to be made from it
    def _mark_order(self, tx: dict, deltas: dict) -> None:
        if not any(x.get('account', '') == jupiter.ORDER_AUTHORITY for x in tx.get('accountData', [])):
            return
        for mint, amount in self._token_totals(tx, self._account.address()).items():
            vault = self._token_counterparty(tx, mint, False)
            if amount < Decimal('0') and vault and self._token_totals(tx, vault).get(mint, Decimal('0')) != -amount:
                logging.warning(self.tr("A token charged a fee for its transfer to the order vault, the fee isn't recorded: ")
                                + tx.get('signature', ''))
        for data in deltas.values():
            vault = data['counterparty'] or ''
            if data['amount'] < Decimal('0') and self._own_wallet(vault) is None and not self._is_order_vault(vault) \
                    and not self._box_new_vault(tx, vault):
                data['note'] = self._joined_note(self._custody_mark(jupiter.ORDERS_PROTOCOL), data['note'])

    # Books a swap the wallet made through a registered program, when exactly one asset left the wallet and one came in.
    # Returns False, with nothing booked, for any other transaction.
    def _process_swap(self, tx: dict, timestamp: int, signature: str, gas: Decimal) -> bool:
        venue = self._swap_venue(tx, self._is_payer(tx))
        if not venue:
            return False
        rents = self._token_account_rents(tx)
        moved = dict(self._token_totals(tx, self._account.address()))
        native = self._native_delta(tx) + sum(rents.values())     # rent is not a part of the price
        receiver = self._native_counterparty(tx, False)
        wrapped, _ = self._wrapped_for_another(tx, receiver)
        if Decimal('0') < wrapped < -native:     # the wallet also paid the rent of the maker's wSOL account
            rents[receiver] = -native - wrapped
            native = -wrapped
        if native != Decimal('0'):
            moved[''] = native     # no mint = the native coin
        outs = [mint for mint, amount in moved.items() if amount < Decimal('0')]
        ins = [mint for mint, amount in moved.items() if amount > Decimal('0')]
        if len(outs) != 1 or len(ins) != 1:
            return False
        assets = {mint: self._token_leg(tx, mint, moved[mint], '', timestamp, from_swap=True) if mint
                  else self._native_asset_id() for mint in outs + ins}
        if None in assets.values():
            raise _HaltImport(self.tr("swap of a quarantined token"))
        self._add_rents(tx, timestamp, signature, rents)
        self._add_swap(timestamp, assets[outs[0]], -moved[outs[0]], assets[ins[0]], moved[ins[0]], signature,
                       note=venue, fee=gas, fee_asset_id=self._native_asset_id() if gas > Decimal('0') else None)
        return True

    # Name of the registered swap program the wallet used, or ''. Whoever pays the fee made the swap, except for an RFQ
    # fill: there the wallet is the taker the order engine names.
    def _swap_venue(self, tx: dict, own: bool) -> str:
        for instruction in tx.get('instructions', []):
            program = instruction.get('programId', '')
            if protocol_category(self.location_id, program) != ProtocolCategory.SWAP:
                continue
            if program == _ORDER_ENGINE:
                own = instruction.get('accounts', [])[:1] == [self._account.address()]
            if own:
                return protocol_name(self.location_id, program)
        return ''

    # Rent the wallet locked in (positive) or got back from (negative) token accounts, as {account: SOL}. An account
    # opened and closed within the transaction nets to zero. An account whose wSOL balance changed is left out: its
    # lamports are the wrapped coins.
    def _token_account_rents(self, tx: dict) -> dict:
        address = self._account.address()
        candidates = set()
        for instruction in tx.get('instructions', []):
            for call in [instruction] + instruction.get('innerInstructions', []):
                accounts = call.get('accounts', [])
                if len(accounts) < 2:
                    continue
                if call.get('programId', '') == _ATA_PROGRAM and accounts[0] == address:
                    candidates.add(accounts[1])
                if call.get('programId', '') in _TOKEN_PROGRAMS and call.get('data', '') in _RENT_RELEASES \
                        and accounts[1] == address:
                    candidates.add(accounts[0])
        rents = {}
        for entry in tx.get('accountData', []):
            change = self._lamports(entry.get('nativeBalanceChange', 0))
            wrapped = any(x.get('mint', '') == _WRAPPED_SOL for x in entry.get('tokenBalanceChanges', []))
            if entry.get('account', '') in candidates and change != Decimal('0') and not wrapped:
                rents[entry['account']] = change
        return rents

    # Books rents given as {account: SOL}, locked (positive) or returned (negative). Those of one direction make one
    # record: two equal ones of the same transaction would be taken for a duplicate.
    def _add_rents(self, tx: dict, timestamp: int, signature: str, rents: dict) -> None:
        for returned, kind in ((False, JSF.PAYMENT_TOKEN_RENT), (True, JSF.PAYMENT_TOKEN_RENT_RETURN)):
            moved = {address: abs(amount) for address, amount in rents.items() if (amount < Decimal('0')) == returned}
            if moved:
                self._add_payment(kind, timestamp, self._native_asset_id(), sum(moved.values()), signature,
                                  note='; '.join(self._rent_note(tx, address, returned) for address in moved))

    # Emits the wallet's movements as plain transfers, one per asset. The gas rides one of them the way a broker's
    # transfer fee does - the outgoing leg where there is one, and otherwise the first leg by asset id, the same
    # deterministic rule evm.py follows. A transaction that moved something is never a gas operation of its own.
    def _emit_transfers(self, timestamp: int, deltas: dict, signature: str, gas: Decimal, own: bool) -> None:
        legs = sorted(deltas.items())
        carrier = self._gas_carrier(legs)
        for asset_id, data in legs:
            fee = gas if asset_id == carrier else Decimal('0')
            self._add_transfer(timestamp, asset_id, abs(data['amount']), data['amount'] > Decimal('0'), signature,
                               note=data['note'],
                               fee=fee, fee_asset_id=self._native_asset_id() if fee > Decimal('0') else None,
                               counterparty=data['counterparty'] or '')
        if own and carrier is None and gas > Decimal('0'):
            self._add_payment(JSF.PAYMENT_GAS_FEE, timestamp, self._native_asset_id(), gas, signature)

    def _add_rent_return(self, timestamp: int, signature: str, returned: dict, gas: Decimal) -> None:
        self._add_payment(JSF.PAYMENT_TOKEN_RENT_RETURN, timestamp, self._native_asset_id(), returned['amount'],
                          signature, note=returned['note'],
                          fee=gas, fee_asset_id=self._native_asset_id() if gas > Decimal('0') else None)

    # ------------------------------------------------------------------------------------------------------------------
    # Native staking. A stake account is an address of its own that holds the wallet's lamports while they earn: the
    # wallet keeps the withdraw authority throughout, so nothing is bought, sold or converted - the coins simply sit
    # somewhere else for a while. That is the container pattern, so both directions are plain
    # transfers whose counterparty JAL doesn't know, and the import asks which account the stake account stands for.
    #
    # A withdrawal returns MORE than was staked, the difference being the yield earned inside the container. The
    # amount staked into each stake account is therefore remembered between fetches (see _load_stakes), which lets
    # the withdrawal be split into the principal - a transfer back out of the box - and a StakingReward for the rest.
    #
    # The stake account is recorded as the leg's COUNTERPARTY and not only named in its description: an address is
    # what settles a leg without anybody being asked, so a staking box holding that address adopts every further
    # stake and withdrawal of that validator by itself (JalAccount.at_address / TransferSettlement.settle_by_address),
    # while free text in a note can be matched against nothing.
    def _process_stake(self, tx: dict, timestamp: int, signature: str, gas: Decimal) -> bool:
        if not self._invokes(tx, _STAKE_PROGRAM):
            return False
        kind = tx.get('type', '')
        if kind == _STAKE_DEACTIVATE:
            # Deactivation only stops the stake from earning; the lamports stay in the stake account and change no
            # hands, so there is nothing to record beyond the gas it cost.
            if gas > Decimal('0'):
                self._add_payment(JSF.PAYMENT_GAS_FEE, timestamp, self._native_asset_id(), gas, signature,
                                  note=_STAKE_DEACTIVATE_CALL, event=JSF.EVENT_POSITION_COMMAND)
            return True
        native = self._native_delta(tx)
        if kind == _STAKE_DEPOSIT and native < Decimal('0'):
            amount = -native
            stake_account = self._counterpart_account(tx, native)
            self._stakes[stake_account] = self._stakes.get(stake_account, Decimal('0')) + amount
            self._add_transfer(timestamp, self._native_asset_id(), amount, False, signature,
                               note=self._joined_note(self._custody_mark(self.tr("Solana staking")),
                                                      self.tr("Staked to ") + stake_account),
                               fee=gas, fee_asset_id=self._native_asset_id() if gas > Decimal('0') else None,
                               counterparty=stake_account)
            return True
        if kind == _STAKE_WITHDRAW and native > Decimal('0'):
            self._process_stake_withdrawal(tx, timestamp, signature, gas, native)
            return True
        raise _HaltImport(self.tr("unrecognized staking shape: ") + (kind or self.tr("unlabelled")))

    # One transaction may withdraw from several stake accounts, e.g. to claim the MEV rewards of all of them
    def _process_stake_withdrawal(self, tx: dict, timestamp: int, signature: str, gas: Decimal, native: Decimal) -> None:
        withdrawals, tip = self._stake_withdrawals(tx, native)
        fee = gas + tip
        left = self._balances_after(signature) if any(x in self._stakes for x in withdrawals) else {}
        rewards = []
        for stake_account, withdrawn in withdrawals.items():
            remainder = left.get(stake_account, Decimal('0'))
            principal, reward = self._split_withdrawal(stake_account, withdrawn, signature, timestamp, remainder)
            if principal > Decimal('0'):
                self._add_transfer(timestamp, self._native_asset_id(), principal, True, signature,
                                   note=self._joined_note(self._custody_mark(self.tr("Solana staking")),
                                                          self.tr("Withdrawn from ") + stake_account),
                                   fee=fee, fee_asset_id=self._native_asset_id() if fee > Decimal('0') else None,
                                   counterparty=stake_account)
                fee = Decimal('0')
            if reward > Decimal('0'):
                # The note is a part of the duplicate key: without the address equal rewards would be taken for one
                named = len(withdrawals) > 1 or remainder > Decimal('0')
                rewards.append((reward, self.tr("Staking reward from ") + stake_account if named
                                else self.tr("Staking reward")))
        for reward, note in rewards:
            self._add_payment(JSF.PAYMENT_STAKING_REWARD, timestamp, self._native_asset_id(), reward, signature,
                              note=note, fee=fee, fee_asset_id=self._native_asset_id())
            fee = Decimal('0')

    # What every stake account paid out, as {address: amount}, and the tip (a Jito one, for example) sent along with it
    def _stake_withdrawals(self, tx: dict, native: Decimal) -> tuple:
        called = [x['accounts'][0] for x in tx.get('instructions', [])
                  if x.get('programId', '') == _STAKE_PROGRAM and x.get('accounts')]
        changes = {x.get('account', ''): self._lamports(x.get('nativeBalanceChange', 0)) for x in tx.get('accountData', [])
                   if x.get('account', '') != self._account.address()}
        withdrawals = {x: -changes[x] for x in called if changes.get(x, Decimal('0')) < Decimal('0')}
        tip = sum((x for x in changes.values() if x > Decimal('0')), Decimal('0'))
        if not withdrawals or sum(withdrawals.values()) != native + tip:
            raise _HaltImport(self.tr("staking transaction with no matching stake account"))
        if tip > Decimal('0') and not self._is_native_dust(tip):
            raise _HaltImport(self.tr("staking withdrawal that also sends SOL to another address"))
        return withdrawals, tip

    # Splits a withdrawal from a container into the principal staked there and the yield above it. Yield goes first:
    # principal is only what the withdrawal took below the staked amount, given what is 'left' in the container.
    def _split_withdrawal(self, container: str, withdrawn: Decimal, signature: str, timestamp: int,
                          left: Decimal = Decimal('0')) -> tuple:
        staked = self._stakes.get(container)
        if staked is None:
            # The deposit happened before JAL started following the wallet, so there is nothing to measure the yield
            # against. The whole amount is booked as a return of principal, never as income: inventing income out of
            # a returned deposit is the one error that must not happen here.
            self._skip(self.tr("stake withdrawal whose deposit predates the sync cursor - yield not separated"),
                       signature, timestamp, container)
            return withdrawn, Decimal('0')
        principal = min(withdrawn, max(staked - left, Decimal('0')))
        if staked > principal:
            self._stakes[container] = staked - principal
        else:
            self._stakes.pop(container, None)
        return principal, withdrawn - principal

    # ------------------------------------------------------------------------------------------------------------------
    # Jupiter DAO staking, classified on what the wallet and its own escrow (a box's address) gained or lost.
    # Spent SOL is the event's fee; a reward claimed into the escrow is a StakingReward plus a transfer into the box.
    def _process_jupiter_staking(self, tx: dict, timestamp: int, signature: str, gas: Decimal) -> bool:
        if not self._calls(tx, jupiter.LOCKED_VOTER) and not self._calls(tx, jupiter.DISTRIBUTOR):
            return False
        escrow = jupiter.escrow_of(self._account.address())
        moved = self._token_totals(tx, self._account.address())
        locked = self._token_totals(tx, escrow)
        mints = set(moved) | set(locked)
        if len(mints) > 1:
            raise _HaltImport(self.tr("Jupiter staking transaction moving several tokens"))
        mint = mints.pop() if mints else ''
        sent, gained = moved.get(mint, Decimal('0')), locked.get(mint, Decimal('0'))
        claimed = gained if not sent and gained > Decimal('0') and self._calls(tx, jupiter.DISTRIBUTOR) else None
        if (sent and gained != -sent) or (not sent and gained and claimed is None):
            raise _HaltImport(self.tr("Jupiter staking transaction moving tokens past the wallet's escrow"))
        native = self._native_delta(tx)
        spent = -native if native < Decimal('0') else Decimal('0')
        native_id = self._native_asset_id()
        if native > Decimal('0'):
            self._add_payment(JSF.PAYMENT_TOKEN_RENT_RETURN, timestamp, native_id, native, signature,
                              note=self.tr("Rent returned by Jupiter staking accounts"),
                              fee=Decimal('0') if mint else gas, fee_asset_id=native_id)
        if not mint:     # a command on the position only
            if gas > Decimal('0') and native <= Decimal('0'):
                self._add_payment(JSF.PAYMENT_GAS_FEE, timestamp, native_id, gas, signature,
                                  note=self._jupiter_calls(tx), event=JSF.EVENT_POSITION_COMMAND)
            if spent > Decimal('0'):
                self._add_payment(JSF.PAYMENT_TOKEN_RENT, timestamp, native_id, spent, signature,
                                  note=self.tr("Rent of Jupiter staking accounts"))
            return True
        amount = abs(sent) if sent else claimed
        asset_id = self._token_leg(tx, mint, amount if sent >= Decimal('0') else -amount, escrow, timestamp)
        if asset_id is None:
            raise _HaltImport(self.tr("Jupiter staking of a quarantined token"))
        fee = gas + spent
        mark = self._custody_mark(self.tr("Jupiter staking"))
        if sent > Decimal('0'):
            principal, reward = self._split_withdrawal(escrow, sent, signature, timestamp)
            self._add_transfer(timestamp, asset_id, principal, True, signature,
                               note=self._joined_note(mark, self.tr("Withdrawn from ") + escrow),
                               fee=fee, fee_asset_id=native_id if fee > Decimal('0') else None, counterparty=escrow)
            if reward > Decimal('0'):
                self._add_payment(JSF.PAYMENT_STAKING_REWARD, timestamp, asset_id, reward, signature,
                                  note=self.tr("Staking reward"))
            return True
        if claimed is not None:
            self._add_payment(JSF.PAYMENT_STAKING_REWARD, timestamp, asset_id, amount, signature,
                              note=self.tr("Jupiter Active Staking Rewards"))
        self._stakes[escrow] = self._stakes.get(escrow, Decimal('0')) + amount
        self._add_transfer(timestamp, asset_id, amount, False, signature,
                           note=self._joined_note(mark, self.tr("Staked to ") + escrow),
                           fee=fee, fee_asset_id=native_id if fee > Decimal('0') else None, counterparty=escrow)
        return True

    # The Jupiter staking instructions a transaction called, named untranslated for an operation's note
    @staticmethod
    def _jupiter_calls(tx: dict) -> str:
        names = []
        for program, data in SolanaFetcher._program_calls(tx):
            name = jupiter.instruction_name(data) if program in (jupiter.LOCKED_VOTER, jupiter.DISTRIBUTOR) else ''
            if name and f"{name}()" not in names:
                names.append(f"{name}()")
        return ', '.join(names)

    # The address on the other side of a staking movement: the account whose balance changed by exactly the opposite
    # of the wallet's ('native' is the wallet's own signed change). Matching on the amount rather than on a label
    # keeps this exact even when a transaction touches several accounts, and it is why the gross - fee-free -
    # movement is computed first: the fee is paid to the network and has no counterpart to match against.
    def _counterpart_account(self, tx: dict, native: Decimal) -> str:
        for entry in tx.get('accountData', []):
            if entry.get('account') == self._account.address():
                continue
            if self._lamports(entry.get('nativeBalanceChange', 0)) == -native:
                return entry.get('account', '')
        raise _HaltImport(self.tr("staking transaction with no matching stake account"))

    # The staking state survives between fetches in the account's own data, as one JSON row (the way
    # Bitcoin's HD state is kept). Amounts are stored as strings so that a Decimal never passes through a float.
    def _load_stakes(self) -> dict:
        stored = self._account.get_data(AccountData.StakeAccounts) or ''
        if not stored:
            return {}
        try:
            return {address: Decimal(amount) for address, amount in json.loads(stored).items()}
        except (json.JSONDecodeError, TypeError, ValueError, ArithmeticError):
            logging.warning(self.tr("Unreadable staking state of account ") + self._account.name())
            return {}

    # Written only once the fetched data has actually reached the database, exactly like the sync cursor: a state
    # saying "this much is staked" must never get ahead of the transfers that put it there.
    def _commit_state(self) -> None:
        if self._stakes is None:      # nothing was fetched, so there is nothing to say about the stake accounts -
            return                    # writing here would erase a state that is still perfectly valid
        self._account.set_data(AccountData.StakeAccounts,
                               json.dumps({address: str(amount) for address, amount in self._stakes.items()}))
        for vault, cursor in self._vaults.items():
            if cursor:
                self._boxes[vault].account().set_data(AccountData.SyncCursor, cursor)

    # ------------------------------------------------------------------------------------------------------------------
    # The wallet's net movement per asset in this transaction: incoming positive, outgoing negative. Gas is NOT part
    # of it - it is charged separately - and net-zero assets (a token routed in and straight back out) are dropped.
    # Token account rent coming back is returned apart, as {'amount', 'note'} or None, for the caller to book.
    def _wallet_deltas(self, tx: dict) -> tuple:
        returned = None
        deltas = defaultdict(lambda: {'amount': Decimal('0'), 'note': '', 'counterparty': None})
        timestamp = self._timestamp_of(tx)
        native = self._native_delta(tx)
        if native != Decimal('0'):
            incoming = native > Decimal('0')
            counterparty = self._native_counterparty(tx, incoming)
            released = self._rent_released_by(tx, native) if incoming else []
            rents = self._token_account_rents(tx)
            if sum(rents.values()) == -native and min(rents.values()) < Decimal('0') < max(rents.values()):
                self._add_rents(tx, timestamp, tx.get('signature', ''), rents)     # one account closed, another opened
            elif released:
                returned = {'amount': native,
                            'note': '; '.join(self._rent_note(tx, address, True) for address in released)}
            # Address-poisoning dust: a lamport or two sent from an address that imitates one the wallet really uses,
            # so that a later copy-paste out of the history pays the attacker. This wallet receives it in batches
            # blasted at a dozen addresses at once. It is still real SOL that changed the wallet's balance, so it is
            # imported as a DustAttack payment rather than dropped, just not as an ordinary transfer implying a real
            # counterparty.
            elif incoming and self._is_native_dust(native, self._is_own_address(counterparty)):
                self._add_payment(JSF.PAYMENT_DUST_ATTACK, timestamp, self._native_asset_id(), native,
                                  tx.get('signature', ''), note=self._counterparty_note(counterparty, incoming))
            elif not incoming and self._wrapped_for_another(tx, counterparty)[0]:
                # Lamports synced into someone else's wSOL account are SOL paid to its owner (an RFQ fill), and only
                # what they don't explain is rent
                wrapped, owner = self._wrapped_for_another(tx, counterparty)
                paid = min(wrapped, -native)
                if -native > paid:
                    self._add_payment(JSF.PAYMENT_TOKEN_RENT, timestamp, self._native_asset_id(), -native - paid,
                                      tx.get('signature', ''), note=self._rent_note(tx, counterparty, incoming))
                entry = deltas[self._native_asset_id()]
                entry['amount'] -= paid
                entry['note'] = self._counterparty_note(owner, incoming)
                self._merge_counterparty(entry, owner)
            elif not incoming and self._rent_locked_by(tx, -native):
                self._add_rents(tx, timestamp, tx.get('signature', ''), self._rent_locked_by(tx, -native))
            elif self._is_token_account(tx, counterparty):
                # The rent of a token account, going in or coming back - see _is_token_account(). It is real SOL
                # that changed the wallet's balance, so it is imported, but it is nobody's transfer: the account it
                # went to is not a wallet anyone holds a balance on, and left as a transfer leg it would wait for a
                # counterpart that does not exist (which is what leg 4596 of the real wallet did for months).
                if incoming:
                    returned = {'amount': native, 'note': self._rent_note(tx, counterparty, incoming)}
                else:
                    self._add_payment(JSF.PAYMENT_TOKEN_RENT, timestamp, self._native_asset_id(), -native,
                                      tx.get('signature', ''), note=self._rent_note(tx, counterparty, incoming))
            else:
                entry = deltas[self._native_asset_id()]
                entry['amount'] += native
                entry['note'] = self._counterparty_note(counterparty, incoming)
                self._merge_counterparty(entry, counterparty)
        for mint, amount, counterparty in self._token_changes(tx):
            asset_id = self._token_leg(tx, mint, amount, counterparty, timestamp)
            if asset_id is not None:
                entry = deltas[asset_id]
                entry['amount'] += amount
                entry['note'] = entry['note'] or self._counterparty_note(counterparty, amount > Decimal('0'))
                self._merge_counterparty(entry, counterparty)
        return {asset_id: data for asset_id, data in deltas.items() if data['amount'] != Decimal('0')}, returned

    # Records the address an asset's movement was with, and clears it as soon as a second one takes part: the delta
    # is a NET amount, so an account may only be put on it when every leg that formed it was with that same address.
    # A cleared counterparty leaves the far side of the transfer unresolved, exactly as an outside address does.
    @staticmethod
    def _merge_counterparty(entry: dict, counterparty: str) -> None:
        if entry['counterparty'] is None:
            entry['counterparty'] = counterparty
        elif entry['counterparty'] != counterparty:
            entry['counterparty'] = ''

    # The wallet's native balance change, with the fee added back when the wallet paid it. Helius reports the change
    # net of the fee, but a fee is not a movement of assets - it is charged separately, on the operation - and the
    # gross figure is also the one that matches the counterpart account of a staking transfer to the lamport.
    def _native_delta(self, tx: dict) -> Decimal:
        change = Decimal('0')
        for entry in tx.get('accountData', []):
            if entry.get('account') == self._account.address():
                change += self._lamports(entry.get('nativeBalanceChange', 0))
        if tx.get('feePayer', '') == self._account.address():
            change += self._fee_of(tx)
        return change

    # Every token balance change of an account the wallet owns, as (mint, signed amount, counterparty). A token lives
    # in its own account on Solana, so ownership is read from 'userAccount' rather than from the address itself.
    def _token_changes(self, tx: dict) -> list:
        totals = self._token_totals(tx, self._account.address())
        return [(mint, amount, self._token_counterparty(tx, mint, amount > Decimal('0')))
                for mint, amount in totals.items()]

    # Net token balance change of every account the given owner has, as {mint: signed amount}, zeros dropped
    def _token_totals(self, tx: dict, owner: str) -> dict:
        totals = defaultdict(Decimal)
        for entry in tx.get('accountData', []):
            for change in entry.get('tokenBalanceChanges', []):
                if change.get('userAccount', '') != owner:
                    continue
                raw = change.get('rawTokenAmount', {})
                try:
                    amount = Decimal(str(raw.get('tokenAmount', '0'))) / (Decimal('10') ** int(raw.get('decimals', 0)))
                except (ValueError, ArithmeticError):
                    self._skip(self.tr("token transfer with an unreadable amount"), tx.get('signature', ''),
                               self._timestamp_of(tx), change.get('mint', ''))
                    continue
                totals[change.get('mint', '')] += amount
        return {mint: amount for mint, amount in totals.items() if amount != Decimal('0')}

    # Applies the spam policy to one token movement and returns the JSF asset id to book it against, or None when the
    # token is quarantined. Nothing is created for a rejected token - no asset, no symbol, no operation - so
    # attacker-chosen names never reach the database.
    def _token_leg(self, tx: dict, mint: str, amount: Decimal, counterparty: str, timestamp: int,
                   from_swap: bool = False):
        if not is_solana_address(mint):
            self._skip(self.tr("token with a malformed mint address"), tx.get('signature', ''), timestamp, mint)
            return None
        symbol, name = self._lists.token_metadata(self.location_id, mint)
        incoming = amount > Decimal('0')
        candidate = TokenCandidate(location_id=self.location_id, address=mint, symbol=symbol, name=name,
                                   incoming=incoming, from_swap=from_swap, amount=abs(amount),
                                   known_counterparty=self._is_own_address(counterparty),
                                   value=self._value_of(mint, abs(amount), timestamp))
        if not self._filter.accept(candidate):
            self._skip(self.tr("token quarantined as dust/spam"), tx.get('signature', ''), timestamp,
                       f"{remove_exponent(abs(amount))} {symbol or mint}, " + self._transaction_details(tx))
            return None
        # A token that passed the filter without being on any list has no name to go by - it was accepted because the
        # wallet itself was involved. The mint is used as its identity, which is honest and traceable; the user may
        # rename the asset afterwards, and the mint address stays its real identifier either way.
        return self._token_asset_id(symbol or mint[:6], name or mint, address=mint)

    # Value of the transfer in the account currency, or None when the token can't be priced. A token JAL already
    # holds is priced from its stored quotes; a token seen for the first time has none, and None is what tells the
    # filter it can't judge the transfer by value (it relies on the allow-list and the counterparty instead).
    def _value_of(self, mint: str, amount: Decimal, timestamp: int):
        symbol = JalSymbol.find_by_identifier(AssetLocation.address_id_of(self.location_id), mint)
        if not symbol.id():
            return None
        rate = symbol.asset().quote(timestamp, self._account.currency())[1]
        return amount * rate if rate else None

    # ------------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _lamports(value) -> Decimal:
        try:
            return Decimal(str(value)) / _LAMPORTS
        except (ValueError, ArithmeticError):
            return Decimal('0')

    def _fee_of(self, tx: dict) -> Decimal:
        return self._lamports(tx.get('fee', 0))

    def _timestamp_of(self, tx: dict) -> int:
        # Helius reports seconds of true UTC time; JAL stores them in its own local-wall-clock convention
        try:
            return int(tx.get('timestamp', 0))
        except (TypeError, ValueError):
            return 0

    # What a skipped transaction was, for the log: Helius' own sentence about it, or else its labels, and who paid for it.
    # The labels are only a hint - see the comment on them at the top of this file.
    def _transaction_details(self, tx: dict) -> str:
        labels = [x for x in (tx.get('type', ''), tx.get('source', '')) if x and x != 'UNKNOWN']
        about = tx.get('description', '').rstrip('.') or ' / '.join(labels) or self.tr("no description available")
        payer = tx.get('feePayer', '')
        if payer == self._account.address():
            return about + ", " + self.tr("paid by this wallet")
        if payer in about:
            return about
        return about + ", " + self.tr("initiated by another address: ") + payer

    # True if the transaction invoked the given program. Solana lists every instruction with the program that runs
    # it, so this is a fact of the transaction rather than an interpretation of it.
    @staticmethod
    def _invokes(tx: dict, program_id: str) -> bool:
        return any(instruction.get('programId', '') == program_id for instruction in tx.get('instructions', []))

    # Every program call of the transaction, inner ones included, as (program id, data)
    @staticmethod
    def _program_calls(tx: dict):
        for instruction in tx.get('instructions', []):
            for call in [instruction] + instruction.get('innerInstructions', []):
                yield call.get('programId', ''), call.get('data', '')

    # True if the transaction called the given program at any depth
    @staticmethod
    def _calls(tx: dict, program_id: str) -> bool:
        return any(program == program_id for program, _ in SolanaFetcher._program_calls(tx))

    # The address the native coin came from (or went to). 'nativeTransfers' is a convenience view that some
    # transactions omit even though the balances did change, so an empty result is normal and simply leaves the note
    # without a counterparty.
    def _native_counterparty(self, tx: dict, incoming: bool) -> str:
        address = self._account.address()
        for transfer in tx.get('nativeTransfers', []):
            if incoming and transfer.get('toUserAccount', '') == address:
                return transfer.get('fromUserAccount', '') or ''
            if not incoming and transfer.get('fromUserAccount', '') == address:
                return transfer.get('toUserAccount', '') or ''
        return ''

    # Whether the address the native coin moved with is a TOKEN ACCOUNT of this transaction, which is what makes the
    # movement a rent rather than a payment to anybody.
    #
    # A token on Solana lives in an account of its own, and that account must hold the rent-exempt minimum to exist -
    # so sending a token to an address that has no account for it creates one and charges the SENDER its rent. The
    # coin does not reach the recipient's balance: a token account is a separate account, its lamports are not part
    # of its owner's balance, and closing it later pays them to the owner rather than back to whoever funded it.
    #
    # It is recognized by what the transaction itself shows: the address is one whose TOKEN balance changed here,
    # which no ordinary wallet address ever does (a wallet owns token accounts, it is not one). That is a fact of the
    # transaction and needs no lamport constant - the rent-exempt minimum differs between a standard token account
    # and a Token-2022 one with extensions, so matching on 2 039 280 would recognize only the common case.
    @staticmethod
    def _is_token_account(tx: dict, address: str) -> bool:
        if not address:
            return False
        return any(entry.get('account', '') == address and entry.get('tokenBalanceChanges')
                   for entry in tx.get('accountData', []))

    # The wSOL that the given token account gained here and the owner it belongs to, when that owner isn't this wallet;
    # (0, '') otherwise
    def _wrapped_for_another(self, tx: dict, address: str) -> tuple:
        for entry in tx.get('accountData', []):
            if not address or entry.get('account', '') != address:
                continue
            for change in entry.get('tokenBalanceChanges', []):
                owner = change.get('userAccount', '')
                if change.get('mint', '') != _WRAPPED_SOL or not owner or owner == self._account.address():
                    continue
                raw = change.get('rawTokenAmount', {})
                try:
                    amount = Decimal(str(raw.get('tokenAmount', '0'))) / (Decimal('10') ** int(raw.get('decimals', 0)))
                except (ValueError, ArithmeticError):
                    continue
                if amount > Decimal('0'):
                    return amount, owner
        return Decimal('0'), ''

    # Token accounts the wallet's whole outgoing 'spent' went to as rent, as {account: SOL}; empty when they don't add
    # up to it. An account that only got its rent shows no token balance change, so created ones are looked at too.
    def _rent_locked_by(self, tx: dict, spent: Decimal) -> dict:
        locked = {address: amount for address, amount in self._token_account_rents(tx).items() if amount > Decimal('0')}
        for entry in tx.get('accountData', []):
            amount = self._lamports(entry.get('nativeBalanceChange', 0))
            mints = {x.get('mint', '') for x in entry.get('tokenBalanceChanges', [])}
            if amount > Decimal('0') and mints and _WRAPPED_SOL not in mints:
                locked[entry.get('account', '')] = amount
        return locked if sum(locked.values()) == spent else {}

    # Token accounts whose lamports a CloseAccount or WithdrawExcessLamports paid to the wallet, when together they make
    # up the wallet's whole incoming 'native'; empty otherwise. Neither instruction shows up in 'nativeTransfers', and
    # the account's token balance needn't change (an excess withdrawal leaves the account open with its tokens).
    def _rent_released_by(self, tx: dict, native: Decimal) -> list:
        address = self._account.address()
        changes = {entry.get('account', ''): self._lamports(entry.get('nativeBalanceChange', 0))
                   for entry in tx.get('accountData', [])}
        sources = []
        for instruction in tx.get('instructions', []):
            for call in [instruction] + instruction.get('innerInstructions', []):
                accounts = call.get('accounts', [])
                if call.get('programId', '') in _TOKEN_PROGRAMS and call.get('data', '') in _RENT_RELEASES \
                        and len(accounts) > 1 and accounts[1] == address and accounts[0] not in sources:
                    sources.append(accounts[0])
        if sources and -sum(changes.get(source, Decimal('0')) for source in sources) == native:
            return sources
        return []

    # What a rent movement says about itself: the token account, and the mint it holds - which is what tells the user
    # WHICH delivery locked the coin, since the amount alone says nothing.
    def _rent_note(self, tx: dict, address: str, incoming: bool) -> str:
        mints = {change.get('mint', '') for entry in tx.get('accountData', [])
                 if entry.get('account', '') == address
                 for change in entry.get('tokenBalanceChanges', [])}
        mint = mints.pop() if len(mints) == 1 else ''
        rent = self.tr("Token account rent returned by ") if incoming else self.tr("Token account rent locked in ")
        return rent + address + (self.tr(", holding ") + mint if mint else '')

    def _token_counterparty(self, tx: dict, mint: str, incoming: bool) -> str:
        address = self._account.address()
        for transfer in tx.get('tokenTransfers', []):
            if transfer.get('mint', '') != mint:
                continue
            if incoming and transfer.get('toUserAccount', '') == address:
                return transfer.get('fromUserAccount', '') or ''
            if not incoming and transfer.get('fromUserAccount', '') == address:
                return transfer.get('toUserAccount', '') or ''
        return ''

    # Both sides are shown, sender first, so the note carries the whole movement whichever way it went. A counterparty
    # that is another wallet of the user's own is left out - it says nothing the operation doesn't already show.
    def _counterparty_note(self, counterparty: str, incoming: bool) -> str:
        if not counterparty or self._is_own_address(counterparty):
            return ''
        address = self._account.address()
        return f"{counterparty} → {address}" if incoming else f"{address} → {counterparty}"


SettingsRegistry.register(SettingDescriptor(
    key="DustThreshold_SOL",
    page=QT_TRANSLATE_NOOP("Preferences", "Blockchain"),
    label=QT_TRANSLATE_NOOP("Preferences", "SOL dust threshold"), default=SolanaFetcher.native_dust_threshold,
    tooltip=QT_TRANSLATE_NOOP("Preferences",
                              "An incoming SOL transfer below this amount, from an address you never dealt with, "
                              "is recorded as a dust attack instead of an ordinary transfer.")))
