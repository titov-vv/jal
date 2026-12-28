import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from decimal import Decimal

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from tests.helpers import d2t, create_assets, create_trades, symbol_id_for
from jal.constants import PredefinedAsset, PredefinedCategory
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.asset import JalAsset
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.db.operation_search import OperationSearch
from jal.db.operations import LedgerTransaction, AssetIncome, AssetPayment, ChainAction, CorporateAction, OpeningBalance
from jal.db.portfolio import JalPortfolio, PortfolioLots
from jal.widgets.icons import JalIcon
from jal.widgets.operations_widget import OperationsWidget

USD, ACME = 2, 4


# A spending with a category, a tag and notes that the list doesn't show, and a trade in a stock with an ISIN
@pytest.fixture
def ledger(prepare_db_fifo):
    PortfolioLots.forget()
    tag = JalDB._exec("INSERT INTO tags (pid, tag) VALUES (0, 'Holiday Trip')", commit=True).lastInsertId()
    LedgerTransaction.create_new(LedgerTransaction.IncomeSpending, {
        'timestamp': d2t(260301), 'account_id': 1, 'peer_id': 1, 'note': 'Paid by Alice',
        'lines': [{'amount': Decimal('-10'), 'category_id': PredefinedCategory.Fees, 'tag_id': tag,
                   'note': 'Espresso machine'}]})
    create_assets([('ACME', 'Acme Rockets Inc.', 'US0000000ACM', USD, PredefinedAsset.Stock, 0)])
    create_trades(1, [(d2t(260302), d2t(260302), ACME, Decimal('1'), Decimal('100'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)
    trade = JalDB._read("SELECT oid FROM trades WHERE timestamp=:ts", [(":ts", d2t(260302))])
    JalPortfolio.assign(trade, JalDB._read("SELECT id FROM tags WHERE tag='Card'"))
    yield
    PortfolioLots.forget()


@pytest.fixture
def window(ledger):
    JalIcon()
    parent = QWidget()
    window = OperationsWidget(parent)
    window.ui.DateRange.setRange(d2t(260201), d2t(260331))
    yield window
    parent.deleteLater()


def _rows(window) -> list:
    model = window.operations_filtered_model
    return [model.index(row, 2).data() for row in range(model.rowCount())]


def _search(window, text) -> list:
    window.ui.SearchString.setText(text)
    window.ui.SearchString.returnPressed.emit()
    return _rows(window)


@pytest.mark.parametrize("text, otype", [
    ("holiday trip", LedgerTransaction.IncomeSpending),     # tag
    ("FEES", LedgerTransaction.IncomeSpending),             # category
    ("espresso", LedgerTransaction.IncomeSpending),         # line note
    ("alice", LedgerTransaction.IncomeSpending),            # operation note
    ("us0000000acm", LedgerTransaction.Trade),              # ISIN
    ("card", LedgerTransaction.Trade),                      # portfolio
])
def test_hidden_names_are_searched(window, text, otype):
    assert len(_search(window, text)) == 1
    source = window.operations_filtered_model.mapToSource(window.operations_filtered_model.index(0, 0))
    assert window.operations_model.get_operation(source.row())[0] == otype


def test_shown_text_is_still_searched(window):
    assert len(_rows(window)) == 2
    assert len(_search(window, "acme")) == 1
    assert _search(window, "no such thing") == []
    assert len(_search(window, "  ")) == 2


def test_search_waits_for_a_pause_in_typing(window):
    window.ui.SearchString.setText("rockets")
    assert window._search_timer.isActive()
    assert len(_rows(window)) == 2
    window._search_timer.timeout.emit()
    assert len(_rows(window)) == 1


def test_names_follow_the_period(window):
    assert len(_search(window, "rockets")) == 1
    window.ui.DateRange.setRange(d2t(260401), d2t(260430))
    assert _rows(window) == []
    window.ui.DateRange.setRange(d2t(260201), d2t(260331))
    assert len(_rows(window)) == 1


# A currency isn't found by its name, and its code finds only what shows it
def test_currencies_are_found_where_they_are_shown(window):
    currency = JalAsset(JalAccount(1).currency())
    assert len(_search(window, currency.symbol())) == 2
    assert _search(window, currency.name()) == []


# {type: class} of all operations
def _operation_classes(parent=LedgerTransaction) -> dict:
    found = {x._otype: x for x in parent.__subclasses__() if x._otype}
    for x in parent.__subclasses__():
        found.update(_operation_classes(x))
    return found


# One operation of every type; its note and number hold the name of the type
@pytest.fixture
def all_types(prepare_db_fifo):
    PortfolioLots.forget()
    JalAccountCreator(currency_id=3, number='W2', name='Второй Кошелёк', investing=1, organization=1).commit()
    create_assets([('ACME', 'Acme Rockets Inc.', '', USD, PredefinedAsset.Stock, 0),
                   ('AVAX', 'Avalanche', '', USD, PredefinedAsset.Crypto, 0),
                   ('GASS', 'Gas Coin', '', USD, PredefinedAsset.Crypto, 0)])
    acme, avax, gas = (symbol_id_for(x, USD) for x in (4, 5, 6))
    fee = {'fee_symbol_id': gas, 'fee_account': 1}
    amount, qty = {'fee': Decimal('0.5'), **fee}, {'fee_qty': Decimal('0.5'), 'fee_symbol_id': gas}
    swap = {'out_symbol_id': acme, 'out_qty': Decimal('1'), 'in_symbol_id': avax, 'in_qty': Decimal('2')}
    data = {
        LedgerTransaction.IncomeSpending: {'account_id': 1, 'peer_id': 1, 'alt_currency_id': 3, 'lines': [
            {'amount': Decimal('-1'), 'amount_alt': Decimal('-2'), 'category_id': PredefinedCategory.Fees}]},
        LedgerTransaction.AssetPayment: {'account_id': 1, 'symbol_id': acme, 'type': AssetPayment.Dividend,
                                         'timestamp_day_only': True, 'amount': Decimal('1'), 'tax': Decimal('1')},
        LedgerTransaction.AssetIncome: {'account_id': 1, 'symbol_id': avax, 'type': AssetIncome.StakingReward,
                                        'amount': Decimal('1'), 'tax': Decimal('1')},
        LedgerTransaction.Trade: {'account_id': 1, 'symbol_id': acme, 'qty': Decimal('1'), 'price': Decimal('2')},
        LedgerTransaction.Transfer: {
            'withdrawal_account': 1, 'withdrawal': Decimal('1'), 'deposit_account': 2, 'deposit': Decimal('2'), **amount},
        LedgerTransaction.CorporateAction: {
            'account_id': 1, 'type': CorporateAction.SymbolChange, 'symbol_id': acme, 'qty': Decimal('1'),
            'outcome': [{'symbol_id': avax, 'qty': Decimal('1'), 'value_share': Decimal('1')}]},
        LedgerTransaction.Conversion: {'account_id': 1, **swap, **qty},
        LedgerTransaction.Swap: {'account_id': 1, **swap, **qty},
        LedgerTransaction.Bridge: {'out_account_id': 1, 'in_account_id': 2, **swap, **qty},
        LedgerTransaction.ChainAction: {'account_id': 1, 'type': ChainAction.Authorization, **amount},
        LedgerTransaction.OpeningBalance: {'account_id': 1, 'type': OpeningBalance.Money, 'amount': Decimal('1')}
    }
    for day, (otype, fields) in enumerate(data.items()):
        when = d2t(260301 + day) + (0 if otype == LedgerTransaction.OpeningBalance else 3600)
        times = {x: when for x in ('timestamp', 'withdrawal_timestamp', 'deposit_timestamp', 'out_timestamp', 'in_timestamp')}
        numbers = {x: f"0xHASH{otype}." for x in ('number', 'tx_hash', 'out_tx_hash')}
        common = {'note': f"Заметка {otype}.", **times, **numbers}
        known = _operation_classes()[otype]._db_fields
        LedgerTransaction.create_new(otype, {**{k: v for k, v in common.items() if k in known}, **fields})
    Ledger.refresh_sequence()
    yield data
    PortfolioLots.forget()


# A row of the filtered list isn't the same row of the full one: the spending is above the trade there
def test_reconcile_acts_on_the_row_shown_by_the_search(window):
    assert len(_search(window, "rockets")) == 1
    window.current_index = window.operations_filtered_model.index(0, 0)
    window.reconcile_at_current_operation()
    assert JalAccount(1).reconciled_at() == d2t(260302)


def test_reconcile_below_the_last_row_does_nothing(window):
    window.current_index = window.operations_filtered_model.index(-1, 0)
    window.reconcile_at_current_operation()
    assert JalAccount(1).reconciled_at() == 0


# Moving the date back un-reconciles what was checked before, so it is asked first; forward it just moves
def test_reconcile_asks_before_moving_the_date_back(window, monkeypatch):
    asked, answer = [], QMessageBox.No
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: (asked.append(args[3]), answer)[1])

    def reconcile(row):
        window.current_index = window.operations_filtered_model.index(row, 0)
        window.reconcile_at_current_operation()
        return JalAccount(1).reconciled_at()

    assert reconcile(0) == d2t(260301)
    assert reconcile(1) == d2t(260302)
    assert reconcile(1) == d2t(260302)   # the same operation again
    assert asked == []
    assert reconcile(0) == d2t(260302)   # refused
    assert len(asked) == 1 and JalAccount(1).name() in asked[0] and '02/03/2026' in asked[0] and '01/03/2026' in asked[0]
    answer = QMessageBox.Yes
    assert reconcile(0) == d2t(260301)


# ----------------------------------------------------------------------------------------------------------------------
# A type added without its texts would vanish from every search in silence
def test_every_type_of_operation_is_searched(all_types):
    assert set(OperationSearch.SOURCES) == set(all_types) == set(_operation_classes())


# What the list shows of an operation is found: dates, numbers, accounts, assets, currencies, and its note
def test_shown_texts_of_every_type_are_found(all_types):
    parent = QWidget()
    model = OperationsWidget(parent).operations_model
    model.setDateRange(d2t(260201), d2t(260331))
    seen = set()
    for row in range(model.rowCount()):
        otype, _ = model.get_operation(row)
        seen.add(otype)
        text = model.search_text(row)
        shown = "\n".join(model.index(row, column).data() for column in (0, 1, 5))
        for part in shown.replace(' -> ', '\n').replace(' <- ', '\n').replace('# ', '').casefold().split('\n'):
            assert part in text, (otype, part)
        assert f"заметка {otype}." in text
        assert otype == LedgerTransaction.OpeningBalance or f"0xhash{otype}." in text
    assert seen == set(all_types)
    parent.deleteLater()


@pytest.mark.parametrize("text, otypes", [
    ("ВТОРОЙ кошелёк", {LedgerTransaction.Transfer, LedgerTransaction.Bridge}),
    ("symbol change", {LedgerTransaction.CorporateAction}),
    ("authorization", {LedgerTransaction.ChainAction}),
    ("04/03/2026", {LedgerTransaction.Trade}),
    ("gass", {LedgerTransaction.Transfer, LedgerTransaction.Conversion, LedgerTransaction.Swap, LedgerTransaction.Bridge,
              LedgerTransaction.ChainAction})])
def test_search_among_all_types(all_types, text, otypes):
    parent = QWidget()
    window = OperationsWidget(parent)
    window.ui.DateRange.setRange(d2t(260201), d2t(260331))
    _search(window, text)
    model = window.operations_filtered_model
    rows = [model.mapToSource(model.index(row, 0)).row() for row in range(model.rowCount())]
    assert {window.operations_model.get_operation(row)[0] for row in rows} == otypes
    parent.deleteLater()


# Building the operations is what made the search of a long list take half a minute
def test_search_builds_no_operations(window, monkeypatch):
    model = window.operations_model
    model.prepareData()
    monkeypatch.setattr(LedgerTransaction, 'get_operation', lambda *args: pytest.fail("an operation was built"))
    assert sum("rockets" in model.search_text(row) for row in range(model.rowCount())) == 1


def test_changed_note_is_found_after_a_refresh(window):
    assert _search(window, "bob") == []
    JalDB._exec("UPDATE actions SET note='Paid by Bob'", commit=True)
    window.operations_model.refresh()
    assert len(_rows(window)) == 1


# ----------------------------------------------------------------------------------------------------------------------
def _offered(window) -> bool:
    assert window.ui.SearchOfferFrame.isHidden() != window.ui.OperationsTableView.isHidden()
    return not window.ui.SearchOfferFrame.isHidden()


def test_all_dates_are_offered_when_nothing_is_found(window):
    assert not _offered(window)
    _search(window, "rockets")
    assert not _offered(window)
    _search(window, "no such thing")
    assert _offered(window)
    _search(window, "")
    assert not _offered(window)


# The search is kept, and the found operations are of any time
def test_offer_searches_all_dates(window):
    window.ui.DateRange.setRange(d2t(260401), d2t(260430))
    assert not _offered(window)   # an empty period without a search
    assert _search(window, "rockets") == []
    assert _offered(window)
    window.ui.SearchAllDatesBtn.click()
    assert not _offered(window)
    assert len(_rows(window)) == 1
    assert window.ui.SearchString.text() == "rockets"
    assert window.ui.DateRange.coversAllDates()


def test_nothing_is_offered_when_all_dates_are_searched(window):
    window.ui.DateRange.showAllDates()
    assert _search(window, "no such thing") == []
    assert not _offered(window)


def test_offer_follows_the_period(window):
    _search(window, "rockets")
    window.ui.DateRange.setRange(d2t(260401), d2t(260430))
    assert _offered(window)
    window.ui.DateRange.setRange(0, d2t(260110))   # open at the start, but it ends before today
    assert _offered(window)
    window.ui.DateRange.setRange(d2t(260201), d2t(260331))
    assert not _offered(window)


def test_empty_ledger_shows_the_first_steps_only(prepare_db_fifo):
    parent = QWidget()
    window = OperationsWidget(parent)
    _search(window, "rockets")
    assert not window.ui.FirstStepsFrame.isHidden()
    assert window.ui.SearchOfferFrame.isHidden() and window.ui.OperationsTableView.isHidden()
    parent.deleteLater()
