import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from decimal import Decimal

import pytest
from PySide6.QtCore import Qt, QDate, QModelIndex
from PySide6.QtWidgets import QWidget, QMessageBox, QDialogButtonBox, QDialog
from PySide6.QtTest import QTest

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_assets, create_actions, create_quotes, create_trades, symbol_id_for
from jal.constants import PredefinedAsset, PredefinedAccountType, PredefinedCategory, AssetLocation, AccountData
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.asset import JalAsset, JalAssetCreator
from jal.db.db import JalDB
from jal.db.helpers import localize_decimal
from jal.db.symbol import JalSymbol
from jal.db.operations import AssetPayment, ChainAction, FeeKind, LedgerTransaction, Transfer, AssetIncome
from jal.db.ledger import Ledger
from jal.db.pending_transfers_model import PendingTransfersModel
from jal.db.transfer_settlement import TransferSettlement
from jal.widgets.custom.treeview_with_footer import TreeViewWithFooter
from jal.widgets.bridge_convert_dialog import BridgeConvertDialog
from jal.widgets.bridge_match_dialog import BridgeMatchDialog
from jal.widgets.refund_convert_dialog import RefundConvertDialog
from jal.widgets.swap_convert_dialog import SwapConvertDialog
from jal.reports.reports import Reports
from jal.reports.unsettled_transfers import UnsettledTransfersReportWindow
from jal.widgets.operations_widget import OperationsWidget
from jal.widgets.transfer_assign_dialog import TransferAssignDialog
from jal.widgets.transfer_match_dialog import TransferMatchDialog
from jal.widgets.transfer_payment_dialog import TransferPaymentDialog
from jal.widgets.helpers import ts2dt

# ----------------------------------------------------------------------------------------------------------------------
# A transfer may be recorded knowing only one of its two ends. The report of those legs is the safety net of that
# model: the one failure mode it introduces is legs accumulating unnoticed, and this is where they are noticed.

USDT = 4                       # the asset created by the fixture below
WALLET_A, WALLET_B = 1, 2
USD, EUR = 2, 3


@pytest.fixture
def wallets(prepare_db):
    JalAccountCreator(currency_id=USD, number='', name='ARB wallet', investing=1, organization=1,
                      account_type=PredefinedAccountType.Wallet, address='0x' + '1' * 40,
                      chain=AssetLocation.ARB_BLOCKCHAIN).commit()
    JalAccountCreator(currency_id=USD, number='', name='ETH wallet', investing=1, organization=1,
                      account_type=PredefinedAccountType.Wallet, address='0x' + '2' * 40,
                      chain=AssetLocation.ETH_BLOCKCHAIN).commit()
    create_assets([('USDT', 'Tether USD', '', USD, PredefinedAsset.Crypto, 0)])   # ID = USDT
    yield


def _transfer(from_account, to_account, amount, timestamp, asset_id=USDT, deposit=None, number='', address=None,
              symbol_id=None, note=''):
    deposit = amount if deposit is None else deposit
    if symbol_id is None:
        symbol_id = symbol_id_for(asset_id) if asset_id else None
    data = {'withdrawal_timestamp': timestamp, 'withdrawal_account': from_account, 'withdrawal': str(amount),
            'deposit_timestamp': timestamp, 'deposit_account': to_account, 'deposit': str(deposit),
            'number': number, 'counterparty_address': address, 'symbol_id': symbol_id, 'note': note}
    return LedgerTransaction.create_new(LedgerTransaction.Transfer, data)


# ----------------------------------------------------------------------------------------------------------------------
# The source of the list: 'transfers' rows with a NULL account, read with no ledger involved

def test_pending_legs_reports_each_open_leg_from_the_side_that_is_known(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), number='0xsent')
    _transfer(None, WALLET_B, 150, d2t(210104), number='0xarrived')

    legs = Transfer.pending_legs()

    assert len(legs) == 2
    sent, arrived = legs                                    # ordered by the date of the leg that exists
    assert sent['opart'] == Transfer.Outgoing
    assert sent['account'].id() == WALLET_A and sent['qty'] == Decimal('400') and sent['number'] == '0xsent'
    assert arrived['opart'] == Transfer.Incoming
    assert arrived['account'].id() == WALLET_B and arrived['qty'] == Decimal('150')


def test_pending_legs_ignores_a_settled_transfer(wallets):
    _transfer(WALLET_A, WALLET_B, 400, d2t(210103))

    assert Transfer.pending_legs() == []


# The report is asked "what was unsettled on this date", so a leg that only appears later is not in the answer.
# Note that it is the date of the leg that EXISTS that decides - the absent side has no date of its own.
def test_pending_legs_are_bounded_by_the_date_asked_about(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 150, d2t(210204))

    assert len(Transfer.pending_legs(d2t(210103))) == 1
    assert len(Transfer.pending_legs(d2t(210201))) == 1
    assert len(Transfer.pending_legs(d2t(210204))) == 2


# An asset transfer carries the moved quantity in 'withdrawal' on BOTH legs, while a money transfer may convert
# currency and so states each side separately - the arriving side of a money leg is its own amount.
def test_pending_legs_take_the_quantity_from_the_right_side(wallets):
    _transfer(None, WALLET_B, 400, d2t(210103), deposit=0)                      # asset: cost basis unknown, qty 400
    _transfer(None, WALLET_B, 1000, d2t(210104), asset_id=None, deposit=900)    # money: 900 arrived

    legs = Transfer.pending_legs()
    assert legs[0]['qty'] == Decimal('400') and legs[0]['asset'].id() == USDT
    assert legs[1]['qty'] == Decimal('900') and legs[1]['asset'].id() == USD    # money moves the account currency


# ----------------------------------------------------------------------------------------------------------------------
# The report itself

def _model(currency_id=USD, with_basis_gaps=False, filter_text='', grouping='', hide_unsolicited=False):
    view = TreeViewWithFooter(QWidget())
    model = PendingTransfersModel(view)
    view.setModel(model)
    model.updateView(currency_id=currency_id, date=QDate.fromString('01/03/2021', 'dd/MM/yyyy'),
                     with_basis_gaps=with_basis_gaps, filter_text=filter_text, grouping=grouping,
                     hide_unsolicited=hide_unsolicited)
    return model


def _column(model, name):
    return model.fieldIndex(name)


def _rows(model) -> int:
    return model.rowCount(QModelIndex())


def _row(model, row, name):
    return model.data(model.index(row, _column(model, name), QModelIndex()))


# Selects a top-level row of a report panel, as a click does
def _click(view, row):
    view.setCurrentIndex(view.model().index(row, 0, QModelIndex()))


# Money that was sent and reached no account is invisible in every per-account balance - it belongs to none. This
# report is the only place it is counted, so its value is the point of the whole thing.
def test_sent_leg_is_counted_as_money_in_transit(wallets):
    create_quotes(USDT, USD, [(d2t(210101), 1.05)])
    _transfer(WALLET_A, None, 400, d2t(210103), number='0xsent')

    model = _model()

    assert _rows(model) == 1
    assert _row(model, 0, 'from') == 'ARB wallet'
    assert _row(model, 0, 'to') == '(unknown)'
    assert _row(model, 0, 'qty') == Decimal('400')
    assert _row(model, 0, 'value') == Decimal('420')          # 400 @ 1.05, valued at read time
    assert _row(model, 0, 'number') == '0xsent'


# An arriving leg has already landed: it is counted in the account it reached, so counting it here as well would
# double it. It is listed - the list has to be complete - but adds nothing to the money in flight.
def test_arrived_leg_is_listed_but_adds_no_value(wallets):
    create_quotes(USDT, USD, [(d2t(210101), 1.05)])
    _transfer(None, WALLET_B, 150, d2t(210104))

    model = _model()

    assert _rows(model) == 1
    assert _row(model, 0, 'from') == '(unknown)'
    assert _row(model, 0, 'to') == 'ETH wallet'
    assert _row(model, 0, 'qty') == Decimal('150')            # the quantity is still shown ...
    assert _row(model, 0, 'value') == Decimal('0')            # ... but it is not in transit


def test_total_is_the_money_actually_in_flight(wallets):
    create_quotes(USDT, USD, [(d2t(210101), 1.05)])
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 150, d2t(210104))
    _transfer(WALLET_A, WALLET_B, 999, d2t(210105))           # settled - not in the list at all

    model = _model()

    assert _rows(model) == 2
    assert model._root.details()['value'] == Decimal('420')   # the sent leg only
    assert model.footerData(_column(model, 'value')) == '420.00'


# Values are computed at read time from the quotes of the report date - nothing derived is stored, so the same leg
# is worth what the report currency says it is worth today.
def test_value_follows_the_report_currency(wallets):
    create_quotes(USDT, USD, [(d2t(210101), 1.05)])
    create_quotes(USD, EUR, [(d2t(210101), 0.5)])
    _transfer(WALLET_A, None, 400, d2t(210103))

    assert _row(_model(currency_id=USD), 0, 'value') == Decimal('420')
    assert _row(_model(currency_id=EUR), 0, 'value') == Decimal('210')


# The chain a row names is the chain of the LISTING it moves, not of the account holding it: one token has a
# listing per chain, and which of them a leg names is what tells the two ends of a crossing apart in a list where
# both read as the same ticker.
def test_the_chain_column_names_the_chain_of_the_listing(wallets):
    JalDB()._exec("UPDATE asset_symbol SET location_id=:location WHERE id=:symbol",
                  [(":location", AssetLocation.ARB_BLOCKCHAIN), (":symbol", symbol_id_for(USDT))], commit=True)
    JalSymbol.db_cache.clear_cache()
    _transfer(WALLET_A, None, 400, d2t(210103))

    model = _model()
    assert _row(model, 0, 'chain') == 'Arbitrum'
    # ... and it is marked with the chain's own logo, exactly as a wallet account is wherever one is named
    from jal.widgets.icons import JalIcon, chain_icon
    JalIcon()   # the glyph table is built by MainWindow in the application, and by hand where there is none
    icon = model.data(model.index(0, _column(model, 'chain'), QModelIndex()), Qt.DecorationRole)
    assert icon.cacheKey() == chain_icon(AssetLocation.ARB_BLOCKCHAIN).cacheKey()


# ... and what sits on no chain says nothing there rather than something vaguely true: a listing nobody located, a
# coin held on an exchange (the custodian's books are not a chain), and a money transfer, which names no listing
def test_a_leg_that_is_on_no_chain_leaves_the_column_empty(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))                     # a listing with no location
    _transfer(WALLET_A, None, 1000, d2t(210104), asset_id=None)     # money: the account's own currency

    model = _model()

    assert _row(model, 0, 'chain') == '' and _row(model, 1, 'chain') == ''
    # No name and no mark either - a row with nothing to say there keeps no space for a logo
    for row in (0, 1):
        assert model.data(model.index(row, _column(model, 'chain'), QModelIndex()), Qt.DecorationRole) is None


# ----------------------------------------------------------------------------------------------------------------------
# The list is made of three different tables, each read in an order of its own. Appended one after another they laid
# three date sequences on top of each other - and the two ends of one movement, which is what this report exists to
# bring together, could then never be near each other whatever their dates were.

def test_the_three_sources_are_listed_as_one_ordered_list(wallets):
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103))               # a pending leg ...
    _pending_half(qty=300, timestamp=d2t(210104))             # ... a half-bridge dated between it and ...
    _transfer(None, WALLET_B, 150, d2t(210105))               # ... an arrival, read from a third source

    model = _model()

    assert _rows(model) == 3
    assert [model.transfer_kind(model.index(row, 0, QModelIndex())) for row in range(3)] == \
           [PendingTransfersModel.SENT, PendingTransfersModel.BRIDGE, PendingTransfersModel.ARRIVED]


# The order is a question the user asks of a worklist ("the largest amount still in flight"), not a property of the
# data - so any column may be sorted by, and the rows are already in memory to do it with.
def test_the_list_can_be_sorted_by_another_column(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(WALLET_A, None, 900, d2t(210104))
    _transfer(WALLET_A, None, 150, d2t(210105))
    model = _model()

    model.sort(_column(model, 'qty'), Qt.DescendingOrder)

    assert [_row(model, row, 'qty') for row in range(3)] == [Decimal('900'), Decimal('400'), Decimal('150')]
    model.sort(_column(model, 'timestamp'), Qt.AscendingOrder)
    assert [_row(model, row, 'qty') for row in range(3)] == [Decimal('400'), Decimal('900'), Decimal('150')]


# Rows that agree on the sorted column must not move around between two identical reports, so the date and then the
# oid decide under every other order - without them the order would be whatever the tables were read in.
def test_rows_that_agree_on_the_sorted_column_keep_a_stable_order(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), number='0xfirst')
    _transfer(WALLET_A, None, 400, d2t(210104), number='0xsecond')
    model = _model()

    model.sort(_column(model, 'qty'), Qt.AscendingOrder)

    assert [_row(model, row, 'number') for row in range(2)] == ['0xfirst', '0xsecond']


