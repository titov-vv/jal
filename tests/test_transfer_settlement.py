from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_assets, create_actions, create_trades, create_quotes, symbol_id_for
from jal.constants import BookAccount, PredefinedAsset, PredefinedCategory, PredefinedAccountType, AssetLocation
from jal.data_import.statement import Statement, JSF
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.asset import JalAsset
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.db.operations import LedgerTransaction, Transfer
from jal.db.transfer_settlement import TransferSettlement
from jal.net.arrival_reconciler import ArrivalReconciler
from jal.net.route import Confidence, Route, RouteLeg, RouteResolver
from jal.net.route_resolvers import RouteResolvers

# ----------------------------------------------------------------------------------------------------------------------
# One movement reaches JAL as two records, each knowing the end the other doesn't - the wallet that sent it and the
# wallet that received it are fetched separately, and an exchange that sends coins out is a statement of its own.
# Settlement pairs those records back into one transfer, and it does so on the TRANSACTION HASH alone: amount and date
# proximity is a resemblance and stays the user's decision, while the same transaction moving the same asset is proof.
#
# What a transaction hash does NOT identify is a single movement - one transaction may pay many addresses - so the
# whole safety of this rests on the shapes it REFUSES, which is most of what is tested here.

USDT, USDC = 4, 5               # the assets created by the fixture below
WALLET_A, WALLET_B, WALLET_C = 1, 2, 3
USD, EUR = 2, 3
HASH = '0x' + 'a' * 64


@pytest.fixture
def wallets(prepare_db):
    JalAccountCreator(currency_id=USD, number='', name='ARB wallet', investing=1, organization=1,
                      account_type=PredefinedAccountType.Wallet, address='0x' + '1' * 40,
                      chain=AssetLocation.ARB_BLOCKCHAIN).commit()
    JalAccountCreator(currency_id=USD, number='', name='ETH wallet', investing=1, organization=1,
                      account_type=PredefinedAccountType.Wallet, address='0x' + '2' * 40,
                      chain=AssetLocation.ETH_BLOCKCHAIN).commit()
    JalAccountCreator(currency_id=EUR, number='', name='EUR wallet', investing=1, organization=1,
                      account_type=PredefinedAccountType.Wallet, address='0x' + '3' * 40,
                      chain=AssetLocation.ETH_BLOCKCHAIN).commit()
    create_assets([('USDT', 'Tether USD', '', USD, PredefinedAsset.Crypto, 0),      # ID = USDT
                   ('USDC', 'USD Coin', '', USD, PredefinedAsset.Crypto, 0)])       # ID = USDC
    yield


def _transfer(from_account, to_account, amount, timestamp, asset_id=USDT, deposit=0, number=HASH,
              deposit_timestamp=None, fee=None, fee_account=None, note='', address=None, symbol_id=None):
    if symbol_id is None:
        symbol_id = symbol_id_for(asset_id) if asset_id else None
    data = {'withdrawal_timestamp': timestamp, 'withdrawal_account': from_account, 'withdrawal': str(amount),
            'deposit_timestamp': timestamp if deposit_timestamp is None else deposit_timestamp,
            'deposit_account': to_account, 'deposit': str(deposit), 'number': number, 'note': note,
            'counterparty_address': address, 'symbol_id': symbol_id}
    if fee is not None:
        data['fee'] = str(fee)
        data['fee_account'] = fee_account
        data['fee_symbol_id'] = symbol_id_for(asset_id)
    return LedgerTransaction.create_new(LedgerTransaction.Transfer, data)


def _stored() -> list:
    query = LedgerTransaction._exec("SELECT t.oid, t.withdrawal_timestamp, t.withdrawal_account, t.withdrawal, "
                                    "t.deposit_timestamp, t.deposit_account, t.deposit, f.amount AS fee, "
                                    "f.account_id AS fee_account, t.number, t.counterparty_address, t.note "
                                    "FROM transfers AS t "
                                    "LEFT JOIN fees AS f ON f.operation_id=t.oid AND f.idx=0 ORDER BY t.oid")
    rows = []
    while query.next():
        rows.append(LedgerTransaction._read_record(query, named=True))
    return rows


def _in_transit(asset_id) -> Decimal:
    total = Ledger._read("SELECT SUM(amount) FROM ledger WHERE book_account=:book AND asset_id=:asset",
                         [(":book", BookAccount.Transfers), (":asset", asset_id)])
    return Decimal(total) if total else Decimal('0')


# ----------------------------------------------------------------------------------------------------------------------
# Two pending legs of one movement

def test_two_pending_legs_of_one_transaction_are_settled_into_one_transfer(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 400, d2t(210103))

    assert TransferSettlement().settle_all() == 1

    rows = _stored()
    assert len(rows) == 1
    assert (int(rows[0]['withdrawal_account']), int(rows[0]['deposit_account'])) == (WALLET_A, WALLET_B)
    assert not Transfer(int(rows[0]['oid']), Transfer.Outgoing).is_pending()


# The record to keep is the SENDING one: on-chain gas is paid by the sender, so that is the side that knows the fee
def test_the_sending_record_survives_with_its_fee(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), fee=Decimal('0.5'), fee_account=WALLET_A, note='sent')
    _transfer(None, WALLET_B, 400, d2t(210103), note='arrived')

    TransferSettlement().settle_all()

    rows = _stored()
    assert len(rows) == 1
    assert Decimal(rows[0]['fee']) == Decimal('0.5') and int(rows[0]['fee_account']) == WALLET_A
    assert rows[0]['note'] == 'sent'


# ... but a fee the surviving record has none of is adopted rather than dropped with the row that brought it
def test_a_fee_the_sending_record_lacks_is_adopted(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), note='')
    _transfer(None, WALLET_B, 400, d2t(210103), fee=Decimal('0.5'), fee_account=WALLET_B, note='arrived')

    TransferSettlement().settle_all()

    rows = _stored()
    assert Decimal(rows[0]['fee']) == Decimal('0.5') and int(rows[0]['fee_account']) == WALLET_B
    assert rows[0]['note'] == 'arrived'      # the note of the record that had one


# Each side states its own time - a chain fetch of the sending wallet and one of the receiving wallet agree, an
# exchange statement and the chain it landed on need not
def test_each_side_keeps_its_own_timestamp(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 400, d2t(210105))

    TransferSettlement().settle_all()

    rows = _stored()
    assert int(rows[0]['withdrawal_timestamp']) == d2t(210103)
    assert int(rows[0]['deposit_timestamp']) == d2t(210105)


# ----------------------------------------------------------------------------------------------------------------------
# What settlement refuses. A transaction hash proves that two records describe the same TRANSACTION, not that the
# transaction moved the asset only once, so everything ambiguous is left for the user to pair by hand.

