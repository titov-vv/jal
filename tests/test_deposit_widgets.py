import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_assets, create_actions
from jal.constants import PredefinedAsset, PredefinedAccountType, PredefinedCategory
from jal.db.account import JalAccountCreator
from jal.db.deposit import JalDepositBox
from jal.db.ledger import Ledger
from jal.db.operations import LedgerTransaction
from jal.widgets.conversion_widget import ConversionWidget
from jal.widgets.deposit_dialogs import move_money, record_interest
from jal.widgets.operations_tabs import JalOperationsTabs
from jal.reports.deposits import DepositsListModel, DepositDetailsModel
from jal.reports.reports import Reports


@pytest.fixture
def accounts(prepare_db):
    JalAccountCreator(currency_id=2, number='', name='Wallet', investing=1, organization=1,
                      account_type=PredefinedAccountType.Wallet, address='0x' + '1' * 40,
                      chain=301).commit()   # AssetLocation.ETH_BLOCKCHAIN
    create_assets([('ETH', 'Ethereum', '', 2, PredefinedAsset.Crypto, 0),
                   ('WETH', 'Wrapped Ethereum', '', 2, PredefinedAsset.Crypto, 0)])
    yield


# ----------------------------------------------------------------------------------------------------------------------
# The operations panel must build with the Conversion widget registered at index == otype (6), the slot the retired
# term deposit operation used to hold - the stack addresses its pages by operation type.
def test_operations_tabs_include_conversion(accounts):
    tabs = JalOperationsTabs(None)
    assert LedgerTransaction.Conversion in tabs.widgets
    assert isinstance(tabs.widgets[LedgerTransaction.Conversion], ConversionWidget)
    assert tabs.indexOf(tabs.widgets[LedgerTransaction.Conversion]) >= 0
    assert tabs.get_operations_list()[LedgerTransaction.Conversion] == "Wrapping"
    assert all(tabs.operation_hint(x) for x in tabs.get_operations_list())   # every operation says what it records

    widget = ConversionWidget()
    widget.prepareNew(1)
    assert widget.operation_type == LedgerTransaction.Conversion


# ----------------------------------------------------------------------------------------------------------------------
# The Deposits window is discovered by the report loader, so it appears in the Reports menu
def test_deposits_report_is_registered(prepare_db):
    reports = Reports(None, None)
    assert "DepositsReportWindow" in [x['window_class'] for x in reports.items]
    assert "TermDepositsReportWindow" not in [x['window_class'] for x in reports.items]


# ----------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def bank_with_deposit(prepare_db):
    JalAccountCreator(currency_id=2, number='B1', name='Bank account', organization=1,
                      account_type=PredefinedAccountType.Bank).commit()
    create_actions([(d2t(210101), 1, 1, [(PredefinedCategory.Income, 10000.0)])])
    box = JalDepositBox.create("Deposit A", currency_id=2, organization_id=1, end_date=d2t(211231),
                               rate=Decimal('4.25'))
    move_money(1, box.id(), Decimal('1000'), d2t(210201))
    record_interest(box, d2t(210401), Decimal('40'), Decimal('5'))
    Ledger().rebuild(from_timestamp=0)
    yield box


# The model behind the deposits table shows the figures the window promises, and totals them
def test_deposits_list_model_shows_the_deposit(bank_with_deposit):
    from PySide6.QtWidgets import QTableView
    view = QTableView()
    model = DepositsListModel(view)
    view.setModel(model)
    model.updateView(timestamp=d2t(210501))

    assert model.rowCount() == 1
    assert model.data_text(model.deposit(model.index(0, 0)), 0) == "Deposit A"
    assert model.data_text(model.deposit(model.index(0, 0)), 3) == d2t(210201)     # opened
    assert model.data_text(model.deposit(model.index(0, 0)), 4) == d2t(211231)     # ends
    assert model.data_text(model.deposit(model.index(0, 0)), 5) == Decimal('4.25')  # rate
    assert model.data_text(model.deposit(model.index(0, 0)), 6) == Decimal('1035')  # balance
    assert model.data_text(model.deposit(model.index(0, 0)), 7) == Decimal('35')    # interest, net of tax


# ... and the details model lists what happened, with a running balance
def test_deposit_details_model_lists_operations(bank_with_deposit):
    from PySide6.QtWidgets import QTableView
    view = QTableView()
    model = DepositDetailsModel(view)
    model.setDeposit(bank_with_deposit, d2t(210501))

    assert model.rowCount() == 2
    assert model.data(model.index(0, 3)) == Decimal('1000')
    assert model.data(model.index(1, 3)) == Decimal('1035')
    assert [model.data(model.index(row, 1)) for row in range(2)] == ["Incoming transfer", "Income"]

    # Money taken out is named by the other leg
    move_money(bank_with_deposit.id(), 1, Decimal('200'), d2t(210415))
    Ledger().rebuild(from_timestamp=0)
    model.setDeposit(bank_with_deposit, d2t(210501))
    assert [model.data(model.index(row, 1)) for row in range(3)] == ["Incoming transfer", "Income", "Outgoing transfer"]
    assert model.data(model.index(2, 3)) == Decimal('835')