# ----------------------------------------------------------------------------------------------------------------------
# A worklist is only usable while it is short enough to read, and this one is as long as the wallets are busy. The
# filter is what narrows it to one asset, one account or one protocol.

def test_the_filter_keeps_only_the_rows_that_name_its_text(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))               # leaves 'ARB wallet'
    _transfer(None, WALLET_B, 150, d2t(210104))               # arrives at 'ETH wallet'

    model = _model(filter_text='eth wallet')

    assert _rows(model) == 1
    assert _row(model, 0, 'qty') == Decimal('150')


# It looks through every column that holds a name, a reference or free text - which is what makes "show me this
# protocol" work, since the protocol a leg went through is named in its note
def test_the_filter_looks_through_the_text_columns(wallets):
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103), number='0xsent', address=EUR_ADDRESS)
    _pending_half(qty=300, timestamp=d2t(210104))             # its note says 'Sent through a bridge'

    assert _rows(_model(filter_text='0xsent')) == 1           # the reference ...
    assert _rows(_model(filter_text=EUR_ADDRESS[:10])) == 1   # ... the counterparty address ...
    assert _rows(_model(filter_text='through a bridge')) == 1  # ... and the note
    assert _rows(_model(filter_text='usdt')) == 2             # the asset names both
    assert _rows(_model(filter_text='nothing here')) == 0


# The total is accumulated as the rows are added, so it follows the filter - it says what is in transit among the
# rows that are shown, which is the question a filtered list is asking
def test_the_total_follows_the_filter(wallets):
    create_quotes(USDT, USD, [(d2t(210101), 1.05)])
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(WALLET_B, None, 200, d2t(210104))

    everything = _model()
    assert everything.footerData(_column(everything, 'value')) == '630.00'
    narrowed = _model(filter_text='arb wallet')
    assert narrowed.footerData(_column(narrowed, 'value')) == '420.00'


# The filter only changes which of the rows already read are shown, so it must not be mistaken for a reason to
# re-read the database - and a change that DOES alter the data has to discard them
def test_the_filter_reuses_the_rows_it_has_and_a_reload_discards_them(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    model = _model()
    read = model._records

    model.updateView(currency_id=USD, date=QDate.fromString('01/03/2021', 'dd/MM/yyyy'), filter_text='arb')
    assert model._records is read                             # narrowed, not re-read
    model.updateView(currency_id=USD, date=QDate.fromString('01/03/2021', 'dd/MM/yyyy'), filter_text='arb',
                     update=True)
    assert model._records is not read                         # a settlement happened - the rows are stale


def test_the_report_passes_its_filter_box_to_the_list(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 150, d2t(210104))
    window = UnsettledTransfersReportWindow(Reports(None, None))

    window.ui.FilterEdit.setText('eth wallet')

    assert (_rows(window.sent_model), _rows(window.arrived_model)) == (0, 1)


# The window is discovered by the report loader, so it appears in the Reports menu
def test_report_is_registered(prepare_db):
    reports = Reports(None, None)
    assert "UnsettledTransfersReportWindow" in [x['window_class'] for x in reports.items]


def test_report_window_builds(wallets):
    create_quotes(USDT, USD, [(d2t(210101), 1.05)])
    _transfer(WALLET_A, None, 400, d2t(210103))

    window = UnsettledTransfersReportWindow(Reports(None, None))

    assert (_rows(window.sent_model), _rows(window.arrived_model)) == (1, 0)


# The desired state of this report is EMPTY - every leg settled - so that is the state it is most often looked at
# and saved in. Asking a tree model for an index that isn't there must give an INVALID QModelIndex, not None: None
# has no isValid(), and feeding it back into hasIndex() raises instead of simply being invalid. The same applies to
# the parent argument, whose default was None (so any index(row, column) call raised).
def test_missing_index_is_invalid_not_none(wallets, tmp_path):
    from jal.data_export.xlsx import XLSX

    model = _model()
    assert _rows(model) == 0
    assert model.index(0, 0, QModelIndex()).isValid() is False   # no rows: an index that isn't there
    assert model.index(0, 0).isValid() is False                  # ... and no parent given at all

    report = XLSX(str(tmp_path / 'unsettled.xlsx'))               # an empty report still saves
    report.output_model("Unsettled transfers", model)
    report.save()
    assert (tmp_path / 'unsettled.xlsx').exists()


# ----------------------------------------------------------------------------------------------------------------------
# The list holds rows that are settled in different ways, and each says which kind it is - the report is read as the
# few groups it is (each carrying its own background) rather than as one undifferentiated worklist.

EUR_ADDRESS = '0x' + '3' * 40


def _eur_wallet(name='EUR wallet', address=EUR_ADDRESS):
    return JalAccountCreator(currency_id=EUR, number='', name=name, investing=1, organization=1,
                             account_type=PredefinedAccountType.Wallet, address=address,
                             chain=AssetLocation.ARB_BLOCKCHAIN).commit()


def _background(model, row):
    return model.data(model.index(row, 0, QModelIndex()), Qt.BackgroundRole).color()


def test_each_kind_of_row_says_which_it_is(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 150, d2t(210104))

    model = _model()

    assert model.transfer_kind(model.index(0, 0, QModelIndex())) == PendingTransfersModel.SENT
    assert model.transfer_kind(model.index(1, 0, QModelIndex())) == PendingTransfersModel.ARRIVED
    assert _background(model, 0) != _background(model, 1)


# Two records of one transaction across currencies are paired but held back until a cost basis is stated, and the
# row says so in a colour of its own and points at Match - never at Assign, which would book the movement twice.
def test_a_pair_held_for_its_cost_basis_is_a_kind_of_its_own(wallets):
    eur_wallet = _eur_wallet()
    tx_hash = '0x' + 'a' * 64
    _transfer(WALLET_A, None, 400, d2t(210103), number=tx_hash, address=EUR_ADDRESS)
    _transfer(None, eur_wallet.id(), 400, d2t(210103), number=tx_hash)
    _transfer(None, WALLET_B, 150, d2t(210104))

    model = _model()

    kinds = [model.transfer_kind(model.index(row, 0, QModelIndex())) for row in range(_rows(model))]
    assert kinds == [PendingTransfersModel.HELD, PendingTransfersModel.HELD, PendingTransfersModel.ARRIVED]
    assert _row(model, 0, "action") == "Match" and _row(model, 0, "suggestion") == ""
    assert _background(model, 0) != _background(model, 2)
    assert _background(model, 0) in [color for color, _caption in model.legend()]


# The address of the end that has no account is the only exact thing known about it, and what an assignment is made
# against - so it is in the row rather than only in a tooltip.
def test_the_address_a_leg_names_is_shown(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), address=EUR_ADDRESS)

    assert _row(_model(), 0, 'address') == EUR_ADDRESS


# An address that resolves to an account of the user's own turns the row from a question into a confirmation. It
# resolves here even where settlement refuses to act on it by itself - the two accounts below are kept in different
# currencies, so what the asset cost has to be restated and only the user can state it.
def test_the_account_an_address_names_is_offered_in_the_row(wallets):
    wallet = _eur_wallet()
    _transfer(WALLET_A, None, 400, d2t(210103), address=EUR_ADDRESS)

    assert _row(_model(), 0, 'suggestion') == wallet.name()


def test_a_leg_that_names_no_address_suggests_nothing(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))

    assert _row(_model(), 0, 'suggestion') == ''


# ----------------------------------------------------------------------------------------------------------------------
# The report offers six buttons and the row never said which of them applied - the knowledge was in the tooltips and
# in the user's head, and picking wrong means being refused by a dialog rather than being told. The Action column
# says it, named as the button that does it, out of the hints the row already asked for.

def test_a_leg_waiting_for_a_counterpart_is_matched(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))

    assert _row(_model(), 0, 'action') == 'Pair'


# An address that resolves to an account of the user's is a fact about where the money went, so the row asks for
# that account to be named rather than for a counterpart to be hunted for
def test_a_leg_whose_address_resolves_is_assigned(wallets):
    _eur_wallet()
    _transfer(WALLET_A, None, 400, d2t(210103), address=EUR_ADDRESS)

    assert _row(_model(), 0, 'action') == 'Assign...'


# An arrival nobody sent is waiting for nothing at all, which is why it comes before every other answer
def test_an_unsolicited_arrival_is_written_off(wallets):
    _transfer(None, WALLET_B, 400, d2t(210103), symbol_id=_second_asset_listing('SPAM'))

    assert _row(_model(), 0, 'action') == 'Dust'


# Two legs of one transaction recorded under two assets are the one shape no settlement can pair - the obstacle is
# the assets, so that is what the row asks for
def test_a_leg_recorded_under_two_assets_asks_for_a_merge(wallets):
    other = _second_asset_listing()
    _transfer(WALLET_A, None, 400, d2t(210103), number=HASH)
    _transfer(None, WALLET_B, 400, d2t(210103), number=HASH, symbol_id=other)

    assert _row(_model(), 0, 'action') == 'Merge the assets'


# A half-bridge is already recorded as a crossing, so what it waits for is its arrival rather than a settlement of
# this report - and it is completed from a menu rather than from one of these buttons
def test_a_half_bridge_asks_for_its_arrival(wallets):
    _funded_wallet_a()
    _pending_half()

    assert _row(_model(), 0, 'action') == 'Match cross-chain legs...'


# A row listed for a missing cost basis is settled, and no action of this report applies to it - an empty cell would
# read as "the answer isn't known" rather than "there is nothing to do here"
def test_a_basis_row_asks_to_be_looked_at(wallets):
    _eur_wallet()
    _transfer(WALLET_A, 3, 400, d2t(210103), deposit=0)

    assert _row(_model(with_basis_gaps=True), 0, 'action') == 'Check the cost basis'


# ... and because it is a column like any other, the worklist can be narrowed to one kind of work
def test_the_list_can_be_narrowed_to_one_kind_of_work(wallets):
    _eur_wallet()
    _transfer(WALLET_A, None, 400, d2t(210103), address=EUR_ADDRESS)     # to assign
    _transfer(WALLET_A, None, 150, d2t(210104))                          # to match

    assert _rows(_model(filter_text='assign')) == 1
    assert _row(_model(filter_text='assign'), 0, 'qty') == Decimal('400')


# ----------------------------------------------------------------------------------------------------------------------
# Grouping. A worklist of several hundred legs is read by what ties its rows together - the wallet they are stuck on,
# the transaction that recorded them, the protocol they went through - and each heading carries the part of the money
# in transit that is stuck behind it, which a total of everything cannot say.

def _heading(model, row) -> str:
    return model.data(model.index(row, _column(model, model._heading_field), QModelIndex()))


def _under(model, row) -> int:
    return model.rowCount(model.index(row, 0, QModelIndex()))


def test_grouping_files_the_legs_under_headings(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(WALLET_A, None, 150, d2t(210104))
    _transfer(None, WALLET_B, 900, d2t(210105))

    model = _model(grouping='account')

    assert _rows(model) == 2                                  # two accounts, not three legs
    assert _heading(model, 0) == 'Account: ARB wallet' and _under(model, 0) == 2
    assert _heading(model, 1) == 'Account: ETH wallet' and _under(model, 1) == 1


# The money is filed under the account the leg is ON - the end that is KNOWN. Grouping by the 'from' column instead
# would put every send under one '(unknown)' heading, which is the opposite of telling them apart.
def test_a_heading_totals_the_money_stuck_behind_it(wallets):
    create_quotes(USDT, USD, [(d2t(210101), 1.05)])
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(WALLET_B, None, 200, d2t(210104))

    model = _model(grouping='account')

    assert model.data(model.index(0, _column(model, 'value'), QModelIndex())) == Decimal('420')
    assert model.data(model.index(1, _column(model, 'value'), QModelIndex())) == Decimal('210')
    assert model.footerData(_column(model, 'value')) == '630.00'   # ... and the whole is still the whole


# The point of grouping by protocol: the two ends of one crossing are recorded by two different imports, and only one
# of them writes the name bare - an arriving leg still has to be acted on, so it carries a localized mark around it
# ("[bridge] X: ..."). Reading the NAME rather than the text is what puts them under one heading - and keeps doing so
# in a database imported in another language.
def test_the_two_ends_of_one_crossing_are_filed_together(wallets):
    _funded_wallet_a()
    _pending_half(qty=300, timestamp=d2t(210103))              # note: 'Sent through a bridge'
    _transfer(None, WALLET_B, 295, d2t(210104), note='[bridge] LI.FI Diamond (Jumper): arriving leg')
    _transfer(None, WALLET_B, 150, d2t(210105))                # through nothing the registry knows

    model = _model(grouping='protocol')

    headings = {_heading(model, row): _under(model, row) for row in range(_rows(model))}
    assert headings == {'Protocol: LI.FI Diamond (Jumper)': 1, 'Protocol: (none)': 2}


def test_the_protocol_is_a_column_of_its_own(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), note='LI.FI Diamond (Jumper)')
    _transfer(WALLET_A, None, 150, d2t(210104))               # through nothing the registry knows

    model = _model()

    assert _row(model, 0, 'protocol') == 'LI.FI Diamond (Jumper)'
    assert _row(model, 1, 'protocol') == ''
    assert _rows(_model(filter_text='li.fi')) == 1            # ... and the list can be narrowed to it