# A multisend pays several addresses in one transaction: three records of one transaction and one asset are three
# movements, and no two of them can be shown to be the same one
def test_a_transaction_that_moved_the_asset_more_than_twice_is_left_alone(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(WALLET_A, None, 500, d2t(210103))
    _transfer(None, WALLET_B, 400, d2t(210103))

    assert TransferSettlement().settle_all() == 0
    assert len(_stored()) == 3


# One movement moves one quantity; records that disagree about it are records of two movements
def test_legs_of_different_quantity_are_not_paired(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 399, d2t(210103))

    assert TransferSettlement().settle_all() == 0


# What identifies a movement is the ASSET the two records name, never the listing that names it. One asset carries an
# active listing per chain and per currency, so the two records of one movement routinely name two different ones -
# the ends of a bridged move are two chains, and an exchange kept in another currency lists what it holds in that
# currency. Grouping the records by their listing left such a movement as two groups of one, which is a group nothing
# can pair, and the transfer stayed unsettled forever with no sign of why.
def test_two_listings_of_one_asset_are_still_one_movement(wallets):
    arb_usdt = JalAsset(USDT).add_symbol('USDT', USD, AssetLocation.ARB_BLOCKCHAIN)   # a second chain, still active
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 400, d2t(210103), symbol_id=arb_usdt)

    assert TransferSettlement().settle_all() == 1

    rows = _stored()
    assert len(rows) == 1
    assert (int(rows[0]['withdrawal_account']), int(rows[0]['deposit_account'])) == (WALLET_A, WALLET_B)


# ... and widening what one group holds never widens what is SETTLED: a transaction that moved the asset more than
# twice is ambiguous whichever listings its records name, and stays the user's to pair by hand
def test_a_third_record_under_another_listing_is_still_ambiguous(wallets):
    arb_usdt = JalAsset(USDT).add_symbol('USDT', USD, AssetLocation.ARB_BLOCKCHAIN)
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(WALLET_A, None, 400, d2t(210103), symbol_id=arb_usdt)
    _transfer(None, WALLET_B, 400, d2t(210103), symbol_id=arb_usdt)

    assert TransferSettlement().settle_all() == 0
    assert len(_stored()) == 3


# One transaction may deliver several assets at once (a token plus a gas top-up) and each is a movement of its own
def test_legs_of_different_assets_are_not_paired(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), asset_id=USDT)
    _transfer(None, WALLET_B, 400, d2t(210103), asset_id=USDC)

    assert TransferSettlement().settle_all() == 0


def test_legs_of_different_transactions_are_not_paired(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), number=HASH)
    _transfer(None, WALLET_B, 400, d2t(210103), number='0x' + 'b' * 64)

    assert TransferSettlement().settle_all() == 0


# A movement that names no transaction is identified by nothing - a money transfer's 'number' is a free-form
# reference, and an empty one is not even that
def test_legs_without_a_transaction_hash_are_not_paired(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), number='')
    _transfer(None, WALLET_B, 400, d2t(210103), number='')

    assert TransferSettlement().settle_all() == 0


def test_money_legs_are_not_paired(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), asset_id=None, deposit=400)
    _transfer(None, WALLET_B, 400, d2t(210103), asset_id=None, deposit=400)

    assert TransferSettlement().settle_all() == 0


