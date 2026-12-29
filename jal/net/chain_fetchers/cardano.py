import json
from dataclasses import dataclass
from decimal import Decimal

from PySide6.QtCore import QT_TRANSLATE_NOOP

from jal.constants import AssetLocation
from jal.data_import.statement import Statement_ImportError, JSF
from jal.db.settings_registry import SettingsRegistry, SettingDescriptor
from jal.net.chain_fetchers.cardano_keys import stake_address
from jal.net.chain_fetchers.fetcher import ChainFetcher
from jal.net.web_request import WebRequest

JAL_FETCHER_CLASS = "CardanoFetcher"

# Koios: a public PostgREST API over cardano-db-sync, keyless on its public tier (koios.rest)
_API_ROOT = "https://api.koios.rest/api/v1"
_PAGE_SIZE = 1000          # rows Koios returns at most per answer
_MAX_PAGES = 100           # stops a runaway paging loop
_BODY_LIMIT = 1000         # bytes; the public tier refuses a larger request body
# Blocks a transaction must be buried under before import (~5 minutes); a younger one may still be rolled back
_CONFIRMATIONS = 15
# What tx_info is asked to include: everything the wallet's balance delta and its certificates are read from
_TX_INFO_FLAGS = {"_inputs": True, "_assets": True, "_withdrawals": True, "_certs": True, "_scripts": True,
                  "_metadata": False, "_bytecode": False}
_LOVELACE = Decimal('1000000')     # 1 ADA
_REGISTRATION = 'stake_registration'       # carries the deposit paid in info.deposit
_DEREGISTRATION = 'stake_deregistration'   # carries no amount; the refund is the transaction's negative deposit
# Certificates that may share a transaction with a stake key deposit; any other one there halts the import
_STAKE_KEY_CERTIFICATES = (_REGISTRATION, _DEREGISTRATION, 'pool_delegation', 'vote_delegation')
_DEPOSIT_PROTOCOL = "Cardano stake key"    # protocol of the box holding the deposit; data, so not translated