def test_a_protocol_name_is_read_out_of_either_end_of_a_crossing(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), note='LI.FI Diamond (Jumper)')
    _transfer(None, WALLET_B, 395, d2t(210104), note='[bridge] LI.FI Diamond (Jumper): arriving leg')

    model = _model(grouping='protocol')

    assert _rows(model) == 1 and _under(model, 0) == 2


# One transaction that pays two addresses leaves one pending leg per recipient, and that is exactly the group the
# hash pass REFUSES to settle - so those rows are the ones most in need of being seen together
def test_grouping_by_transaction_puts_one_hash_together(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), number=HASH)
    _transfer(WALLET_A, None, 150, d2t(210103), number=HASH)
    _transfer(WALLET_A, None, 900, d2t(210104), number='0xother')

    model = _model(grouping='number')

    assert _rows(model) == 2
    assert _under(model, 0) == 2 and _under(model, 1) == 1


# A heading is not a leg: every settlement acts on an oid, and a heading has none to give
def test_a_heading_is_never_offered_to_a_settlement(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    model = _model(grouping='account')

    heading = model.index(0, 0, QModelIndex())

    assert model.transfer_oid(heading) == 0
    assert model.transfer_kind(heading) == ''
    assert model.data(heading, Qt.BackgroundRole) is None      # ... and it carries no leg's colour


def test_the_list_is_flat_again_when_nothing_is_grouped(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 150, d2t(210104))

    model = _model(grouping='')

    assert _rows(model) == 2 and _under(model, 0) == 0
    assert model.transfer_oid(model.index(0, 0, QModelIndex())) != 0


# ----------------------------------------------------------------------------------------------------------------------
# Age. The date is already in the row, but a worklist is read for what has been stuck longest, and that question is
# answered by a number of days rather than by a date the reader has to subtract today from.

def test_a_leg_says_how_long_it_has_been_waiting(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(WALLET_A, None, 150, d2t(210203))     # a month later, so a month less of waiting

    model = _model()                                # ... as of 01/03/2021

    assert _row(model, 0, 'age') - _row(model, 1, 'age') == 31
    assert _row(model, 1, 'age') == 26


def test_a_leg_of_the_report_day_itself_has_waited_nothing(wallets):
    _transfer(WALLET_A, None, 400, d2t(210301))

    assert _row(_model(), 0, 'age') == 0


# ----------------------------------------------------------------------------------------------------------------------
# Arrivals nobody sent. They are not unfinished work - nothing will ever settle them - so they sit in the list for
# good until they are written off, and a worklist they fill up is one that stops being read.

def test_unsolicited_arrivals_can_be_hidden(wallets):
    _poisoned_wallet_a()
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103))                                  # real work
    _transfer(None, WALLET_B, 400, d2t(210104), symbol_id=_second_asset_listing('SPAM'))   # an airdrop
    _poisoning_leg()                                                             # ... and an attack

    assert _rows(_model()) == 3
    hidden = _model(hide_unsolicited=True)
    assert _rows(hidden) == 1
    assert hidden.transfer_kind(hidden.index(0, 0, QModelIndex())) == PendingTransfersModel.SENT


# The one bulk settlement that needs nobody's judgement: a poisoning leg is identified by an address MINTED to
# imitate one of the user's accounts, which is a fact about the address rather than a resemblance between amounts
def test_only_poisoning_legs_are_offered_for_a_bulk_write_off(wallets):
    _poisoned_wallet_a()
    _poisoning_leg()
    _poisoning_leg(timestamp=d2t(210104))       # a second one: the attack is cheap to repeat, which is the point
    _transfer(None, WALLET_B, 400, d2t(210104), symbol_id=_second_asset_listing('SPAM'))   # a suspicion, not a fact
    _transfer(WALLET_A, None, 400, d2t(210105))

    model = _model()

    assert len(model.poisoning_oids()) == 2


def test_the_bulk_write_off_clears_every_poisoning_leg(wallets, monkeypatch):
    monkeypatch.setattr(QMessageBox, 'question', lambda *args, **kwargs: QMessageBox.Yes)
    _poisoned_wallet_a()
    _funded_wallet_a()          # the sending leg below meets the ledger rebuild that follows the write-off
    _poisoning_leg()
    _poisoning_leg(timestamp=d2t(210104))
    _transfer(WALLET_A, None, 400, d2t(210105))
    window = UnsettledTransfersReportWindow(Reports(_MainWindowStub(), None))
    assert (_rows(window.sent_model), _rows(window.arrived_model)) == (1, 2)

    window.writeOffPoisoning()

    assert (_rows(window.sent_model), _rows(window.arrived_model)) == (1, 0)   # only the real work is left
    dust = JalDB()._read("SELECT count(*) FROM asset_incomes WHERE type=:type", [(":type", AssetIncome.DustAttack)])
    assert int(dust) == 2


# ----------------------------------------------------------------------------------------------------------------------
# What the total leaves out. Hundreds of rows totalling far less than they appear to is not a mistake - an arrival is
# already counted in the account it landed on - but a total that can't be reconciled with the rows above it is a
# total nobody trusts.

def test_the_footer_says_what_is_not_in_transit(wallets):
    create_quotes(USDT, USD, [(d2t(210101), 1.05)])
    _transfer(WALLET_A, None, 400, d2t(210103))     # in transit
    _transfer(None, WALLET_B, 150, d2t(210104))     # arrived: counted in ETH wallet already

    model = _model()

    assert model.footerData(_column(model, 'value')) == '420.00'
    assert model.footerData(_column(model, 'action')) == 'Not in transit: 1 already arrived'


def test_the_footer_counts_the_settled_rows_apart(wallets):
    _eur_wallet()
    _transfer(None, WALLET_B, 150, d2t(210103))
    _transfer(WALLET_A, 3, 400, d2t(210104), deposit=0)

    model = _model(with_basis_gaps=True)

    assert model.footerData(_column(model, 'action')) == 'Not in transit: 1 already arrived, 1 settled'


def test_the_footer_says_nothing_when_everything_is_in_flight(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))

    model = _model()

    assert model.footerData(_column(model, 'action')) == ''


def test_the_report_offers_every_grouping_the_list_knows(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    window = UnsettledTransfersReportWindow(Reports(None, None))
    model = window.sent_model

    offered = [window.ui.GroupCombo.itemData(row) for row in range(window.ui.GroupCombo.count())]

    assert offered == [''] + [field for field, _name in model.groupings()]
    window.ui.GroupCombo.setCurrentIndex(offered.index('account'))
    assert _heading(model, 0) == 'Account: ARB wallet'


# ----------------------------------------------------------------------------------------------------------------------
# The asset column names the listing the LEG names, and never the asset behind it. A token held on several chains has
# one active listing per chain in one and the same currency, so asking the asset for its ticker in the account's
# currency answered with all of them run together - 'USDTUSDT' - a ticker that exists nowhere and says nothing about
# which chain the leg moved on, which is precisely what tells the two ends of such a leg apart.
def test_the_asset_column_names_the_listing_the_leg_moved(wallets):
    arb_usdt = JalAsset(USDT).add_symbol('USDT', USD, AssetLocation.ARB_BLOCKCHAIN)  # a second chain, still active
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 150, d2t(210104), symbol_id=arb_usdt)

    model = _model()

    assert _row(model, 0, 'asset') == 'USDT'
    assert _row(model, 1, 'asset') == 'USDT'


# A money transfer names no listing at all - it moves the currency of its own account, which is a single symbol
def test_a_money_leg_is_named_by_its_currency(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), asset_id=None)

    assert _row(_model(), 0, 'asset') == JalAsset(USD).symbol()


# ----------------------------------------------------------------------------------------------------------------------
# Transfers that are settled but arrived with no cost basis. They are in no other list - the transfer is complete, so
# every settlement view is done with them - and the zero surfaces only as a gain when the asset is finally sold. A
# zero may well be right, so they are shown only when asked for.

def test_a_settled_transfer_without_a_cost_basis_is_listed_only_on_request(wallets):
    _eur_wallet()
    _transfer(WALLET_A, 3, 400, d2t(210103), deposit=0)      # USD account -> EUR account, nothing states the basis

    assert _rows(_model()) == 0
    assert _rows(_model(with_basis_gaps=True)) == 1


def test_a_transfer_without_a_cost_basis_is_shown_as_settled_and_not_in_transit(wallets):
    wallet = _eur_wallet()
    _transfer(WALLET_A, wallet.id(), 400, d2t(210103), deposit=0)

    model = _model(with_basis_gaps=True)

    assert model.transfer_kind(model.index(0, 0, QModelIndex())) == PendingTransfersModel.BASIS
    assert _row(model, 0, 'from') == 'ARB wallet' and _row(model, 0, 'to') == wallet.name()
    assert _row(model, 0, 'value') == Decimal('0')           # both ends are known: nothing about it is in flight
    assert model._root.details()['value'] == Decimal('0')


def test_one_currency_at_both_ends_has_no_cost_basis_to_miss(wallets):
    _transfer(WALLET_A, WALLET_B, 400, d2t(210103), deposit=0)   # both wallets are kept in USD

    assert _rows(_model(with_basis_gaps=True)) == 0


def test_a_transfer_that_states_its_cost_basis_is_not_listed(wallets):
    wallet = _eur_wallet()
    _transfer(WALLET_A, wallet.id(), 400, d2t(210103), deposit=350)

    assert _rows(_model(with_basis_gaps=True)) == 0


def test_a_money_transfer_is_never_listed_as_missing_a_cost_basis(wallets):
    wallet = _eur_wallet()
    _transfer(WALLET_A, wallet.id(), 400, d2t(210103), asset_id=None, deposit=0)

    assert Transfer.legs_without_cost_basis() == []


def test_transfers_without_a_cost_basis_are_bounded_by_the_date_asked_about(wallets):
    wallet = _eur_wallet()
    _transfer(WALLET_A, wallet.id(), 400, d2t(210103), deposit=0)
    _transfer(WALLET_A, wallet.id(), 500, d2t(210401), deposit=0)     # after the date the report is asked about

    assert len(Transfer.legs_without_cost_basis()) == 2
    assert len(Transfer.legs_without_cost_basis(d2t(210301))) == 1
    assert _rows(_model(with_basis_gaps=True)) == 1


# ----------------------------------------------------------------------------------------------------------------------
# The report window's actions


# Settling rebuilds the ledger through the window the report was opened from - the main window owns the one every
# editor uses, and here it is only that
class _MainWindowStub:
    def __init__(self):
        self.ledger = Ledger()


# Settling is followed by a ledger rebuild, which meets the operation it just wrote - so the account the asset leaves
# has to actually hold it, as it would in any database where these legs came from a real movement
def _funded_wallet_a():
    create_actions([(d2t(210101), WALLET_A, 1, [(PredefinedCategory.StartingBalance, 10000.0)])])
    create_trades(WALLET_A, [(d2t(210102), d2t(210102), USDT, 1000.0, 1.0, 0.0)])


# Assigning acts on the selected row, and the rows listed for a missing cost basis are settled transfers that no
# settlement action applies to - so the button follows what is actually selected rather than clicking into nothing.
def test_the_assign_button_follows_the_selection(wallets):
    wallet = _eur_wallet()
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(WALLET_A, wallet.id(), 500, d2t(210104), deposit=0)
    window = UnsettledTransfersReportWindow(Reports(None, None))
    window.ui.BasisGapsCheck.setChecked(True)

    assert window.ui.AssignButton.isEnabled() is False        # nothing is selected yet
    _click(window.ui.SentTreeView, 0)
    assert window.ui.AssignButton.isEnabled() is True         # the leg waiting for an account
    _click(window.ui.ArrivedTreeView, 0)
    assert window.ui.AssignButton.isEnabled() is False        # the settled one that only lacks a cost basis


