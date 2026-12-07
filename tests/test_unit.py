from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t
from jal.constants import AssetLocation, PredefinedAccountType, PredefinedAsset
from jal.db.account import JalAccountCreator
from jal.db.asset import JalAssetCreator
from jal.db.db import JalDB
from jal.db.operations import LedgerTransaction
from jal.net.arrival_reconciler import ArrivalReconciler
from jal.net.route import Confidence
from jal.net.route_resolvers import RouteResolvers
from jal.net.unit import UnitResolver, _API_EXPLORER, _API_OPERATIONS

# Nobody's addresses: the BTC one is the published BIP84 test vector, the rest are filler
OWN = '0x' + 'a1' * 20
PROTOCOL = '0x' + 'b2' * 20           # the Unit-made Hyperliquid address of one destination
OTHER = '0x' + 'c3' * 20
BTC_ADDRESS = "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu"
SOL_ADDRESS = "7" * 44
HL_HASH = '0x' + 'd4' * 32
BTC_HASH = 'e5' * 32
SOL_SIGNATURE = '5' * 88
NONCE = 1770512570646
USD = 2


def _operation(nonce=NONCE, protocol=PROTOCOL, chain='bitcoin', destination=BTC_ADDRESS, arrival=BTC_HASH,
               state='done', asset='btc') -> dict:
    return {"operationId": f"{OWN[:4]}{OWN[4:].upper()}:{nonce}", "sourceChain": "hyperliquid",
            "destinationChain": chain, "sourceTxHash": f"{OWN}:{nonce}", "destinationTxHash": arrival,
            "protocolAddress": protocol.upper().replace('0X', '0x'), "sourceAddress": OWN,
            "destinationAddress": destination, "asset": asset, "sourceAmount": "433826",
            "destinationFeeAmount": "487.5", "state": state}


def _tx(nonce=NONCE, user=OWN, destination=PROTOCOL, tx_hash=HL_HASH) -> dict:
    return {"type": "txDetails", "tx": {"time": 1770512675599, "user": user, "hash": tx_hash, "error": None,
                                        "action": {"type": "sendAsset", "destination": destination,
                                                   "amount": "0.004338264", "nonce": nonce}}}


# Serves the two APIs from the given answers and counts what was asked
@pytest.fixture
def unit(monkeypatch):
    state = {'operations': [_operation()], 'tx': _tx(), 'asked': []}

    def fake_get_json(self, operation, url, params=None):
        state['asked'].append(url)
        if url == _API_OPERATIONS + OWN:
            return {"addresses": [], "operations": state['operations']}
        if url == _API_EXPLORER and params == {"type": "txDetails", "hash": HL_HASH}:
            return state['tx']
        return None
    monkeypatch.setattr(UnitResolver, "_get_json", fake_get_json)
    yield state


def test_a_withdrawal_is_routed_to_its_arrival_on_the_destination_chain(unit):
    route = UnitResolver().resolve(HL_HASH, OWN, PROTOCOL)

    assert route.source == "Unit" and route.confidence == Confidence.PROPOSED
    assert route.sending.tx_hash == HL_HASH and route.sending.location_id == AssetLocation.HL_BLOCKCHAIN
    assert route.receiving.tx_hash == BTC_HASH and route.receiving.location_id == AssetLocation.BTC_BLOCKCHAIN
    assert route.to_address == BTC_ADDRESS and route.receiving.qty is None
    assert route.is_cross_chain() and not route.is_bookable()


def test_a_solana_arrival_is_named_by_its_signature_alone(unit):
    unit['operations'] = [_operation(chain='solana', destination=SOL_ADDRESS, arrival=f"{SOL_SIGNATURE}:{SOL_ADDRESS}",
                                     asset='sol')]

    route = UnitResolver().resolve(HL_HASH, OWN, PROTOCOL)

    assert route.receiving.tx_hash == SOL_SIGNATURE and route.to_address == SOL_ADDRESS


# A send to an address Unit doesn't list costs one Unit request per run and no explorer request at all
def test_a_send_elsewhere_never_reaches_the_explorer(unit):
    resolver = UnitResolver()

    assert resolver.resolve(HL_HASH, OWN, OTHER) is None
    assert resolver.resolve('0x' + 'f6' * 32, OWN, OTHER) is None
    assert unit['asked'] == [_API_OPERATIONS + OWN]


