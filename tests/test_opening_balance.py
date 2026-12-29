# What was owned before the records began: the ledger it makes, the taxes of a sold lot, its editor and the migration
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from decimal import Decimal

import pytest
from PySide6.QtWidgets import QWidget, QMessageBox

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_taxes
from tests.helpers import d2t, dt2t, create_stocks, create_actions, create_trades, create_quotes, symbol_id_for
from jal.constants import BookAccount, PredefinedCategory
from jal.data_export.tax_reports.portugal import TaxesPortugal
from jal.data_export.tax_reports.russia import TaxesRussia
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.asset import JalAsset
from jal.db.category import JalCategory
from jal.db.db import JalDB, JalDBError, JalQueryError
from jal.db.ledger import Ledger
from jal.db.operations import LedgerTransaction, OpeningBalance
from jal.widgets.opening_balance_widget import OpeningBalanceWidget
from jal.widgets.operations_tabs import JalOperationsTabs

ACC = 1
USD = 2
SHARE = 4


@pytest.fixture
def broker(prepare_db):
    JalAccountCreator(currency_id=USD, number='U1', name='Broker', investing=1, organization=1).commit()
    create_stocks([('A', 'Share A'), ('B', 'Share B')], USD)
    yield


def _open_money(timestamp, amount, account=ACC, note=''):
    return LedgerTransaction.create_new(LedgerTransaction.OpeningBalance, {
        'timestamp': timestamp, 'type': OpeningBalance.Money, 'account_id': account, 'amount': Decimal(amount), 'note': note})


def _open_asset(timestamp, qty, price, asset=SHARE, account=ACC):
    return LedgerTransaction.create_new(LedgerTransaction.OpeningBalance, {
        'timestamp': timestamp, 'type': OpeningBalance.Asset, 'account_id': account,
        'symbol_id': symbol_id_for(asset, USD), 'amount': Decimal(qty), 'price': Decimal(price)})


def _book(book) -> Decimal:
    rows = JalDB._read_to_list("SELECT amount, value, book_account FROM ledger WHERE book_account=:book", [(":book", book)])
    return sum((Decimal(x[1] if x[2] == BookAccount.Assets else x[0]) for x in rows), Decimal('0'))


# ----------------------------------------------------------------------------------------------------------------------
def test_money_is_a_balance_and_not_an_income(broker):
    _open_money(d2t(210101), '1000')
    Ledger().rebuild(from_timestamp=0)
    assert JalAccount(ACC).get_asset_amount(d2t(210102), USD) == Decimal('1000')
    assert _book(BookAccount.Opening) == Decimal('-1000')
    assert _book(BookAccount.Incomes) == _book(BookAccount.Costs) == Decimal('0')
    assert JalCategory(PredefinedCategory.Income).get_turnover(0, d2t(220101), USD) == Decimal('0')


# A debt goes to the credit of the account, and money that comes later pays it back
def test_debt(broker):
    _open_money(d2t(210101), '-300')
    create_actions([(d2t(210201), ACC, 1, [(PredefinedCategory.Income, 500.0)])])
    Ledger().rebuild(from_timestamp=0)
    account = JalAccount(ACC)
    assert account.get_asset_amount(d2t(210102), USD) == Decimal('-300')
    assert account.get_asset_amount(d2t(210202), USD) == Decimal('200')
    assert _book(BookAccount.Opening) == Decimal('300')


def test_asset_opens_a_lot_without_money(broker):
    opening = _open_asset(d2t(190314), '40', '112.35')
    Ledger().rebuild(from_timestamp=0)
    account = JalAccount(ACC)
    assert account.get_asset_amount(d2t(210101), USD) == Decimal('0')
    assert account.get_asset_amount(d2t(210101), SHARE) == Decimal('40')
    lots = account.open_trades_list(JalAsset(SHARE))
    assert [(x.open_operation().id(), x.acquired(), x.open_price(), x.open_qty()) for x in lots] == \
           [(opening.id(), d2t(190314), Decimal('112.35'), Decimal('40'))]
    assert _book(BookAccount.Assets) == Decimal('4494') == -_book(BookAccount.Opening)
    assert _book(BookAccount.Incomes) == Decimal('0')


# The lots are sold by their acquisition dates, whatever order they were entered in
def test_fifo_follows_the_acquisition_date(broker):
    create_trades(ACC, [(d2t(200101), d2t(200103), SHARE, 10, 50.0, 0.0), (d2t(210101), d2t(210103), SHARE, -10, 60.0, 0.0)])
    opening = _open_asset(d2t(190314), '10', '20')
    Ledger().rebuild(from_timestamp=0)
    deals = JalAccount(ACC).closed_trades_list()
    assert [(x.open_operation().id(), x.profit()) for x in deals] == [(opening.id(), Decimal('400'))]


