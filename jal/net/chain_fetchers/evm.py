import json
import logging
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from PySide6.QtCore import QT_TRANSLATE_NOOP

from jal.constants import AssetLocation, AccountData, PredefinedAccountType
from jal.data_import.statement import Statement_ImportError, JSF
from jal.data_import.token_filter import TokenCandidate
from jal.db.account import JalAccount
from jal.db.settings_registry import SettingsRegistry, SettingDescriptor
from jal.db.symbol import JalSymbol
from jal.db.address_match import impersonated_target
from jal.db.token_blacklist import normalize_address, is_evm_address
from jal.db.protocols import protocol_category, protocol_name, ProtocolCategory
from jal.net import benqi, lido, stakelink
from jal.net.chain_fetchers.evm_protocols import EvmProtocols, _HaltImport

# This module has no JAL_FETCHER_CLASS on purpose: it is the shared base of the EVM chains, not a selectable chain
# itself. Each concrete chain (Ethereum, Arbitrum, Avalanche, ...) is a thin subclass in its own module that only
# sets the 'chainid', the native coin and - where the chain isn't served by Etherscan - the endpoint to read it from.
# See ethereum.py / arbitrum.py / avalanche.py.
#
# It is built in three layers: evm_api.py reads the chain, evm_protocols.py knows single protocols, and this module
# classifies the transactions.

_METHOD_APPROVE = '0x095ea7b3'    # approve(address,uint256) selector, the one gas-only call worth naming apart
_TOKEN_SEND_METHODS = ('0xa9059cbb', '0x23b872dd')    # transfer(address,uint256), transferFrom(address,address,uint256)

# What a transaction that moved NOTHING was, read from the method it called. Curated by hand like the protocol
# registry and for the same reason: a wrong entry mis-files a record, and an unknown name is answered honestly by the
# generic EVENT_CONTRACT_CALL rather than guessed at. Keyed on the name and not on the selector, so that a variant of
# one signature (claim() and claim(address) are different selectors) is recognized as the same act.
#
# What makes a 'claim' a no-op is the branch this is read in: nothing moved, so the claim claimed zero.
_CALL_EVENTS = {
    'approve': JSF.EVENT_AUTHORIZATION,            # ... and the selector above catches it with no ABI at all
    'setApprovalForAll': JSF.EVENT_AUTHORIZATION,
    'approveDelegation': JSF.EVENT_AUTHORIZATION,
    'permit': JSF.EVENT_AUTHORIZATION,
    'toggleOperator': JSF.EVENT_AUTHORIZATION,
    'cooldown': JSF.EVENT_POSITION_COMMAND,
    'claim': JSF.EVENT_NO_OP,
    'claimRewards': JSF.EVENT_NO_OP,
    'claimRewardsAndStake': JSF.EVENT_NO_OP
}


# What a transaction did to the wallet, and the protocol it went through
@dataclass
class _Movement:
    tx: dict
    timestamp: int
    tx_hash: str
    own_record: dict | None    # the wallet's own record, None if it didn't sign the transaction
    gas: Decimal               # paid by the wallet
    is_error: bool
    deltas: dict               # {asset_id: net movement}, see _wallet_deltas()
    outs: dict                 # the part of deltas that left the wallet
    ins: dict                  # the part of deltas that arrived
    contract: str              # that the wallet called, '' if it didn't sign the transaction
    category: str | None       # ProtocolCategory of the contract
    protocol: str              # its name

    @property
    def own(self) -> bool:
        return self.own_record is not None

    @property
    def is_exchange(self) -> bool:
        return len(self.outs) == 1 and len(self.ins) == 1