@pytest.mark.parametrize("operations, tx", [
    ([_operation(nonce=NONCE + 1)], _tx()),            # another withdrawal to the same Unit address
    ([_operation(state='queuedForWithdraw')], _tx()),  # not paid out yet
    ([_operation(arrival='')], _tx()),
    ([_operation()], _tx(user=OTHER)),                 # the explorer speaks of somebody else's transaction
    ([_operation()], _tx(destination=OTHER)),
    ([_operation()], _tx(tx_hash='0x' + 'f6' * 32)),
    ([_operation()], None),                            # the explorer didn't answer
])
def test_nothing_short_of_an_exact_match_is_a_route(unit, operations, tx):
    unit['operations'], unit['tx'] = operations, tx

    assert UnitResolver().resolve(HL_HASH, OWN, PROTOCOL) is None


def test_unit_is_asked_only_about_hyperliquid_transactions(unit):
    resolvers = RouteResolvers([UnitResolver()])

    assert resolvers.resolve(HL_HASH, location_id=AssetLocation.ETH_BLOCKCHAIN, sender=OWN, recipient=PROTOCOL) is None
    assert unit['asked'] == []
    assert resolvers.resolve(HL_HASH, location_id=AssetLocation.HL_BLOCKCHAIN, sender=OWN, recipient=PROTOCOL)


# ----------------------------------------------------------------------------------------------------------------------
# The whole way: a Hyperliquid send and its Bitcoin arrival, short by Unit's fee, become one bridge
def test_a_unit_withdrawal_and_its_arrival_become_a_bridge(prepare_db, unit):
    hl = JalAccountCreator(currency_id=USD, number='', name='HL', investing=1, organization=1,
                           account_type=PredefinedAccountType.Wallet, address=OWN,
                           chain=AssetLocation.HL_BLOCKCHAIN).commit()
    btc = JalAccountCreator(currency_id=USD, number='', name='BTC', investing=1, organization=1,
                            account_type=PredefinedAccountType.Wallet, address=BTC_ADDRESS,
                            chain=AssetLocation.BTC_BLOCKCHAIN).commit()
    asset = JalAssetCreator(PredefinedAsset.Crypto, 'BTC')
    on_hl = asset.add_symbol('UBTC', USD, location_id=AssetLocation.HL_BLOCKCHAIN)
    on_btc = asset.add_symbol('BTC', USD, location_id=AssetLocation.BTC_BLOCKCHAIN)
    asset.commit()
    for account, number, qty, ts, side, note in ((hl.id(), HL_HASH, '0.004338264', d2t(260208), 'out',
                                                  f"{OWN} → {PROTOCOL}"),
                                                 (btc.id(), BTC_HASH, '0.00432851', d2t(260209), 'in',
                                                  f"bc1qsender → {BTC_ADDRESS}")):
        LedgerTransaction.create_new(LedgerTransaction.Transfer, {
            'withdrawal_timestamp': ts, 'deposit_timestamp': ts, 'withdrawal': qty, 'deposit': '0',
            'withdrawal_account': account if side == 'out' else None,
            'deposit_account': account if side == 'in' else None, 'number': number, 'note': note,
            'counterparty_address': PROTOCOL if side == 'out' else 'bc1qsender',
            'symbol_id': on_hl if side == 'out' else on_btc})

    settled, findings = ArrivalReconciler(RouteResolvers([UnitResolver()])).settle_pending_transfers()

    assert (settled, findings) == (1, [])
    bridge = JalDB()._read("SELECT out_account_id, out_qty, in_account_id, in_qty, note FROM bridges", named=True)
    assert (int(bridge['out_account_id']), Decimal(bridge['out_qty'])) == (hl.id(), Decimal('0.004338264'))
    assert (int(bridge['in_account_id']), Decimal(bridge['in_qty'])) == (btc.id(), Decimal('0.00432851'))
    assert bridge['note'] == f"{OWN} → {BTC_ADDRESS} (via {PROTOCOL})"