# Coins that were received for free have a cost, and it is zero
def test_zero_cost(broker):
    _open_asset(d2t(190314), '10', '0')
    Ledger().rebuild(from_timestamp=0)
    assert JalAccount(ACC).get_asset_amount(d2t(210101), SHARE) == Decimal('10')
    assert _book(BookAccount.Opening) == Decimal('0')


# The table itself refuses an asset without a listing and money with one
@pytest.mark.parametrize("kind, symbol, price", [(1, 1, None), (1, None, '5'), (2, None, '5'), (2, 1, None), (3, None, None)])
def test_contradictory_rows_are_refused(broker, kind, symbol, price):
    oid = JalDB().allocate_operation_id(LedgerTransaction.OpeningBalance)
    symbol = symbol_id_for(SHARE, USD) if symbol else None
    with pytest.raises(JalQueryError):
        JalDB._exec("INSERT INTO opening_balances (oid, timestamp, type, account_id, symbol_id, amount, price) "
                    "VALUES (:oid, 0, :type, 1, :symbol, '1', :price)",
                    [(":oid", oid), (":type", kind), (":symbol", symbol), (":price", price)])


# ----------------------------------------------------------------------------------------------------------------------
# A lot that was opened is taxed as one bought on that day: its cost, date and rate are the same
@pytest.mark.parametrize("report, currency, section", [(TaxesPortugal, 3, 'Shares'), (TaxesRussia, 1, 'Акции')])
def test_taxes_of_a_sold_lot(prepare_db_taxes, report, currency, section):
    create_stocks([('AAA', 'Share A'), ('BBB', 'Share B')], USD)
    first = JalDB._read("SELECT id FROM assets WHERE full_name='Share A'")
    second = JalDB._read("SELECT id FROM assets WHERE full_name='Share B'")
    create_quotes(USD, currency, [(d2t(190314), 0.5), (d2t(240312), 0.8), (d2t(240314), 0.9)])
    create_actions([(d2t(190101), ACC, 1, [(PredefinedCategory.Income, 10000.0)])])
    create_trades(ACC, [(d2t(190314), d2t(190314), first, 10, 100.0, 0.0),
                        (dt2t(2403121430), d2t(240314), first, -10, 150.0, 0.0),
                        (dt2t(2403121430), d2t(240314), second, -10, 150.0, 0.0)])
    _open_asset(d2t(190314), '10', '100', asset=second)
    Ledger().rebuild(from_timestamp=0)
    kwargs = {'use_one_currency_rate': False} if report is TaxesPortugal else {}
    rows = {x['symbol']: x for x in report().prepare_tax_report(2024, ACC, **kwargs)[section] if 'symbol' in x} \
        if report is TaxesPortugal else \
        {x['c_symbol']: x for x in report().prepare_tax_report(2024, ACC)[section] if 'c_symbol' in x}
    bought, opened = rows['AAA'], rows['BBB']
    names = {'symbol', 'c_symbol', 'o_symbol', 'isin', 'c_isin', 'o_isin'}
    assert {k: v for k, v in opened.items() if k not in names} == {k: v for k, v in bought.items() if k not in names}
    assert opened['o_date'] == d2t(190314)


# ----------------------------------------------------------------------------------------------------------------------
# Brings the database to the previous schema: no table of openings and the category in its place
def _downgrade():
    JalDB._exec("DROP TABLE opening_balances")
    JalDB._exec("INSERT INTO categories (id, pid, name) VALUES (4, 1, 'Starting balance')", commit=True)


def _migrate(project_root):
    db = JalDB()
    db.enable_fk(False)     # as an upgrade runs
    assert db.run_sql_script(project_root + "/jal/updates/jal_delta_94.sql").code == JalDBError.NoError
    db.enable_fk(True)


def _openings() -> list:
    return JalDB._read_to_list("SELECT timestamp, type, account_id, amount, note FROM opening_balances ORDER BY oid")