# What a settlement leaves behind. The list is a worklist, so a leg that has just been settled has to leave it - and
# the report is shown for the same date in the same currency afterwards, which is exactly the case a model that
# reloads only when its display parameters change does not notice. The row stayed, listing work already done, and
# every action offered on it would be refused.
def test_a_settled_leg_leaves_the_list(wallets):
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103))
    window = UnsettledTransfersReportWindow(Reports(_MainWindowStub(), None))
    view = window.ui.SentTreeView
    _click(view, 0)
    assert _rows(view.model()) == 1
    assert window.ui.AssignButton.isEnabled() is True

    oid = view.model().transfer_oid(view.currentIndex())
    assert TransferSettlement().assign_end(oid, WALLET_B, d2t(210103), Decimal('0')) == ''
    window._settled(True)

    assert _rows(view.model()) == 0
    # ... and the button doesn't stay enabled over the row that is gone: resetting a model drops the selection
    # without emitting selectionChanged, so nothing else would have told it
    assert window.ui.AssignButton.isEnabled() is False


# The same reload, for the other way a leg is settled
def test_matching_two_legs_empties_the_list(wallets):
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 400, d2t(210103))
    window = UnsettledTransfersReportWindow(Reports(_MainWindowStub(), None))
    assert (_rows(window.sent_model), _rows(window.arrived_model)) == (1, 1)

    _click(window.ui.SentTreeView, 0)
    _click(window.ui.ArrivedTreeView, 0)
    assert window.ui.MatchButton.isEnabled() is True
    window.ui.MatchButton.pressed.emit()

    assert (_rows(window.sent_model), _rows(window.arrived_model)) == (0, 0)
    assert Transfer.pending_legs() == []


# Legs are also settled where this report isn't looking - an import brings in the counterpart, an operation is edited
# or deleted in the main window. All of it ends in a ledger rebuild, on which the main window refreshes every report
# it has open, and this one has to be one of them (MdiWidget.refresh() is a no-op until a window overrides it).
def test_the_report_refreshes_on_a_change_made_elsewhere(wallets):
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103))
    window = UnsettledTransfersReportWindow(Reports(_MainWindowStub(), None))
    assert _rows(window.sent_model) == 1

    assert TransferSettlement().assign_end(Transfer.pending_legs()[0]['oid'], WALLET_B, d2t(210103), Decimal('0')) == ''
    window.refresh()             # what the main window calls when the ledger is rebuilt

    assert _rows(window.sent_model) == 0


# ----------------------------------------------------------------------------------------------------------------------
# Settling what needs nobody's judgement, started from the report rather than only by an import.
#
# The two automatic passes act on PROOF - the transaction hash two records share, the address a leg names and an
# account of the user's holds - so they commit without asking and need no dialog. What makes them worth a button is
# that an import is not the only thing that can make them able to settle something: an address settles the moment the
# account holding it is created, and a rule they follow may itself have been corrected. Without it the only way to
# re-run them over legs already stored is to import something again, which is no answer to "why is this leg here".

HASH = '0x' + 'a' * 64


def test_the_settle_button_pairs_what_needs_no_judgement(wallets, monkeypatch):
    monkeypatch.setattr(QMessageBox, 'information', lambda *args, **kwargs: None)
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103), number=HASH)
    _transfer(None, WALLET_B, 400, d2t(210103), number=HASH)
    window = UnsettledTransfersReportWindow(Reports(_MainWindowStub(), None))
    assert (_rows(window.sent_model), _rows(window.arrived_model)) == (1, 1)

    window.ui.SettleButton.click()

    assert (_rows(window.sent_model), _rows(window.arrived_model)) == (0, 0)


# A leg nothing can pair is left exactly as it was - the button reports that it did nothing rather than doing
# something on a resemblance
def test_the_settle_button_leaves_what_it_cannot_prove(wallets, monkeypatch):
    reported = []
    monkeypatch.setattr(QMessageBox, 'information', lambda _self, _parent, _title, text: reported.append(text))
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103), number=HASH)
    _transfer(None, WALLET_B, 400, d2t(210103), number='0x' + 'b' * 64)   # another transaction: not a pair
    window = UnsettledTransfersReportWindow(Reports(_MainWindowStub(), None))

    window.ui.SettleButton.click()

    assert (_rows(window.sent_model), _rows(window.arrived_model)) == (1, 1)
    assert len(reported) == 1 and 'pair' in reported[0]


# ----------------------------------------------------------------------------------------------------------------------
# Pairing two legs whose sources disagree about WHEN the movement happened.
#
# An arrival dated before its departure is the one thing about a pair the user may overrule: the two moments come from
# two clocks that never agreed (an exchange books a withdrawal seconds after the block that carried it away), so their
# order says something about the sources rather than about the movement. Overruling it costs both ends the moment
# their own source stated - they are stamped with one reading instead - which is why it is confirmed and not quiet.


def _legs_whose_clocks_disagree():
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210105))       # the departure, as the sending source dated it
    _transfer(None, WALLET_B, 400, d2t(210103))       # the arrival, dated earlier by the other source
    return {leg['opart']: leg['oid'] for leg in Transfer.pending_legs()}


def _selected_pair(legs) -> TransferMatchDialog:
    dialog = TransferMatchDialog(legs[Transfer.Outgoing])
    dialog._select(legs[Transfer.Incoming])
    return dialog


# The pair is offered rather than refused, and what matching would do to the dates is said before it is done
def test_the_match_dialog_offers_a_pair_whose_moments_disagree(wallets):
    dialog = _selected_pair(_legs_whose_clocks_disagree())

    assert dialog._buttons.button(QDialogButtonBox.Ok).isEnabled() is True
    assert 'disagree' in dialog._status.text()
    assert ts2dt(d2t(210103)) in dialog._status.text()     # the moment both ends would be stamped with


def test_matching_them_is_confirmed_and_stamps_both_ends_with_one_moment(wallets, monkeypatch):
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: QMessageBox.Yes)
    dialog = _selected_pair(_legs_whose_clocks_disagree())

    dialog.accept()

    assert dialog.changed is True
    assert Transfer.pending_legs() == []
    row = JalDB()._read("SELECT withdrawal_timestamp, deposit_timestamp FROM transfers", named=True)
    assert int(row['withdrawal_timestamp']) == int(row['deposit_timestamp']) == d2t(210103)


# ... and answering "no" to that question leaves both legs exactly as they were
def test_the_legs_are_left_alone_when_the_disagreement_is_not_confirmed(wallets, monkeypatch):
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: QMessageBox.No)
    dialog = _selected_pair(_legs_whose_clocks_disagree())

    dialog.accept()

    assert dialog.changed is False
    assert len(Transfer.pending_legs()) == 2


# A pair that cannot be a transfer whatever anyone confirms is still refused outright: the confirmation waives the
# order of two moments and nothing else
def test_the_match_dialog_still_refuses_what_is_not_a_transfer(wallets):
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210105))
    _transfer(None, WALLET_B, 399, d2t(210103))
    dialog = _selected_pair({leg['opart']: leg['oid'] for leg in Transfer.pending_legs()})

    assert dialog._buttons.button(QDialogButtonBox.Ok).isEnabled() is False
    assert "can't be one operation" in dialog._status.text()


# ----------------------------------------------------------------------------------------------------------------------
# One movement recorded under two assets.
#
# A pending leg whose counterpart is whole except that it names a DIFFERENT asset is the one shape of unsettled leg no
# settlement can ever reach: what stands in the way is not a missing end but the two assets. It happens where a coin's
# identity is its contract address and its ticker only a label - a coin renamed on one chain is fetched as an asset of
# its own - and nothing else in JAL would ever point it out.

def _second_asset_listing(symbol: str = 'USD₮0'):
    asset = JalAssetCreator(PredefinedAsset.Crypto, symbol)
    listing = asset.add_symbol(symbol, USD, location_id=AssetLocation.ARB_BLOCKCHAIN)
    asset.commit()
    return listing


# The QUANTITY is what makes this worth saying: a swap gives back an amount of the other coin, a transfer delivers
# exactly what was sent. Two records of one transaction agreeing to the last digit are one movement.
def test_a_counterpart_under_another_asset_is_pointed_out(wallets):
    other = _second_asset_listing()
    _transfer(WALLET_A, None, 400, d2t(210103), number=HASH)
    _transfer(None, WALLET_B, 400, d2t(210103), number=HASH, symbol_id=other)

    model = _model()
    tooltip = model.data(model.index(0, 0, QModelIndex()), Qt.ToolTipRole)

    assert 'USDT' in tooltip and 'USD₮0' in tooltip
    assert 'two assets' in tooltip


# ... and a transaction that gave back a different amount is a swap, not one movement under two names
def test_a_counterpart_of_another_quantity_is_not_pointed_out(wallets):
    other = _second_asset_listing()
    _transfer(WALLET_A, None, 400, d2t(210103), number=HASH)
    _transfer(None, WALLET_B, 399, d2t(210103), number=HASH, symbol_id=other)

    model = _model()

    assert 'two assets' not in model.data(model.index(0, 0, QModelIndex()), Qt.ToolTipRole)


def test_a_counterpart_of_the_same_asset_is_not_pointed_out(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103), number=HASH)
    _transfer(None, WALLET_B, 400, d2t(210103), number=HASH)

    model = _model()

    assert 'two assets' not in model.data(model.index(0, 0, QModelIndex()), Qt.ToolTipRole)


# One transaction paying two different assets to two accounts says nothing about either being the other, and a hint
# that named an arbitrary one of them would be worse than none
def test_an_ambiguous_transaction_is_not_pointed_out(wallets):
    _second_asset_listing()
    _transfer(WALLET_A, None, 400, d2t(210103), number=HASH)
    _transfer(None, WALLET_B, 400, d2t(210103), number=HASH, symbol_id=_second_asset_listing('OTHER'))
    _transfer(None, WALLET_B, 400, d2t(210103), number=HASH, symbol_id=_second_asset_listing('THIRD'))

    model = _model()

    assert 'two assets' not in model.data(model.index(0, 0, QModelIndex()), Qt.ToolTipRole)


# ----------------------------------------------------------------------------------------------------------------------
# Converting two legs into the swap they are.
#
# One asset leaving and ANOTHER arriving is an exchange, not a movement of the same money - no settlement can ever pair
# such legs, and left as transfers they misstate the money twice: the disposal is never recognized and what arrived
# opens at no cost basis. It reaches the report because whoever recorded it couldn't tell (an intent-based DEX settles
# through a transaction the wallet never signed), so the user is the one who says what it was.

# The row the conversion wrote, read back as it is stored - a swap has no accessor for every field it holds
def _stored_swap():
    return JalDB()._read("SELECT s.timestamp, s.tx_hash, s.account_id, s.out_symbol_id, s.out_qty, s.in_timestamp, "
                         "s.in_account_id, s.in_symbol_id, s.in_qty, f.symbol_id AS fee_symbol_id, "
                         "f.amount AS fee_qty FROM swaps AS s "
                         "LEFT JOIN fees AS f ON f.operation_id=s.oid AND f.idx=0 ORDER BY s.oid DESC LIMIT 1",
                         named=True)


def _swap_pair(quantity_in=350):
    other = _second_asset_listing()
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103), number=HASH)
    _transfer(None, WALLET_A, quantity_in, d2t(210103), number=HASH, symbol_id=other, deposit=0)
    legs = {leg['opart']: leg['oid'] for leg in Transfer.pending_legs()}
    return legs[Transfer.Outgoing], legs[Transfer.Incoming], other


def test_conversion_replaces_both_legs_with_one_swap(wallets):
    sent, arrived, other = _swap_pair()

    assert TransferSettlement().convert_to_swap(sent, arrived) == ''

    assert Transfer.pending_legs() == []                 # the two rows are gone, not merely hidden
    swap = _stored_swap()
    assert int(swap['account_id']) == WALLET_A and swap['in_account_id'] == ''   # same-chain: it receives on the spot
    assert int(swap['out_symbol_id']) == symbol_id_for(USDT) and Decimal(swap['out_qty']) == Decimal('400')
    assert swap['tx_hash'] == HASH


# The quantity of the arrived asset lives in 'withdrawal' on BOTH legs - 'deposit' of an asset transfer is the cost
# basis it opens at, which a leg recorded from a chain leaves at zero. Reading it as the quantity swaps into nothing.
def test_the_received_quantity_is_not_read_from_the_cost_basis(wallets):
    sent, arrived, other = _swap_pair(quantity_in=350)

    assert TransferSettlement().convert_to_swap(sent, arrived) == ''

    swap = _stored_swap()
    assert int(swap['in_symbol_id']) == other and Decimal(swap['in_qty']) == Decimal('350')