# Stops the import at a transaction of unsupported shape; the cursor stays before it and the next fetch retries it
class _HaltImport(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# What a transaction did to the wallet's own lovelace: inputs and outputs carrying its stake address, withdrawals from
# its reward account and its stake key deposit, which is negative when it comes back
@dataclass
class _Movement:
    tx_hash: str
    timestamp: int
    spent: int
    received: int
    withdrawn: int
    fee: int
    deposit: int = 0

    # Paid to others; negative if somebody else funded the transaction too
    @property
    def sent(self) -> int:
        return self.spent + self.withdrawn - self.received - self.fee - self.deposit


# ----------------------------------------------------------------------------------------------------------------------
# Fetches the transaction history of a Cardano wallet from Koios, queried by the wallet's stake address.
#
# The sync cursor holds {'height': block of the newest imported transaction, 'hashes': those imported in that block}:
# Koios' '_after_block_height' includes the block itself, and a halt may stop the import in the middle of a block.
class CardanoFetcher(ChainFetcher):
    location_id = AssetLocation.ADA_BLOCKCHAIN
    native_symbol = 'ADA'
    native_name = "Cardano"
    display_symbol = 'ADA'
    icon_name = 'cardano.png'
    native_dust_threshold = '1.5'    # an output can't hold less than ~1 ADA, so dust is sent at just about that

    def __init__(self):
        super().__init__()
        self.name = self.tr("&Cardano")
        self._new_cursor = ''
        self._state = {}
        self._stake_address = ''

    # ------------------------------------------------------------------------------------------------------------------
    # WebRequest answers '' for any HTTP error, so an answer that isn't JSON of the expected type stops the fetch -
    # it must never read as "no transactions".
    def _get(self, endpoint: str, params: dict):
        return self._answer(WebRequest(WebRequest.GET, f"{_API_ROOT}/{endpoint}", params=params), endpoint)

    def _post(self, endpoint: str, body: dict):
        return self._answer(WebRequest(WebRequest.POST_JSON, f"{_API_ROOT}/{endpoint}", params=body), endpoint)

    def _answer(self, request, endpoint: str) -> list:
        self._wait_for(request)
        self._report_page()
        answer = request.json()
        if not isinstance(answer, list):
            raise Statement_ImportError(self.tr("Unexpected answer from Koios: ") + f"{endpoint}: {request.data()}")
        return answer

    def _tip_height(self) -> int:
        tip = self._get("tip", {})
        try:
            return int(tip[0]['block_height'])
        except (IndexError, KeyError, TypeError, ValueError):
            raise Statement_ImportError(self.tr("Unexpected chain tip from Koios: ") + f"{tip}")

    # Transactions of the stake address from block 'height' on (inclusive), oldest first. Paging by offset is stable
    # here because the list is ascending: new transactions are appended at its end.
    def _transaction_list(self, height: int) -> list:
        collected = []
        params = {"_stake_address": self._stake_address, "order": "block_height.asc,tx_hash.asc",
                  "limit": _PAGE_SIZE}
        if height:
            params["_after_block_height"] = height
        for page_number in range(_MAX_PAGES):
            page = self._get("account_txs", dict(params, offset=page_number * _PAGE_SIZE))
            try:
                collected += [{'tx_hash': str(x['tx_hash']), 'block_height': int(x['block_height'])} for x in page]
            except (KeyError, TypeError, ValueError):
                raise Statement_ImportError(self.tr("Unexpected transaction list from Koios: ") + f"{page}")
            if len(page) < _PAGE_SIZE:
                return collected
        raise Statement_ImportError(self.tr("Too many pages returned by Koios, the history is incomplete"))

    # Full details of the listed transactions, asked for in batches that fit the body limit and yielded oldest first;
    # a block split between two batches is held back until all of it has arrived
    def _transaction_details(self, listed: list):
        pending = []
        batch = []
        for item in listed + [None]:
            if item is not None and len(json.dumps(self._tx_info_body(batch + [item['tx_hash']]))) <= _BODY_LIMIT:
                batch.append(item['tx_hash'])
                continue
            if batch:
                answer = {x['tx_hash']: x for x in self._post("tx_info", self._tx_info_body(batch))
                          if isinstance(x, dict) and x.get('tx_hash') in batch}
                missing = [x for x in batch if x not in answer]
                if missing:    # Koios answers an unknown hash with nothing at all, so a gap is checked explicitly
                    raise Statement_ImportError(self.tr("Koios returned no details of transaction ") + missing[0])
                pending += answer.values()
                complete = [x for x in pending if item is None or int(x['block_height']) < item['block_height']]
                pending = [x for x in pending if item is not None and int(x['block_height']) >= item['block_height']]
                yield sorted(complete, key=self._order_of)
            batch = [item['tx_hash']] if item is not None else []

    @staticmethod
    def _tx_info_body(hashes: list) -> dict:
        return dict({"_tx_hashes": hashes}, **_TX_INFO_FLAGS)

    # ------------------------------------------------------------------------------------------------------------------
    def _fetch(self) -> str:
        try:
            self._stake_address = stake_address(self._account.address())
        except ValueError as error:
            raise Statement_ImportError(f"{error}")
        self._state = self._load_block_cursor()
        confirmed = self._tip_height() - _CONFIRMATIONS
        listed = [x for x in self._transaction_list(self._state['height'])
                  if not (x['block_height'] == self._state['height'] and x['tx_hash'] in self._state['hashes'])]
        recent = [x for x in listed if x['block_height'] > confirmed]
        for transaction in recent:
            self._complete = False
            self._skip(self.tr("transaction is too recent, it will be imported next time"), transaction['tx_hash'],
                       int(transaction.get('block_time') or 0))
        listed = [x for x in listed if x['block_height'] <= confirmed]
        for transactions in self._transaction_details(listed):
            for transaction in transactions:
                try:
                    self._classify(transaction)
                except _HaltImport as halt:
                    self._complete = False
                    self._skip(self.tr("import stopped at an unsupported transaction (") + halt.reason
                               + self.tr("); it will be retried next time"), transaction['tx_hash'],
                               int(transaction.get('tx_timestamp') or 0))
                    return json.dumps(self._state)
                self._advance(transaction)
        return json.dumps(self._state)

    @staticmethod
    def _order_of(transaction: dict) -> tuple:
        return int(transaction['block_height']), int(transaction.get('tx_block_index', 0))

    def _advance(self, transaction: dict) -> None:
        height = int(transaction['block_height'])
        if height != self._state['height']:
            self._state = {'height': height, 'hashes': []}
        self._state['hashes'].append(transaction['tx_hash'])

    # ------------------------------------------------------------------------------------------------------------------
    # What the transaction did to the wallet. One it didn't fund is an incoming transfer; otherwise every part of the
    # movement is booked on its own, as one transaction may withdraw a reward, move the deposit and pay somebody.
    def _classify(self, transaction: dict) -> None:
        self._check_shape(transaction)
        moved = self._movement(transaction)
        if moved.spent == 0:
            self._incoming(transaction, moved)
            return
        if self._lovelace(transaction.get('treasury_donation')) != 0:
            raise _HaltImport(self.tr("a donation to the treasury"))
        moved.deposit = self._stake_key_deposit(transaction)
        if moved.sent < 0:
            raise _HaltImport(self.tr("transaction funded by the wallet and by somebody else at once"))
        fees = {self._fee_carrier(moved): self._ada(moved.fee)}
        if moved.withdrawn:
            self._reward(moved, fees.get('reward', Decimal('0')))
        if moved.deposit:
            self._deposit_transfer(moved, fees.get('deposit', Decimal('0')))
        if moved.sent:
            self._payment(transaction, moved, fees['payment'])
        if None in fees:
            self._fee_only(transaction, moved, fees[None])

    # Which of the bookings carries the fee, None if there is nothing but the fee
    @staticmethod
    def _fee_carrier(moved: _Movement):
        if moved.sent > 0:
            return 'payment'
        if moved.deposit > 0:
            return 'deposit'
        if moved.withdrawn:
            return 'reward'
        return 'deposit' if moved.deposit else None

    def _movement(self, transaction: dict) -> _Movement:
        def total(key: str, amount: str) -> int:
            return sum(self._lovelace(x.get(amount)) for x in self._own_entries(transaction, key))

        return _Movement(tx_hash=transaction['tx_hash'], timestamp=int(transaction.get('tx_timestamp', 0)),
                         spent=total('inputs', 'value'), received=total('outputs', 'value'),
                         withdrawn=total('withdrawals', 'amount'), fee=self._lovelace(transaction.get('fee')))

    def _reward(self, moved: _Movement, fee: Decimal) -> None:
        self._add_payment(JSF.PAYMENT_STAKING_REWARD, moved.timestamp, self._native_asset_id(),
                          self._ada(moved.withdrawn), moved.tx_hash, note=self.tr("Staking rewards withdrawn"),
                          fee=fee, fee_asset_id=self._native_asset_id())

    def _payment(self, transaction: dict, moved: _Movement, fee: Decimal) -> None:
        receivers = self._counterparties(transaction.get('outputs') or [])
        self._add_transfer(moved.timestamp, self._native_asset_id(), self._ada(moved.sent), False, moved.tx_hash,
                           note=self._addresses_note(receivers), fee=fee, fee_asset_id=self._native_asset_id(),
                           counterparty=receivers[0] if len(receivers) == 1 else '')

    # The stake key deposit, in lovelace: positive when the wallet's key registers, negative when it deregisters and
    # the deposit comes back. Any other deposit (a DRep, a pool, a governance proposal) halts.
    def _stake_key_deposit(self, transaction: dict) -> int:
        deposit = self._lovelace(transaction.get('deposit'))
        certificates = transaction.get('certificates') or []
        registered = [x for x in self._own_certificates(transaction) if x.get('type') == _REGISTRATION]
        deregistered = [x for x in self._own_certificates(transaction) if x.get('type') == _DEREGISTRATION]
        if deposit == 0 and not registered and not deregistered:
            return 0
        if transaction.get('proposal_procedures') or len(self._own_certificates(transaction)) != len(certificates) \
                or any(x.get('type') not in _STAKE_KEY_CERTIFICATES for x in certificates):
            raise _HaltImport(self.tr("a deposit for something other than the wallet's stake key"))
        paid = sum(self._lovelace((x.get('info') or {}).get('deposit')) for x in registered)
        if registered and not deregistered and deposit == paid > 0:
            return deposit
        if deregistered and not registered and len(deregistered) == 1 and deposit < 0:
            return deposit
        raise _HaltImport(self.tr("a stake key deposit that doesn't match its certificates"))

    # The deposit is still the wallet's: it moves into the wallet's stake key box and back out of it on deregistration.
    # No address names that box on chain, so the fetcher finds it itself, creating it at the first deposit.
    def _deposit_transfer(self, moved: _Movement, fee: Decimal) -> None:
        paid = moved.deposit > 0
        note = self.tr("Stake key deposit paid") if paid else self.tr("Stake key deposit returned")
        box = self._wallet_box_account(_DEPOSIT_PROTOCOL, self._box_name(), filling=paid)
        if box:
            note = self._joined_note(_DEPOSIT_PROTOCOL, note)
        else:
            note = self._joined_note(self._custody_mark(_DEPOSIT_PROTOCOL), note)
            self._skip(self.tr("stake key deposit with no box to hold it - assign the leg by hand"), moved.tx_hash,
                       moved.timestamp)
        self._add_transfer(moved.timestamp, self._native_asset_id(), self._ada(abs(moved.deposit)), not paid,
                           moved.tx_hash, note=note, fee=fee, fee_asset_id=self._native_asset_id(), far_side=box)

    def _box_name(self) -> str:
        return self._account.name() + ": " + self.tr("stake key deposit")

    def _incoming(self, transaction: dict, moved: _Movement) -> None:
        if moved.withdrawn or self._own_certificates(transaction):
            raise _HaltImport(self.tr("the wallet's stake key acted in a transaction it didn't fund"))
        if moved.received <= 0:
            self._skip(self.tr("transaction that moved nothing of the wallet's"), moved.tx_hash, moved.timestamp)
            return
        senders = self._counterparties(transaction.get('inputs') or [])
        counterparty = senders[0] if len(senders) == 1 else ''
        note = self._incoming_note(senders, self._own_entries(transaction, 'outputs'))
        amount = self._ada(moved.received)
        if self._is_native_dust(amount, self._is_own_address(counterparty)):
            self._add_payment(JSF.PAYMENT_DUST_ATTACK, moved.timestamp, self._native_asset_id(), amount, moved.tx_hash,
                              note=note)
            return
        self._add_transfer(moved.timestamp, self._native_asset_id(), amount, True, moved.tx_hash,
                           note=note, counterparty=counterparty)

    # Nothing left the wallet but the fee: a move between its own addresses, or a certificate (a delegation)
    def _fee_only(self, transaction: dict, moved: _Movement, fee: Decimal) -> None:
        if transaction.get('certificates') or transaction.get('voting_procedures'):
            note, event = self.tr("Fee of a staking or governance certificate"), JSF.EVENT_POSITION_COMMAND
        else:
            note, event = self.tr("Fee of a transfer between the wallet's own addresses"), JSF.EVENT_NO_OP
        self._add_payment(JSF.PAYMENT_GAS_FEE, moved.timestamp, self._native_asset_id(), fee, moved.tx_hash,
                          note=note, event=event)

    # Shapes the classification can't account for
    def _check_shape(self, transaction: dict) -> None:
        if any(x.get('asset_list') for side in ('inputs', 'outputs') for x in self._own_entries(transaction, side)):
            raise _HaltImport(self.tr("native tokens are not supported yet"))
        if transaction.get('collateral_inputs') or transaction.get('plutus_contracts') \
                or transaction.get('native_scripts'):
            raise _HaltImport(self.tr("a script transaction"))

    def _is_own(self, entry: dict) -> bool:
        return entry.get('stake_addr') == self._stake_address

    # The wallet's own entries of a list of the transaction: 'inputs', 'outputs' or 'withdrawals'
    def _own_entries(self, transaction: dict, key: str) -> list:
        return [x for x in transaction.get(key) or [] if self._is_own(x)]

    def _own_certificates(self, transaction: dict) -> list:
        return [x for x in transaction.get('certificates') or []
                if (x.get('info') or {}).get('stake_address') == self._stake_address]

    # The other ends of the transaction, in order and without repeats: a wallet by its stake address, else the address
    def _counterparties(self, entries: list) -> list:
        ends = []
        for entry in entries:
            if self._is_own(entry):
                continue
            end = entry.get('stake_addr') or (entry.get('payment_addr') or {}).get('bech32', '')
            if end and end not in ends:
                ends.append(end)
        return ends

    def _addresses_note(self, addresses: list) -> str:
        if len(addresses) < 2:
            return ''
        shown = ", ".join(addresses[:3])
        return self.tr("Several addresses: ") + (shown + ", ..." if len(addresses) > 3 else shown)

    # "sender → own payment address": the account is a stake address, so the note is the only record of where it landed
    def _incoming_note(self, senders: list, own_outputs: list) -> str:
        receivers = []
        for output in own_outputs:
            address = (output.get('payment_addr') or {}).get('bech32', '')
            if address and address not in receivers:
                receivers.append(address)
        sender = senders[0] if len(senders) == 1 else self._addresses_note(senders)
        return f"{sender} → {', '.join(receivers)}" if sender and receivers else sender

    # Koios reports every amount as a string of integer lovelace
    @staticmethod
    def _lovelace(value) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            raise Statement_ImportError(f"Unreadable Cardano amount: {value}")

    @staticmethod
    def _ada(lovelace: int) -> Decimal:
        return Decimal(lovelace) / _LOVELACE


SettingsRegistry.register(SettingDescriptor(
    key="DustThreshold_ADA",
    page=QT_TRANSLATE_NOOP("Preferences", "Blockchain"),
    label=QT_TRANSLATE_NOOP("Preferences", "ADA dust threshold"), default=CardanoFetcher.native_dust_threshold,
    tooltip=QT_TRANSLATE_NOOP("Preferences",
                              "An incoming ADA transfer below this amount, from an address you never dealt with, "
                              "is recorded as a dust attack instead of an ordinary transfer.")))
