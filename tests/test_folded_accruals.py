import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from decimal import Decimal

import pytest
from PySide6.QtCore import Qt, QItemSelectionModel
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QWidget

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from tests.helpers import d2t, create_actions, create_assets, symbol_id_for
from jal.constants import PredefinedAsset, PredefinedCategory
from jal.db.accruals import Accruals
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.db.operations import LedgerTransaction, AssetIncome
from jal.db.settings import JalSettings
from jal.widgets.icons import JalIcon
from jal.widgets.operations_widget import OperationsWidget
from jal.widgets.operation_icons import operation_icon

USD, COIN = 2, 4
INTEREST, TAXES, FEES = PredefinedCategory.Interest, PredefinedCategory.Taxes, PredefinedCategory.Fees


def _reward(day, qty, subtype=AssetIncome.StakingReward, **extra):
    return LedgerTransaction.create_new(LedgerTransaction.AssetIncome, {
        'timestamp': d2t(day), 'type': subtype, 'account_id': 1, 'symbol_id': symbol_id_for(COIN, USD),
        'amount': Decimal(qty), 'note': '', **extra})


# February: 2 interests. March: a spending, 3 interests (one with a tax), 2 rewards, a paid interest and a mixed operation
@pytest.fixture
def ledger(prepare_db_fifo):
    create_assets([('COIN', 'Coin', '', USD, PredefinedAsset.Crypto, 0)])
    create_actions([(d2t(day), 1, 1, lines) for day, lines in [
        (260227, [(INTEREST, 1.0)]), (260228, [(INTEREST, 2.0)]),
        (260301, [(INTEREST, 3.0)]), (260302, [(FEES, -100.0)]), (260303, [(INTEREST, 5.0), (TAXES, -1.0)]),
        (260305, [(INTEREST, 6.0)]), (260306, [(INTEREST, -7.0)]), (260307, [(INTEREST, 8.0), (FEES, -1.0)])]])
    _reward(260302, '0.1')
    _reward(260304, '0.2')
    Ledger().rebuild(from_timestamp=0)


@pytest.fixture
def window(ledger):
    JalIcon()
    parent = QWidget()
    parent.resize(1200, 800)
    window = OperationsWidget(parent)
    window.resize(1200, 800)
    window.ui.DateRange.setRange(d2t(260201), d2t(260331))
    parent.show()
    window.show()
    QApplication.processEvents()
    yield window
    parent.deleteLater()


def _column(window, column) -> list:
    model = window.operations_filtered_model
    return [model.index(row, column).data() for row in range(model.rowCount())]


def _index(window, note, column=2):
    return window.operations_filtered_model.index(_column(window, 2).index(note), column)


FEBRUARY, MARCH, REWARDS = "2 × Interest since 27/02/2026", "3 × Interest since 01/03/2026", "2 × Staking reward since 02/03/2026"


# ----------------------------------------------------------------------------------------------------------------------
def test_accruals_are_folded_by_month(window):
    assert len(_column(window, 0)) == 10
    balances = _column(window, 4)
    window.ui.FoldBtn.click()
    assert _column(window, 2) == [FEBRUARY, 'None', REWARDS, MARCH, 'None', 'None']
    assert _column(window, 0)[0] == '▸ 28/02/2026' and _column(window, 0)[3] == '▸ 05/03/2026'
    assert _column(window, 3) == [[Decimal('3')], [Decimal('-100')], [Decimal('0.3'), None], [Decimal('13')],
                                  [Decimal('-7')], [Decimal('7')]]
    assert _column(window, 4)[-1] == balances[-1] and _column(window, 4)[0] == balances[1]
    assert _index(window, MARCH, 0).data(Qt.DecorationRole).cacheKey() == \
        operation_icon(LedgerTransaction.get_operation(LedgerTransaction.IncomeSpending, 1, 0)).cacheKey()   # keeps its own icon
    window.ui.FoldBtn.click()
    assert len(_column(window, 0)) == 10


# Only the loaded part of a month is summed up
def test_a_part_of_a_month(window):
    window.ui.FoldBtn.click()
    window.ui.DateRange.setRange(d2t(260302), d2t(260331))
    assert "2 × Interest since 03/03/2026" in _column(window, 2)
    window.ui.DateRange.setRange(d2t(260304), d2t(260331))
    assert not any('×' in x for x in _column(window, 2))   # one accrual isn't folded