# The window itself builds, finds its deposit and reacts to a selection (which is what fills the details table)
def test_deposits_window_builds_and_selects(bank_with_deposit):
    from jal.reports.deposits import DepositsReportWindow
    window = DepositsReportWindow(Reports(None, None))
    window.ui.DepositsDate.setDate(window.ui.DepositsDate.date())   # keep the default 'today'
    window.updateReport()

    assert window.deposits_model.rowCount() == 1
    window.ui.ReportTableView.selectRow(0)
    assert window._selected().id() == bank_with_deposit.id()
    assert window.details_model.rowCount() == 2


# Nothing selected means nothing to show - and no exception
def test_deposit_details_model_without_a_deposit(prepare_db):
    from PySide6.QtWidgets import QTableView
    model = DepositDetailsModel(QTableView())
    model.setDeposit(None, d2t(210501))
    assert model.rowCount() == 0


# This list is the only place a deposit is seen, so it is where it is corrected: the row's menu and the Edit button
# open the account editor cut down to a name, an icon and a few attributes (AccountDialog.edit_container)
def test_the_report_offers_to_edit_a_deposit(bank_with_deposit):
    from PySide6.QtWidgets import QMenu
    from jal.reports.deposits import DepositsReportWindow

    window = DepositsReportWindow(Reports(None, None))
    window.show()
    window.updateReport()
    view = window.ui.ReportTableView
    window.onDepositContextMenu(view.visualRect(window.deposits_model.index(0, 0)).center())

    menu = view.findChild(QMenu)
    assert [x.text() for x in menu.actions()] == ['Edit deposit...']
    menu.close()
    assert window.ui.EditButton.text() == 'Edit...'
    window.deleteLater()


# ... and the rename touches the name alone: the terms of the deposit live in the account attributes the cut-down
# dialog doesn't show (JalDepositBox.set_terms), and its currency is what every amount in its ledger was booked with.
def test_renaming_a_deposit_keeps_its_terms(bank_with_deposit):
    from PySide6.QtWidgets import QDialog, QWidget
    from jal.db.account import JalAccount
    from jal.widgets.account_dialog import AccountDialog

    parent = QWidget()
    dialog = AccountDialog(parent)
    dialog.setSelectedId(bank_with_deposit.id())
    dialog.edit_container("Deposit")
    dialog.ui.NameEdit.setText("Deposit A, renewed")
    dialog.accept()
    assert dialog.result() == QDialog.Accepted

    JalAccount.db_cache.clear_cache()
    deposit = JalDepositBox(bank_with_deposit.id())
    assert deposit.name() == "Deposit A, renewed"
    assert deposit.end_date() == d2t(211231) and deposit.rate() == Decimal('4.25')
    assert deposit.currency().id() == 2 and deposit.organization() == 1
    assert deposit.balance(d2t(210501)) == Decimal('1035')
    parent.deleteLater()


# The deposit editor shows and offers only the end date, the rate and the import ID; other attributes stay as they are
def test_deposit_editor_limits_the_attributes(bank_with_deposit):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QComboBox, QDialog, QTableView, QWidget
    from jal.constants import AccountData, ImportIdentity
    from jal.db.account import JalAccount
    from jal.reports.deposits import DepositsListModel
    from jal.widgets.account_dialog import AccountDialog

    bank_with_deposit.account().set_data(AccountData.Number, 'BOX-1')
    parent = QWidget()
    dialog = AccountDialog(parent)
    dialog.setSelectedId(bank_with_deposit.id())
    dialog.edit_container("Deposit", attributes=(AccountData.DepositEnd, AccountData.DepositRate,
                                                  AccountData.ImportId))
    model = dialog._data_model
    shown = sorted(int(model.data(model.index(row, model.fieldIndex("datatype")), Qt.EditRole))
                   for row in range(model.rowCount()))
    assert shown == [AccountData.DepositEnd, AccountData.DepositRate]

    dialog.onAddData()                                   # the one attribute left free is the import ID
    row = [x for x in range(model.rowCount())
           if int(model.data(model.index(x, model.fieldIndex("datatype")), Qt.EditRole)) == AccountData.ImportId][0]
    type_editor = dialog._attribute_delegate.createEditor(parent, None, model.index(row, model.fieldIndex("datatype")))
    assert isinstance(type_editor, QComboBox)
    assert [type_editor.itemData(i) for i in range(type_editor.count())] == \
           [AccountData.DepositEnd, AccountData.DepositRate, AccountData.ImportId]
    model.setData(model.index(row, model.fieldIndex("value")), str(ImportIdentity.RevolutDeposit))
    dialog.accept()
    assert dialog.result() == QDialog.Accepted

    JalAccount.db_cache.clear_cache()
    deposit = JalDepositBox(bank_with_deposit.id())
    assert deposit.account().get_data(AccountData.ImportId) == str(ImportIdentity.RevolutDeposit)
    assert deposit.account().get_data(AccountData.Number) == 'BOX-1'
    assert deposit.end_date() == d2t(211231) and deposit.rate() == Decimal('4.25')
    deposits = DepositsListModel(QTableView(parent))
    deposits.updateView(timestamp=d2t(210501))
    assert deposits.data(deposits.index(0, 8)) == "Revolut savings pocket"
    parent.deleteLater()