# ----------------------------------------------------------------------------------------------------------------------
# Fetches the transaction history of an EVM wallet from an Etherscan-compatible API and turns it into JSF.
#
# Three account endpoints are read and they do not overlap: 'txlist' returns the top-level transactions the wallet
# sent or received (native coin movements and the gas of everything it initiated), 'tokentx' returns ERC-20 token
# movements, and 'txlistinternal' returns the native coin that contracts moved on the wallet's behalf (a swap output,
# a withdrawal). They are tied together by transaction hash, and the fetcher classifies each transaction as a WHOLE:
# all of a hash's legs are gathered, netted per asset, and turned into a single operation (a transfer, a swap, a gas
# fee, a reward), rather than each leg becoming its own transfer. A one-asset-out one-asset-in transaction is a swap
# only when it goes through a known swap router (see the protocol registry); an unknown or deferred shape halts the
# import at that transaction (_fetch) instead of being booked as something misleading.
class EVMFetcher(EvmProtocols):
    icon_name = ''
    # Dust threshold is shared by every EVM chain this fetcher backs whose native coin is ETH (Ethereum, Arbitrum,
    # ...). A chain with a native coin of its own (Avalanche) is worth a different amount per unit and overrides it.
    native_dust_threshold = '0.0000001'

    def __init__(self):
        super().__init__()
        self._new_cursor = ''
        self._supplied = None    # {"<container>:<token>": principal held by a DEPOSIT protocol}, loaded by _fetch

    # The cursor is the block number of the last imported transaction; the next fetch starts at the following block.
    # A block is immutable once mined, so everything up to and including the cursor block was already seen in full.
    def _start_block(self) -> int:
        cursor = self._cursor()
        try:
            return int(cursor) + 1
        except (TypeError, ValueError):
            return 0

    # ------------------------------------------------------------------------------------------------------------------
    def _fetch(self) -> str:
        address = self._address()
        if not is_evm_address(address):
            raise Statement_ImportError(self.tr("Not a valid EVM address: ") + address)
        start_block = self._start_block()
        self._window_limit = None
        self._supplied = self._load_supplied()
        native = self._get_pages("txlist", start_block)
        tokens = self._get_pages("tokentx", start_block)
        internal = self._get_pages("txlistinternal", start_block)
        transactions = self._within_window(self._group_by_transaction(native, tokens, internal))

        # Transactions are imported in block order. When the classifier meets a shape it can't support it raises
        # _HaltImport: the current block is rolled back whole and the import stops there, keeping every earlier block
        # (which is complete and safe) and parking the cursor just before the halting block. The next fetch resumes
        # from that block and re-tries it - so once the protocol registry or a new operation type catches up, the
        # transaction imports on its own without any manual replay. A block is committed atomically: its operations
        # become safe only once the whole block has classified without a halt.
        last_safe_block = start_block - 1
        checkpoint, supplied = self._checkpoint(), dict(self._supplied)
        current_block = None
        for tx in transactions:
            if current_block is not None and tx['block'] != current_block:
                last_safe_block = current_block
                checkpoint, supplied = self._checkpoint(), dict(self._supplied)
            current_block = tx['block']
            try:
                self._classify_transaction(tx)
            except _HaltImport as halt:
                self._complete = False
                self._restore(checkpoint)   # drop this block's partial operations - it is retried next fetch
                self._supplied = supplied
                self._skip(self.tr("import stopped at an unsupported transaction (") + halt.reason
                           + self.tr("); it will be retried next time"), tx['hash'], tx['timestamp'],
                           self._transaction_details(tx))
                return str(last_safe_block) if last_safe_block >= start_block else ''
        latest = current_block if current_block is not None else start_block - 1
        return str(latest) if latest >= start_block else ''

    # Snapshot of how many operations (and assets) each JSF section holds, used to roll a partially-built block back.
    def _checkpoint(self) -> dict:
        return {section: len(self._data.get(section, [])) for section in
                (JSF.ASSETS, JSF.TRANSFERS, JSF.ASSET_PAYMENTS, JSF.SWAPS, JSF.BRIDGES, JSF.CONVERSIONS)}

    # Discards everything appended since the checkpoint - the operations of the halting block and any asset records it
    # created (a still-unused asset is harmless, but dropping it keeps the statement identical to a clean re-fetch).
    def _restore(self, checkpoint: dict) -> None:
        for section, length in checkpoint.items():
            if section in self._data:
                del self._data[section][length:]

    # ------------------------------------------------------------------------------------------------------------------
    # Classifies a whole transaction into one operation. The wallet's asset movements are netted per asset first, then
    # the shape (what left, what arrived) plus the contract the wallet interacted with decide the operation.
    def _classify_transaction(self, tx: dict) -> None:
        m = self._measure(tx)
        # Nothing moved: an approval, a reverted transaction, or a contract call whose only effect was spam we
        # filtered out. If it was the wallet's own transaction the event itself is recorded, with its gas as the cost.
        if not m.outs and not m.ins:
            self._book_gas(m.timestamp, m.tx_hash, m.gas, m.own_record, m.is_error)
            return
        if m.category is None:
            self._check_hub(m)
        m.contract, m.category, m.protocol = self._forwarded_protocol(m.own, m.outs, m.ins,
                                                                      m.contract, m.category, m.protocol)
        process = {
            ProtocolCategory.LENDING: self._process_lending,
            ProtocolCategory.BRIDGE: self._process_cross_chain,
            ProtocolCategory.REWARD: self._process_reward,
            ProtocolCategory.CUSTODY: self._process_custody,
            ProtocolCategory.DEPOSIT: self._process_deposit,
            ProtocolCategory.SWAP: self._process_swap,
            ProtocolCategory.AGGREGATOR: self._process_aggregator
        }.get(m.category, self._process_unregistered)
        process(m)

    # Nets what the transaction moved and finds the protocol the wallet called. Interest and dust are booked here, as
    # they are no part of what is classified, so a transaction may be measured only once.
    def _measure(self, tx: dict) -> _Movement:
        own_record = self._own_record(tx)
        own = own_record is not None
        timestamp = tx['timestamp']
        self._extract_lending_interest(tx, timestamp)
        deltas = self._wallet_deltas(tx)
        # Address-poisoning dust is pulled out before anything below looks at 'deltas': it is never part of a
        # swap/lending/bridge shape, and left in it would skew that classification (a real single-asset receive
        # would suddenly look like two assets moving). See _extract_native_dust.
        self._extract_native_dust(deltas, timestamp, tx['hash'])
        self._extract_poisoning_dust(deltas, timestamp, tx['hash'])
        outs = {asset_id: data for asset_id, data in deltas.items() if data['amount'] < 0}
        ins = {asset_id: data for asset_id, data in deltas.items() if data['amount'] > 0}
        contract = self._norm(own_record.get('to', '')) if own else ''
        category = protocol_category(self.location_id, contract)
        protocol = self._protocol_name(contract)
        if category is None and own and self._is_fluid_token(contract):
            category = ProtocolCategory.LENDING
        if category is not None and self._is_token_send(own_record, contract, outs, ins):
            category, protocol = None, ''    # a registered contract that is also a token (stETH) only being sent
        return _Movement(tx=tx, timestamp=timestamp, tx_hash=tx['hash'], own_record=own_record,
                         gas=self._gas_of(own_record) if own else Decimal('0'),
                         is_error=own and own_record.get('isError', '0') == '1',
                         deltas=deltas, outs=outs, ins=ins, contract=contract, category=category, protocol=protocol)

    # Halts on an asset that moved with the hub of a protocol through a contract that isn't registered
    def _check_hub(self, m: _Movement) -> None:
        hub = self._hub_moved_with(m.deltas)
        if hub:
            # Naming both lets the user register the contract (and add it to the readers of the hub's positions)
            raise _HaltImport(protocol_name(self.location_id, hub)
                              + self.tr(" reached through an unregistered contract ") + m.contract)

    def _process_lending(self, m: _Movement) -> None:
        if m.contract == benqi.SAVAX.get(self.location_id) and not self._is_benqi_stake(m.outs, m.ins):
            self._emit_benqi_unstake(m.timestamp, m.outs, m.ins, m.tx_hash, m.gas, m.contract)
            return
        # One asset in, one out - supplying to (or withdrawing from) a lending protocol, wrapping a coin, or
        # staking it: the position is kept, only its shape changes, so it is a basis-preserving Conversion.
        if m.is_exchange:
            self._emit_conversion(m.timestamp, m.outs, m.ins, m.tx_hash, m.gas, m.protocol)
            return
        # A withdrawal of no more than the interest accrued burns nothing, so nothing leaves the wallet
        a_token = self._settled_rebasing_token(m.tx)
        if a_token is not None and not m.outs and len(m.ins) - (a_token in m.ins) == 1:
            self._emit_withdrawal_of_interest(m.timestamp, a_token, m.ins, m.tx_hash, m.gas, m.protocol)
            return
        # A protocol may also just pay out - a reward accrued on the supplied position, delivered with nothing
        # going the other way. That is a real inflow with no counterpart, which is what a StakingReward is.
        if m.ins and not m.outs:
            self._emit_rewards(m.timestamp, m.ins, m.tx_hash, m.gas, m.protocol)
            return
        raise _HaltImport(self.tr("unrecognized lending/wrap shape"))

    def _process_cross_chain(self, m: _Movement) -> None:
        self._emit_cross_chain_leg(m.timestamp, m.deltas, m.outs, m.ins, m.tx_hash, m.gas, m.own_record, m.is_error,
                                   m.protocol, m.contract)

    def _process_reward(self, m: _Movement) -> None:
        if m.outs or not m.ins:
            raise _HaltImport(self.tr("unrecognized reward-claim shape"))
        self._emit_rewards(m.timestamp, m.ins, m.tx_hash, m.gas, m.protocol)

    # The contract keeps the asset on the wallet's behalf and hands back no receipt token, so nothing about
    # the position changes hands: what leaves is still owned, what comes back was owned all along. Both
    # directions are therefore plain transfers - never income (which is what REWARD would make of a return of
    # the wallet's own money) and never a disposal. The counterparty is an address JAL doesn't know, so the
    # import asks which account it stands for, and the balance lives on in that account. Anything the position
    # earned inside the container is invisible here and stays unrecognized until it is actually claimed.
    def _process_custody(self, m: _Movement) -> None:
        if m.contract == lido.WITHDRAWAL_QUEUE.get(self.location_id):
            self._emit_lido_queue(m.timestamp, m.outs, m.ins, m.tx_hash, m.gas, m.contract)
            return
        if m.contract == stakelink.PRIORITY_POOL \
                and self._emit_stakelink(m.timestamp, m.outs, m.ins, m.tx_hash, m.gas):
            return
        self._check_custody_shape(m)
        self._emit_custody_transfers(m)

    # The same, but what comes back above everything supplied is interest
    def _process_deposit(self, m: _Movement) -> None:
        self._check_custody_shape(m)
        m.gas = self._split_deposit_interest(m.timestamp, m.deltas, m.tx_hash, m.gas, m.protocol)
        if m.deltas:
            self._emit_custody_transfers(m)

    def _check_custody_shape(self, m: _Movement) -> None:
        if m.outs and m.ins:   # something was given back in exchange - that is not custody, don't guess at it
            raise _HaltImport(self.tr("unrecognized custody shape"))

    def _emit_custody_transfers(self, m: _Movement) -> None:
        self._emit_transfers(m.timestamp, m.deltas, m.tx_hash, m.gas, m.own_record, m.is_error,
                             mark=self._custody_mark(m.protocol))

    def _process_swap(self, m: _Movement) -> None:
        if not m.is_exchange:
            raise _HaltImport(self.tr("unrecognized swap shape"))
        self._emit_swap(m.timestamp, m.outs, m.ins, m.tx_hash, m.gas, m.protocol)

    def _process_aggregator(self, m: _Movement) -> None:
        if m.is_exchange:                              # both legs on this chain -> a same-chain swap
            self._process_swap(m)
        else:   # a single leg -> one side of a cross-chain move, whose counterpart lives on another chain
            self._process_cross_chain(m)

    # The contract (if any) is unregistered. What is neither settled for the wallet nor an exchange is a plain transfer:
    # assets sent out (a payment, a deposit to an exchange) or received from the outside world (an ordinary receive, an
    # airdrop that passed the spam filter).
    def _process_unregistered(self, m: _Movement) -> None:
        if m.own:
            self._check_not_an_exchange(m)
        elif self._process_unsigned(m):
            return
        self._emit_transfers(m.timestamp, m.deltas, m.tx_hash, m.gas, m.own_record, m.is_error)

    # Books what a protocol did for the wallet in a transaction somebody else signed, False if it is nothing of the kind
    def _process_unsigned(self, m: _Movement) -> bool:
        # A swap the wallet never signed. An intent-based DEX (CoW Protocol, and the same way 1inch Fusion, UniswapX
        # or 0x Settler work) is gasless for the user: the order is signed off-chain and a SOLVER submits the batch
        # that settles it, so the wallet is neither the 'from' nor the 'to' of the transaction and appears only in its
        # token/internal legs. There is no own record, hence no interacted-with contract and no category above - and
        # the transaction would fall through to two plain transfers, which is what it did.
        # The protocol is therefore read off the address the assets actually moved with, and only when BOTH sides
        # moved with that same one: that is what makes the pair one exchange rather than two movements that happen to
        # share a hash. The fee is not lost by taking gas as zero - the wallet paid none, and the protocol's own fee
        # is already inside the amounts the chain reports.
        settled_by = self._settling_swap_protocol(m.outs, m.ins) if m.is_exchange else ''
        if settled_by:
            self._emit_swap(m.timestamp, m.outs, m.ins, m.tx_hash, Decimal('0'), settled_by)
            return True

        # ... and a reward CLAIMED FOR this wallet rather than BY it. Merkl and the other distributors let anyone
        # submit the claim on a recipient's behalf, so the beneficiary may sign nothing and pay no gas: the wallet
        # then appears only in the token leg, exactly as above, and the payout falls through to a plain incoming
        # transfer - a leg no settlement can ever pair, opened at a zero cost basis, with the income never recognized.
        #
        # What makes it readable is the registry entry itself, and only that. A REWARD contract is by definition one
        # that pays out a CLAIMABLE reward - it pays what the recipient earned, whoever presses the button - and the
        # category is decided per address by hand, with the returned-principal cases deliberately kept out of it
        # (stake.link's PriorityPool is CUSTODY and not REWARD for exactly that reason, see protocols.py). So who
        # signed says nothing here that the payer's address doesn't already say, which is as well: the signer is not
        # in what a fetch reads at all - 'txlist' returns only the transactions the wallet is the 'from' or 'to' of,
        # and this one is neither.
        #
        # Gas is taken as zero because the wallet paid none; whoever signed the claim books it on their own account.
        claimed_from = self._claimed_reward_protocol(m.ins) if m.ins and not m.outs else ''
        if claimed_from:
            self._emit_rewards(m.timestamp, m.ins, m.tx_hash, Decimal('0'), claimed_from)
            return True
        return False

    # A transaction the wallet signed that both spends and receives an asset is a swap/lending/bridge through an unknown
    # contract - it must never be guessed at; likewise an unfamiliar multi-asset shape or an own-initiated pure
    # acquisition (a claim whose cost basis we can't establish) halts, to be revisited once the registry knows the
    # contract.
    def _check_not_an_exchange(self, m: _Movement) -> None:
        if m.is_exchange:
            # Naming the contract lets the user add it to the protocol registry with the right category and re-fetch.
            raise _HaltImport(self.tr("asset exchange through an unregistered contract ") + m.contract)
        if m.outs and m.ins:
            raise _HaltImport(self.tr("unrecognized multi-asset transaction"))
        if m.ins:
            raise _HaltImport(self.tr("incoming asset through an unregistered contract"))

    # Emits the wallet's movements as plain transfers, one per asset. The gas rides one of them the way a broker's
    # transfer fee does - the outgoing leg where there is one, and otherwise the first leg by asset id, which is the
    # same deterministic rule a multi-asset claim follows. A transaction that moved something is never a gas
    # operation of its own: the movement is the event, and the gas is what it cost.
    #
    # 'mark' is set when a transfer is all this classification can record of something bigger (a custody movement, an
    # arriving bridge leg): it goes in front of the counterparty note, so both the ledger and the account-selection
    # dialog of the import say what the operation still needs - see TransferMark.
    def _emit_transfers(self, timestamp: int, deltas: dict, tx_hash: str, gas: Decimal,
                        own_record, is_error: bool, mark: str = '') -> None:
        legs = sorted(deltas.items())
        carrier = self._gas_carrier(legs)
        for asset_id, data in legs:
            fee = gas if asset_id == carrier else Decimal('0')
            self._add_transfer(timestamp, asset_id, abs(data['amount']), data['amount'] > Decimal('0'), tx_hash,
                               note=self._joined_note(mark, data['note']),
                               fee=fee, fee_asset_id=self._native_asset_id() if fee > Decimal('0') else None,
                               counterparty=data['counterparty'] or '')
        if carrier is None:
            self._book_gas(timestamp, tx_hash, gas, own_record, is_error)

    # Records a call of the wallet's own as an event with its gas as the cost
    def _book_gas(self, timestamp: int, tx_hash: str, gas: Decimal, own_record, is_error: bool) -> None:
        if own_record is None or gas <= Decimal('0'):
            return
        subject = self._gas_subject(own_record)
        self._add_payment(JSF.PAYMENT_GAS_FEE, timestamp, self._native_asset_id(), gas, tx_hash,
                          note=self._call_note(own_record, subject),
                          event=self._gas_event(own_record, is_error), subject_asset_id=subject)

    # Address of a ProtocolCategory.HUB that any of the wallet's movements was with, '' when there is none
    def _hub_moved_with(self, deltas: dict) -> str:
        for data in deltas.values():
            for address in data['sent_to'] | {data['counterparty'] or ''}:
                if protocol_category(self.location_id, address) == ProtocolCategory.HUB:
                    return address
        return ''

    # Principal-first split of what a DEPOSIT protocol returns: a return is principal until everything supplied is
    # back, and the excess is LendingInterest (the rule solana.py and hyperliquid.py follow for an unstake).
    # 'deltas' is changed in place; returns the gas still to be charged on the transfers.
    def _split_deposit_interest(self, timestamp: int, deltas: dict, tx_hash: str, gas: Decimal,
                                protocol: str) -> Decimal:
        interests = []
        for asset_id, data in sorted(deltas.items()):
            if not data['counterparty']:
                raise _HaltImport(self.tr("unrecognized custody shape"))
            key = f"{data['counterparty']}:{self._asset_address(asset_id)}"
            if data['amount'] < Decimal('0'):
                self._supplied[key] = self._supplied.get(key, Decimal('0')) - data['amount']
                continue
            supplied = self._supplied.get(key)
            if supplied is None:
                # Never income out of a returned deposit
                self._skip(self.tr("withdrawal whose deposit predates the sync cursor - interest not separated"),
                           tx_hash, timestamp, protocol)
                continue
            principal = min(data['amount'], supplied)
            # An exhausted principal is kept as zero: what comes back after it is interest, not an unknown deposit
            self._supplied[key] = supplied - principal
            if data['amount'] > principal:
                interests.append((asset_id, data['amount'] - principal))
            if principal > Decimal('0'):
                data['amount'] = principal
            else:
                del deltas[asset_id]
        for position, (asset_id, interest) in enumerate(interests):
            carried = gas if position == 0 and not deltas else Decimal('0')   # no transfer is left to carry the gas
            self._add_payment(JSF.PAYMENT_LENDING_INTEREST, timestamp, asset_id, interest, tx_hash, note=protocol,
                              fee=carried, fee_asset_id=self._native_asset_id() if carried > Decimal('0') else None)
            gas -= carried
        return gas

    def _load_supplied(self) -> dict:
        stored = self._account.get_data(AccountData.StakeAccounts) or ''
        if not stored:
            return {}
        try:
            return {key: Decimal(amount) for key, amount in json.loads(stored).items()}
        except (json.JSONDecodeError, TypeError, ValueError, ArithmeticError, AttributeError):
            logging.warning(self.tr("Unreadable staking state of account ") + self._account.name())
            return {}

    # Stored only after the import, like the sync cursor (see ChainFetcher._commit_state)
    def _commit_state(self) -> None:
        if not self._supplied:
            return
        self._account.set_data(AccountData.StakeAccounts,
                               json.dumps({key: str(amount) for key, amount in self._supplied.items()}))

    # True if the wallet's own call is a plain transfer of the very token the called contract is
    def _is_token_send(self, own_record, contract: str, outs: dict, ins: dict) -> bool:
        if own_record is None or own_record.get('methodId', '') not in _TOKEN_SEND_METHODS:
            return False
        if ins or len(outs) != 1:
            return False
        return self._norm(self._asset_address(next(iter(outs)))) == contract

    # ------------------------------------------------------------------------------------------------------------------
    # Resolves a protocol the wallet reached THROUGH a token instead of calling it, as the (contract, category,
    # protocol) the classification should go on with - unchanged when there is nothing to resolve.
    #
    # A transaction is classified by the contract the WALLET CALLED, which is the right question to ask: that contract
    # is what the user chose to deal with, and an address the money merely passed through (a bridge's token pool) says
    # nothing about the operation. But a token implementing ERC-677 transferAndCall() carries the call itself - the
    # wallet calls the TOKEN, the token forwards the coins onwards, and the transaction names the token as the
    # contract it interacted with. Queueing LINK into stake.link's PriorityPool is exactly that, and it is why the
    # answer can't be a registry entry on LINK: LINK is an ordinary coin sent to ordinary addresses every day, while
    # the pool it was forwarded to is a protocol whichever route the coins took to reach it.
    #
    # So when the contract the wallet called is not a protocol JAL knows, where the money ACTUALLY WENT is asked
    # instead - and only in the shape a forwarding call has:
    #   * the wallet signed the transaction (what a contract does to the wallet's tokens on somebody else's
    #     transaction is not a choice of the wallet's, and is read by the rules at the end of the classification);
    #   * assets left and nothing came back - anything given in exchange makes this a trade of some kind, which is
    #     told apart by the contract the user picked and not by an address the coins travelled through. The one
    #     exception is a CUSTODY contract paying back itself: stake.link's pool returns stLINK when it stakes at once;
    #   * every outgoing leg went to one and the same registered address, so there is a single protocol to name.
    # An address that resolves to no registry entry changes nothing, which is the normal case: a plain transfer to
    # somebody's wallet lands here and leaves exactly as it arrived.
    def _forwarded_protocol(self, own: bool, outs: dict, ins: dict, contract: str, category, protocol: str):
        if category is not None or not own or not outs:
            return contract, category, protocol
        destinations = {address for data in outs.values() for address in data['sent_to']}
        if len(destinations) != 1:
            return contract, category, protocol
        destination = destinations.pop()
        forwarded = protocol_category(self.location_id, destination)
        if forwarded is None:
            return contract, category, protocol
        if ins and (forwarded != ProtocolCategory.CUSTODY
                    or any(data['counterparty'] != destination for data in ins.values())):
            return contract, category, protocol
        return destination, forwarded, protocol_name(self.location_id, destination)

    # The wallet's net movement per asset in this transaction: incoming amounts positive, outgoing negative, summed
    # across the native, internal and (spam-filtered) token legs. Gas is NOT part of it - it is charged separately.
    # Net-zero assets (a token routed in and back out) are dropped, so only what actually changed hands remains.
    def _wallet_deltas(self, tx: dict) -> dict:
        deltas = defaultdict(lambda: {'amount': Decimal('0'), 'note': '', 'counterparty': None, 'sent_to': set()})
        for record in tx['native'] + tx['internal']:      # native coin, moved directly or by a contract
            signed = self._native_signed_amount(record)
            if signed != Decimal('0'):
                entry = deltas[self._native_asset_id()]
                entry['amount'] += signed
                entry['note'] = entry['note'] or self._counterparty_note(record)
                self._merge_counterparty(entry, self._counterparty_of(record), signed)
        for record in tx['tokens']:
            leg = self._token_leg(record, tx)
            if leg is not None:
                asset_id, signed, note, counterparty = leg
                entry = deltas[asset_id]
                entry['amount'] += signed
                entry['note'] = entry['note'] or note
                self._merge_counterparty(entry, counterparty, signed)
        return {asset_id: data for asset_id, data in deltas.items() if data['amount'] != Decimal('0')}

    # Pulls the native coin's entry out of 'deltas' and records it as a DustAttack payment instead, when it is
    # incoming, below the chain's threshold, and not from a wallet of the user's own - address-poisoning dust, the
    # same shape tron.py and solana.py record. It is still real coin that changed the wallet's balance - unlike a
    # token it carries no contract and can't be a honeypot - so it is imported, just not counted towards the
    # swap/lending/bridge shape the rest of the transaction is classified by (see the call site).
    def _extract_native_dust(self, deltas: dict, timestamp: int, tx_hash: str) -> None:
        native_id = self._native_asset_id()
        entry = deltas.get(native_id)
        if entry is None or entry['amount'] <= Decimal('0'):
            return
        if self._is_native_dust(entry['amount'], self._is_own_address(entry['counterparty'] or '')):
            self._add_payment(JSF.PAYMENT_DUST_ATTACK, timestamp, native_id, entry['amount'], tx_hash,
                              note=entry['note'])
            del deltas[native_id]

    # Pulls out every incoming delta that came from an address minted to be mistaken for one of the user's own, and
    # records it as a DustAttack payment instead - address poisoning, of the kind the native-coin rule above catches
    # by size. Here the size is no help: the token arrives as the GENUINE asset (real USDT, in the wallet this was
    # written for), so it passes the spam filter on the allow-list before its value is ever weighed, and the amount
    # is trivial only by convention rather than by any rule. What gives it away is the sender - see
    # jal/db/address_match.py on why the resemblance can't be an accident.
    #
    # Nothing is blacklisted: the blacklist is keyed by the token's CONTRACT, and the contract here is the real one,
    # so quarantining it would throw away every future transfer of an asset the user holds for real.
    #
    # It is taken out before the transaction is classified for the same reason the native dust is: the coins are
    # real and are imported, but they are nobody's half of anything, and leaving them among the deltas would make a
    # plain receive look like two assets moving and a swap look like three.
    def _extract_poisoning_dust(self, deltas: dict, timestamp: int, tx_hash: str) -> None:
        for asset_id, entry in list(deltas.items()):
            if entry['amount'] <= Decimal('0') or not entry['counterparty']:
                continue
            impersonated = impersonated_target(self.location_id, entry['counterparty'])
            if impersonated is None:
                continue
            self._add_payment(JSF.PAYMENT_DUST_ATTACK, timestamp, asset_id, entry['amount'], tx_hash,
                              note=self.tr("Address poisoning, imitating ") + impersonated['name'])
            del deltas[asset_id]

    # Records the address an asset's movement was with, and clears it as soon as a second one takes part: the delta
    # is a NET amount, so an account may only be put on it when every leg that formed it was with that same address.
    # A cleared counterparty leaves the far side of the transfer unresolved, exactly as an outside address does.
    #
    # 'sent_to' collects the same addresses but from the OUTGOING legs alone, and is never cleared. The two answer
    # different questions: 'counterparty' asks who the whole net movement was with (which nothing can answer once
    # several addresses took part), while 'sent_to' asks where the wallet's money actually went - a question each leg
    # answers for itself, and which stays answerable however many addresses paid something back. See
    # _take_messaging_fee for what needs the difference.
    def _merge_counterparty(self, entry: dict, counterparty: str, signed: Decimal) -> None:
        counterparty = self._norm(counterparty)
        if signed < Decimal('0'):
            entry['sent_to'].add(counterparty)
        if entry['counterparty'] is None:
            entry['counterparty'] = counterparty
        elif entry['counterparty'] != counterparty:
            entry['counterparty'] = ''

    # One token leg as (asset_id, signed_amount, note, counterparty), or None when the leg carries nothing importable
    # (a malformed contract, a zero-value event, or a token the spam filter quarantined). The spam policy is unchanged
    # from the per-leg version: provenance decides trust - only a transaction the wallet itself signed is user-driven, so any
    # other event, whichever direction it claims, must face the dust filter (a spoofed 'outgoing' fake-USDT otherwise
    # sails in, because the shared filter never treats an outgoing transfer as dust).
    #
    # Signing the transaction is not the only proof the user chose the token, though: a leg that moved with a
    # REGISTERED swap protocol was chosen too, even when a solver submitted the settlement (see the gasless swaps
    # of _process_unsigned() - without this a legitimate swap into a thinly-priced token has one of its two
    # legs quarantined as spam, and what is left of the exchange is a lone transfer). A REWARD payer counts for the
    # same reason and would otherwise break the same way: a reward CLAIMED FOR the wallet by somebody else is signed
    # by nobody the filter can see, so a thinly-priced reward token would be quarantined and the claim would come out
    # empty (see _claimed_reward_protocol). It is not a hole a spoofer can use: the registry is curated by hand, and
    # the address checked is the real counterparty of the transfer event rather than anything the token itself claims
    # about its name or ticker.
    def _token_leg(self, record: dict, tx: dict):
        address = self._norm(record.get('contractAddress', ''))
        tx_hash = record.get('hash', '')
        if not is_evm_address(address):
            self._skip(self.tr("token with a malformed contract address"), tx_hash,
                       self._timestamp_of(record), self._token_details(record))
            return None
        symbol, name = record.get('tokenSymbol', ''), record.get('tokenName', '')
        incoming = self._norm(record.get('to', '')) == self._address()
        amount = self._token_amount(record)
        if amount is None:
            return None
        initiated = self._own_record(tx) is not None
        counterparty = record.get('from', '') if incoming else record.get('to', '')
        chosen = initiated or protocol_category(self.location_id, counterparty) in (ProtocolCategory.SWAP,
                                                                                   ProtocolCategory.AGGREGATOR,
                                                                                   ProtocolCategory.REWARD)
        candidate = TokenCandidate(location_id=self.location_id, address=address, symbol=symbol, name=name,
                                   incoming=incoming or not initiated, from_swap=chosen, amount=amount,
                                   known_counterparty=self._is_own_address(counterparty),
                                   value=self._value_of(address, amount, self._timestamp_of(record)))
        if not self._filter.accept(candidate):
            self._skip(self.tr("token quarantined as dust/spam"), tx_hash, self._timestamp_of(record),
                       self._token_details(record, amount))
            return None
        asset_id = self._token_asset_id(symbol, name, address=address)
        return asset_id, (amount if incoming else -amount), self._counterparty_note(record), counterparty

    # The name of the swap protocol that moved BOTH sides of a transaction the wallet did not sign, or '' when there
    # is none - see the call site for what it is for.
    #
    # Every leg has to name one and the same counterparty: a delta whose counterparty was cleared (several addresses
    # took part in it, see _merge_counterparty) or that names a different address than the other side is not a
    # settlement, and an unregistered address is not a protocol JAL may classify by. Only the two categories that
    # exchange one asset for another on this chain count - a lending or custody contract acting on a wallet that
    # never asked it to is a shape no evidence covers, and it keeps being imported as the plain transfer it is.
    # (A REWARD payer is the one exception, and it is read separately - see _claimed_reward_protocol.)
    def _settling_swap_protocol(self, outs: dict, ins: dict) -> str:
        counterparties = {data['counterparty'] for data in list(outs.values()) + list(ins.values())}
        if len(counterparties) != 1:
            return ''
        address = counterparties.pop() or ''
        if protocol_category(self.location_id, address) not in (ProtocolCategory.SWAP, ProtocolCategory.AGGREGATOR):
            return ''
        return protocol_name(self.location_id, address)

    # The name of the REWARD protocol that paid EVERY incoming leg of a transaction the wallet did not sign, or ''
    # when there is none - see the call site for what it is for.
    #
    # The demand made of the counterparty is the same one above: every leg has to name one and the same address, so
    # a delta whose counterparty was cleared (several addresses took part in it, see _merge_counterparty) names
    # nobody and settles nothing. Two distributors paying into one transaction is left alone rather than guessed at.
    def _claimed_reward_protocol(self, ins: dict) -> str:
        payers = {data['counterparty'] for data in ins.values()}
        if len(payers) != 1:
            return ''
        payer = payers.pop() or ''
        if protocol_category(self.location_id, payer) != ProtocolCategory.REWARD:
            return ''
        return protocol_name(self.location_id, payer)

    # Emits a swap: one asset out, one asset in, gas paid in the native coin as the fee. The venue it went through
    # is its description, as the bare registry name - see _emit_conversion.
    def _emit_swap(self, timestamp: int, outs: dict, ins: dict, tx_hash: str, gas: Decimal,
                   protocol: str = '') -> None:
        out_asset, out_data = next(iter(outs.items()))
        in_asset, in_data = next(iter(ins.items()))
        self._add_swap(timestamp, out_asset, abs(out_data['amount']), in_asset, in_data['amount'], tx_hash,
                       note=protocol, fee=gas, fee_asset_id=self._native_asset_id() if gas > Decimal('0') else None)

    # Emits one leg of a cross-chain move - the fetched wallet is on a single chain, so it sees only one of them and
    # the two legs are paired later (BridgeMatcher). What the move IS can't be decided here: sending an asset into a
    # bridge/aggregator looks identical whether the same asset comes back on the other chain (a bridge) or another one
    # does (a cross-chain swap), so only the sending leg is recorded as a pending half-bridge and the pairing decides.
    #   * one out, none in -> the sending leg: a pending half-bridge, the gas of the send rides it;
    #   * one in, none out -> the arriving leg: NOTHING here tells what was sent for it (a relayer usually delivers it
    #     as an ordinary receive anyway), so it is imported as a plain incoming transfer, exactly like the relayed
    #     ones, and the user pairs it with its pending sending half by hand.
    # A cross-chain move that both spends and receives on the same chain isn't a shape we recognize, so it halts.
    def _emit_cross_chain_leg(self, timestamp: int, deltas: dict, outs: dict, ins: dict, tx_hash: str, gas: Decimal,
                              own_record, is_error: bool, protocol: str = '', contract: str = '') -> None:
        gas += self._take_messaging_fee(deltas, outs, contract)
        if len(outs) == 1 and not ins:
            asset_id, data = next(iter(outs.items()))
            # The half is already an operation of its own kind, so it needs no mark - but naming the protocol it went
            # through helps the user recognize its counterpart when the matcher offers the candidates. The bare name,
            # as everywhere else - BridgeMatcher copies this note onto the operation the pairing builds.
            self._add_bridge_half(timestamp, asset_id, abs(data['amount']), tx_hash,
                                  note=protocol,
                                  fee=gas, fee_asset_id=self._native_asset_id() if gas > Decimal('0') else None)
            return
        if len(ins) == 1 and not outs:
            # Marked as the arriving leg it is: the pending half it belongs to was fetched from another chain (or is
            # not fetched yet), and nothing in this transaction can point at it - only the user can.
            self._emit_transfers(timestamp, deltas, tx_hash, gas, own_record, is_error,
                                 mark=self._bridge_arrival_mark(protocol))
            return
        raise _HaltImport(self.tr("unrecognized cross-chain transaction shape"))

    # Takes the protocol's MESSAGING FEE out of a cross-chain send and returns it, to be charged with the gas.
    #
    # A LayerZero OFT - which is what USDT0 is - is paid for delivering the message in native coin, sent to the very
    # contract the asset is being bridged through, in the same transaction. On the chain that looks like two assets
    # leaving at once, and the shape below would refuse it: "one asset out" is what a crossing is, and the second
    # one would halt the import of every send the wallet ever makes through such a bridge.
    #
    # It is not a second asset crossing, though - nothing of it arrives anywhere. It is a cost of the transfer, the
    # same kind of thing as the gas it is folded into, and charging it that way is what keeps the amount that
    # actually crossed equal to the amount that arrives.
    #
    # Narrow on purpose: only the native coin, only when it went to the very contract being classified by (a native
    # amount to anyone else is a movement of its own), and only when something else left too - a send of nothing but
    # native coin IS the asset being bridged, and taking it as a fee would leave a crossing of nothing.
    #
    # "Went to the contract" is asked of the OUTGOING legs ('sent_to'), not of the delta's net counterparty. The fee
    # is quoted before the transaction runs and the wallet has to cover it in full, so a protocol that settles for
    # less REFUNDS the excess in the same transaction - and a LayerZero OFT pays that refund out of its endpoint,
    # which is not the contract the asset was bridged through. That second address is what a net counterparty cannot
    # survive (_merge_counterparty clears it), and judging by it would refuse every refunded send while accepting the
    # unrefunded one - the same operation, told apart by nothing that concerns the user. What the refund does to the
    # amount needs no handling at all: the delta is already net of it, which is exactly the fee that was really paid.
    def _take_messaging_fee(self, deltas: dict, outs: dict, contract: str) -> Decimal:
        native = self._native_asset_id()
        if not contract or len(outs) < 2 or native not in outs:
            return Decimal('0')
        if outs[native]['sent_to'] != {self._norm(contract)}:
            return Decimal('0')
        fee = abs(outs[native]['amount'])
        del outs[native]
        deltas.pop(native, None)
        return fee

    # Emits a conversion: the position is kept but changes shape (supply/withdraw a lending position, wrap/unwrap,
    # liquid staking). No profit or loss is realized and the quantity is free to differ - a rebasing receipt token
    # folds the yield accrued since the last interaction into the amount it mints or burns. Gas is the fee.
    # The venue is the description, as the bare registry name: it is read back by name (protocol_names()), so any
    # sentence around it would only be a localized difference between the operations of one movement.
    def _emit_conversion(self, timestamp: int, outs: dict, ins: dict, tx_hash: str, gas: Decimal,
                         protocol: str = '') -> None:
        out_asset, out_data = next(iter(outs.items()))
        in_asset, in_data = next(iter(ins.items()))
        self._add_conversion(timestamp, out_asset, abs(out_data['amount']), in_asset, in_data['amount'], tx_hash,
                             note=protocol,
                             fee=gas, fee_asset_id=self._native_asset_id() if gas > Decimal('0') else None)

    # Emits claimed rewards as StakingReward payments (each opens a zero-cost lot). One claim can pay out in SEVERAL
    # assets at once - a single Merkl claim delivered stkGHO and aEthUSDG together - so each received asset gets a
    # payment of its own, and the gas of the claim rides the FIRST of them by asset id. Arbitrary and deliberate: the
    # cost was never divided, the rule has to be one a re-import can reproduce exactly, and attaching it to one of
    # the two is strictly more than the gas used to say for itself.
    def _emit_rewards(self, timestamp: int, ins: dict, tx_hash: str, gas: Decimal, protocol: str = '') -> None:
        for position, (asset_id, data) in enumerate(sorted(ins.items())):
            carried = gas if position == 0 else Decimal('0')
            self._add_payment(JSF.PAYMENT_STAKING_REWARD, timestamp, asset_id, data['amount'], tx_hash,
                              note=protocol, fee=carried,
                              fee_asset_id=self._native_asset_id() if carried > Decimal('0') else None)

    # The call the gas paid for, written the way the chain states it: "approve(Aave v3 Pool)", "cooldown() @ Aave
    # Safety Module (stkGHO)". Untranslated on purpose - a method and a protocol are proper names, and WHAT KIND of
    # event it was is the operation's subtype, which is queryable where free text is not.
    #
    # 'subject' is what the approval was about, as _gas_subject() resolved it. The contract called is named after the
    # '@' only when nothing else records it: for an approval that contract IS the token, so it is left out once the
    # subject holds it and spelled as an address when it doesn't - which is what keeps the whole record of an
    # approval of a token JAL doesn't hold.
    def _call_note(self, record: dict, subject=None) -> str:
        contract = self._norm(record.get('to', ''))
        if record.get('methodId', '') == _METHOD_APPROVE:
            spender = self._spender_of(record)
            call = f"approve({self._protocol_name(spender) or spender})" if spender else "approve()"
            return call if subject is not None else self._at(call, contract)
        method, selector = self._method_name(record), record.get('methodId', '')
        # No ABI name leaves the bare selector, and a transaction carrying no call data at all ('0x') leaves nothing
        return self._at(f"{method}()" if method else (selector if len(selector) == 10 else ''), contract)

    # Who an approval granted the right TO: the first argument of approve(address,uint256), which is one word of the
    # call data. '' when the transaction carries none - a record the provider truncated, or a test that built none.
    def _spender_of(self, record: dict) -> str:
        address = record.get('input', '')[34:74]
        return self._norm('0x' + address) if len(address) == 40 else ''

    # "<call> @ <where>", naming the contract by the protocol registry and falling back to its address. Either half
    # may be missing: a transaction to an address with no data at all has nothing but the address to say.
    def _at(self, call: str, contract: str) -> str:
        if not contract:
            return call
        where = self._protocol_name(contract) or contract
        return f"{call} @ {where}" if call else where

    # What happened, as a STORED value rather than as a sentence. A revert is what the transaction IS, whatever it
    # was trying to do, so it is asked first; the approve selector next, because it holds with no ABI at all; and the
    # method name last, through the curated table. A name the table doesn't hold keeps EVENT_CONTRACT_CALL, which
    # says "not known to be anything finer" - true, where a wrong answer would be indistinguishable from a right one.
    def _gas_event(self, record: dict, is_error: bool) -> str:
        if is_error:
            return JSF.EVENT_FAILED
        if record.get('methodId', '') == _METHOD_APPROVE:
            return JSF.EVENT_AUTHORIZATION
        return _CALL_EVENTS.get(self._method_name(record), JSF.EVENT_CONTRACT_CALL)

    # What an approval was FOR. The wallet sent the transaction to the token's own contract, so the address is in
    # hand - but it is stored only when JAL already holds that asset. A wallet phished into approving a scam token
    # keeps the full record of what happened (the address is in the note) without the token entering the asset list.
    def _gas_subject(self, record: dict):
        if record.get('methodId', '') != _METHOD_APPROVE:
            return None
        address = self._norm(record.get('to', ''))
        symbol = JalSymbol.find_by_identifier(AssetLocation.address_id_of(self.location_id), address)
        if not symbol.id():
            return None
        return self._token_asset_id(symbol.symbol(), symbol.asset().name(), address=address)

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

    # The counterparty addresses are put in the note only when the other side is NOT an account JAL already knows:
    # a transfer between two of the user's own wallets needs no address note, while an outside address is worth
    # recording so the user can identify (or later name) the counterparty. Sender is shown first.
    def _counterparty_note(self, record: dict) -> str:
        sender, receiver = record.get('from', ''), record.get('to', '')
        if self._is_known_account(self._counterparty_of(record)):
            return ''
        return f"{sender} → {receiver}"

    # True if the address belongs to any wallet account JAL holds (on any chain - an EVM address is shared across
    # EVM chains, and addresses of different chains never collide, so a cross-chain check is safe). That breadth
    # suits a note, which only says whether the address is one of the user's; picking the ACCOUNT a transfer is
    # booked on is a different question, and ChainFetcher._own_wallet answers it for this chain alone.
    def _is_known_account(self, address: str) -> bool:
        address = self._norm(address)
        if not address:
            return False
        for account in JalAccount.get_all_accounts():
            if account.account_type() == PredefinedAccountType.Wallet and \
                    normalize_address(account.chain(), account.address()) == address:
                return True
        return False


SettingsRegistry.register(SettingDescriptor(
    key="DustThreshold_ETH",
    page=QT_TRANSLATE_NOOP("Preferences", "Blockchain"),
    label=QT_TRANSLATE_NOOP("Preferences", "ETH dust threshold"), default=EVMFetcher.native_dust_threshold,
    tooltip=QT_TRANSLATE_NOOP("Preferences",
                              "An incoming ETH transfer below this amount, from an address you never dealt with, "
                              "is recorded as a dust attack instead of an ordinary transfer. Applies to every EVM "
                              "chain whose native coin is ETH (Ethereum, Arbitrum, ...); a chain with a coin of its "
                              "own has a threshold of its own.")))