def test_conversion_refuses_two_legs_of_the_same_asset(wallets):
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103), number=HASH)
    _transfer(None, WALLET_B, 400, d2t(210103), number=HASH)
    legs = {leg['opart']: leg['oid'] for leg in Transfer.pending_legs()}

    refusal = TransferSettlement().convert_to_swap(legs[Transfer.Outgoing], legs[Transfer.Incoming])

    assert 'same asset' in refusal
    assert len(Transfer.pending_legs()) == 2             # ... and nothing was written


def test_conversion_refuses_an_arrival_that_precedes_the_exchange(wallets):
    other = _second_asset_listing()
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210104), number=HASH)
    _transfer(None, WALLET_A, 350, d2t(210103), number=HASH, symbol_id=other, deposit=0)
    legs = {leg['opart']: leg['oid'] for leg in Transfer.pending_legs()}

    refusal = TransferSettlement().convert_to_swap(legs[Transfer.Outgoing], legs[Transfer.Incoming])

    assert 'received before' in refusal


def test_conversion_refuses_a_money_leg(wallets):
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103), asset_id=None, number=HASH)   # money, so it names no symbol
    _transfer(None, WALLET_A, 350, d2t(210103), number=HASH, deposit=0)
    legs = {leg['opart']: leg['oid'] for leg in Transfer.pending_legs()}

    refusal = TransferSettlement().convert_to_swap(legs[Transfer.Outgoing], legs[Transfer.Incoming])

    assert 'moves money' in refusal


# The legs may sit on two accounts - one asset given on one chain, another received on another. The Swap operation
# already knows that shape and keeps the acquiring leg's own account and moment.
def test_legs_on_two_accounts_become_a_cross_chain_swap(wallets):
    other = _second_asset_listing()
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103), number=HASH)
    _transfer(None, WALLET_B, 350, d2t(210104), number='0xbbbb', symbol_id=other, deposit=0)
    legs = {leg['opart']: leg['oid'] for leg in Transfer.pending_legs()}

    assert TransferSettlement().convert_to_swap(legs[Transfer.Outgoing], legs[Transfer.Incoming]) == ''

    swap = _stored_swap()
    assert int(swap['account_id']) == WALLET_A and int(swap['in_account_id']) == WALLET_B
    assert int(swap['timestamp']) == d2t(210103) and int(swap['in_timestamp']) == d2t(210104)


# A fee a leg paid is money that was really spent, so it moves onto the swap rather than vanishing with the row
def test_the_fee_of_a_leg_is_carried_onto_the_swap(wallets):
    sent, arrived, _other = _swap_pair()
    JalDB()._exec("INSERT INTO fees (operation_id, idx, account_id, symbol_id, amount, kind) "
                  "VALUES (:oid, 0, :account, :symbol, :amount, 1)",
                  [(":oid", sent), (":account", WALLET_A), (":symbol", symbol_id_for(USDT)), (":amount", Decimal('0.5'))], commit=True)

    assert TransferSettlement().convert_to_swap(sent, arrived) == ''

    swap = _stored_swap()
    assert Decimal(swap['fee_qty']) == Decimal('0.5') and int(swap['fee_symbol_id']) == symbol_id_for(USDT)


def test_refusal_to_convert_answers_before_anything_is_written(wallets):
    sent, arrived, _other = _swap_pair()
    settlement = TransferSettlement()

    assert settlement.refusal_to_convert(sent, arrived) == ''
    # ... and the same leg offered as both sides of the exchange is not a pair at all
    assert 'no longer pending' in settlement.refusal_to_convert(sent, sent)
    assert len(Transfer.pending_legs()) == 2


# ----------------------------------------------------------------------------------------------------------------------
# A pair button needs a leg on each side, and is enabled only for the operation the pair can become
def test_the_pair_buttons_follow_what_the_pair_can_be(wallets):
    _funded_wallet_a()
    other = _second_asset_listing()
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 380, d2t(210104), symbol_id=other)
    window = UnsettledTransfersReportWindow(Reports(_MainWindowStub(), None))
    buttons = (window.ui.MatchButton, window.ui.SwapButton, window.ui.BridgeButton, window.ui.RefundButton)

    assert [b.isEnabled() for b in buttons] == [False] * 4      # nothing is selected yet
    _click(window.ui.SentTreeView, 0)
    assert [b.isEnabled() for b in buttons] == [False] * 4      # one side is not a pair
    _click(window.ui.ArrivedTreeView, 0)
    assert [b.isEnabled() for b in buttons] == [False, True, False, False]   # another asset arrived: a swap
    assert 'one swap' in window.ui.PairStatus.text()
    assert window.ui.MatchButton.toolTip() != ''                  # ... and Match says why not

    window.ui.SwapButton.pressed.emit()
    assert window.ui.SwapButton.isEnabled() is False
    assert Transfer.pending_legs() == []


# The dialog offers the legs of the other side, puts the one sharing a transaction reference first - that is proof the
# two moved together - and refuses to convert what cannot be a swap.
def test_the_swap_dialog_offers_the_counterpart_of_the_same_transaction(wallets):
    other = _second_asset_listing()
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103), number=HASH)
    _transfer(None, WALLET_A, 350, d2t(210110), number='0xelse', symbol_id=_second_asset_listing('OTHER'), deposit=0)
    _transfer(None, WALLET_A, 350, d2t(210103), number=HASH, symbol_id=other, deposit=0)
    sending = [leg['oid'] for leg in Transfer.pending_legs() if leg['opart'] == Transfer.Outgoing][0]

    dialog = SwapConvertDialog(sending)

    assert dialog._candidates.topLevelItemCount() == 2
    first = dialog._candidates.topLevelItem(0)
    assert HASH in first.toolTip(0)                        # the one that names the same transaction leads
    dialog._candidates.setCurrentItem(first)
    assert dialog._buttons.button(QDialogButtonBox.Ok).isEnabled() is True

    dialog.accept()

    assert dialog.changed is True
    # the pair became a swap; the unrelated leg of another transaction is untouched and still waiting
    assert [leg['number'] for leg in Transfer.pending_legs()] == ['0xelse']


def test_the_swap_dialog_refuses_a_pair_that_is_a_transfer(wallets):
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103), number=HASH)
    _transfer(None, WALLET_B, 400, d2t(210103), number=HASH)   # the same asset - a transfer, not an exchange
    sending = [leg['oid'] for leg in Transfer.pending_legs() if leg['opart'] == Transfer.Outgoing][0]

    dialog = SwapConvertDialog(sending)

    assert dialog._candidates.topLevelItemCount() == 1
    dialog._candidates.setCurrentItem(dialog._candidates.topLevelItem(0))
    assert dialog._buttons.button(QDialogButtonBox.Ok).isEnabled() is False
    assert 'same asset' in dialog._status.text()


# The conversion writes a real disposal, so the ledger has to be able to process what it wrote - a swap that breaks
# the next rebuild would be worse than the two transfers it replaced
def test_the_ledger_processes_the_converted_swap(wallets):
    sent, arrived, other = _swap_pair()
    create_quotes(JalSymbol(other).asset().id(), USD, [(d2t(210103), 1.1)])

    assert TransferSettlement().convert_to_swap(sent, arrived) == ''
    Ledger().rebuild(from_timestamp=0)

    assert JalDB()._read("SELECT COUNT(*) FROM ledger WHERE otype=:swap",
                         [(":swap", LedgerTransaction.Swap)]) != '0'



# A fee is money that was really spent, so a pair whose fees one swap cannot hold is refused rather than converted
# with part of it dropped
def test_conversion_refuses_fees_one_swap_cannot_hold(wallets):
    sent, arrived, other = _swap_pair()
    JalDB()._exec("INSERT INTO fees (operation_id, idx, account_id, symbol_id, amount, kind) "
                  "VALUES (:oid, 0, :account, :symbol, :amount, 1)",
                  [(":oid", sent), (":account", WALLET_A), (":symbol", symbol_id_for(USDT)), (":amount", Decimal('0.5'))])
    JalDB()._exec("INSERT INTO fees (operation_id, idx, account_id, symbol_id, amount, kind) "
                  "VALUES (:oid, 0, :account, :symbol, :amount, 1)",
                  [(":oid", arrived), (":account", WALLET_A), (":symbol", other), (":amount", Decimal('0.5'))], commit=True)

    assert 'different assets' in TransferSettlement().convert_to_swap(sent, arrived)
    assert len(Transfer.pending_legs()) == 2


def test_conversion_refuses_a_fee_charged_on_another_account(wallets):
    sent, arrived, _other = _swap_pair()
    JalDB()._exec("INSERT INTO fees (operation_id, idx, account_id, symbol_id, amount, kind) "
                  "VALUES (:oid, 0, :account, :symbol, :amount, 1)",
                  [(":oid", sent), (":account", WALLET_B), (":symbol", symbol_id_for(USDT)), (":amount", Decimal('0.5'))], commit=True)

    assert 'another account' in TransferSettlement().convert_to_swap(sent, arrived)


# ----------------------------------------------------------------------------------------------------------------------
# Converting two legs into the bridge they are.
#
# JAL completes a crossing whose SENDING leg the fetcher recognized - that one is a pending half-bridge, matched from
# the Operations list. What reaches this conversion is the crossing the fetcher did NOT recognize, imported as two
# plain transfers: Match refuses it as soon as the bridge kept a cut (what arrived isn't what was sent), the swap
# conversion refuses it on the asset, and the bridge matcher has nothing to match - so it has no other path at all.

def _crossing(quantity_in=395, sent_note='', arrived_note=''):
    other = _second_asset_listing()   # the same asset would do; a second listing is what a real crossing arrives as
    JalDB()._exec("UPDATE asset_symbol SET asset_id=:asset WHERE id=:sym",
                  [(":asset", USDT), (":sym", other)], commit=True)
    JalAsset.db_cache.clear_cache()
    JalSymbol.db_cache.clear_cache()
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103), number='0xsent', note=sent_note)
    _transfer(None, WALLET_B, quantity_in, d2t(210104), number='0xarrived', symbol_id=other, deposit=0,
              note=arrived_note)
    legs = {leg['opart']: leg['oid'] for leg in Transfer.pending_legs()}
    return legs[Transfer.Outgoing], legs[Transfer.Incoming]


def _stored_bridge():
    return JalDB()._read("SELECT b.out_timestamp, b.out_account_id, b.out_symbol_id, b.out_qty, b.out_tx_hash, "
                         "b.in_timestamp, b.in_account_id, b.in_symbol_id, b.in_qty, b.in_tx_hash, "
                         "f.symbol_id AS fee_symbol_id, f.amount AS fee_qty FROM bridges AS b "
                         "LEFT JOIN fees AS f ON f.operation_id=b.oid AND f.idx=0 "
                         "ORDER BY b.oid DESC LIMIT 1", named=True)


def test_a_crossing_that_kept_a_cut_becomes_a_bridge(wallets):
    sent, arrived = _crossing(quantity_in=395)
    # This is the pair that has nowhere else to go: a transfer settlement refuses it outright
    assert 'not a transfer' in TransferSettlement().refusal_for(sent, arrived)

    assert TransferSettlement().convert_to_bridge(sent, arrived) == ''

    assert Transfer.pending_legs() == []
    bridge = _stored_bridge()
    assert int(bridge['out_account_id']) == WALLET_A and Decimal(bridge['out_qty']) == Decimal('400')
    assert int(bridge['in_account_id']) == WALLET_B and Decimal(bridge['in_qty']) == Decimal('395')
    assert bridge['out_tx_hash'] == '0xsent' and bridge['in_tx_hash'] == '0xarrived'
    assert int(bridge['out_timestamp']) == d2t(210103) and int(bridge['in_timestamp']) == d2t(210104)


def test_the_bridge_keeps_each_leg_own_listing(wallets):
    # The two ends are two listings of one token, one per chain - the bridge records the listing each side actually
    # moved, not one of them twice
    sent, arrived = _crossing()
    out_symbol = JalDB()._read("SELECT symbol_id FROM transfers WHERE oid=:oid", [(":oid", sent)])
    in_symbol = JalDB()._read("SELECT symbol_id FROM transfers WHERE oid=:oid", [(":oid", arrived)])

    assert TransferSettlement().convert_to_bridge(sent, arrived) == ''

    bridge = _stored_bridge()
    assert int(bridge['out_symbol_id']) == int(out_symbol) and int(bridge['in_symbol_id']) == int(in_symbol)
    assert bridge['out_symbol_id'] != bridge['in_symbol_id']