# Two records missing the SAME end are two movements out of one wallet, not the two sides of one movement
def test_two_legs_missing_the_same_end_are_not_paired(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(WALLET_B, None, 400, d2t(210103))

    assert TransferSettlement().settle_all() == 0


# One wallet may both send and receive the same asset in one transaction - a contract passing money through it - and
# those two legs are not a transfer of an account to itself
def test_a_wallet_that_both_sends_and_receives_is_not_paired_with_itself(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_A, 400, d2t(210103))

    assert TransferSettlement().settle_all() == 0


# ----------------------------------------------------------------------------------------------------------------------
# Two records of one transaction that disagree about WHEN it happened.
#
# An arrival can't precede its departure, and a transfer that says it does can't be processed at all: the arriving leg
# reads the value the sending leg parked in the Transfers book, which isn't there yet. But two records of ONE
# TRANSACTION are not two events to be ordered - the movement happened once, in the block that carried it, and every
# other moment stated about it is bookkeeping around that one (an exchange debits its own ledger some twenty seconds
# after the block that took the coins away, and its statement carries that moment, not the block's). Their order is
# evidence about the two sources, not about the movement, so it cannot refuse a pair the hash has already proved.
# What it does instead is cost the pair its two moments: both ends are stamped with one reading.


def _exchange() -> int:
    return JalAccountCreator(currency_id=USD, number='', name='CEX', investing=1, organization=1,
                             account_type=PredefinedAccountType.CEX).commit().id()


# The reading to keep is the CHAIN's - the block is when the movement happened - and the leg on a wallet account is
# the chain's side of the pair, whichever end of the pair that turns out to be.
@pytest.mark.parametrize('chain_is_sender', [False, True], ids=['chain_receives', 'chain_sends'])
def test_the_chain_moment_wins_whichever_end_it_is(wallets, chain_is_sender):
    if chain_is_sender:
        # Here the chain is the SENDING end and the exchange books the arrival earlier than the block.
        _transfer(WALLET_A, None, 400, d2t(210103))
        _transfer(None, _exchange(), 400, d2t(210103) - 3600)
    else:
        # Here the chain is the RECEIVING end - the arrival - dated 21 seconds before the exchange booked the
        # withdrawal.
        _transfer(_exchange(), None, 400, d2t(210103) + 21)
        _transfer(None, WALLET_A, 400, d2t(210103))

    assert TransferSettlement().settle_all() == 1

    rows = _stored()
    assert len(rows) == 1
    assert int(rows[0]['withdrawal_timestamp']) == d2t(210103)
    assert int(rows[0]['deposit_timestamp']) == d2t(210103)


# When both ends are wallets nothing tells the two readings apart, so the earlier one is taken: it is the departure,
# which is the end the ledger reads first and the one that must not move forward past what it funds.
def test_two_wallet_legs_that_disagree_take_the_earlier_moment(wallets):
    _transfer(WALLET_A, None, 400, d2t(210105))
    _transfer(None, WALLET_B, 400, d2t(210103))

    assert TransferSettlement().settle_all() == 1

    rows = _stored()
    assert int(rows[0]['withdrawal_timestamp']) == int(rows[0]['deposit_timestamp']) == d2t(210103)


# The point of all of it: what a pair like this settles into is a transfer the ledger can actually process - which is
# what an arrival before its departure is not (see Transfer.processAssetTransfer)
def test_a_pair_that_disagreed_settles_into_a_transfer_the_ledger_processes(funded):
    _transfer(WALLET_A, None, 400, d2t(210105))
    _transfer(None, WALLET_B, 400, d2t(210103))

    assert TransferSettlement().settle_all() == 1

    Ledger().rebuild(from_timestamp=0)
    assert JalAccount(WALLET_B).get_asset_amount(d2t(210201), USDT) == Decimal('400')
    assert _in_transit(USDT) == Decimal('0')


# Nothing of this reaches a pair that names two DIFFERENT transactions, or none at all: there the two moments are the
# only thing said about the order of two events, and an arrival before its departure stays refused. Whoever pairs such
# legs - the address pass, a route source, the user - is told so instead.
def test_an_arrival_before_its_departure_of_another_transaction_is_still_refused(wallets):
    sent = _transfer(WALLET_A, None, 400, d2t(210105), number='0x' + 'b' * 64).oid()
    arrived = _transfer(None, WALLET_B, 400, d2t(210103)).oid()

    assert 'precedes' in TransferSettlement().refusal_for(sent, arrived)
    assert 'precedes' in TransferSettlement().settle_linked(sent, arrived)
    assert len(_stored()) == 2


# ... but it is a refusal the user may overrule, which is what the manual matcher does after saying what it costs:
# the two legs are one movement or they are not, and only the user can tell. The moment both ends are stamped with is
# chosen exactly as it is above.
def test_the_user_may_overrule_the_order_of_two_moments(wallets):
    sent = _transfer(_exchange(), None, 400, d2t(210105), number='').oid()
    arrived = _transfer(None, WALLET_A, 400, d2t(210103), number='').oid()

    assert TransferSettlement().refusal_for(sent, arrived, override=True) == ''
    assert TransferSettlement().agreed_moment_for(sent, arrived) == d2t(210103)
    assert TransferSettlement().settle_linked(sent, arrived, override=True) == ''

    rows = _stored()
    assert len(rows) == 1
    assert int(rows[0]['withdrawal_timestamp']) == int(rows[0]['deposit_timestamp']) == d2t(210103)


# The override waives THAT refusal and nothing else: what a transfer cannot express is not a matter of anyone's word
@pytest.mark.parametrize("quantity, arriving_account", [(399, WALLET_B), (400, WALLET_A)])
def test_an_override_waives_nothing_a_transfer_cannot_express(wallets, quantity, arriving_account):
    sent = _transfer(WALLET_A, None, 400, d2t(210105), number='').oid()
    arrived = _transfer(None, arriving_account, quantity, d2t(210103), number='').oid()

    assert TransferSettlement().refusal_for(sent, arrived, override=True) != ''
    assert TransferSettlement().settle_linked(sent, arrived, override=True) != ''
    assert len(_stored()) == 2


# A pair in the right order is left exactly as it was: two readings of one movement in the order they happened are
# what the movement TOOK, and nothing about it needs correcting (see also test_each_side_keeps_its_own_timestamp)
def test_a_pair_in_the_right_order_is_not_restamped(wallets):
    sent = _transfer(WALLET_A, None, 400, d2t(210103)).oid()
    arrived = _transfer(None, WALLET_B, 400, d2t(210105)).oid()

    assert TransferSettlement().agreed_moment_for(sent, arrived) == 0
    assert TransferSettlement().settle_linked(sent, arrived) == ''

    rows = _stored()
    assert int(rows[0]['withdrawal_timestamp']) == d2t(210103)
    assert int(rows[0]['deposit_timestamp']) == d2t(210105)


# A record that already knows both of its ends is not a leg waiting for anything - and within one transaction it is
# exactly what a multisend to a resolved and an unresolved address looks like
def test_a_complete_transfer_is_never_folded_into_a_pending_leg(wallets):
    _transfer(WALLET_A, WALLET_B, 400, d2t(210103))
    _transfer(WALLET_A, None, 400, d2t(210103))

    assert TransferSettlement().settle_all() == 0
    assert len(_stored()) == 2


# ----------------------------------------------------------------------------------------------------------------------
# What settlement does to the ledger - the point of the whole thing

@pytest.fixture
def funded(wallets):
    create_actions([(d2t(210101), WALLET_A, 1, [(PredefinedCategory.StartingBalance, 10000.0)])])
    create_trades(WALLET_A, [(d2t(210102), d2t(210102), USDT, 1000.0, 1.0, 0.0)])   # 1000 USDT at basis 1000
    yield


# Unsettled, the two legs are 400 sent from a position that was closed and 400 arrived at zero cost basis. Settled,
# they are one movement: nothing is in transit any more and the cost basis travelled with the asset.
def test_settlement_carries_the_cost_basis_and_empties_the_transfers_book(funded):
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 400, d2t(210103))
    Ledger().rebuild(from_timestamp=0)
    lots = JalAccount(WALLET_B).open_trades_list(JalAsset(USDT))
    assert lots[0].open_price(adjusted=True) == Decimal('0')       # arrived from nowhere: basis unknown
    assert _in_transit(USDT) == Decimal('0')                       # +400 sent and -400 arrived cancel by themselves

    TransferSettlement().settle_all()
    Ledger().rebuild(from_timestamp=0)

    assert JalAccount(WALLET_A).get_asset_amount(d2t(210201), USDT) == Decimal('600')
    assert JalAccount(WALLET_B).get_asset_amount(d2t(210201), USDT) == Decimal('400')
    assert _in_transit(USDT) == Decimal('0')
    lots = JalAccount(WALLET_B).open_trades_list(JalAsset(USDT))
    assert len(lots) == 1 and lots[0].open_price(adjusted=True) == Decimal('1')   # the lot that left A is the one here


# Nothing in the pair states a cost basis in the currency of the destination account, and none is invented: the
# hash pass holds the pair back, both legs stay pending, and an automatic caller of settle_linked() is refused.
def test_a_cross_currency_pair_is_held_back_for_its_cost_basis(funded):
    sent = _transfer(WALLET_A, None, 400, d2t(210103))
    arrived = _transfer(None, WALLET_C, 400, d2t(210103))      # WALLET_C is kept in EUR, WALLET_A in USD

    assert TransferSettlement().settle_all() == 0
    assert len(_stored()) == 2                                  # both legs still stored, neither merged
    assert TransferSettlement().held_for_basis() == {sent.id(), arrived.id()}
    assert TransferSettlement().basis_needed_for(sent.id(), arrived.id()) is True
    assert TransferSettlement().settle_linked(sent.id(), arrived.id()) != ''
    assert TransferSettlement().refusal_for_assignment(sent.id(), WALLET_B, d2t(210103)) != ''


# Stated by the user, the basis is what the arrived lots open at: 400 USDT for 200 EUR is 0.5 a coin
def test_a_cross_currency_pair_opens_at_the_basis_stated(funded):
    sent = _transfer(WALLET_A, None, 400, d2t(210103))
    arrived = _transfer(None, WALLET_C, 400, d2t(210103))

    assert TransferSettlement().settle_linked(sent.id(), arrived.id(), basis=Decimal('200')) == ''
    Ledger().rebuild(from_timestamp=0)

    assert JalAccount(WALLET_C).get_asset_amount(d2t(210201), USDT) == Decimal('400')
    lots = JalAccount(WALLET_C).open_trades_list(JalAsset(USDT))
    assert len(lots) == 1 and lots[0].open_price(adjusted=True) == Decimal('0.5')
    assert TransferSettlement().held_for_basis() == set()


# A pending send has already taken its lots out of the account, so what it cost is read from what it parked in the
# Transfers book: the 1000 USDT at 1.0 it took, not the later lot at 3.0 that is left
def test_the_basis_of_a_send_is_the_lots_it_took(funded):
    create_trades(WALLET_A, [(d2t(210102) + 60, d2t(210102) + 60, USDT, 1000.0, 3.0, 0.0)])
    create_quotes(USD, EUR, [(d2t(210103), 0.5)])
    sent = _transfer(WALLET_A, None, 1000, d2t(210103))
    Ledger().rebuild(from_timestamp=0)

    basis = TransferSettlement().sent_basis(sent.id(), EUR)
    assert basis['basis'] == Decimal('1000') and basis['currency'] == USD and basis['lots'] == 1
    assert basis['value'] == Decimal('500') and basis['complete'] is True


