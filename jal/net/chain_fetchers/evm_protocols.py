from collections import defaultdict
from decimal import Decimal

from jal.constants import AssetLocation
from jal.data_import.statement import JSF
from jal.db.protocols import protocol_name
from jal.db.symbol import JalSymbol
from jal.db.token_blacklist import is_evm_address
from jal.net import aave, benqi, fluid, lido, stakelink
from jal.net.chain_fetchers.evm_api import EvmApi, _WEI

_ZERO_ADDRESS = '0x' + '0' * 40    # a token is minted from it and burnt to it


# Raised by the classifier for a transaction whose shape it does not (yet) support - an unregistered exchange, a
# lending/bridge operation, an unfamiliar multi-asset shape. It stops the import at that transaction rather than
# guessing: see _fetch for the halt-and-checkpoint that imports every earlier block and re-tries this one next time.
class _HaltImport(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# ----------------------------------------------------------------------------------------------------------------------
# What single protocols need beyond the registry: tokens that are recognized by asking the chain (Aave, Fluid), interest
# of rebasing tokens, and transactions that only the rules of one protocol explain (stake.link, Lido, BENQI).
class EvmProtocols(EvmApi):
    def __init__(self):
        super().__init__()
        self._aave_tokens = {}   # {contract: True if it is a new aToken}, see _is_new_aave_token()
        self._fluid_tokens = None   # fTokens the Fluid factory lists, loaded once by _is_fluid_token()
        self._fluid_names = {}      # {fToken: protocol name}, see _protocol_name()

    # Registry name of a contract, or 'Fluid <symbol>@<chain>' for an fToken; '' for an unknown one
    def _protocol_name(self, contract: str) -> str:
        name = protocol_name(self.location_id, contract)
        if name or not contract or not self._is_fluid_token(contract):
            return name
        if contract not in self._fluid_names:
            symbol = fluid.text_answer(self._eth_call(contract, fluid.SELECTOR_SYMBOL))
            self._fluid_names[contract] = fluid.vault_name(symbol, self.display_symbol) if symbol else fluid.PROTOCOL
        return self._fluid_names[contract]

    # True for a contract the Fluid LendingFactory of this chain lists as its fToken; the list is read once per fetch
    def _is_fluid_token(self, contract: str) -> bool:
        factory = fluid.LENDING_FACTORIES.get(self.location_id)
        if not factory or not is_evm_address(contract):
            return False
        if self._fluid_tokens is None:
            self._fluid_tokens = fluid.tokens_answer(self._eth_call(factory, fluid.SELECTOR_ALL_TOKENS))
        return contract in self._fluid_tokens

    def _is_new_fluid_token(self, contract: str) -> bool:
        stored = JalSymbol.find_by_identifier(AssetLocation.address_id_of(self.location_id), contract).id()
        return not stored and self._is_fluid_token(contract)

    # True for a token JAL doesn't hold yet that the Aave v3 Pool of this chain names as the aToken of the underlying
    # the token reports - the Pool is asked and a name is never read. Asked once per contract in a fetch.
    def _is_new_aave_token(self, contract: str) -> bool:
        pool = aave.V3_POOLS.get(self.location_id)
        if not pool or not is_evm_address(contract):
            return False
        if contract not in self._aave_tokens:
            stored = JalSymbol.find_by_identifier(AssetLocation.address_id_of(self.location_id), contract).id()
            self._aave_tokens[contract] = not stored and self._pool_names_token(pool, contract)
        return self._aave_tokens[contract]

    def _pool_names_token(self, pool: str, contract: str) -> bool:
        underlying = aave.address_answer(self._eth_call(contract, aave.SELECTOR_UNDERLYING))
        if not underlying:
            return False
        named = self._eth_call(pool, aave.call_data(aave.SELECTOR_RESERVE_ATOKEN, underlying))
        return aave.address_answer(named) == contract

    # (rebasing, protocol) of a liquid staking receipt token known by its address, None for any other contract
    def _receipt_marks(self, contract: str):
        for module in (lido, stakelink, benqi):
            marks = module.receipt_marks(self.location_id, contract)
            if marks is not None:
                return marks
        return None

    # The protocol name of a rebasing token ('' if it has none), None for a token that isn't rebasing. A stored token
    # answers with the mark it has (see AssetData.Rebasing), one JAL doesn't hold yet is checked with the chain.
    def _rebasing_protocol(self, contract: str):
        symbol = JalSymbol.find_by_identifier(AssetLocation.address_id_of(self.location_id), contract)
        if symbol.id():
            return symbol.asset().protocol() if symbol.asset().rebasing() else None
        marks = self._receipt_marks(contract)
        if marks is not None:
            return marks[1] if marks[0] else None
        return aave.V3_PROTOCOL if self._is_new_aave_token(contract) else None

    # A token met for the first time is marked when it is an aToken or a staking receipt, so its first import is right
    def _token_asset_id(self, symbol: str, name: str, address: str = '') -> int:
        asset_id = super()._token_asset_id(symbol, name, address=address)
        marks = self._receipt_marks(address)
        if marks is None and address and self._is_new_aave_token(address):
            marks = True, aave.V3_PROTOCOL
        if marks is None and address and self._is_new_fluid_token(address):
            marks = False, fluid.PROTOCOL
        if marks is not None:
            asset = next(x for x in self._data[JSF.ASSETS] if x['id'] == asset_id)
            if marks[0]:
                asset['rebasing'] = True
            asset['protocol'] = marks[1]
        return asset_id

    # Contract address of a statement asset, '' for the native coin
    def _asset_address(self, asset_id: int) -> str:
        for asset in self._data[JSF.ASSETS]:
            if asset['id'] == asset_id:
                return asset[JSF.SYMBOLS][0].get('address', '')
        return ''

    # Takes the interest a rebasing receipt token settled out of the transaction and records it as a LendingInterest
    # payment of its own. An aToken that is TRANSFERRED - swapped, moved, paid out as a reward - mints what the
    # holder accrued in a separate event of the same transaction, and netted with the movement it would understate
    # what left the wallet or overstate what arrived.
    # It is a mint only beside another leg of the same token with a real counterparty: a supply mints with the
    # interest welded into its one event, which split_welded_interest() reads at import.
    def _extract_lending_interest(self, tx: dict, timestamp: int) -> None:
        interest, protocols = defaultdict(Decimal), {}
        for record in list(tx['tokens']):
            minted = self._norm(record.get('from', '')) == _ZERO_ADDRESS
            if not minted or self._norm(record.get('to', '')) != self._address():
                continue
            contract = self._norm(record.get('contractAddress', ''))
            if not self._moved_with_a_counterparty(tx, contract):   # checked first: the next one may ask the chain
                continue
            protocol = self._rebasing_protocol(contract)
            if protocol is None:
                continue
            # Not through the spam filter: the token is marked, and a small mint from the zero address in
            # a claim somebody else sent is exactly what the filter would quarantine - blacklisting the token.
            amount = self._token_amount(record)
            tx['tokens'].remove(record)
            if amount is not None:
                asset_id = self._token_asset_id(record.get('tokenSymbol', ''), record.get('tokenName', ''),
                                                address=contract)
                interest[asset_id] += amount
                protocols[asset_id] = protocol
        for asset_id, amount in sorted(interest.items()):
            # One second earlier: an outgoing movement surrenders the interest, so it has to be on the books by then
            self._add_payment(JSF.PAYMENT_LENDING_INTEREST, timestamp - 1, asset_id, amount, tx['hash'],
                              note=protocols[asset_id])

    # True if the transaction moves this token between the wallet and anyone but the zero address
    def _moved_with_a_counterparty(self, tx: dict, contract: str) -> bool:
        return any(self._norm(record.get('contractAddress', '')) == contract
                   and self._norm(self._counterparty_of(record)) != _ZERO_ADDRESS for record in tx['tokens'])

    # The rebasing token whose interest this transaction settled with no burn, or None. An aToken burns
    # 'amount - accrued' on a withdrawal, and when the interest is the larger of the two it MINTS the difference
    # instead - or burns a zero amount when they are equal.
    def _settled_rebasing_token(self, tx: dict):
        for record in tx['tokens']:
            sender, receiver = self._norm(record.get('from', '')), self._norm(record.get('to', ''))
            minted = sender == _ZERO_ADDRESS and receiver == self._address()
            burnt_nothing = sender == self._address() and receiver == _ZERO_ADDRESS \
                and not str(record.get('value', '')).strip('0')
            contract = self._norm(record.get('contractAddress', ''))
            if (minted or burnt_nothing) and self._rebasing_protocol(contract) is not None:
                return self._token_asset_id(record.get('tokenSymbol', ''), record.get('tokenName', ''),
                                            address=contract)
        return None

    # Emits a withdrawal that took out no more than the interest the position had accrued: the interest is all of
    # what was minted plus all of what was withdrawn, and the withdrawn part is then converted into the underlying.
    def _emit_withdrawal_of_interest(self, timestamp: int, a_token: int, ins: dict, tx_hash: str, gas: Decimal,
                                     protocol: str = '') -> None:
        minted = ins[a_token]['amount'] if a_token in ins else Decimal('0')
        underlying, withdrawn = next((asset_id, data['amount']) for asset_id, data in ins.items()
                                     if asset_id != a_token)
        # One second earlier: the conversion surrenders part of the interest, so it has to be on the books by then
        self._add_payment(JSF.PAYMENT_LENDING_INTEREST, timestamp - 1, a_token, minted + withdrawn, tx_hash,
                          note=protocol)
        self._add_conversion(timestamp, a_token, withdrawn, underlying, withdrawn, tx_hash, note=protocol,
                             fee=gas, fee_asset_id=self._native_asset_id() if gas > Decimal('0') else None)

    # stake.link's PriorityPool handing stLINK back, False for any other shape (left to the custody rules).
    # A deposit it stakes at once returns stLINK 1:1 for the staked part - a Conversion - and the rest stays queued.
    # A claim pays stLINK for queued LINK staked since: that LINK returns from the box and is converted, and the
    # stLINK above it, which the pool's event tells apart, is the staking reward.
    def _emit_stakelink(self, timestamp: int, outs: dict, ins: dict, tx_hash: str, gas: Decimal) -> bool:
        if len(ins) != 1 or self._asset_address(next(iter(ins))) != stakelink.STLINK:
            return False
        stlink, received = next(iter(ins.items()))
        protocol = protocol_name(self.location_id, stakelink.PRIORITY_POOL)
        mark = self._custody_mark(protocol)
        fee_asset_id = self._native_asset_id() if gas > Decimal('0') else None
        if outs:
            link, sent = next(iter(outs.items()))
            if len(outs) != 1 or self._asset_address(link) != stakelink.LINK:
                return False
            queued = abs(sent['amount']) - received['amount']
            if queued < Decimal('0'):
                raise _HaltImport(self.tr("stake.link deposit returned more stLINK than it took LINK"))
            self._add_conversion(timestamp, link, received['amount'], stlink, received['amount'], tx_hash,
                                 note=protocol, fee=gas, fee_asset_id=fee_asset_id)
            if queued > Decimal('0'):
                self._add_transfer(timestamp, link, queued, False, tx_hash,
                                   note=self._joined_note(mark, sent['note']), counterparty=stakelink.PRIORITY_POOL)
            return True
        claim = stakelink.claimed(self._receipt_logs(tx_hash))
        if claim is None:
            raise _HaltImport(self.tr("stake.link claim without a readable ClaimLSDTokens event"))
        principal, paid = Decimal(claim[0]) / _WEI, Decimal(claim[1]) / _WEI     # LINK and stLINK, 18 decimals both
        if paid != received['amount'] or principal > paid:
            raise _HaltImport(self.tr("stake.link claim that disagrees with its ClaimLSDTokens event"))
        link = self._token_asset_id('LINK', 'ChainLink Token', address=stakelink.LINK)
        # One second earlier: the conversion takes this LINK
        self._add_transfer(timestamp - 1, link, principal, True, tx_hash,
                           note=self._joined_note(mark, received['note']), counterparty=stakelink.PRIORITY_POOL)
        self._add_conversion(timestamp, link, principal, stlink, principal, tx_hash, note=protocol,
                             fee=gas, fee_asset_id=fee_asset_id)
        if paid > principal:
            self._add_payment(JSF.PAYMENT_STAKING_REWARD, timestamp, stlink, paid - principal, tx_hash, note=protocol)
        return True

    # Lido withdrawal queue. A request parks the stETH in the wallet's box (an exit that realizes its accrual); a claim
    # returns the claimed requests' stETH from the box and converts it into the ETH paid, as a stake.link claim does.
    def _emit_lido_queue(self, timestamp: int, outs: dict, ins: dict, tx_hash: str, gas: Decimal,
                         queue: str) -> None:
        protocol = protocol_name(self.location_id, queue)
        steth = lido.STETH[self.location_id]
        native = self._native_asset_id()
        fee_asset_id = native if gas > Decimal('0') else None
        box_name = self._account.name() + ": " + self.tr("Lido withdrawals")
        if outs and not ins:
            asset_id, sent = next(iter(outs.items()))
            if len(outs) != 1 or self._asset_address(asset_id) != steth:
                raise _HaltImport(self.tr("Lido withdrawal request of anything but stETH"))
            box = self._wallet_box_account(protocol, box_name, filling=True)
            if not box:
                raise _HaltImport(self.tr("no account to hold a Lido withdrawal request: ") + box_name)
            self._add_transfer(timestamp, asset_id, abs(sent['amount']), False, tx_hash, note=protocol,
                               fee=gas, fee_asset_id=fee_asset_id, far_side=box)
            return
        if outs or list(ins) != [native]:
            raise _HaltImport(self.tr("unrecognized Lido withdrawal queue shape"))
        received = ins[native]['amount']
        claimed = lido.claimed_requests(self._receipt_logs(tx_hash), queue, self._address())
        if not claimed or Decimal(sum(claimed.values())) / _WEI != received:
            raise _HaltImport(self.tr("Lido claim that disagrees with its WithdrawalClaimed events"))
        ids = sorted(claimed)
        requested = lido.requested_steth(self._eth_call(queue, lido.status_call(ids)), len(ids), self._address())
        if requested is None:
            raise _HaltImport(self.tr("Lido claim whose requests can't be read"))
        box = self._wallet_box_account(protocol, box_name, filling=False)
        if not box:
            raise _HaltImport(self.tr("Lido claim whose request JAL never saw"))
        steth_id = self._token_asset_id('stETH', 'Liquid staked Ether 2.0', address=steth)
        principal = Decimal(sum(requested)) / _WEI
        # One second earlier: the conversion takes this stETH
        self._add_transfer(timestamp - 1, steth_id, principal, True, tx_hash, note=protocol, far_side=box)
        self._add_conversion(timestamp, steth_id, principal, native, received, tx_hash, note=protocol,
                             fee=gas, fee_asset_id=fee_asset_id)

    # True for a BENQI submit(): the native coin out, sAVAX in; the unstake queue shares its contract
    def _is_benqi_stake(self, outs: dict, ins: dict) -> bool:
        return len(outs) == 1 and len(ins) == 1 and next(iter(outs)) == self._native_asset_id() \
            and self._asset_address(next(iter(ins))) == benqi.SAVAX[self.location_id]

    # BENQI unstake queue, the shape of the Lido one: a request parks the sAVAX (burnt on chain) in the wallet's box,
    # a redeem returns the sAVAX of the redeemed requests from the box and converts it into the AVAX paid.
    def _emit_benqi_unstake(self, timestamp: int, outs: dict, ins: dict, tx_hash: str, gas: Decimal,
                            contract: str) -> None:
        protocol = protocol_name(self.location_id, contract)
        native = self._native_asset_id()
        fee_asset_id = native if gas > Decimal('0') else None
        box_name = self._account.name() + ": " + self.tr("BENQI unlocks")
        if len(outs) == 1 and not ins and self._asset_address(next(iter(outs))) == contract:
            savax, sent = next(iter(outs.items()))
            box = self._wallet_box_account(protocol, box_name, filling=True)
            if not box:
                raise _HaltImport(self.tr("no account to hold a BENQI unlock request: ") + box_name)
            self._add_transfer(timestamp, savax, abs(sent['amount']), False, tx_hash, note=protocol,
                               fee=gas, fee_asset_id=fee_asset_id, far_side=box)
            return
        if outs or list(ins) != [native]:
            raise _HaltImport(self.tr("unrecognized BENQI unstaking shape"))
        received = ins[native]['amount']
        redeemed = benqi.redeemed(self._receipt_logs(tx_hash), contract, self._address())
        if redeemed is None or Decimal(redeemed[1]) / _WEI != received:
            raise _HaltImport(self.tr("BENQI redeem that disagrees with its Redeem events"))
        box = self._wallet_box_account(protocol, box_name, filling=False)
        if not box:
            raise _HaltImport(self.tr("BENQI redeem whose request JAL never saw"))
        savax = self._token_asset_id('sAVAX', 'Staked AVAX', address=contract)
        shares = Decimal(redeemed[0]) / _WEI
        # One second earlier: the conversion takes this sAVAX
        self._add_transfer(timestamp - 1, savax, shares, True, tx_hash, note=protocol, far_side=box)
        self._add_conversion(timestamp, savax, shares, native, received, tx_hash, note=protocol,
                             fee=gas, fee_asset_id=fee_asset_id)