def _bridge_note():
    return JalDB()._read("SELECT note FROM bridges ORDER BY oid DESC LIMIT 1")


# Sent to a deposit address the bridge made for the destination: the note names where the asset really landed
def test_the_bridge_note_runs_to_the_address_the_arrival_landed_on(wallets):
    sent, arrived = _crossing(sent_note='0xmine → 0xdeposit', arrived_note='bc1qguardian → bc1qmine')

    assert TransferSettlement().convert_to_bridge(sent, arrived) == ''

    assert _bridge_note() == '0xmine → bc1qmine (via 0xdeposit)'


@pytest.mark.parametrize("sent_note, arrived_note, expected", [
    ('0xmine → 0xdeposit', '', '0xmine → 0xdeposit'),                           # nowhere known to land on
    ('0xmine → 0xdeposit', '0xdeposit2 → 0xdeposit', '0xmine → 0xdeposit'),     # landed where it was sent
    ('Circle CCTP', '0xsender → 0xmine', 'Circle CCTP'),                        # not a route
    ('Via trocador.app [TSG → TUL]', 'x → y', 'Via trocador.app [TSG → TUL]'),  # a route inside other text
    ('', '0xsender → 0xmine', '0xsender → 0xmine'),
])
def test_the_bridge_note_is_kept_when_there_is_no_route_to_extend(wallets, sent_note, arrived_note, expected):
    sent, arrived = _crossing(sent_note=sent_note, arrived_note=arrived_note)

    assert TransferSettlement().convert_to_bridge(sent, arrived) == ''

    assert _bridge_note() == expected


def test_bridge_refuses_more_arriving_than_was_sent(wallets):
    sent, arrived = _crossing(quantity_in=401)

    refusal = TransferSettlement().convert_to_bridge(sent, arrived)

    assert 'more arrived than was sent' in refusal
    assert len(Transfer.pending_legs()) == 2


def test_bridge_refuses_two_different_assets(wallets):
    other = _second_asset_listing()          # left on an asset of its own - the asset changed on the way
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 395, d2t(210104), symbol_id=other, deposit=0)
    legs = {leg['opart']: leg['oid'] for leg in Transfer.pending_legs()}

    refusal = TransferSettlement().convert_to_bridge(legs[Transfer.Outgoing], legs[Transfer.Incoming])

    assert 'cross-chain swap' in refusal


def test_bridge_refuses_both_legs_on_one_account(wallets):
    sent, arrived = _crossing()
    JalDB()._exec("UPDATE transfers SET deposit_account=:acc WHERE oid=:oid",
                  [(":acc", WALLET_A), (":oid", arrived)], commit=True)

    assert 'same account' in TransferSettlement().convert_to_bridge(sent, arrived)


def test_the_ledger_processes_the_converted_bridge(wallets):
    sent, arrived = _crossing()

    assert TransferSettlement().convert_to_bridge(sent, arrived) == ''
    Ledger().rebuild(from_timestamp=0)

    assert JalDB()._read("SELECT COUNT(*) FROM ledger WHERE otype=:bridge",
                         [(":bridge", LedgerTransaction.Bridge)]) != '0'


# ----------------------------------------------------------------------------------------------------------------------
# An action that failed and was refunded: the asset left the account and came back to it, short of what was kept.
# Shaped after a CoW cross-chain swap whose bridge leg failed (325 USDC out, 324.904775 back half an hour later).

def _refund(quantity_back='324.904775', back_to=WALLET_A):
    _funded_wallet_a()
    JalAccount(WALLET_A).set_data(AccountData.Precision, 18)   # a wallet's precision, not the fixture's 2
    _transfer(WALLET_A, None, 325, d2t(210103), number='0xsent', address='0xsettlement')
    _transfer(None, back_to, quantity_back, d2t(210103) + 1800, number='0xrefund', address='0xsolver', deposit=0)
    legs = {leg['opart']: leg['oid'] for leg in Transfer.pending_legs()}
    return legs[Transfer.Outgoing], legs[Transfer.Incoming]


def _stored_chain_action():
    return JalDB()._read("SELECT oid, timestamp, type, account_id, number, symbol_id, note FROM chain_actions "
                         "ORDER BY oid DESC LIMIT 1", named=True)


def test_a_refund_on_the_same_account_has_no_other_path(wallets):
    sent, arrived = _refund()
    settlement = TransferSettlement()
    assert 'same account' in settlement.refusal_for(sent, arrived, override=True)
    assert 'same asset' in settlement.refusal_to_convert(sent, arrived)
    assert 'same account' in settlement.refusal_to_bridge(sent, arrived)
    assert settlement.refusal_to_refund(sent, arrived) == ''


def test_a_refund_becomes_a_failed_transaction_whose_fee_is_what_was_kept(wallets):
    sent, arrived = _refund()

    assert TransferSettlement().convert_to_refund(sent, arrived) == ''

    assert Transfer.pending_legs() == []
    assert JalDB()._read("SELECT COUNT(*) FROM transfers") == 0
    action = _stored_chain_action()
    assert int(action['type']) == ChainAction.FailedTransaction
    assert int(action['account_id']) == WALLET_A and int(action['timestamp']) == d2t(210103)
    assert action['number'] == '0xsent' and int(action['symbol_id']) == symbol_id_for(USDT)
    assert 'refunded in 0xrefund' in action['note']
    fees = JalDB()._exec("SELECT account_id, symbol_id, amount, kind FROM fees WHERE operation_id=:oid",
                         [(":oid", int(action['oid']))])
    rows = []
    while fees.next():
        rows.append([fees.value(i) for i in range(4)])
    assert len(rows) == 1
    assert int(rows[0][0]) == WALLET_A and int(rows[0][1]) == symbol_id_for(USDT)
    assert Decimal(rows[0][2]) == Decimal('0.095225') and int(rows[0][3]) == FeeKind.Gas


def test_the_ledger_takes_only_the_kept_part_from_the_account(wallets):
    sent, arrived = _refund()

    assert TransferSettlement().convert_to_refund(sent, arrived) == ''
    Ledger().rebuild(from_timestamp=0)

    assert JalAccount(WALLET_A).get_asset_amount(d2t(210105), USDT) == Decimal('999.904775')


def test_a_leg_fee_is_added_to_the_failed_transaction(wallets):
    sent, arrived = _refund()
    JalDB()._exec("INSERT INTO fees (operation_id, idx, account_id, symbol_id, amount, kind) "
                  "VALUES (:oid, 0, :acc, :sym, '0.5', :kind)",
                  [(":oid", sent), (":acc", WALLET_A), (":sym", symbol_id_for(USDT)), (":kind", FeeKind.Gas)],
                  commit=True)

    assert TransferSettlement().convert_to_refund(sent, arrived) == ''

    oid = int(_stored_chain_action()['oid'])
    assert Decimal(JalDB()._read("SELECT amount FROM fees WHERE operation_id=:oid", [(":oid", oid)])) \
           == Decimal('0.595225')


def test_refund_refuses_more_coming_back_than_was_sent(wallets):
    sent, arrived = _refund(quantity_back='325.1')

    assert 'more came back' in TransferSettlement().convert_to_refund(sent, arrived)
    assert len(Transfer.pending_legs()) == 2


def test_refund_refuses_another_account(wallets):
    sent, arrived = _refund(back_to=WALLET_B)

    assert 'different accounts' in TransferSettlement().convert_to_refund(sent, arrived)


def test_refund_refuses_two_different_assets(wallets):
    other = _second_asset_listing()
    _funded_wallet_a()
    _transfer(WALLET_A, None, 325, d2t(210103))
    _transfer(None, WALLET_A, 324, d2t(210104), symbol_id=other, deposit=0)
    legs = {leg['opart']: leg['oid'] for leg in Transfer.pending_legs()}

    assert 'different assets' in TransferSettlement().convert_to_refund(legs[Transfer.Outgoing],
                                                                        legs[Transfer.Incoming])


def test_the_refund_dialog_offers_the_refund_first_and_converts_it(wallets):
    sent, arrived = _refund()
    _transfer(None, WALLET_B, 324, d2t(210103) + 600, number='0xother', deposit=0)
    parent = QWidget()
    dialog = RefundConvertDialog(sent, parent=parent)
    first = dialog._candidates.topLevelItem(0)
    assert first.data(0, RefundConvertDialog.OID) == arrived
    dialog._candidates.setCurrentItem(first)
    assert '0.095225' in dialog._status.text()

    dialog.accept()

    assert dialog.changed
    assert len(Transfer.pending_legs()) == 1


# ----------------------------------------------------------------------------------------------------------------------
# A pending half-bridge is the same money in flight as a pending sending leg - it left an account and reached none.
# Which of the two a movement became depends only on whether the fetcher recognized the contract, so a worklist that
# listed one and not the other would answer "what money of mine is in flight" with a number leaving the other out.

def _pending_half(qty=300, timestamp=None):
    data = {'out_timestamp': d2t(210103) if timestamp is None else timestamp, 'out_account_id': WALLET_A,
            'out_symbol_id': symbol_id_for(USDT), 'out_qty': str(qty), 'out_tx_hash': '0xcrossing',
            'note': 'Sent through a bridge'}
    return LedgerTransaction.create_new(LedgerTransaction.Bridge, data)


def test_a_pending_half_bridge_is_listed_and_counted_as_money_in_transit(wallets):
    create_quotes(USDT, USD, [(d2t(210103), 1.0)])
    _funded_wallet_a()
    _pending_half(qty=300)

    model = _model()

    assert _rows(model) == 1
    assert model.transfer_kind(model.index(0, 0, QModelIndex())) == PendingTransfersModel.BRIDGE
    assert _row(model, 0, 'qty') == Decimal('300')
    assert _row(model, 0, 'value') == Decimal('300')     # in flight: it left WALLET_A and reached nothing


def test_a_completed_bridge_is_not_listed(wallets):
    _funded_wallet_a()
    half = _pending_half()
    JalDB()._exec("UPDATE bridges SET in_account_id=:acc, in_timestamp=:ts, in_symbol_id=:sym, in_qty=:qty "
                  "WHERE oid=:oid",
                  [(":acc", WALLET_B), (":ts", d2t(210104)), (":sym", symbol_id_for(USDT)), (":qty", Decimal('295')),
                   (":oid", half.oid())], commit=True)

    assert _rows(_model()) == 0


def test_a_half_bridge_later_than_the_report_date_is_not_listed(wallets):
    _funded_wallet_a()
    _pending_half(timestamp=d2t(210304))       # _model() reports as of 01/03/2021

    assert _rows(_model()) == 0


# The settlements act on 'transfers' oids. A half-bridge names an oid in 'bridges', which is a perfectly valid number
# in the wrong table - handing it to one of them would settle a different operation entirely.
def test_the_transfer_actions_never_reach_a_half_bridge_row(wallets):
    _funded_wallet_a()
    _pending_half()
    window = UnsettledTransfersReportWindow(Reports(None, None))
    view = window.ui.SentTreeView
    _click(view, 0)

    assert window._leg_oid(view.currentIndex()) == 0           # not offered to Assign/Dust/Payment
    assert window.ui.AssignButton.isEnabled() is False
    assert window.ui.BridgeButton.isEnabled() is True          # ... but to the cross-chain matcher instead


# A pending half-bridge and the arrival selected beside it complete the bridge through the bridge matcher
def test_the_bridge_button_completes_a_half_bridge(wallets):
    _funded_wallet_a()
    _pending_half(qty=300)
    _transfer(None, WALLET_B, 299, d2t(210104))
    window = UnsettledTransfersReportWindow(Reports(_MainWindowStub(), None))

    _click(window.ui.SentTreeView, 0)
    _click(window.ui.ArrivedTreeView, 0)
    assert window.ui.BridgeButton.isEnabled() is True
    assert window.ui.MatchButton.isEnabled() is False
    window.ui.BridgeButton.pressed.emit()

    assert (_rows(window.sent_model), _rows(window.arrived_model)) == (0, 0)
    assert int(JalDB()._read("SELECT COUNT(*) FROM bridges WHERE in_account_id IS NULL")) == 0


# A pair of plain transfer legs that crossed chains with a cut kept becomes a bridge
def test_the_bridge_button_converts_two_transfer_legs(wallets):
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 399, d2t(210104))
    window = UnsettledTransfersReportWindow(Reports(_MainWindowStub(), None))

    _click(window.ui.SentTreeView, 0)
    _click(window.ui.ArrivedTreeView, 0)
    assert [b.isEnabled() for b in (window.ui.MatchButton, window.ui.BridgeButton)] == [False, True]
    window.ui.BridgeButton.pressed.emit()

    assert Transfer.pending_legs() == []


