import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QMessageBox, QWidget

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_taxes, prepare_db_fifo
from tests.helpers import d2t, create_stocks, create_dividends, create_trades, operation_id, nth_operation
from tests.test_operations_search import ledger, window, _search
from jal.db.db import JalDB
from jal.db.operations import LedgerTransaction, AssetPayment
from jal.db.tax_override import JalTaxOverride, TaxOverride
from jal.widgets.icons import JalIcon
from jal.widgets.asset_payment_widget import AssetPaymentWidget
from jal.widgets.trade_widget import TradeWidget
from jal.widgets.tax_widget import TaxWidget


# A dividend decided 'not a tax event' for PT and 'no tax treaty' for RU, and a trade without decisions
def _dividend_and_trade() -> tuple:
    create_stocks([('A', 'Asset A')], currency_id=2)   # ID 4
    create_dividends([(d2t(250303), 1, 4, 10.0, 1.0, "Dividend")])
    create_trades(1, [(d2t(250102), d2t(250104), 4, 10, 10, 0, "buy")])
    dividend = operation_id(LedgerTransaction.AssetPayment)
    JalTaxOverride.set('pt', dividend, TaxOverride.NotTaxEvent, '', "Return of capital")
    JalTaxOverride.set('ru', dividend, TaxOverride.Treaty, TaxOverride.NoTreaty, "Broker lost its status")
    return dividend, operation_id(LedgerTransaction.Trade)


def _to_bond_interest(oid):
    JalDB._exec("UPDATE asset_payments SET type=:interest WHERE oid=:oid",
                [(":interest", AssetPayment.BondInterest), (":oid", oid)], commit=True)


def _answer(monkeypatch, answer) -> list:
    texts = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _self, _parent, _title, text, *args: texts.append(text) or answer)
    return texts


# A treaty decision stops fitting a payment that is no longer a dividend; 'not a tax event' fits any operation
def test_misfits(prepare_db_taxes):
    dividend, _ = _dividend_and_trade()
    operation = nth_operation(LedgerTransaction.AssetPayment)
    assert JalTaxOverride.misfits(operation) == []
    assert JalTaxOverride.misfits_of('ru') == []
    _to_bond_interest(dividend)
    operation = nth_operation(LedgerTransaction.AssetPayment)
    treaty = {'jurisdiction': 'ru', 'kind': TaxOverride.Treaty, 'value': TaxOverride.NoTreaty,
              'note': "Broker lost its status"}
    assert JalTaxOverride.misfits(operation) == [treaty]
    assert [(x.id(), y) for x, y in JalTaxOverride.misfits_of('ru')] == [(dividend, treaty)]
    assert JalTaxOverride.misfits_of('pt') == []


# The editor shows the decisions read-only and hides the field for an operation without them
def test_editor_shows_decisions(prepare_db_taxes):
    dividend, trade = _dividend_and_trade()
    parent = QWidget()          # a parentless widget is collected in a way that aborts the process
    payments, trades = AssetPaymentWidget(parent=parent), TradeWidget(parent=parent)
    payments.set_id(dividend)
    assert payments.ui.tax_decisions.text() == "PT: Not a tax event; RU: No tax treaty"
    assert payments.ui.tax_decisions.isReadOnly() and not payments.ui.tax_decisions.isHidden()
    assert "Return of capital" in payments.ui.tax_decisions.toolTip()
    trades.set_id(trade)
    assert trades.ui.tax_decisions.isHidden() and trades.ui.tax_icon.isHidden()
    payments.createNew(account_id=1)
    assert payments.ui.tax_decisions.isHidden()