def test_migration(broker, project_root):
    _downgrade()
    peer = JalDB._exec("INSERT INTO agents (pid, name) VALUES (0, 'My Bank')", commit=True).lastInsertId()
    JalDB._exec("INSERT INTO categories (id, pid, name) VALUES (50, 4, 'Mine')", commit=True)
    JalDB._exec("INSERT INTO receipt_items (peer_id, printed, category_id) VALUES (:peer, 'x', 4)", [(":peer", peer)], commit=True)
    create_actions([(dt2t(2101011430), ACC, peer, [(4, 1000.0, 'cash')]),                              # alone
                    (d2t(210102), ACC, 1, [(4, -50.0), (PredefinedCategory.Fees, -5.0)]),              # beside another line
                    (d2t(210103), ACC, peer, [(50, 7.0)])])                                             # the user's own

    _migrate(project_root)
    Ledger().rebuild(from_timestamp=0)

    assert JalAccount(ACC).get_asset_amount(d2t(220101), USD) == Decimal('952')
    assert _openings() == [[dt2t(2101011430), OpeningBalance.Money, ACC, '1E+3', 'My Bank; cash'],
                           [d2t(210102), OpeningBalance.Money, ACC, '-5E+1', '']]
    assert JalDB._read_to_list("SELECT category_id, amount FROM action_details ORDER BY id") == \
           [[PredefinedCategory.Fees, '-5'], [50, '7']]
    assert JalDB._read("SELECT COUNT(*) FROM actions") == 2
    assert JalDB._read("SELECT COUNT(*) FROM operations") == 4
    assert JalDB._read("SELECT COUNT(*) FROM operations AS o JOIN opening_balances AS b ON b.oid=o.id "
                       "WHERE o.otype=11 AND o.timestamp=b.timestamp") == 2
    assert JalCategory(50).parent_id() == PredefinedCategory.Income
    assert JalDB._read("SELECT COUNT(*) FROM categories WHERE id=4") == 0
    assert JalDB._read("SELECT category_id FROM receipt_items") == PredefinedCategory.Income
    assert JalDB._read_to_list("PRAGMA foreign_key_check") == []


def test_migration_without_starting_balances(broker, project_root):
    _downgrade()
    _migrate(project_root)
    assert _openings() == []


# ----------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def editor(broker, monkeypatch):
    parent = QWidget()
    widget = OpeningBalanceWidget(parent=parent)
    widget.refusals = []
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: widget.refusals.append(args[3 if len(args) > 4 else 2]))
    yield widget
    widget.deleteLater()
    del parent


def _fill(widget, **values):
    for field, value in values.items():
        assert widget.model.setData(widget.model.index(0, widget.model.fieldIndex(field)), value)


def test_editor_is_in_the_operations_panel(broker):
    parent = QWidget()
    assert isinstance(JalOperationsTabs(parent).widgets[LedgerTransaction.OpeningBalance], OpeningBalanceWidget)


def test_editor_shows_what_the_type_needs(editor):
    money, asset = _open_money(d2t(210101), '10'), _open_asset(d2t(190314), '40', '112.35')
    editor.set_id(money.id())
    assert editor.ui.symbol_widget.isHidden() and editor.ui.price_edit.isHidden()
    editor.set_id(asset.id())
    assert not editor.ui.symbol_widget.isHidden() and not editor.ui.price_edit.isHidden()
    assert editor.ui.symbol_widget.selected_id == symbol_id_for(SHARE, USD)


# Nothing is saved until it is said what was owned, and an asset needs its listing, quantity and cost
@pytest.mark.parametrize("values", [
    {'amount': '40'},
    {'type': OpeningBalance.Money, 'amount': '0'},
    {'type': OpeningBalance.Asset, 'amount': '40', 'price': '5'},
    {'type': OpeningBalance.Asset, 'symbol_id': 1, 'amount': '-40', 'price': '5'},
    {'type': OpeningBalance.Asset, 'symbol_id': 1, 'amount': '40'},
    {'type': OpeningBalance.Asset, 'symbol_id': 1, 'amount': '40', 'price': '-5'}
])
def test_editor_refuses(editor, values):
    editor.createNew(ACC)
    if 'symbol_id' in values:
        values = {**values, 'symbol_id': symbol_id_for(SHARE, USD)}
    _fill(editor, **values)
    editor.saveChanges()
    assert len(editor.refusals) == 1
    assert _openings() == []


# An asset that is turned into money leaves neither the asset nor the cost behind
def test_editor_turns_an_asset_into_money(editor):
    opening = _open_asset(d2t(190314), '40', '112.35')
    editor.set_id(opening.id())
    _fill(editor, type=OpeningBalance.Money)
    editor.saveChanges()
    assert editor.refusals == []
    assert JalDB._read_to_list("SELECT type, symbol_id, amount, price FROM opening_balances") == [[1, '', '4E+1', '']]


def test_editor_saves_a_new_asset(editor):
    editor.createNew(ACC)
    _fill(editor, type=OpeningBalance.Asset, symbol_id=symbol_id_for(SHARE, USD), amount='40', price='0')
    editor.saveChanges()
    assert editor.refusals == []
    Ledger().rebuild(from_timestamp=0)
    assert JalAccount(ACC).get_asset_amount(d2t(350101), SHARE) == Decimal('40')