# The dialog warns when the arrival it is about to consume is one a pending half-bridge could be waiting for: both
# paths end at the same Bridge, and taking it here would leave that half stranded with its send still on the books.
def test_the_bridge_dialog_warns_about_a_half_bridge_that_wants_the_same_arrival(wallets):
    sent, arrived = _crossing(quantity_in=395)
    _pending_half(qty=400, timestamp=d2t(210103))

    dialog = BridgeConvertDialog(sent)
    notes, _emphasize = dialog.marks(dict(oid=arrived, opart=Transfer.Incoming))

    assert notes and 'recorded twice' in notes[0]
    assert 'Match cross-chain legs' in notes[0]


def test_the_bridge_dialog_is_silent_when_no_half_bridge_wants_it(wallets):
    sent, arrived = _crossing(quantity_in=395)

    dialog = BridgeConvertDialog(sent)

    assert dialog.marks(dict(oid=arrived, opart=Transfer.Incoming)) == ([], False)


# ----------------------------------------------------------------------------------------------------------------------
# The same settlements, offered where the user happens to be standing: the Operations list already opens the bridge
# matcher on a pending half-bridge, and a one-legged transfer is the same kind of unfinished thing.

def test_operations_offers_the_settlements_on_a_pending_transfer_leg(wallets):
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103))
    widget = OperationsWidget()
    names = [action.text() for action in widget._pending_transfer_actions()]

    assert names == ['Assign an account…', 'Match with another leg…', 'Convert into a swap…',
                     'Convert into a bridge…', 'Record as failed and refunded…']
    # An asset leg is not a payment; a money leg is offered the conversion too
    asset_leg = Transfer.pending_legs()[0]['oid']
    assert len(widget._pending_transfer_actions(asset_leg)) == 5
    money_leg = _money_leg(True, '20', d2t(210105))
    assert [action.text() for action in widget._pending_transfer_actions(money_leg)][5:] \
        == ['Record as a spending or an income…']


# _settle_pending_transfer() opens each of them the same way, so they have to agree on the shape it relies on:
# constructed from (oid, parent), and reporting through 'changed' whether anything was written.
@pytest.mark.parametrize("dialog_class",
                         [TransferAssignDialog, TransferMatchDialog, SwapConvertDialog, BridgeConvertDialog,
                          RefundConvertDialog, TransferPaymentDialog])
def test_every_settlement_dialog_takes_a_leg_and_reports_what_it_did(wallets, dialog_class):
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103))
    oid = Transfer.pending_legs()[0]['oid']

    dialog = dialog_class(oid, parent=None)

    assert dialog.changed is False


# ----------------------------------------------------------------------------------------------------------------------
# Legs nobody sent. An arrival from an address minted to imitate one of the user's own is an address-poisoning attack:
# it is not half of anything, so no settlement will ever complete it and it sits in this worklist for good. Worse, the
# address it puts in the history is the whole point of the attack - it is there to be copied into a real transfer.

POISONED = '0x6da64f4a6e15251d4c689ce1c3c90c1e7e457e63'   # imitates WALLET_A's address below at both ends
STRANGER = '0x6357d3843d715496257e338a878ab0b72040a918'


# Makes WALLET_A's address the one POISONED was minted to imitate, so an arrival from POISONED is recognized
# as the attack it is rather than as an ordinary stranger
def _poisoned_wallet_a():
    JalDB()._exec("UPDATE account_data SET value=:addr WHERE account_id=:acc AND value LIKE '0x%'",
                  [(":addr", '0x6da6708a1b5946cade863f7f5792084731c57e63'), (":acc", WALLET_A)], commit=True)
    JalAccount.db_cache.clear_cache() if hasattr(JalAccount, 'db_cache') else None


def _poisoning_leg(address=POISONED, timestamp=None):
    return _transfer(None, WALLET_B, Decimal('0.001'), d2t(210103) if timestamp is None else timestamp,
                     address=address)


def test_a_poisoning_arrival_is_marked_and_named(wallets):
    JalDB()._exec("UPDATE account_data SET value=:addr WHERE account_id=:acc AND value LIKE '0x%'",
                  [(":addr", '0x6da6708a1b5946cade863f7f5792084731c57e63'), (":acc", WALLET_A)], commit=True)
    JalAccount.db_cache.clear_cache() if hasattr(JalAccount, 'db_cache') else None
    _poisoning_leg()

    model = _model()
    index = model.index(0, 0, QModelIndex())

    assert model.transfer_kind(index) == PendingTransfersModel.POISONING
    tooltip = model.data(index, Qt.ToolTipRole)
    assert 'ADDRESS POISONING' in tooltip
    assert 'ARB wallet' in tooltip          # it names WHICH wallet is being imitated
    assert 'Never copy this address' in tooltip


def test_an_arrival_from_a_stranger_is_an_ordinary_pending_leg(wallets):
    _funded_wallet_a()      # so the asset it brings is one the wallet really deals in
    _transfer(None, WALLET_B, 400, d2t(210103), address=STRANGER)

    model = _model()

    assert model.transfer_kind(model.index(0, 0, QModelIndex())) == PendingTransfersModel.ARRIVED


# The second, weaker signal: an asset that arrived once and that the wallet has never otherwise dealt in
def test_an_asset_the_wallet_never_dealt_in_is_marked_as_an_airdrop(wallets):
    _transfer(None, WALLET_B, 400, d2t(210103), symbol_id=_second_asset_listing('SPAM'))

    model = _model()
    index = model.index(0, 0, QModelIndex())

    assert model.transfer_kind(index) == PendingTransfersModel.AIRDROP
    assert 'has ever dealt in' in model.data(index, Qt.ToolTipRole)


# ... which must not fire on an asset the wallet really trades. This is the case that made the value-based rules
# unusable: an asset can be perfectly real and still have no quote and a tiny amount.
def test_an_asset_the_wallet_trades_is_not_an_airdrop(wallets):
    _funded_wallet_a()                       # buys USDT, so the wallet has dealt in it
    _transfer(None, WALLET_B, Decimal('0.000001'), d2t(210103))

    model = _model()

    assert model.transfer_kind(model.index(0, 0, QModelIndex())) == PendingTransfersModel.ARRIVED


def test_a_sent_leg_is_never_unsolicited(wallets):
    # What the user sent, the user sent - only an arrival can come from nowhere
    _transfer(WALLET_A, None, 400, d2t(210103), address=POISONED, symbol_id=_second_asset_listing('SPAM'))

    model = _model()

    assert model.transfer_kind(model.index(0, 0, QModelIndex())) == PendingTransfersModel.SENT
    assert TransferSettlement().dust_hint(Transfer.pending_legs()[0]['oid']) is None


# ----------------------------------------------------------------------------------------------------------------------
def test_writing_off_dust_keeps_the_coins_and_drops_the_leg(wallets):
    _poisoning_leg()
    oid = Transfer.pending_legs()[0]['oid']

    assert TransferSettlement().mark_as_dust(oid) == ''

    assert Transfer.pending_legs() == []          # it stops waiting for a sender it never had ...
    payment = JalDB()._read("SELECT type, account_id, symbol_id, amount FROM asset_incomes ORDER BY oid DESC LIMIT 1",
                            named=True)
    assert int(payment['type']) == AssetIncome.DustAttack
    assert int(payment['account_id']) == WALLET_B          # ... and the coins stay where they really arrived
    assert Decimal(payment['amount']) == Decimal('0.001')


def test_dust_refuses_a_leg_that_was_sent(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    oid = Transfer.pending_legs()[0]['oid']

    assert 'arrived from nowhere' in TransferSettlement().mark_as_dust(oid)
    assert len(Transfer.pending_legs()) == 1


def test_dust_refuses_a_settled_transfer(wallets):
    _funded_wallet_a()
    transfer = _transfer(WALLET_A, WALLET_B, 400, d2t(210103))

    assert 'arrived from nowhere' in TransferSettlement().mark_as_dust(transfer.oid())


def test_the_ledger_processes_a_written_off_leg(wallets):
    _poisoning_leg()

    assert TransferSettlement().mark_as_dust(Transfer.pending_legs()[0]['oid']) == ''
    Ledger().rebuild(from_timestamp=0)

    assert JalDB()._read("SELECT COUNT(*) FROM ledger WHERE otype=:t",
                         [(":t", LedgerTransaction.AssetIncome)]) != '0'


def test_the_dust_button_follows_the_selection(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))      # sent - Dust doesn't apply
    _poisoning_leg()                                  # arrived from nowhere - it does
    window = UnsettledTransfersReportWindow(Reports(None, None))

    assert window.ui.DustButton.isEnabled() is False
    _click(window.ui.SentTreeView, 0)
    assert window.ui.DustButton.isEnabled() is False
    _click(window.ui.ArrivedTreeView, 0)
    assert window.ui.DustButton.isEnabled() is True


# ----------------------------------------------------------------------------------------------------------------------
# A money leg whose other end is a person is a spending or an income, and never finds an account

def _money_leg(sending: bool, amount, timestamp, fee=None, note='To a friend'):
    data = {'withdrawal_timestamp': timestamp, 'withdrawal_account': WALLET_A if sending else None,
            'withdrawal': Decimal(amount), 'deposit_timestamp': timestamp,
            'deposit_account': None if sending else WALLET_A, 'deposit': Decimal(amount), 'note': note}
    if fee is not None:
        data.update(fee=Decimal(fee), fee_account=WALLET_A)
    return LedgerTransaction.create_new(LedgerTransaction.Transfer, data).oid()


def _balance_of_wallet_a(timestamp) -> Decimal:
    Ledger().rebuild(from_timestamp=0)
    return JalAccount(WALLET_A).get_asset_amount(timestamp, USD)


def test_a_sent_money_leg_becomes_a_spending_of_the_same_money(wallets):
    create_actions([(d2t(210101), WALLET_A, 1, [(PredefinedCategory.Income, 100.0)])])
    oid = _money_leg(True, '20', d2t(210103), fee='0.5')
    assert _balance_of_wallet_a(d2t(210110)) == Decimal('79.5')

    assert TransferSettlement().convert_to_income_spending(oid, 1, PredefinedCategory.Spending, 'Lunch') == ''

    assert Transfer.pending_legs() == []
    assert int(JalDB()._read("SELECT COUNT(*) FROM transfers")) == 0
    action = JalDB()._read("SELECT oid, timestamp, account_id, peer_id, note FROM actions ORDER BY oid DESC LIMIT 1",
                           named=True)
    assert (int(action['timestamp']), int(action['account_id']), int(action['peer_id']), action['note']) \
        == (d2t(210103), WALLET_A, 1, 'To a friend')
    query = JalDB._exec("SELECT category_id, amount, note FROM action_details WHERE pid=:pid ORDER BY oid",
                        [(":pid", int(action['oid']))])
    lines = []
    while query.next():
        lines.append((int(query.value(0)), Decimal(query.value(1)), query.value(2)))
    assert lines == [(PredefinedCategory.Spending, Decimal('-20'), 'Lunch'), (PredefinedCategory.Fees, Decimal('-0.5'), '')]
    assert _balance_of_wallet_a(d2t(210110)) == Decimal('79.5')       # the account holds what it held before


def test_an_arrived_money_leg_becomes_an_income(wallets):
    oid = _money_leg(False, '30', d2t(210103))
    assert _balance_of_wallet_a(d2t(210110)) == Decimal('30')

    assert TransferSettlement().convert_to_income_spending(oid, 1, PredefinedCategory.Income) == ''

    assert Transfer.pending_legs() == []
    assert Decimal(JalDB()._read("SELECT amount FROM action_details ORDER BY oid DESC LIMIT 1")) == Decimal('30')
    assert _balance_of_wallet_a(d2t(210110)) == Decimal('30')


def test_only_a_pending_money_leg_becomes_a_payment(wallets):
    asset_leg = _transfer(WALLET_A, None, 400, d2t(210103)).oid()
    settled = _transfer(WALLET_A, WALLET_B, 10, d2t(210104), asset_id=0).oid()
    money_leg = _money_leg(True, '20', d2t(210105))
    settlement = TransferSettlement()
    assert 'only money' in settlement.convert_to_income_spending(asset_leg, 1, PredefinedCategory.Spending)
    assert 'not waiting' in settlement.convert_to_income_spending(settled, 1, PredefinedCategory.Spending)
    assert 'peer and a category' in settlement.convert_to_income_spending(money_leg, 0, PredefinedCategory.Spending)
    assert int(JalDB()._read("SELECT COUNT(*) FROM transfers")) == 3
    assert int(JalDB()._read("SELECT COUNT(*) FROM actions")) == 0