# ----------------------------------------------------------------------------------------------------------------------
# The import side: a record that names BOTH ends completes a leg an EARLIER import left pending, instead of being
# stored as a second transfer of the same movement.

STATEMENT_ASSET, STATEMENT_SYMBOL = 10, 100     # ids inside the statement, mapped to the db ones


def _statement(monkeypatch, symbol_id=None) -> Statement:
    statement = Statement()
    monkeypatch.setattr(type(statement), "_transfers_are_unique_per_transaction", True)
    for statement_id, account_id in ((1, WALLET_A), (2, WALLET_B)):
        statement.set_mapped_id(JSF.ACCOUNTS, statement_id, account_id)
    statement.set_mapped_id(JSF.ASSETS, 1, USD)        # the currency the statement states its symbols in
    statement.set_mapped_id(JSF.ASSETS, STATEMENT_ASSET, USDT)
    statement.set_mapped_id(JSF.SYMBOLS, STATEMENT_SYMBOL,
                            symbol_id_for(USDT) if symbol_id is None else symbol_id)
    statement._data[JSF.ASSETS] = [
        {"id": STATEMENT_ASSET, "type": JSF.ASSET_CRYPTO, "name": "Tether USD",
         JSF.SYMBOLS: [{"id": STATEMENT_SYMBOL, "symbol": "USDT", "currency": 1,
                        "location": AssetLocation.UNDEFINED}]}]     # the symbol the fixture created
    statement._data[JSF.ACCOUNTS] = [{"id": 1, "number": '', "currency": STATEMENT_ASSET},
                                     {"id": 2, "number": '', "currency": STATEMENT_ASSET}]
    return statement


def _record(accounts: list, number: str = HASH, amount=Decimal('1000'), fee=Decimal('0')) -> dict:
    return {"id": 1, "account": accounts, "symbol": [STATEMENT_SYMBOL, STATEMENT_SYMBOL], "timestamp": d2t(210103),
            "withdrawal": amount, "deposit": Decimal('0'), "fee": fee, "number": number}


def _import(monkeypatch, records: list, symbol_id=None):
    statement = _statement(monkeypatch, symbol_id=symbol_id)
    for index, record in enumerate(records):
        record['id'] = index + 1
    statement._import_transfers(records)


# The counterpart of a pending leg may name both ends - the wallet on the other side was added to JAL in the meantime,
# so the fetch of it recognizes the sender. Without this the movement would be stored twice: deduplication can't
# recognize the stored leg, because an unknown end is part of its key rather than a wildcard.
@pytest.mark.parametrize("pending, complete", [([1, 0, 1], [1, 2, 1]), ([0, 2, 2], [1, 2, 1])])
def test_a_record_of_both_ends_completes_a_leg_stored_earlier(wallets, monkeypatch, pending, complete):
    _import(monkeypatch, [_record(pending)])
    _import(monkeypatch, [_record(complete)])

    rows = _stored()
    assert len(rows) == 1
    assert (int(rows[0]['withdrawal_account']), int(rows[0]['deposit_account'])) == (WALLET_A, WALLET_B)


# An importer puts the quantity into 'deposit', and across currencies that field is the cost basis the asset opens
# at - so a transfer to the EUR wallet is stored at zero, where the unsettled transfers report lists it
def _import_across(monkeypatch, records: list, unique=True):
    statement = _statement(monkeypatch)
    monkeypatch.setattr(type(statement), "_transfers_are_unique_per_transaction", unique)
    statement.set_mapped_id(JSF.ACCOUNTS, 3, WALLET_C)
    statement._data[JSF.ACCOUNTS].append({"id": 3, "number": '', "currency": STATEMENT_ASSET})
    for index, record in enumerate(records):
        record['id'] = index + 1
    statement._import_transfers(records)


def test_an_imported_transfer_across_currencies_is_stored_at_zero_basis(wallets, monkeypatch):
    _import_across(monkeypatch, [_record([1, 3, 1]) | {"deposit": Decimal('1000')}])

    rows = _stored()
    assert len(rows) == 1 and int(rows[0]['deposit_account']) == WALLET_C
    assert Decimal(rows[0]['deposit']) == Decimal('0')


def test_completing_a_leg_across_currencies_takes_no_basis(wallets, monkeypatch):
    _import(monkeypatch, [_record([1, 0, 1]) | {"deposit": Decimal('1000')}])
    _import_across(monkeypatch, [_record([1, 3, 1]) | {"deposit": Decimal('1000')}])

    rows = _stored()
    assert len(rows) == 1 and int(rows[0]['deposit_account']) == WALLET_C
    assert Decimal(rows[0]['deposit']) == Decimal('0')


# A transfer imported before, with the quantity stored as its basis, is still the same movement when the statement
# comes again: 'deposit' is no part of an asset transfer's identity, so the re-import adds nothing
def test_a_transfer_stored_with_the_quantity_as_basis_is_not_imported_again(wallets, monkeypatch):
    _transfer(WALLET_A, WALLET_C, Decimal('1E+3'), d2t(210103), deposit=Decimal('1E+3'), number='')   # as imported
    _import_across(monkeypatch, [_record([1, 3, 1], number='') | {"deposit": Decimal('1000')}], unique=False)

    rows = _stored()
    assert len(rows) == 1 and Decimal(rows[0]['deposit']) == Decimal('1000')


# ... but completing it can be refused, and then the movement must not be stored a second time instead. The leg was
# found by the transaction it happened in, so it IS this movement - and putting a fresh transfer beside a pending leg
# of the same transaction credits the asset twice while leaving the leg pending for a counterpart it already met.
# An arrival dated before its own departure is how this happens in practice, two clocks disagreeing by a few hours.
@pytest.mark.parametrize("pending, complete, stored_day, record_day", [
    ([0, 2, 2], [1, 2, 1], 210103, 210104),      # a leg that only knows where it arrived, departing later
    ([1, 0, 1], [1, 2, 1], 210104, 210103),      # ... and one that only knows where it left, arriving earlier
])
def test_a_refused_settlement_does_not_store_the_movement_twice(wallets, monkeypatch, pending, complete,
                                                                stored_day, record_day):
    _import(monkeypatch, [_record(pending) | {"timestamp": d2t(stored_day)}])
    assert len(_stored()) == 1

    statement = _statement(monkeypatch)
    statement._import_transfers([_record(complete) | {"timestamp": d2t(record_day)}])

    rows = _stored()
    assert len(rows) == 1                                    # nothing was added beside the leg
    assert Transfer(int(rows[0]['oid']), Transfer.Outgoing).is_pending()   # which is still waiting for its other end
    assert sum(statement.skipped().values()) == 1            # and the import says so rather than passing it over


