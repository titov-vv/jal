import json
import logging
from decimal import Decimal

from PySide6.QtCore import QT_TRANSLATE_NOOP

from jal.constants import AssetLocation
from jal.data_import.statement import Statement_ImportError, JSF
from jal.data_import.token_filter import TokenCandidate
from jal.db.helpers import remove_exponent
from jal.db.settings import JalSettings
from jal.db.settings_registry import SettingsRegistry, SettingDescriptor
from jal.db.symbol import JalSymbol
from jal.db.token_blacklist import tron_address_from_hex, is_tron_address
from jal.net.chain_fetchers.fetcher import ChainFetcher
from jal.net.web_request import WebRequest

JAL_FETCHER_CLASS = "TronFetcher"

# TronGrid is the reference public API of the Tron network. A personal key is required: keyless access was measured
# at 2 requests before a sustained 429, while the free key allows 15 requests per second.
_API_ROOT = "https://api.trongrid.io"
_PAGE_SIZE = 200                  # Maximum the API accepts
_MAX_PAGES = 100                  # Stops a runaway paging loop on an address with a very long history
_SUN = Decimal('1000000')         # 1 TRX = 10^6 sun, the unit every native amount is returned in

# Selectors of the TRC-20 contract methods that matter. A call whose selector is 'transfer' has a matching record in
# the token endpoint and is only read here for the fee; anything else moves no tokens and merely burns gas.
_METHOD_TRANSFER = 'a9059cbb'         # transfer(address,uint256)
_METHOD_TRANSFER_FROM = '23b872dd'    # transferFrom(address,address,uint256)
_METHOD_APPROVE = '095ea7b3'          # approve(address,uint256)

_STAKING_PROTOCOL = "Tron Stake 2.0"  # protocol of the box holding frozen TRX; data, so not translated
# Staking transactions that move no TRX: an unfrozen amount stays in the box until withdrawn
_STAKING_COMMANDS = ('UnfreezeBalanceV2Contract', 'VoteWitnessContract')


