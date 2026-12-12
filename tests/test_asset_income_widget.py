import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_assets, create_stock_dividends, \
    nth_operation
from jal.constants import PredefinedAsset, PredefinedAccountType
from PySide6.QtWidgets import QMessageBox, QWidget
from jal.db.db import JalDB
from jal.db.account import JalAccountCreator
from jal.db.operations import AssetIncome
from jal.db.operations import LedgerTransaction
from jal.db.helpers import delocalize_decimal
from jal.widgets.asset_income_widget import AssetIncomeWidget
from jal.widgets.field_marks import is_marked

ACCOUNT = 1
AAPL = 4


@pytest.fixture
def account(prepare_db):
    JalAccountCreator(currency_id=2, number='', name='Broker', investing=1, organization=1,
                      account_type=PredefinedAccountType.Broker).commit()
    create_assets([('AAPL', 'Apple', '', 2, PredefinedAsset.Stock, 0)])
    yield


# The price of a stock dividend/vesting is stored in the operation itself, so it must be typed in by hand -
# there is no quote to take it from.
def test_stock_dividend_price_is_editable(account):
    create_stock_dividends([(AssetIncome.StockDividend, d2t(210101), ACCOUNT, AAPL, Decimal('10'), 2,
                             Decimal('100'), Decimal('0'), '')])
    parent = QWidget()          # a parentless dialog is collected in a way that aborts the process
    widget = AssetIncomeWidget(parent=parent)
    widget.set_id(1)
    assert not widget.ui.price_edit.isReadOnly()

    widget.ui.price_edit.setText('123.4567')
    widget.mapper.submit()
    assert Decimal(widget.model.record(0).value("price")) == Decimal('123.4567')
    assert widget._validated()
    widget._save()
    assert nth_operation(LedgerTransaction.AssetIncome, 1).price() == Decimal('123.4567')


# A non-numeric price stays out of the model, and the save is refused with the price field marked
def test_stock_dividend_price_is_validated(account, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.Ok)
    create_stock_dividends([(AssetIncome.StockDividend, d2t(210101), ACCOUNT, AAPL, Decimal('10'), 2,
                             Decimal('100'), Decimal('0'), '')])
    parent = QWidget()          # a parentless dialog is collected in a way that aborts the process
    widget = AssetIncomeWidget(parent=parent)
    widget.set_id(1)

    widget.ui.price_edit.setText('not a price')
    widget.mapper.submit()
    assert Decimal(widget.model.record(0).value("price")) == Decimal('100')
    assert widget.modified
    widget.saveChanges()
    assert is_marked(widget.ui.price_edit)
    assert JalDB._read("SELECT price FROM asset_incomes WHERE oid=1") == '1E+2'

    widget.ui.price_edit.setText('0')        # a zero reads, but no shares are granted for nothing
    widget.mapper.submit()
    assert not is_marked(widget.ui.price_edit)
    widget.saveChanges()
    assert is_marked(widget.ui.price_edit)

    widget.revertChanges()
    assert not is_marked(widget.ui.price_edit)
    assert Decimal(delocalize_decimal(widget.ui.price_edit.text())) == Decimal('100')




# An income typed in from scratch is saved - the new record states every NOT NULL column, its day-only flag too
def test_a_new_income_is_saved(account):
    parent = QWidget()          # a parentless dialog is collected in a way that aborts the process
    widget = AssetIncomeWidget(parent=parent)
    widget.createNew(account_id=ACCOUNT)
    for field, value in (('type', AssetIncome.StockDividend), ('symbol_id', AAPL), ('amount', '10'), ('price', '100')):
        widget.model.setData(widget.model.index(0, widget.model.fieldIndex(field)), value)
    widget._save()
    assert JalDB._read("SELECT count(*) FROM asset_incomes WHERE timestamp_day_only=0") == 1