def test_the_payment_button_and_dialog(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))       # an asset - Payment doesn't apply
    oid = _money_leg(True, '20', d2t(210105))         # money - it does
    window = UnsettledTransfersReportWindow(Reports(None, None))
    assert window.ui.PaymentButton.isEnabled() is False
    _click(window.ui.SentTreeView, 0)
    assert window.ui.PaymentButton.isEnabled() is False
    _click(window.ui.SentTreeView, 1)
    assert window.ui.PaymentButton.isEnabled() is True

    dialog = TransferPaymentDialog(oid, parent=window)
    ok = dialog._buttons.button(QDialogButtonBox.Ok)
    assert ok.isEnabled() is False                    # neither a peer nor a category yet
    dialog._peer.selected_id = 1
    dialog._category.selected_id = PredefinedCategory.Spending
    dialog._category.changed.emit()                   # a selector reports what the user picked, not what is set
    assert ok.isEnabled() is True
    dialog._note.setText('Birthday present')
    dialog.accept()
    assert dialog.changed is True
    assert Transfer.pending_legs()[0]['symbol'] is not None and len(Transfer.pending_legs()) == 1
    action = JalDB()._read("SELECT oid, note FROM actions ORDER BY oid DESC LIMIT 1", named=True)
    assert action['note'] == 'To a friend'            # the description of the transfer
    assert JalDB()._read("SELECT note FROM action_details WHERE pid=:pid",
                         [(":pid", int(action['oid']))]) == 'Birthday present'



# ----------------------------------------------------------------------------------------------------------------------
# The two panels: sent legs on the left, arrived legs on the right; a leg selected on one side ranks the other.

def _listed_oids(model) -> list:
    return [model.transfer_oid(model.index(row, 0, QModelIndex())) for row in range(_rows(model))]


def _side_model(side, with_basis_gaps=False):
    view = TreeViewWithFooter(QWidget())
    model = PendingTransfersModel(view, side)
    view.setModel(model)
    model.updateView(currency_id=USD, date=QDate.fromString('01/03/2021', 'dd/MM/yyyy'),
                     with_basis_gaps=with_basis_gaps)
    return model


# Each side holds its own kinds: a half-bridge is a send, a transfer missing its cost basis is an arrival
def test_each_panel_holds_one_side_of_the_movement(wallets):
    _funded_wallet_a()
    sent = _transfer(WALLET_A, None, 400, d2t(210103)).oid()
    arrived = _transfer(None, WALLET_B, 150, d2t(210104)).oid()
    half = _pending_half(qty=300).oid()
    basis = _transfer(WALLET_A, _eur_wallet().id(), 500, d2t(210105), deposit=0).oid()

    sent_model = _side_model(Transfer.Outgoing, with_basis_gaps=True)
    arrived_model = _side_model(Transfer.Incoming, with_basis_gaps=True)

    assert sorted(_listed_oids(sent_model)) == sorted([sent, half])
    assert _listed_oids(arrived_model) == [arrived, basis]
    assert _row(sent_model, 0, 'shown_account') == 'ARB wallet'      # the end that is known
    assert _row(arrived_model, 0, 'shown_account') == 'ETH wallet'


# The left total is the money in flight; the right one what has landed - already counted in its account
def test_the_arrived_panel_values_what_already_landed(wallets):
    create_quotes(USDT, USD, [(d2t(210101), 1.0)])
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 150, d2t(210104))

    sent_model, arrived_model = _side_model(Transfer.Outgoing), _side_model(Transfer.Incoming)

    assert sent_model.footerData(_column(sent_model, 'timestamp')) == 'Total in transit:'
    assert sent_model.footerData(_column(sent_model, 'value')) == localize_decimal(Decimal('400'), precision=2)
    assert arrived_model.footerData(_column(arrived_model, 'timestamp')) == 'Already in accounts:'
    assert arrived_model.footerData(_column(arrived_model, 'value')) == localize_decimal(Decimal('150'), precision=2)


# Against the selected send, what can be its arrival comes first, nearest first; what can't be anything sinks
def test_a_selected_leg_ranks_the_other_side(wallets):
    sent = _transfer(WALLET_A, None, 400, d2t(210103)).oid()
    impossible = _transfer(None, WALLET_B, 400, d2t(210103), asset_id=0).oid()   # money: no operation takes it
    later = _transfer(None, WALLET_B, 400, d2t(210110)).oid()
    sooner = _transfer(None, WALLET_B, 400, d2t(210104)).oid()
    window = UnsettledTransfersReportWindow(Reports(None, None))
    model = window.arrived_model
    assert _listed_oids(model) == [impossible, sooner, later]           # by date while nothing is selected

    _click(window.ui.SentTreeView, 0)

    assert _listed_oids(model) == [sooner, later, impossible]
    assert _row(model, 0, 'fits') == 'Match, Bridge'                  # equal ends may be either
    assert _row(model, 2, 'fits') == ''
    assert "don't move the same asset" in model.data(model.index(2, _column(model, 'fits'), QModelIndex()), Qt.ToolTipRole)
    assert _row(model, 0, 'difference').startswith('+1.0')
    assert model.data(model.index(0, 0, QModelIndex()), Qt.FontRole).bold() is True     # the one likely pair
    assert model.data(model.index(1, 0, QModelIndex()), Qt.FontRole).bold() is False
    assert sent in [leg['oid'] for leg in Transfer.pending_legs()]


# Picking the arrival in the ranked panel leaves the panel the anchor was chosen in as it was
def test_choosing_in_the_ranked_panel_does_not_reorder_the_other(wallets):
    first = _transfer(WALLET_A, None, 400, d2t(210103)).oid()
    second = _transfer(WALLET_A, None, 100, d2t(210105)).oid()
    _transfer(None, WALLET_B, 100, d2t(210106))
    window = UnsettledTransfersReportWindow(Reports(None, None))

    _click(window.ui.SentTreeView, 0)
    _click(window.ui.ArrivedTreeView, 0)

    assert _listed_oids(window.sent_model) == [first, second]
    assert window.sent_model.anchored() is False and window.arrived_model.anchored() is True
    assert window.sent_model.transfer_oid(window.ui.SentTreeView.currentIndex()) == first


# A header click orders the ranked panel by that column instead, until another anchor is chosen
def test_a_header_click_overrides_the_ranking(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    early = _transfer(None, WALLET_B, 50, d2t(210102)).oid()
    match = _transfer(None, WALLET_B, 400, d2t(210104)).oid()
    window = UnsettledTransfersReportWindow(Reports(None, None))
    _click(window.ui.SentTreeView, 0)
    assert _listed_oids(window.arrived_model) == [match, early]

    window.ui.ArrivedTreeView.sortByColumn(_column(window.arrived_model, 'timestamp'), Qt.AscendingOrder)

    assert _listed_oids(window.arrived_model) == [early, match]


# After a pair is made, the next leg of the anchor's panel is selected to go on down the list
def test_the_next_leg_is_selected_after_a_pair_is_made(wallets):
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103))
    following = _transfer(WALLET_A, None, 100, d2t(210105)).oid()
    _transfer(None, WALLET_B, 400, d2t(210104))
    window = UnsettledTransfersReportWindow(Reports(_MainWindowStub(), None))
    _click(window.ui.SentTreeView, 0)
    _click(window.ui.ArrivedTreeView, 0)

    window.ui.MatchButton.pressed.emit()

    assert window.sent_model.transfer_oid(window.ui.SentTreeView.currentIndex()) == following
    assert window.ui.MatchButton.isEnabled() is False      # nothing is left on the other side


# Enter in either panel presses Match, and only when Match is what the pair can be
def test_enter_matches_the_selected_pair(wallets):
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 399, d2t(210104))
    window = UnsettledTransfersReportWindow(Reports(_MainWindowStub(), None))
    _click(window.ui.SentTreeView, 0)
    _click(window.ui.ArrivedTreeView, 0)

    QTest.keyClick(window.ui.ArrivedTreeView, Qt.Key_Return)
    assert len(Transfer.pending_legs()) == 2               # a bridge, not a transfer: Enter does nothing

    whole = _transfer(None, WALLET_B, 400, d2t(210104)).oid()
    window.refresh()
    _click(window.ui.SentTreeView, 0)
    window._select_leg(window.ui.ArrivedTreeView, {'oid': whole})
    QTest.keyClick(window.ui.ArrivedTreeView, Qt.Key_Return)
    assert len(Transfer.pending_legs()) == 1


# A pair across currencies is matched only with the cost basis stated in the box under the panels
def test_the_pair_bar_asks_for_the_cost_basis_across_currencies(wallets):
    _funded_wallet_a()
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, _eur_wallet().id(), 400, d2t(210104))
    Ledger().rebuild(from_timestamp=0)
    window = UnsettledTransfersReportWindow(Reports(_MainWindowStub(), None))
    _click(window.ui.SentTreeView, 0)
    _click(window.ui.ArrivedTreeView, 0)
    assert window.ui.BasisBox.shown() is True
    window.ui.BasisBox._basis.clear()
    window.ui.BasisBox._typed('')
    assert window.ui.MatchButton.isEnabled() is False

    QTest.keyClicks(window.ui.BasisBox._basis, '350')
    assert window.ui.MatchButton.isEnabled() is True
    window.ui.MatchButton.pressed.emit()

    assert Transfer.pending_legs() == []
    assert Decimal(JalDB()._read("SELECT deposit FROM transfers")) == Decimal('350')


# Narrowing the lists drops their selections, so the ranking and the pair go with them
def test_a_filter_drops_the_ranking_with_the_selection(wallets):
    _transfer(WALLET_A, None, 400, d2t(210103))
    _transfer(None, WALLET_B, 400, d2t(210104))
    window = UnsettledTransfersReportWindow(Reports(None, None))
    _click(window.ui.SentTreeView, 0)
    _click(window.ui.ArrivedTreeView, 0)
    assert window.arrived_model.anchored() and window.ui.MatchButton.isEnabled()

    window.ui.FilterEdit.setText('usdt')

    assert window.arrived_model.anchored() is False
    assert window.ui.MatchButton.isEnabled() is False
    assert _row(window.arrived_model, 0, 'fits') == ''


# Assign names either an account or a staked position, from its drop-down
def test_the_assign_button_offers_an_account_or_a_staked_position(wallets, monkeypatch):
    _transfer(WALLET_A, None, 400, d2t(210103))
    opened = []
    monkeypatch.setattr(TransferAssignDialog, 'exec', lambda self: opened.append(self.windowTitle()) or 0)
    window = UnsettledTransfersReportWindow(Reports(None, None))
    _click(window.ui.SentTreeView, 0)

    actions = window.ui.AssignButton.menu().actions()
    assert [action.text() for action in actions] == ['An account...', 'A staked position...']
    for action in actions:
        action.trigger()

    assert opened == ['Assign an account', 'Assign a staked position']


# The bulk write-off is in the Dust drop-down, enabled with nothing selected as long as there is poisoning to clear
def test_the_dust_button_writes_off_every_poisoning_arrival(wallets, monkeypatch):
    monkeypatch.setattr(QMessageBox, 'question', lambda *args, **kwargs: QMessageBox.Yes)
    _poisoned_wallet_a()
    _poisoning_leg()
    _poisoning_leg(timestamp=d2t(210104))
    window = UnsettledTransfersReportWindow(Reports(_MainWindowStub(), None))
    one, everything = window.ui.DustButton.menu().actions()

    assert window.ui.DustButton.isEnabled() is True
    assert one.isEnabled() is False and everything.text() == 'All poisoning arrivals (2)...'
    everything.trigger()

    assert _rows(window.arrived_model) == 0
    assert window.ui.DustButton.isEnabled() is False


# Bridge with a half-bridge alone opens the cross-chain matcher, which can find arrivals not listed here
def test_bridge_alone_on_a_half_bridge_opens_the_cross_chain_matcher(wallets, monkeypatch):
    _funded_wallet_a()
    half = _pending_half().oid()
    opened = []
    monkeypatch.setattr(BridgeMatchDialog, '__init__', lambda self, oid, parent=None, reconciler=None:
                        (QDialog.__init__(self, parent), opened.append(oid))[0])
    monkeypatch.setattr(BridgeMatchDialog, 'exec', lambda self: QDialog.Rejected)
    window = UnsettledTransfersReportWindow(Reports(None, None))
    _click(window.ui.SentTreeView, 0)

    assert window.ui.BridgeButton.isEnabled() is True
    window.ui.BridgeButton.pressed.emit()

    assert opened == [half]