# ... and the record that completes it may name another LISTING of the asset than the leg it completes: the wallet on
# the other side is fetched on another chain, or the exchange keeps its books in another currency. What makes the two
# one movement is the ASSET, exactly as it is for the pairing above.
def test_a_record_of_both_ends_completes_a_leg_stored_under_another_listing(wallets, monkeypatch):
    arb_usdt = JalAsset(USDT).add_symbol('USDT', USD, AssetLocation.ARB_BLOCKCHAIN)
    _import(monkeypatch, [_record([1, 0, 1])])
    _import(monkeypatch, [_record([1, 2, 1])], symbol_id=arb_usdt)

    rows = _stored()
    assert len(rows) == 1
    assert (int(rows[0]['withdrawal_account']), int(rows[0]['deposit_account'])) == (WALLET_A, WALLET_B)


# The gas of the movement was recorded by the leg that knew about it and is not lost when the other end arrives
def test_completing_a_leg_keeps_what_it_already_knew(wallets, monkeypatch):
    _import(monkeypatch, [_record([1, 0, 1], fee=Decimal('0.5'))])
    _import(monkeypatch, [_record([1, 2, 1])])

    rows = _stored()
    assert len(rows) == 1 and Decimal(rows[0]['fee']) == Decimal('0.5')


# ... and a fee the stored leg had none of is taken from the record that brings it
def test_completing_a_leg_adopts_a_fee_it_did_not_have(wallets, monkeypatch):
    _import(monkeypatch, [_record([0, 2, 2])])
    _import(monkeypatch, [_record([1, 2, 1], fee=Decimal('0.5'))])

    rows = _stored()
    assert len(rows) == 1 and Decimal(rows[0]['fee']) == Decimal('0.5')


# THE guard of this path: within ONE import, "A -> B" and "A -> ?" of the same transaction, asset and amount is a
# multisend paying two addresses of which only one could be resolved. Folding them together would delete a movement.
def test_two_records_of_one_import_never_complete_each_other(wallets, monkeypatch):
    _import(monkeypatch, [_record([1, 2, 1], number='0x' + 'c' * 64)])   # something stored before, so the guard is on
    _import(monkeypatch, [_record([1, 0, 1]), _record([1, 2, 1])])

    assert len(_stored()) == 3


# A movement recorded twice from the same side is the same record, and stays the deduplication's business
def test_a_repeated_record_is_still_deduplicated_not_settled(wallets, monkeypatch):
    _import(monkeypatch, [_record([1, 2, 1])])
    _import(monkeypatch, [_record([1, 2, 1])])

    assert len(_stored()) == 1


# ----------------------------------------------------------------------------------------------------------------------
# The same boundary bounds the GENERIC duplicate check of create_operation(), which had no boundary at all

# Two legs of one transaction that are identical in every stored field - a multisend to two addresses neither of which
# JAL can resolve, or a contract paying one address twice - are two movements. Unbounded, locate_operation() asks
# whether an identical row exists ANYWHERE and so swallows the second, and the money that left the wallet is then in
# no ledger at all. Bounded to what an earlier import stored, it can't see the row this import just wrote.
def test_two_identical_legs_of_one_transaction_are_both_stored(wallets, monkeypatch):
    _import(monkeypatch, [_record([1, 2, 1], number='0x' + 'c' * 64)])   # so the import boundary isn't 0
    _import(monkeypatch, [_record([1, 0, 1]), _record([1, 0, 1])])

    rows = _stored()
    assert len(rows) == 3
    assert [r['deposit_account'] for r in rows] == [WALLET_B, '', '']     # both pending legs are there


# ... and the check still does what it is for: a statement imported twice duplicates nothing
def test_a_reimported_statement_still_duplicates_nothing(wallets, monkeypatch):
    _import(monkeypatch, [_record([1, 0, 1]), _record([1, 0, 1], amount=Decimal('500'))])
    _import(monkeypatch, [_record([1, 0, 1]), _record([1, 0, 1], amount=Decimal('500'))])

    assert len(_stored()) == 2


# A statement whose 'number' identifies nothing keeps the UNBOUNDED check - it has no movement identity of its own to
# fall back on, so that check is its only guard against a re-import
def test_a_statement_without_transaction_hashes_keeps_the_unbounded_check(wallets, monkeypatch):
    statement = _statement(monkeypatch)
    monkeypatch.setattr(type(statement), "_transfers_are_unique_per_transaction", False)
    statement._import_transfers([_record([1, 2, 1], number='ref-1') | {"id": 1},
                                 _record([1, 2, 1], number='ref-1') | {"id": 2}])

    assert len(_stored()) == 1


# The pass runs at the end of every import that can vouch for its 'number', so a statement that brings the missing
# side of a leg settles it without anything else being asked
def test_the_import_settles_pending_legs_it_completes(wallets, monkeypatch):
    _transfer(WALLET_A, None, 1000, d2t(210103))
    statement = _statement(monkeypatch)
    statement._data[JSF.TRANSFERS] = [_record([0, 2, 2])]

    statement.import_into_db()

    rows = _stored()
    assert len(rows) == 1
    assert (int(rows[0]['withdrawal_account']), int(rows[0]['deposit_account'])) == (WALLET_A, WALLET_B)


# A statement whose 'number' is a free-form reference rather than a transaction hash can't identify a movement, so
# nothing is paired on it
def test_a_statement_without_transaction_hashes_settles_nothing(wallets, monkeypatch):
    _transfer(WALLET_A, None, 1000, d2t(210103))
    statement = _statement(monkeypatch)
    monkeypatch.setattr(type(statement), "_transfers_are_unique_per_transaction", False)
    statement._data[JSF.TRANSFERS] = [_record([0, 2, 2])]

    statement.import_into_db()

    assert len(_stored()) == 2


# ----------------------------------------------------------------------------------------------------------------------
# The two ends of a CROSS-CHAIN move, which the pass above can never pair
#
# Everything so far rests on the two records naming the SAME transaction. A cross-chain move has no such transaction:
# it is one on each chain, and nothing on either points at the other, so both legs stay pending however many wallets
# are fetched. Only whoever routed the move can join them - and joining is all that is taken from them, because what
# moved, when and how much is what JAL already read off the two chains.

SRC_HASH = '0x' + 'b' * 64      # what the wallet sent on one chain ...
DST_HASH = '0x' + 'c' * 64      # ... and what was delivered on the other, minutes later


# A source that answers "these two transactions are one move" and nothing more, which is the least any of them says
class _Router(RouteResolver):
    name = "Test router"
    confidence = Confidence.PROPOSED

    def __init__(self, routes: dict = None, confidence: int = None):
        super().__init__()
        self._routes = {SRC_HASH: (DST_HASH, 'chain-2')} if routes is None else routes
        self.asked = 0
        if confidence is not None:
            self.confidence = confidence

    def _request(self, tx_hash: str, sender: str = '', recipient: str = ''):
        self.asked += 1
        if tx_hash not in self._routes:
            return None
        arrival, chain = self._routes[tx_hash]
        return Route(self.name, self.confidence, RouteLeg(chain='chain-1', tx_hash=tx_hash),
                     RouteLeg(chain=chain, tx_hash=arrival))


def _settle(router=None) -> tuple:
    return ArrivalReconciler(RouteResolvers([router if router is not None else _Router()])).settle_pending_transfers()