# ----------------------------------------------------------------------------------------------------------------------
# Fetches the transaction history of a Tron wallet from TronGrid and turns it into JSF.
#
# Two endpoints are needed and they do not overlap: '/transactions/trc20' returns token movements, '/transactions'
# returns native TRX transactions. A TRC-20 transfer appears in BOTH - as a token record and as the
# TriggerSmartContract that carried it - so the two are joined by transaction hash: the token record supplies the
# amounts, the native one supplies the gas that was burned.
class TronFetcher(ChainFetcher):
    location_id = AssetLocation.TRX_BLOCKCHAIN
    native_symbol = 'TRX'
    native_name = "Tron"
    display_symbol = 'TRX'
    icon_name = 'tron.png'
    native_dust_threshold = '0.001'

    def __init__(self):
        super().__init__()
        self.name = self.tr("&Tron")
        self._new_cursor = ''
        self._unspent_gas = {}   # tx hash -> the part of its fee that hasn't been charged to anything yet

    # ------------------------------------------------------------------------------------------------------------------
    def _api_key(self) -> str:
        key = JalSettings().getStr("ApiKey_TronGrid").strip()
        if not key:
            raise Statement_ImportError(
                self.tr("TronGrid API key isn't set - fill it in Settings/Preferences/Blockchain"))
        return key

    # Executes one paged GET against TronGrid and returns the 'data' list. Paging follows the documented
    # fingerprint cursor rather than an offset, which the API caps.
    def _get_pages(self, endpoint: str, params: dict) -> list:
        headers = {"TRON-PRO-API-KEY": self._api_key()}
        records = []
        fingerprint = ''
        for _ in range(_MAX_PAGES):
            query = dict(params, limit=_PAGE_SIZE)
            if fingerprint:
                query['fingerprint'] = fingerprint
            request = WebRequest(WebRequest.GET, f"{_API_ROOT}{endpoint}", params=query, headers=headers)
            self._wait_for(request)
            try:
                answer = json.loads(request.data())
            except (json.JSONDecodeError, TypeError):
                raise Statement_ImportError(self.tr("Unexpected answer from TronGrid: ") + f"{request.data()}")
            if not answer.get('success', False):
                raise Statement_ImportError(self.tr("TronGrid request failed: ") + f"{answer.get('error', answer)}")
            records += answer.get('data', [])
            self._report_page()
            fingerprint = answer.get('meta', {}).get('fingerprint', '')
            if not fingerprint:
                break
        else:
            logging.warning(self.tr("Too many pages returned by TronGrid, the history may be incomplete"))
        return records

    # The cursor is the block timestamp of the last imported transaction, in milliseconds as the API reports it.
    # It is used as an exclusive lower bound: 'min_timestamp' is inclusive, so 1 ms is added to avoid re-importing
    # the transaction the previous run ended on.
    def _min_timestamp(self) -> int:
        cursor = self._cursor()
        try:
            return int(cursor) + 1
        except (TypeError, ValueError):
            return 0

    # ------------------------------------------------------------------------------------------------------------------
    def _fetch(self) -> str:
        address = self._account.address()
        if not is_tron_address(address):
            raise Statement_ImportError(self.tr("Not a valid Tron address: ") + address)
        params = {'order_by': 'block_timestamp,asc', 'min_timestamp': self._min_timestamp()}
        tokens = self._get_pages(f"/v1/accounts/{address}/transactions/trc20", params)
        native = self._get_pages(f"/v1/accounts/{address}/transactions", params)
        self._unspent_gas = self._gas_by_hash(native)
        latest = self._min_timestamp() - 1

        # Tokens first, so that the gas of a transaction is charged to the assets it moved and only what is left of
        # it - a call that moved nothing out - becomes the chain action that burned it
        for record in tokens:
            latest = max(latest, int(record.get('block_timestamp', 0)))
            self._process_token_transfer(record)
        for record in native:
            latest = max(latest, int(record.get('block_timestamp', 0)))
            self._process_native_transaction(record, address)
        return str(latest) if latest > 0 else ''

    # Gas burned by each native transaction, keyed by hash. Tron charges bandwidth and energy, both settled in TRX;
    # 'fee' in the result record is their total and is 0 when the account's free allowance covered the transaction.
    @staticmethod
    def _gas_by_hash(native: list) -> dict:
        gas = {}
        for record in native:
            results = record.get('ret', [])
            fee = results[0].get('fee', 0) if results else 0
            gas[record.get('txID', '')] = Decimal(str(fee)) / _SUN
        return gas

    # The gas of a transaction that hasn't been charged yet, which taking it here spends.
    #
    # Tron reports the fee PER TRANSACTION, not per leg, and a transaction may hold several legs: two token
    # transfers of a multisend, or a token transfer plus the contract call that carried it. Every one of them reads
    # the same number out of the fee dictionary, so a fee that is read without being consumed is charged as many
    # times as the transaction has legs - burning TRX that never left the wallet. It belongs to the transaction, so
    # it is spent once, by whichever leg reaches it first. This is what the EVM and Solana fetchers do with
    # 'remaining_gas' inside _emit_transfers(); on Tron the legs arrive from two different endpoints in two separate
    # loops, so the state has to outlive them both.
    def _take_gas(self, tx_hash: str) -> Decimal:
        fee = self._unspent_gas.get(tx_hash, Decimal('0'))
        self._unspent_gas[tx_hash] = Decimal('0')
        return fee

    @staticmethod
    def _contract_of(record: dict) -> dict:
        contracts = record.get('raw_data', {}).get('contract', [])
        return contracts[0] if contracts else {}

    # ------------------------------------------------------------------------------------------------------------------
    def _process_token_transfer(self, record: dict) -> None:
        info = record.get('token_info', {})
        address = info.get('address', '')
        tx_hash = record.get('transaction_id', '')
        if not is_tron_address(address):
            self._skip(self.tr("token with a malformed contract address"), tx_hash,
                       self._timestamp_of(record), self._token_details(record))
            return
        incoming = record.get('to', '') == self._account.address()
        try:
            decimals = int(info.get('decimals', 0))
            amount = Decimal(record.get('value', '0')) / (Decimal('10') ** decimals)
        except (ValueError, ArithmeticError):
            self._skip(self.tr("token transfer with an unreadable amount"), tx_hash,
                       self._timestamp_of(record), self._token_details(record))
            return
        # The spam policy runs before anything is created: a rejected token becomes no asset, no symbol and no
        # operation, so attacker-chosen names never reach the database.
        # Both hints below matter for a real token: without them an incoming transfer of an asset JAL can't price
        # is dust by definition, which would quarantine the very first USDT a wallet ever receives.
        counterparty = record.get('from', '') if incoming else record.get('to', '')
        known_counterparty = self._is_own_address(counterparty)
        candidate = TokenCandidate(location_id=self.location_id, address=address, symbol=info.get('symbol', ''),
                                   name=info.get('name', ''), incoming=incoming, amount=amount,
                                   known_counterparty=known_counterparty,
                                   value=self._value_of(address, amount, self._timestamp_of(record)))
        if not self._filter.accept(candidate):
            self._skip(self.tr("token quarantined as dust/spam"), tx_hash, self._timestamp_of(record),
                       self._token_details(record, amount))
            return
        asset_id = self._token_asset_id(info.get('symbol', ''), info.get('name', ''), address=address)
        # Gas is charged in TRX, never in the token that moved, and only the sender pays it
        fee = self._take_gas(tx_hash) if not incoming else Decimal('0')
        fee_asset_id = self._native_asset_id() if fee > Decimal('0') else None
        note = '' if known_counterparty else self._counterparty_note(record)
        self._add_transfer(self._timestamp_of(record), asset_id, amount, incoming, tx_hash,
                           note=note, fee=fee, fee_asset_id=fee_asset_id,
                           counterparty=counterparty)

    def _process_native_transaction(self, record: dict, address: str) -> None:
        contract = self._contract_of(record)
        tx_type = contract.get('type', '')
        tx_hash = record.get('txID', '')
        if tx_type == 'TransferContract':
            self._process_native_transfer(record, contract, address)
            return
        if tx_type == 'TriggerSmartContract':
            # A contract call either carried a token transfer - already imported from the token endpoint, where the
            # amounts are - or moved nothing and only burned gas, which the chain action below records. Either
            # way there is nothing to add here.
            data = contract.get('parameter', {}).get('value', {}).get('data', '')
            if data[:8] in (_METHOD_TRANSFER, _METHOD_TRANSFER_FROM):
                return
            self._process_gas_only_call(record, contract, data)
            return
        if tx_type == 'WithdrawBalanceContract':
            self._process_staking_reward(record)
            return
        if tx_type in ('FreezeBalanceV2Contract', 'WithdrawExpireUnfreezeContract') + _STAKING_COMMANDS:
            self._process_staking(record, contract)
            return
        if tx_type == 'CancelAllUnfreezeV2Contract':
            raise Statement_ImportError(self.tr("Cancelled unfreezing isn't supported yet: ") + tx_hash)
        self._skip(self.tr("unsupported transaction type: ") + tx_type, tx_hash,
                   self._timestamp_of(record), self._contract_details(record))

    def _process_native_transfer(self, record: dict, contract: dict, address: str) -> None:
        value = contract.get('parameter', {}).get('value', {})
        tx_hash = record.get('txID', '')
        try:
            amount = Decimal(str(value.get('amount', 0))) / _SUN
        except ArithmeticError:
            self._skip(self.tr("native transfer with an unreadable amount"), tx_hash,
                       self._timestamp_of(record), self._contract_details(record))
            return
        owner = tron_address_from_hex(value.get('owner_address', ''))
        incoming = owner != address
        # Address-poisoning dust: a few sun sent from an address that mimics one the user really deals with, so
        # that a later copy-paste from the history sends funds to the attacker. It is still real TRX that changed
        # the wallet's balance - unlike a spam token it carries no contract and can't be a honeypot - so it is
        # imported as a DustAttack payment rather than dropped, just not as an ordinary Transfer implying a real
        # counterparty (see ChainFetcher._is_native_dust).
        if incoming and self._is_native_dust(amount, self._is_own_address(owner)):
            self._add_payment(JSF.PAYMENT_DUST_ATTACK, self._timestamp_of(record), self._native_asset_id(), amount,
                              tx_hash, note=self._native_counterparty_note(value))
            return
        fee = self._take_gas(tx_hash) if not incoming else Decimal('0')
        asset_id = self._native_asset_id()
        counterparty = owner if incoming else tron_address_from_hex(value.get('to_address', ''))
        note = '' if self._is_own_address(counterparty) else self._native_counterparty_note(value)
        self._add_transfer(self._timestamp_of(record), asset_id, amount, incoming, tx_hash,
                           note=note,
                           fee=fee, fee_asset_id=asset_id if fee > Decimal('0') else None,
                           counterparty=counterparty)

    # A call that transferred nothing and only burned gas: a token approval, a contract call, or a transaction
    # that ran out of energy and failed - the fee is charged either way.
    #
    # Nothing is recorded when there is no gas left to charge, which happens two ways: the account's free bandwidth
    # covered the call, or the call DID move assets and they already carry the fee on their outgoing leg. The second
    # is the multisend/router shape - such a call isn't a bare transfer(), so it reaches this path even though the
    # token endpoint has already reported everything it moved.
    def _process_gas_only_call(self, record: dict, contract: dict, data: str) -> None:
        tx_hash = record.get('txID', '')
        # Only the transaction's owner pays for it. The native endpoint returns every transaction the wallet took
        # PART in, not only the ones it sent - each incoming transfer is one - so a call someone else paid for
        # reaches this path too, and charging its fee here would invent a cost the wallet never had.
        owner = tron_address_from_hex(contract.get('parameter', {}).get('value', {}).get('owner_address', ''))
        if owner != self._account.address():
            self._skip(self.tr("contract call paid for by another address"), tx_hash,
                       self._timestamp_of(record), self._contract_details(record))
            return
        fee = self._take_gas(tx_hash)
        if fee <= Decimal('0'):
            self._skip(self.tr("contract call with no gas left to charge"), tx_hash,
                       self._timestamp_of(record), self._contract_details(record))
            return
        self._add_payment(JSF.PAYMENT_GAS_FEE, self._timestamp_of(record), self._native_asset_id(), fee,
                          tx_hash, note=self._gas_note(record, contract, data), event=self._gas_event(record, data))

    # The call the gas paid for, as the chain states it and untranslated - the rule EVMFetcher._call_note follows.
    # The revert reason is appended because it is the one thing the operation's subtype does not already carry.
    def _gas_note(self, record: dict, contract: dict, data: str) -> str:
        call = self._call_note(contract, data)
        result = self._failure_of(record)
        if not result:
            return call
        return f"{call} ({result})" if call else result

    # "approve(<spender>) @ <token>" for an approval, "<selector> @ <contract>" for anything else. The contract is
    # always named: this fetcher resolves no subject (it has no address lookup of its own yet), so the note is the
    # only place the token an approval was granted over is recorded. TronGrid decodes no method name, so a call that
    # is not an approval has nothing but its selector to give.
    def _call_note(self, contract: dict, data: str) -> str:
        value = contract.get('parameter', {}).get('value', {})
        called = tron_address_from_hex(value.get('contract_address', ''))
        if data[:8] == _METHOD_APPROVE:
            spender = tron_address_from_hex(data[8:72][-40:]) if len(data) >= 72 else ''
            call = f"approve({spender})" if spender else "approve()"
        else:
            call = data[:8]
        if not called:
            return call
        return f"{call} @ {called}" if call else called

    # ... and the same facts as a stored value.
    def _gas_event(self, record: dict, data: str) -> str:
        if self._failure_of(record):
            return JSF.EVENT_FAILED
        if data[:8] == _METHOD_APPROVE:
            return JSF.EVENT_AUTHORIZATION
        return JSF.EVENT_CONTRACT_CALL

    # Why the transaction failed, as the chain names it ('OUT_OF_ENERGY', 'REVERT'), or '' when it did not fail
    def _failure_of(self, record: dict) -> str:
        result = record.get('ret', [{}])[0].get('contractRet', '')
        return result if result and result != 'SUCCESS' else ''

    # Frozen TRX stays the wallet's but can't be spent, so it is booked in a staking box, like any pool stake:
    # the freeze moves it in, the withdrawal of an expired unfreeze moves it back out.
    def _process_staking(self, record: dict, contract: dict) -> None:
        tx_hash = record.get('txID', '')
        value = contract.get('parameter', {}).get('value', {})
        if tron_address_from_hex(value.get('owner_address', '')) != self._account.address():
            self._skip(self.tr("staking transaction of another address"), tx_hash,
                       self._timestamp_of(record), self._contract_details(record))
            return
        tx_type = contract.get('type', '')
        if tx_type in _STAKING_COMMANDS or self._failure_of(record):
            self._staking_command(record, tx_type)
            return
        filling = tx_type == 'FreezeBalanceV2Contract'
        try:
            if filling:
                amount = Decimal(str(value.get('frozen_balance', 0))) / _SUN
            else:
                amount = Decimal(str(self._transaction_info(tx_hash)['withdraw_expire_amount'])) / _SUN
        except (KeyError, TypeError, ArithmeticError):
            raise Statement_ImportError(self.tr("Unreadable amount of a staking transaction: ") + tx_hash)
        if amount <= Decimal('0'):
            self._skip(self.tr("staking transaction of zero"), tx_hash,
                       self._timestamp_of(record), self._contract_details(record))
            return
        native = self._native_asset_id()
        box = self._wallet_box_account(_STAKING_PROTOCOL, self._box_name(), filling=filling)
        note = self.tr("TRX frozen") if filling else self.tr("Unfrozen TRX withdrawn")
        if box:
            note = self._joined_note(_STAKING_PROTOCOL, note)
        else:
            note = self._joined_note(self._custody_mark(_STAKING_PROTOCOL), note)
            self._skip(self.tr("frozen TRX with no box to hold it - assign the leg by hand"), tx_hash,
                       self._timestamp_of(record), self._contract_details(record))
        fee = self._take_gas(tx_hash)
        self._add_transfer(self._timestamp_of(record), native, amount, not filling, tx_hash, note=note,
                           fee=fee, fee_asset_id=native if fee > Decimal('0') else None, far_side=box)

    # An unfreeze, a vote or a failed staking transaction: nothing moves, only the gas it burned (usually none -
    # bandwidth covers it) is booked
    def _staking_command(self, record: dict, tx_type: str) -> None:
        tx_hash = record.get('txID', '')
        fee = self._take_gas(tx_hash)
        if fee <= Decimal('0'):
            self._skip(self.tr("staking command that moves nothing"), tx_hash,
                       self._timestamp_of(record), self._contract_details(record))
            return
        failure = self._failure_of(record)
        self._add_payment(JSF.PAYMENT_GAS_FEE, self._timestamp_of(record), self._native_asset_id(), fee, tx_hash,
                          note=f"{tx_type} ({failure})" if failure else tx_type,
                          event=JSF.EVENT_FAILED if failure else JSF.EVENT_POSITION_COMMAND)

    def _box_name(self) -> str:
        return self._account.name() + ": " + self.tr("frozen TRX")

    # The node's record of a transaction - the only place the amount of an expired-unfreeze withdrawal is given
    def _transaction_info(self, tx_hash: str) -> dict:
        request = WebRequest(WebRequest.POST_JSON, f"{_API_ROOT}/wallet/gettransactioninfobyid",
                             params={'value': tx_hash}, headers={"TRON-PRO-API-KEY": self._api_key()})
        self._wait_for(request)
        try:
            answer = json.loads(request.data())
        except (json.JSONDecodeError, TypeError):
            answer = None
        if not isinstance(answer, dict) or answer.get('id') != tx_hash:
            raise Statement_ImportError(self.tr("Unexpected answer from TronGrid: ") + f"{request.data()}")
        return answer

    # Staking rewards accumulate on-chain and are credited to the wallet when they are claimed. The claimed amount
    # isn't in the contract parameters - it is the 'withdraw_amount' the node reports for the transaction.
    def _process_staking_reward(self, record: dict) -> None:
        tx_hash = record.get('txID', '')
        try:
            amount = Decimal(str(record.get('withdraw_amount', 0))) / _SUN
        except ArithmeticError:
            self._skip(self.tr("staking reward with an unreadable amount"), tx_hash,
                       self._timestamp_of(record), self._contract_details(record))
            return
        if amount <= Decimal('0'):
            self._skip(self.tr("staking reward claim of zero"), tx_hash,
                       self._timestamp_of(record), self._contract_details(record))
            return
        self._add_payment(JSF.PAYMENT_STAKING_REWARD, self._timestamp_of(record), self._native_asset_id(), amount,
                          tx_hash, note=self.tr("Staking reward"))

    # ------------------------------------------------------------------------------------------------------------------
    # Value of the transfer in the account currency, or None when the token can't be priced. A token JAL already
    # holds is priced from its stored quotes; a token seen for the first time has none, and None is what tells the
    # filter it can't judge the transfer by value (it then relies on the allow-list and the counterparty instead).
    def _value_of(self, address: str, amount: Decimal, timestamp: int):
        id_type = AssetLocation.address_id_of(self.location_id)
        symbol = JalSymbol.find_by_identifier(id_type, address)
        if not symbol.id():
            return None
        rate = symbol.asset().quote(timestamp, self._account.currency())[1]
        return amount * rate if rate else None

    def _timestamp_of(self, record: dict) -> int:
        return int(record.get('block_timestamp', 0)) // 1000   # the API reports milliseconds of the UTC JAL stores

    # What a skipped token record was, for the log: "<amount> <symbol>, <sender> → <receiver>"
    def _token_details(self, record: dict, amount: Decimal = None) -> str:
        token = record.get('token_info', {}).get('symbol', '')
        if amount is not None:
            token = f"{remove_exponent(amount)} {token}"
        return f"{token}, {self._counterparty_note(record)}"

    # The same for a native transaction: its type and the address that sent it
    def _contract_details(self, record: dict) -> str:
        contract = self._contract_of(record)
        owner = contract.get('parameter', {}).get('value', {}).get('owner_address', '')
        return ', '.join(filter(None, [contract.get('type', ''), tron_address_from_hex(owner) if owner else '']))

    # Both counterparties are shown, sender first, so the note holds the whole movement regardless of its direction.
    # Left empty by the caller when the other side is a wallet of the user's own - it says nothing the operation
    # doesn't already show.
    @staticmethod
    def _counterparty_note(record: dict) -> str:
        return f"{record.get('from', '')} → {record.get('to', '')}"

    @staticmethod
    def _native_counterparty_note(value: dict) -> str:
        sender = tron_address_from_hex(value.get('owner_address', ''))
        receiver = tron_address_from_hex(value.get('to_address', ''))
        return f"{sender} → {receiver}"


SettingsRegistry.register(SettingDescriptor(
    key="DustThreshold_TRX",
    page=QT_TRANSLATE_NOOP("Preferences", "Blockchain"),
    label=QT_TRANSLATE_NOOP("Preferences", "TRX dust threshold"), default=TronFetcher.native_dust_threshold,
    tooltip=QT_TRANSLATE_NOOP("Preferences",
                              "An incoming TRX transfer below this amount, from an address you never dealt with, "
                              "is recorded as a dust attack instead of an ordinary transfer.")))