# Saving an edit the decision no longer fits asks first: No keeps the decision, Yes removes it and nothing else
def test_save_asks_to_remove_misfits(prepare_db_taxes, monkeypatch):
    dividend, _ = _dividend_and_trade()
    parent = QWidget()
    widget = AssetPaymentWidget(parent=parent)
    for answer, kinds in ((QMessageBox.No, [TaxOverride.NotTaxEvent, TaxOverride.Treaty]),
                          (QMessageBox.Yes, [TaxOverride.NotTaxEvent])):
        widget.set_id(dividend)
        widget.model.setData(widget.model.index(0, widget.model.fieldIndex('type')), AssetPayment.BondInterest)
        widget.model.setData(widget.model.index(0, widget.model.fieldIndex('note')), f"Edited {answer}")
        texts = _answer(monkeypatch, answer)
        widget.saveChanges()
        assert not widget.modified
        assert len(texts) == 1 and "No tax treaty - Broker lost its status" in texts[0]
        assert [x['kind'] for x in JalTaxOverride.for_operation(dividend)] == kinds
    assert widget.ui.tax_decisions.text() == "PT: Not a tax event"


# An edit that leaves the decisions fitting asks nothing
def test_save_without_misfits_asks_nothing(prepare_db_taxes, monkeypatch):
    dividend, _ = _dividend_and_trade()
    parent = QWidget()
    widget = AssetPaymentWidget(parent=parent)
    widget.set_id(dividend)
    widget.model.setData(widget.model.index(0, widget.model.fieldIndex('note')), "Edited")
    texts = _answer(monkeypatch, QMessageBox.Yes)
    widget.saveChanges()
    assert texts == [] and len(JalTaxOverride.for_operation(dividend)) == 2


# The confirmation names the decisions deleted with the operation, and a filtered list deletes the row selected
def test_delete_names_decisions_of_the_selected_row(window, monkeypatch):
    trade = JalDB._read("SELECT oid FROM trades")
    JalTaxOverride.set('pt', trade, TaxOverride.NotTaxEvent, '', "Gift")
    assert len(_search(window, "acme")) == 1       # the trade, which is the second row of the unfiltered list
    window.ui.OperationsTableView.selectRow(0)
    actions = JalDB._read("SELECT count(*) FROM actions")
    texts = _answer(monkeypatch, QMessageBox.Yes)
    window.delete_operation()
    assert "Not a tax event - Gift" in texts[0]
    assert JalDB._read("SELECT count(*) FROM trades") == 0
    assert JalDB._read("SELECT count(*) FROM actions") == actions
    assert JalTaxOverride.for_operation(trade) == []


# A tax report asks to remove the decisions of its jurisdiction that no longer fit, and keeps them on No
def test_report_asks_to_remove_misfits(prepare_db_taxes, monkeypatch):
    dividend, _ = _dividend_and_trade()
    _to_bond_interest(dividend)
    JalIcon()
    parent = QWidget()
    widget = TaxWidget(parent)
    widget.ui.Country.setCurrentIndex(widget.ui.Country.findData('ru'))
    texts = _answer(monkeypatch, QMessageBox.No)
    widget._remove_misfit_decisions()
    assert len(texts) == 1 and "No tax treaty - Broker lost its status" in texts[0]
    assert len(JalTaxOverride.for_operation(dividend)) == 2
    texts = _answer(monkeypatch, QMessageBox.Yes)
    widget._remove_misfit_decisions()
    assert [x['kind'] for x in JalTaxOverride.for_operation(dividend)] == [TaxOverride.NotTaxEvent]
    texts = _answer(monkeypatch, QMessageBox.Yes)
    widget._remove_misfit_decisions()
    assert texts == []


# The number in the question is what the deletion removes, and nothing is asked without a selection
def test_delete_counts_operations(window, monkeypatch):
    texts = _answer(monkeypatch, QMessageBox.Yes)
    window.ui.OperationsTableView.clearSelection()
    window.delete_operation()
    assert texts == []
    count = JalDB._read("SELECT count(*) FROM operations")
    window.ui.OperationsTableView.selectAll()
    window.delete_operation()
    removed = count - JalDB._read("SELECT count(*) FROM operations")
    assert removed > 1 and f"(total: {removed})" in texts[0]