# The ordinary case: what left one chain and what arrived on the other become one transfer, and the money stops
# being in transit - which is the whole purpose of settling it.
def test_the_two_legs_of_a_routed_move_are_settled_into_one_transfer(funded):
    _transfer(WALLET_A, None, 400, d2t(210103), number=SRC_HASH)
    _transfer(None, WALLET_B, 400, d2t(210104), number=DST_HASH)

    settled, findings = _settle()

    assert (settled, findings) == (1, [])
    rows = _stored()
    assert len(rows) == 1
    assert (int(rows[0]['withdrawal_account']), int(rows[0]['deposit_account'])) == (WALLET_A, WALLET_B)
    assert rows[0]['number'] == SRC_HASH      # the record kept is the sending one, which carries the gas
    Ledger().rebuild(from_timestamp=0)
    assert JalAccount(WALLET_B).get_asset_amount(d2t(210201), USDT) == Decimal('400')
    assert _in_transit(USDT) == Decimal('0')


# Naming the counterpart is all this needs, so the weakest kind of source is enough for it - and that is the one
# thing such a source is for. Nothing it says about quantities or times is read: those come from the two legs.
def test_a_source_that_only_names_the_transactions_is_enough(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), number=SRC_HASH)
    _transfer(None, WALLET_B, 400, d2t(210104), number=DST_HASH)

    assert _settle(_Router(confidence=Confidence.PROPOSED))[0] == 1


# A route that delivers less than it was sent is a bridge: the proven pair is converted, the difference is the cut
def test_a_route_that_lost_something_on_the_way_becomes_a_bridge(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), number=SRC_HASH)
    _transfer(None, WALLET_B, 399, d2t(210104), number=DST_HASH)

    settled, findings = _settle()

    assert (settled, findings) == (1, [])
    assert len(_stored()) == 0
    bridge = JalDB()._read("SELECT out_account_id, out_qty, out_tx_hash, in_account_id, in_qty, in_tx_hash "
                           "FROM bridges", named=True)
    assert (int(bridge['out_account_id']), Decimal(bridge['out_qty']), bridge['out_tx_hash']) == \
           (WALLET_A, Decimal('400'), SRC_HASH)
    assert (int(bridge['in_account_id']), Decimal(bridge['in_qty']), bridge['in_tx_hash']) == \
           (WALLET_B, Decimal('399'), DST_HASH)


# More arriving than was sent is neither a transfer nor a bridge, so it is only reported
def test_a_route_that_delivered_more_is_reported_not_settled(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), number=SRC_HASH)
    _transfer(None, WALLET_B, 401, d2t(210104), number=DST_HASH)

    settled, findings = _settle()

    assert settled == 0 and len(findings) == 1
    assert len(_stored()) == 2


# An arrival that precedes its departure is refused here exactly as it is when the two name one transaction
def test_an_arrival_before_its_departure_is_reported_not_settled(wallets):
    _transfer(WALLET_A, None, 400, d2t(210104), number=SRC_HASH)
    _transfer(None, WALLET_B, 400, d2t(210103), number=DST_HASH)

    settled, findings = _settle()

    assert settled == 0 and len(findings) == 1
    assert len(_stored()) == 2


# A move nobody has a record of - most of them - leaves both legs exactly as they were
def test_a_leg_no_source_knows_is_left_alone(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), number=SRC_HASH)
    _transfer(None, WALLET_B, 400, d2t(210104), number=DST_HASH)

    assert _settle(_Router(routes={}))[0] == 0
    assert len(_stored()) == 2


# The arrival was never imported: there is nothing to pair with, so the leg keeps waiting rather than being completed
# out of what was reported - and nobody is even asked about it. This sweep runs after every fetch and each leg in it
# costs a network request per source, so a leg that has no possible counterpart must not be one of them.
def test_a_leg_with_no_possible_counterpart_is_not_asked_about(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), number=SRC_HASH)
    router = _Router()

    assert _settle(router)[0] == 0
    assert router.asked == 0
    assert len(_stored()) == 1


# A move that begins and ends on the same chain is not what this settles: its two records name ONE transaction and
# the pass on the hash has already had its say about them.
def test_a_same_chain_route_is_not_settled_here(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), number=SRC_HASH)
    _transfer(None, WALLET_B, 400, d2t(210104), number=DST_HASH)

    assert _settle(_Router(routes={SRC_HASH: (DST_HASH, 'chain-1')}))[0] == 0


# A transfer that already knows both of its ends is not a candidate for anything - it may carry the arriving hash
# because it IS the whole movement, and adopting it would be a second copy of money already booked.
def test_a_settled_transfer_is_not_paired_again(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), number=SRC_HASH)
    _transfer(WALLET_C, WALLET_B, 400, d2t(210104), number=DST_HASH)

    assert _settle()[0] == 0
    assert len(_stored()) == 2


# ----------------------------------------------------------------------------------------------------------------------
# Settlement on the COUNTERPARTY ADDRESS
#
# The pass above needs both records of a movement to exist. This one doesn't: a movement fetched from a chain states
# the address at its other end, and when an account holds that address the transaction itself has said where the
# money went. So a leg settles even though the wallet on the other side has never been fetched - and it settles
# without any hash having to coincide.
#
# The address is resolved on ONE chain, the chain of the end that is known: an EVM address is commonly registered as
# a wallet on several chains at once, and assets stay on the chain they moved on.

ARB2_ADDRESS = '0x' + '4' * 40


def _arb_wallet(name='ARB wallet 2', address=ARB2_ADDRESS, currency=USD, chain=AssetLocation.ARB_BLOCKCHAIN):
    return JalAccountCreator(currency_id=currency, number='', name=name, investing=1, organization=1,
                             account_type=PredefinedAccountType.Wallet, address=address, chain=chain).commit()


# A leg settles with the account that holds the address it names whichever end it is on: a departure settles with
# the account it names as its destination, and an arrival settles with the account it names as its source.
@pytest.mark.parametrize('sending', [True, False], ids=['sending_leg', 'arriving_leg'])
def test_a_leg_settles_with_the_account_that_holds_the_address_it_names(wallets, sending):
    other = _arb_wallet()
    if sending:
        _transfer(WALLET_A, None, 400, d2t(210103), address=ARB2_ADDRESS)
        expected = (WALLET_A, other.id())
    else:
        _transfer(None, WALLET_A, 400, d2t(210103), address=ARB2_ADDRESS)
        expected = (other.id(), WALLET_A)

    assert TransferSettlement().settle_by_address() == 1

    rows = _stored()
    assert len(rows) == 1
    assert (int(rows[0]['withdrawal_account']), int(rows[0]['deposit_account'])) == expected
    assert Decimal(rows[0]['withdrawal']) == Decimal('400')   # what the leg states about the movement is untouched
    assert rows[0]['counterparty_address'] == ''             # ... and the end it named is an account now, not an address


def test_an_address_no_account_holds_leaves_the_leg_pending(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), address='0x' + '9' * 40)

    assert TransferSettlement().settle_by_address() == 0
    assert Transfer(int(_stored()[0]['oid']), Transfer.Outgoing).is_pending()