def test_what_is_not_an_accrual(ledger):
    known = Accruals.of_period(d2t(260201), d2t(261231))
    _reward(260601, '1', AssetIncome.StockDividend, price=Decimal('5'))
    _reward(260602, '1', AssetIncome.DustAttack)
    _reward(260603, '1', tax=Decimal('1'))
    _reward(260604, '1', fees=[{'account_id': 1, 'symbol_id': symbol_id_for(USD, USD), 'amount': Decimal('1')}])
    assert JalDB._read("SELECT COUNT(*) FROM fees") == 1
    assert Accruals.of_period(d2t(260201), d2t(261231)) == known and len(known) == 8


def test_a_folded_row_is_opened_and_closed(window):
    window.ui.FoldBtn.click()
    view = window.ui.OperationsTableView
    place = lambda: view.visualRect(_index(window, MARCH, 0)).center()
    QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, place())
    row = _index(window, MARCH).row()
    assert _column(window, 0)[row] == '▾ 05/03/2026' and len(_column(window, 0)) == 9
    assert _column(window, 3)[row + 1:row + 4] == [[Decimal('3')], [Decimal('4')], [Decimal('6')]]
    assert view.currentIndex().row() == row
    window.refresh()
    assert len(_column(window, 0)) == 9   # stays open
    view.setCurrentIndex(_index(window, MARCH))
    window.open_current_row()
    assert len(_column(window, 0)) == 6
    window.operation_double_clicked(_index(window, MARCH, 3))
    assert len(_column(window, 0)) == 9


# Nothing can be done to a folded row, and an operation inside an opened one is an ordinary one
def test_a_folded_row_is_read_only(window, monkeypatch):
    asked = []
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: asked.append(args[3]) or QMessageBox.Yes)
    window.ui.FoldBtn.click()
    view = window.ui.OperationsTableView
    view.selectRow(_index(window, MARCH).row())
    menus = []
    monkeypatch.setattr(QMenu, 'popup', lambda menu, pos: menus.append({x.text(): x.isEnabled() for x in menu.actions()}))
    window.operation_context_menu(view.visualRect(_index(window, MARCH)).center())
    assert not any(menus[0][x] for x in ("Reconcile", "Assign tag", "Tax treatment…", "Copy", "Delete"))
    changes = JalDB.total_changes()
    window.delete_operation()
    window.operations_model.delete_rows([_index(window, MARCH).row()])
    window.operations_model.assign_tag_to_rows([_index(window, MARCH).row()], 1)
    assert JalDB.total_changes() == changes and not asked

    window._toggle_folded(_index(window, MARCH))
    view.selectRow(_index(window, MARCH).row())
    view.selectionModel().select(window.operations_filtered_model.index(_index(window, MARCH).row() + 1, 0),
                                 QItemSelectionModel.Select | QItemSelectionModel.Rows)
    before = JalDB._read_to_list("SELECT timestamp FROM actions")
    window.delete_operation()
    assert len(asked) == 1 and "(total: 1)" in asked[0]
    assert set(before) - set(JalDB._read_to_list("SELECT timestamp FROM actions")) == {d2t(260301)}


def test_a_search_finds_folded_operations(window):
    window.ui.FoldBtn.click()
    window.ui.SearchString.setText('03/03/2026')
    window.ui.SearchString.returnPressed.emit()
    assert _column(window, 3) == [[Decimal('4')]]
    window.ui.SearchString.setText('')
    assert len(_column(window, 0)) == 6


# The selected operation stays selected, or the row it is folded into
def test_folding_keeps_the_selection(window):
    view = window.ui.OperationsTableView
    view.selectRow(_column(window, 3).index([Decimal('4')]))
    window.ui.FoldBtn.click()
    assert view.currentIndex().row() == _index(window, MARCH).row()
    view.selectRow(_column(window, 3).index([Decimal('-100')]))
    window.ui.FoldBtn.click()
    assert _column(window, 3)[view.currentIndex().row()] == [Decimal('-100')]


def test_the_choice_is_remembered(window):
    window.ui.FoldBtn.click()
    assert JalSettings().getBool("FoldAccruals")
    parent = QWidget()
    again = OperationsWidget(parent)
    again.ui.DateRange.setRange(d2t(260201), d2t(260331))
    assert again.ui.FoldBtn.isChecked() and len(_column(again, 0)) == 6
    parent.deleteLater()