def test_an_address_registered_on_another_chain_is_not_that_wallet(wallets):
    # WALLET_B holds this address on Ethereum while the leg moved on Arbitrum. One address is commonly registered
    # once per chain, and booking the movement onto the wallet of another chain would move assets between chains.
    _transfer(WALLET_A, None, 400, d2t(210103), address='0x' + '2' * 40)

    assert TransferSettlement().settle_by_address() == 0


def test_an_address_two_accounts_hold_is_not_resolved(wallets):
    _arb_wallet(name='ARB wallet 2')
    _arb_wallet(name='ARB wallet 3')     # the same address on the same chain, twice
    _transfer(WALLET_A, None, 400, d2t(210103), address=ARB2_ADDRESS)

    assert TransferSettlement().settle_by_address() == 0   # nothing here can tell which of the two it went to


def test_a_leg_naming_the_address_of_its_own_account_is_not_settled(wallets):
    # A transaction paying the address it was sent from names no counterparty. Settling it would make the account
    # transfer to itself, which is not a movement of assets at all.
    _transfer(WALLET_A, None, 400, d2t(210103), address='0x' + '1' * 40)

    assert TransferSettlement().settle_by_address() == 0


def test_a_counterparty_kept_in_another_currency_is_left_alone(wallets):
    # An asset transfer between two currencies takes its destination cost basis from a 'deposit' no fetcher can know,
    # so filling this end in would open the arrived lots at zero. Such a pair IS settled when both records of it
    # exist - a movement seen from both sides - but never invented from an address alone.
    _arb_wallet(currency=EUR)
    _transfer(WALLET_A, None, 400, d2t(210103), address=ARB2_ADDRESS)

    assert TransferSettlement().settle_by_address() == 0


def test_the_other_record_of_the_movement_is_folded_in_rather_than_filled_in_beside_it(wallets):
    # A multisend pays several addresses in one transaction, which is what the pass on the hash refuses: it sees
    # more than two records of one transaction and asset and cannot tell which of them belong together. The address
    # can - and what it settles is the two RECORDS, since filling the account in beside the arrival that is already
    # stored would put the same movement into the ledger twice.
    other = _arb_wallet()
    _transfer(WALLET_A, None, 400, d2t(210103), address=ARB2_ADDRESS)          # ... to a wallet of the user's own
    _transfer(WALLET_A, None, 500, d2t(210103), address='0x' + '9' * 40)       # ... and to an address nobody holds
    _transfer(None, other.id(), 400, d2t(210103))                              # the arrival, fetched from that wallet

    assert TransferSettlement().settle_all() == 1

    rows = _stored()
    assert len(rows) == 2
    settled = [x for x in rows if x['deposit_account'] != '']
    assert len(settled) == 1
    assert (int(settled[0]['withdrawal_account']), int(settled[0]['deposit_account'])) == (WALLET_A, other.id())
    assert [x['counterparty_address'] for x in rows if x['deposit_account'] == ''] == ['0x' + '9' * 40]


def test_a_leg_whose_own_end_is_not_a_wallet_resolves_the_address_on_the_chain_of_its_asset(wallets):
    # An exchange account has no chain of its own, so the chain the address belongs to is the one the moved token is
    # listed on. Without it a withdrawal named by its destination address could not be settled at all.
    other = _arb_wallet()
    exchange = JalAccountCreator(currency_id=USD, number='', name='Exchange', investing=1, organization=1,
                                 account_type=PredefinedAccountType.Broker).commit()
    JalDB._exec("UPDATE asset_symbol SET location_id=:chain WHERE id=:sid",
                [(":chain", AssetLocation.ARB_BLOCKCHAIN), (":sid", symbol_id_for(USDT))], commit=True)
    _transfer(exchange.id(), None, 400, d2t(210103), address=ARB2_ADDRESS)

    assert TransferSettlement().settle_by_address() == 1
    assert int(_stored()[0]['deposit_account']) == other.id()


def test_an_address_paid_twice_by_one_transaction_is_left_for_the_user(wallets):
    # The transaction moved the asset to that account twice, so which of the two arrivals this leg is the other half
    # of is exactly what nothing here can tell - and filling the account in beside them would book it a second time.
    other = _arb_wallet()
    _transfer(WALLET_A, None, 400, d2t(210103), address=ARB2_ADDRESS)
    _transfer(None, other.id(), 400, d2t(210103), note='first')
    _transfer(None, other.id(), 500, d2t(210103), note='second')

    assert TransferSettlement().settle_by_address() == 0
    assert len(_stored()) == 3


# ----------------------------------------------------------------------------------------------------------------------
# Assigning the missing end by hand.
#
# Everything above settles a leg against something recorded. This is what is left when nothing was: a centralized
# exchange whose statement names neither an address nor a transaction hash leaves the wallet on the other side
# holding the only record the movement will ever have, and the account at the missing end is then the user's
# assertion rather than anything that can be deduced. What is tested here is what such an assertion is NOT allowed
# to do - and that what it carries across is the cost basis, which is the one thing a settlement cannot invent.

# An assignment fills whichever end was missing: the account a departure is filled in with as its destination, or
# the account an arrival names as the source it came from.
@pytest.mark.parametrize('sending', [True, False], ids=['fills_the_deposit_end', 'fills_the_withdrawal_end'])
def test_an_assignment_fills_the_end_that_was_missing(funded, sending):
    if sending:
        transfer = _transfer(WALLET_A, None, 400, d2t(210103), address=ARB2_ADDRESS)

        assert TransferSettlement().assign_end(transfer.id(), WALLET_B, d2t(210104), Decimal('0')) == ''

        rows = _stored()
        assert len(rows) == 1                                     # the record is filled in, not merged into another
        assert int(rows[0]['oid']) == transfer.id()
        assert (int(rows[0]['withdrawal_account']), int(rows[0]['deposit_account'])) == (WALLET_A, WALLET_B)
        assert int(rows[0]['deposit_timestamp']) == d2t(210104)
        assert Decimal(rows[0]['withdrawal']) == Decimal('400')   # what the leg said about the movement is untouched
        assert rows[0]['counterparty_address'] == ''             # ... and the end it named is an account now
    else:
        transfer = _transfer(None, WALLET_B, 400, d2t(210104))
        Ledger().rebuild(from_timestamp=0)     # the lots the assigned account holds are what the ledger has booked

        assert TransferSettlement().assign_end(transfer.id(), WALLET_A, d2t(210103), Decimal('0')) == ''

        rows = _stored()
        assert (int(rows[0]['withdrawal_account']), int(rows[0]['deposit_account'])) == (WALLET_A, WALLET_B)
        assert int(rows[0]['withdrawal_timestamp']) == d2t(210103)


def test_an_account_cannot_be_assigned_as_its_own_counterpart(wallets):
    transfer = _transfer(WALLET_A, None, 400, d2t(210103))

    assert TransferSettlement().assign_end(transfer.id(), WALLET_A, d2t(210103), Decimal('0')) != ''
    assert _stored()[0]['deposit_account'] == ''


def test_an_assignment_that_arrives_before_it_departs_is_refused(funded):
    transfer = _transfer(None, WALLET_B, 400, d2t(210103))

    assert TransferSettlement().assign_end(transfer.id(), WALLET_A, d2t(210104), Decimal('0')) != ''
    assert _stored()[0]['withdrawal_account'] == ''


# The refusal that has no counterpart among the pairing rules, and the reason an assignment is checked at all: an
# account that never held the asset doesn't merely put the money in the wrong place, it raises inside the rebuild -
# which then stops there, taking every later operation out of every report until the assignment is undone.
def test_an_account_that_could_not_have_sent_it_is_refused(funded):
    transfer = _transfer(None, WALLET_B, 400, d2t(210103))
    Ledger().rebuild(from_timestamp=0)

    refusal = TransferSettlement().assign_end(transfer.id(), WALLET_C, d2t(210103), Decimal('0'))

    assert 'short' in refusal
    assert _stored()[0]['withdrawal_account'] == ''


def test_a_leg_that_is_no_longer_pending_is_not_assigned(wallets):
    transfer = _transfer(WALLET_A, WALLET_B, 400, d2t(210103))

    assert TransferSettlement().assign_end(transfer.id(), WALLET_B, d2t(210103), Decimal('0')) != ''


# The whole point of asking for a number: the two accounts are kept in different currencies, so what the asset cost
# has to be restated in the currency it arrives in, and 'deposit' is where processAssetTransfer() reads it from.
# Without it the lots open at zero and everything the asset is ever sold for counts as gain.
def test_an_assignment_carries_the_cost_basis_across_currencies(funded):
    transfer = _transfer(WALLET_A, None, 400, d2t(210103))   # WALLET_A is kept in USD, WALLET_C in EUR

    assert TransferSettlement().assign_end(transfer.id(), WALLET_C, d2t(210103), Decimal('200')) == ''
    Ledger().rebuild(from_timestamp=0)

    assert JalAccount(WALLET_C).get_asset_amount(d2t(210201), USDT) == Decimal('400')
    lots = JalAccount(WALLET_C).open_trades_list(JalAsset(USDT))
    assert len(lots) == 1 and lots[0].open_price(adjusted=True) == Decimal('0.5')   # 200 EUR for the 400 that arrived


def test_one_currency_at_both_ends_ignores_the_cost_basis(funded):
    transfer = _transfer(WALLET_A, None, 400, d2t(210103))   # both wallets are kept in USD

    assert TransferSettlement().assign_end(transfer.id(), WALLET_B, d2t(210103), Decimal('0')) == ''
    Ledger().rebuild(from_timestamp=0)

    lots = JalAccount(WALLET_B).open_trades_list(JalAsset(USDT))
    assert len(lots) == 1 and lots[0].open_price(adjusted=True) == Decimal('1')     # the basis travelled with it


# A money transfer converts instead of carrying a basis, so each end states its own amount and the one being filled
# in is the one that was missing - 'withdrawal' when it is the source, not the 'deposit' an asset transfer uses.
def test_a_money_transfer_takes_the_amount_at_the_end_being_filled_in(wallets):
    transfer = _transfer(None, WALLET_C, 400, d2t(210103), asset_id=None, number='', deposit=400)

    assert TransferSettlement().assign_end(transfer.id(), WALLET_A, d2t(210103), Decimal('500')) == ''

    rows = _stored()
    assert Decimal(rows[0]['withdrawal']) == Decimal('500')   # what left the source, in the currency of the source
    assert Decimal(rows[0]['deposit']) == Decimal('400')      # ... and what arrived is what it already said


# ----------------------------------------------------------------------------------------------------------------------
# The account an address names, offered rather than acted on

def test_the_account_an_address_names_is_offered_for_a_leg_it_cannot_settle(wallets):
    other = _arb_wallet(currency=EUR)      # kept in another currency than WALLET_A, so settle_by_address won't act
    transfer = _transfer(WALLET_A, None, 400, d2t(210103), address=ARB2_ADDRESS)

    assert TransferSettlement().settle_by_address() == 0      # nothing is written: the cost basis is not deducible
    assert TransferSettlement().address_suggestion(transfer.id()) == other.id()   # but the account is known


def test_no_account_is_suggested_for_a_leg_that_names_no_address(wallets):
    transfer = _transfer(WALLET_A, None, 400, d2t(210103))

    assert TransferSettlement().address_suggestion(transfer.id()) == 0


# The lots an account holds are read from what the ledger has already booked. When it hasn't been rebuilt yet they
# are simply not there - and an account whose lots were never calculated must not be mistaken for one that never
# held anything, or a correct assignment would be refused for the sole reason that a rebuild is pending.
def test_an_unbuilt_ledger_refuses_nothing(funded):
    transfer = _transfer(None, WALLET_B, 400, d2t(210104))    # no rebuild: 'trades_opened' holds nothing at all

    assert TransferSettlement().assign_end(transfer.id(), WALLET_A, d2t(210103), Decimal('0')) == ''


# ----------------------------------------------------------------------------------------------------------------------
# A settling pass the user stopped
#
# One network request is made per pending leg, so a wallet with a history of cross-chain moves keeps the pass busy
# long enough to be worth stopping. What it settled before it was stopped is kept rather than thrown away: those legs
# are settled in the database already, and its caller has a ledger to rebuild over them.

SRC_HASH_2 = '0x' + 'd' * 64      # a second routed move, so that a stopped pass has something left to leave alone
DST_HASH_2 = '0x' + 'e' * 64


def _two_routed_moves() -> None:
    _transfer(WALLET_A, None, 400, d2t(210103), number=SRC_HASH)
    _transfer(None, WALLET_B, 400, d2t(210104), number=DST_HASH)
    _transfer(WALLET_A, None, 300, d2t(210105), number=SRC_HASH_2)
    _transfer(None, WALLET_B, 300, d2t(210106), number=DST_HASH_2)


def _router_of_both() -> _Router:
    return _Router({SRC_HASH: (DST_HASH, 'chain-2'), SRC_HASH_2: (DST_HASH_2, 'chain-2')})


# Stops the pass the way the user does: 'Stop' is answered from the moment the first leg is looked up, which is where
# the real one is pressed - during the network request that a leg costs.
def _settle_stopping_after_the_first_leg(router) -> tuple:
    stopped = []
    return ArrivalReconciler(RouteResolvers([router])).settle_pending_transfers(
        progress=lambda checked, total: stopped.append(True), interrupted=lambda: bool(stopped))


def test_a_settling_pass_that_was_stopped_keeps_the_legs_it_had_already_settled(funded):
    _two_routed_moves()
    router = _router_of_both()

    settled, findings = _settle_stopping_after_the_first_leg(router)

    assert (settled, findings) == (1, [])
    assert router.asked == 1                  # the second move was never asked about
    assert len(_stored()) == 3                # the first pair became one transfer, the second is still two legs


def test_the_moves_a_stopped_pass_did_not_reach_are_settled_by_the_next_one(funded):
    _two_routed_moves()
    _settle_stopping_after_the_first_leg(_router_of_both())

    # The pass that follows is a new one, with a resolver of its own - as a later fetch builds it
    settled, findings = ArrivalReconciler(RouteResolvers([_router_of_both()])).settle_pending_transfers()

    assert (settled, findings) == (1, [])     # it finds the move the stopped one left behind ...
    assert len(_stored()) == 2                # ... and both moves are now one transfer each
