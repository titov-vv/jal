#!/usr/bin/env python
# Takes every screenshot the manual uses, from the demo database that make_demo_db.py builds.
# Runs head-less (offscreen Qt platform), so it needs no desktop session and always produces the same images.
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from demo_env import prepare_environment, assert_demo_database, DEMO_DIR, MANUAL_DIR, DOCS_DIR, REPO_DIR
from demo_receipts import make_inbox

# NB: the environment is prepared in main() and not here, so that importing this module (capture_first_run.py
# does) can't silently re-point the configuration at another database.

from PySide6.QtCore import Qt, QPoint
from PySide6.QtWidgets import QApplication

IMG_DIR = os.path.join(MANUAL_DIR, "img")        # pictures the manual uses
README_IMG_DIR = os.path.join(DOCS_DIR, "img")   # the few the project README needs on top of those
WINDOW_SIZE = (1440, 860)


def store(pixmap, name: str, directory: str) -> None:
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, name + ".png")
    pixmap.save(path)
    print("saved", os.path.relpath(path, REPO_DIR))


def save(widget, name: str, directory: str = IMG_DIR) -> None:
    widget.ensurePolished()
    QApplication.processEvents()
    store(widget.grab(), name, directory)


def save_menu(menu, name: str) -> None:
    menu.ensurePolished()
    menu.adjustSize()
    QApplication.processEvents()
    save(menu, name)


# The README shows a dialog standing over the main window, which a screenshot of a real desktop gets for free.
# Off-screen there is no desktop and every window is grabbed alone, so the two are composed by hand. The offsets
# are fractions of the free space, so the dialog stays inside the picture whatever size it turns out to be.
def save_over(base, overlay, name: str, directory: str, offset=(0.5, 0.6)) -> None:
    from PySide6.QtGui import QPainter, QColor
    base.ensurePolished()
    overlay.ensurePolished()
    QApplication.processEvents()
    canvas, top = base.grab(), overlay.grab()
    x = int((canvas.width() - top.width()) * offset[0])
    y = int((canvas.height() - top.height()) * offset[1])
    painter = QPainter(canvas)
    painter.fillRect(x + 5, y + 5, top.width(), top.height(), QColor(0, 0, 0, 50))   # a shadow, so that the
    painter.drawPixmap(x, y, top)                                                    # dialog reads as being on top
    painter.setPen(QColor(0, 0, 0, 130))
    painter.drawRect(x, y, top.width() - 1, top.height() - 1)
    painter.end()
    store(canvas, name, directory)


# ----------------------------------------------------------------------------------------------------------------------
def operations_window(window):
    from jal.widgets.operations_widget import OperationsWidget
    for opened in window.ui.windowArea.windows():
        if isinstance(opened, OperationsWidget):
            return opened
    return None


def select_operation(operations, predicate) -> bool:
    model = operations.operations_model
    view = operations.ui.OperationsTableView
    for row in range(model.rowCount()):
        otype, oid = model.get_operation(row)
        if predicate(otype, oid):
            view.selectRow(row)
            QApplication.processEvents()
            return True
    return False


def to_ts(text: str) -> int:
    from datetime import datetime, timezone
    return int(datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())


def set_range(selector, first: str, last: str) -> None:
    selector.setRange(to_ts(first), to_ts(last))
    QApplication.processEvents()


# ----------------------------------------------------------------------------------------------------------------------
def capture_main_window(window, operations):
    from jal.db.operations import LedgerTransaction
    operations.set_account(2)          # 'Isarbank Current'
    set_range(operations.ui.DateRange, "2026-06-01", "2026-08-31")
    QApplication.processEvents()
    select_operation(operations, lambda otype, oid: otype == LedgerTransaction.IncomeSpending)
    save(window, "main_window")
    save(operations.ui.BalanceBox, "balances_panel")
    operations.set_account(6)          # 'Cold Wallet'
    QApplication.processEvents()
    save(window, "main_window_positions")
    operations.set_account(2)


# The wallet is where an operation stops being a single line: a swap shows what it gave and what it got, and its
# gas fee is drawn as a row of its own underneath. Only the table is taken, and only as tall as its rows are, so
# the picture is about the rows and not about the window they sit in.
def capture_crypto_operations(operations):
    view = operations.ui.OperationsTableView
    operations.set_account(6)          # 'Cold Wallet'
    set_range(operations.ui.DateRange, "2025-09-01", "2026-12-31")
    limits = (view.minimumHeight(), view.maximumHeight())
    rows = view.verticalHeader().length()   # the rows as they are drawn, of uneven height and with their grid lines
    view.setFixedHeight(rows + view.horizontalHeader().height() + 2 * view.frameWidth())
    QApplication.processEvents()
    save(view, "crypto_operations")
    view.setMinimumHeight(limits[0])         # give the height back to the splitter the view lives in
    view.setMaximumHeight(limits[1])


# The demo ledger has no daily interest, so it is added for this picture only and rolled back after it
def capture_folded_accruals(operations):
    from decimal import Decimal
    from jal.constants import PredefinedCategory
    from jal.db.account import JalAccount
    from jal.db.db import JalDB
    from jal.db.ledger import Ledger
    from jal.db.operations import LedgerTransaction
    broker = 4                         # 'Northgate Trading'
    JalDB().start_transaction()
    for day in range(1, 32):
        LedgerTransaction.create_new(LedgerTransaction.IncomeSpending, {
            'timestamp': to_ts(f"2026-08-{day:02d}"), 'account_id': broker, 'peer_id': JalAccount(broker).organization(),
            'lines': [{'category_id': PredefinedCategory.Interest, 'amount': Decimal("0.38") + Decimal(day * 7 % 10) / 100}]})
    Ledger().rebuild(from_timestamp=0)
    view = operations.ui.OperationsTableView
    limits = (view.minimumHeight(), view.maximumHeight())
    operations.set_account(0)
    set_range(operations.ui.DateRange, "2026-08-16", "2026-08-31")
    operations.ui.FoldBtn.setChecked(True)
    view.clearSelection()
    view.setFixedHeight(260)
    width = view.columnWidth(1)
    view.setColumnWidth(1, 215)        # leaves room for the whole note
    QApplication.processEvents()
    save(view, "folded_accruals")
    view.setColumnWidth(1, width)
    operations.ui.FoldBtn.setChecked(False)
    view.setMinimumHeight(limits[0])
    view.setMaximumHeight(limits[1])
    JalDB().rollback_transaction()
    operations.set_account(2)
    operations.refresh()


# An operation editor sits in the lower half of the operations window and is only as wide as that split allows,
# which crops its fields. For a picture of the editor itself it is stretched to a width where nothing is cut.
def save_editor(widget, name: str) -> None:
    widget.setMinimumWidth(980)
    widget.adjustSize()
    QApplication.processEvents()
    save(widget, name)
    widget.setMinimumWidth(0)


def capture_operation_editors(window, operations):
    from jal.db.operations import LedgerTransaction, IncomeSpending

    def split_spending(otype, oid) -> bool:
        return otype == LedgerTransaction.IncomeSpending and len(IncomeSpending(oid)._details) > 1

    editors = [
        (3, "2025-01-01", "2026-12-31", split_spending, "op_income_spending"),
        (2, "2026-06-01", "2026-08-31",
         lambda otype, oid: otype == LedgerTransaction.Transfer, "op_transfer"),
        (2, "2025-01-01", "2025-01-31",
         lambda otype, oid: otype == LedgerTransaction.OpeningBalance, "op_opening_money"),
        (4, "2025-01-01", "2026-12-31",
         lambda otype, oid: otype == LedgerTransaction.Trade, "op_trade"),
        (4, "2025-01-01", "2026-12-31",
         lambda otype, oid: otype == LedgerTransaction.AssetPayment, "op_dividend"),
        (6, "2025-01-01", "2026-12-31",
         lambda otype, oid: otype == LedgerTransaction.Swap, "op_swap"),
        (6, "2025-01-01", "2026-12-31",
         lambda otype, oid: otype == LedgerTransaction.Conversion, "op_conversion"),
        (6, "2025-01-01", "2026-12-31",
         lambda otype, oid: otype == LedgerTransaction.AssetIncome, "op_asset_income"),
        (6, "2025-01-01", "2026-12-31",
         lambda otype, oid: otype == LedgerTransaction.ChainAction, "op_chain_action"),
    ]
    for account_id, first, last, predicate, name in editors:
        operations.set_account(account_id)
        set_range(operations.ui.DateRange, first, last)
        if select_operation(operations, predicate):
            save_editor(operations.ui.OperationsTabs.currentWidget(), name)
        else:
            print("!! no operation found for", name)
    save_menu(operations.NewOperationMenu, "new_operation_menu")


# The context menus are built and popped up inside the widget that owns them, so the menu object never reaches
# the caller. It is caught here by intercepting the popup that shows it.
def capture_context_menu(call, name: str) -> None:
    from PySide6.QtWidgets import QMenu
    captured = []
    original = QMenu.popup

    def intercept(menu, *args, **kwargs):
        captured.append(menu)
        return original(menu, *args, **kwargs)

    QMenu.popup = intercept
    try:
        call()
    finally:
        QMenu.popup = original
    if captured:
        save_menu(captured[0], name)
        captured[0].close()
    else:
        print("!! no context menu captured for", name)


def capture_blank_editors(window, operations):
    from jal.db.operations import LedgerTransaction
    blanks = [(LedgerTransaction.CorporateAction, "op_corporate_action"),
              (LedgerTransaction.Bridge, "op_bridge")]
    operations.set_account(4)
    for operation_type, name in blanks:
        operations.ui.OperationsTabs.new_operation(operation_type, 4)
        QApplication.processEvents()
        save_editor(operations.ui.OperationsTabs.currentWidget(), name)
        operations.ui.OperationsTabs.widgets[operation_type].revertChanges()
    capture_opening_asset(operations)


# The demo ledger begins empty of shares, so this one is filled in for the picture and not saved
def capture_opening_asset(operations):
    from jal.db.db import JalDB
    from jal.db.operations import LedgerTransaction, OpeningBalance
    operations.ui.OperationsTabs.new_operation(LedgerTransaction.OpeningBalance, 4)
    editor = operations.ui.OperationsTabs.widgets[LedgerTransaction.OpeningBalance]
    listing = JalDB._read("SELECT id FROM asset_symbol WHERE symbol='ACME'")
    for field, value in (("type", OpeningBalance.Asset), ("symbol_id", listing), ("amount", "40"), ("price", "112.35"),
                         ("timestamp", 1552521600), ("note", "Bought before I started with JAL")):
        editor.model.setData(editor.model.index(0, editor.model.fieldIndex(field)), value)
    save_editor(editor, "op_opening_asset")
    editor.revertChanges()


def capture_menus(window):
    for menu, name in [(window.ui.menuLedger, "menu_ledger"), (window.ui.menu_Data, "menu_data"),
                       (window.ui.menuImport, "menu_import"),
                       (window.ui.menuReports, "menu_reports"),
                       (window.ui.menuReview, "menu_review"),
                       (window.ui.menuTax, "menu_tax"), (window.ui.menuSettings, "menu_settings"),
                       (window.ui.menuHelp, "menu_help"), (window.ui.menuStatement, "menu_statements"),
                       (window.ui.menuBlockchain, "menu_blockchain")]:
        save_menu(menu, name)


def capture_reference_dialogs(window):
    from jal.widgets.reference_dialogs import TagsListDialog, CategoryListDialog, PeerListDialog, ResidenceDialog
    from jal.widgets.account_dialog import AccountListDialog
    from jal.widgets.assets_dialogs import SymbolListDialog, QuotesListDialog
    dialogs = [(AccountListDialog, "dlg_accounts", (860, 420)),
               (CategoryListDialog, "dlg_categories", (620, 540)),
               (TagsListDialog, "dlg_tags", (520, 280)),
               (PeerListDialog, "dlg_peers", (620, 400)),
               (SymbolListDialog, "dlg_assets", (1000, 420)),
               (QuotesListDialog, "dlg_quotes", (760, 400)),
               (ResidenceDialog, "dlg_residence", (700, 300))]
    for dialog_class, name, size in dialogs:
        dialog = dialog_class(window)
        dialog.resize(*size)
        dialog.show()
        if getattr(dialog, "tree_view", False):
            dialog.ui.TreeView.expandAll()
        QApplication.processEvents()
        save(dialog, name)
        dialog.close()


def capture_reports(window):
    reports = [("PortfolioReportWindow", "report_portfolio", None, (1120, 420)),
               ("IncomeSpendingReportWindow", "report_income_spending", None, (1340, 740)),
               ("DealsReportWindow", "report_deals", 4, (1240, 250)),
               ("DepositsReportWindow", "report_deposits", None, (1120, 330)),
               ("NetWorthReportWindow", "report_net_worth", None, (1180, 680)),
               ("WhatChangedReportWindow", "report_what_changed", None, (1180, 680)),
               ("ReturnsReportWindow", "report_returns", None, (1180, 600)),
               ("AssetsPaymentsReportWindow", "report_payments", 4, (1120, 260)),
               ("CategoryReportWindow", "report_by_category", None, (1120, 420)),
               ("TagReportWindow", "report_by_tag", None, (1120, 420)),
               ("UnsettledTransfersReportWindow", "report_unsettled", None, (1400, 320)),
               ("StakingReportWindow", "report_staking", None, (1120, 260))]
    for window_class, name, account_id, size in reports:
        found = [x for x in window.reports.items if x['window_class'] == window_class]
        if not found:
            print("!! report not found:", window_class)
            continue
        module = found[0]['module']
        report = getattr(module, found[0]['window_class'])(window.reports)
        window.ui.windowArea.addWindow(report, floating=True, size=size)
        # The three 'operations by ...' reports show nothing until they are told what to look for
        from jal.db.db import JalDB
        selectors = {
            "ReportCategoryEdit": ("SELECT id FROM categories WHERE name='Groceries'", None),
            "ReportPeerEdit": ("SELECT id FROM agents WHERE name='Sonnenmarkt'", None),
            "ReportTagEdit": ("SELECT id FROM tags WHERE tag='Holiday'", None)}
        for editor_name, (query, _) in selectors.items():
            editor = getattr(report.ui, editor_name, None)
            if editor is not None:
                editor.selected_id = JalDB._read(query)
                report.updateReport()
        if account_id is not None:
            if hasattr(report.ui, "ReportAccountEdit"):
                report.ui.ReportAccountEdit.selected_id = account_id
                report.ui.ReportAccountEdit.changed.emit()
        for range_name in ("ReportRange", "DateRange"):
            if hasattr(report.ui, range_name):
                set_range(getattr(report.ui, range_name), "2025-01-01", "2026-08-31")
        # The focus starts in the date editor, where it paints a selection over the date - move it to the table
        for view_name in ("ReportTreeView", "ReportTableView", "PortfolioTreeView"):
            view = getattr(report.ui, view_name, None)
            if view is not None:
                view.setFocus()
                break
        QApplication.processEvents()
        # A report with a master/detail layout shows nothing below until a row above is picked
        for view_name in ("ReportTableView", "ReportTreeView"):
            view = getattr(report.ui, view_name, None)
            if view is not None and hasattr(report.ui, "DetailsTableView"):
                view.selectRow(0)
                QApplication.processEvents()
        save(report, name)
        if window_class == "IncomeSpendingReportWindow":
            report.ui.ChartCombo.setCurrentIndex(1)
            QApplication.processEvents()
            save(report, "report_spending_years")
            report.ui.ChartCombo.setCurrentIndex(0)
        if window_class == "ReturnsReportWindow":
            report.ui.DepositSpin.setValue(3)
            QApplication.processEvents()
            save(report, "report_returns_deposit")
            report.ui.DepositSpin.setValue(0)
            report.ui.ShowCombo.setCurrentIndex(1)
            report.ui.StepsButton.click()
            QApplication.processEvents()
            save(report, "report_returns_steps")
        report.close()


def capture_edit_dialogs(window):
    from jal.widgets.account_dialog import AccountDialog
    account = AccountDialog(window)
    account.setSelectedId(4)              # 'Northgate Trading'
    account.resize(560, 400)
    account.show()
    QApplication.processEvents()
    save(account, "dlg_account_edit")
    account.reject()

    from jal.db.db import JalDB
    wallet_id = JalDB._read("SELECT id FROM accounts WHERE name='Cold Wallet'")
    wallet = AccountDialog(window)
    wallet.setSelectedId(wallet_id)
    wallet.resize(560, 400)
    wallet.show()
    QApplication.processEvents()
    save(wallet, "dlg_account_wallet")
    wallet.reject()

    from jal.widgets.symbol_dialog import SymbolDialog
    symbol = SymbolDialog(window)
    symbol.setSelectedId(4)               # the 'ACME' listing
    symbol.show()
    QApplication.processEvents()
    save(symbol, "dlg_asset_edit")
    symbol.reject()


# The tax report dialog of each country, its form file ticked so that the file's options read as enabled
def capture_tax_forms(window):
    from jal.widgets.tax_widget import TaxWidget
    for country, name in (('pt', "tax_forms_pt"), ('ru', "tax_forms_ru")):
        widget = TaxWidget(window.ui.windowArea)
        widget.ui.Year.setValue(2025)
        widget.ui.Country.setCurrentIndex(widget.ui.Country.findData(country))
        widget.ui.FormGroup.setChecked(True)
        widget.show()
        QApplication.processEvents()
        widget.resize(720, widget.sizeHint().height())
        QApplication.processEvents()
        save(widget, name)
        widget.close()


def capture_tax_windows(window):
    from jal.widgets.tax_widget import MoneyFlowWidget
    capture_tax_forms(window)
    capture_tax_treatment(window)
    flow = MoneyFlowWidget(window.ui.windowArea)
    flow.resize(720, 200)
    flow.show()
    QApplication.processEvents()
    save(flow, "tax_money_flow")
    flow.close()


# The tax treatment dialog on the first ACME dividend, with a decision for Russia filled in and cancelled, not saved
def capture_tax_treatment(window):
    from jal.db.db import JalDB
    from jal.db.operations import LedgerTransaction, AssetPayment
    from jal.widgets.tax_override_dialog import TaxOverrideDialog
    oid = JalDB._read("SELECT oid FROM asset_payments WHERE type=:dividend ORDER BY timestamp LIMIT 1",
                      [(":dividend", AssetPayment.Dividend)])
    dialog = TaxOverrideDialog(LedgerTransaction.AssetPayment, oid, window)
    decision, _, note = dialog._rows['ru']
    decision.setCurrentIndex(3)   # No tax treaty
    note.setText("Withheld at 30 %: the broker lost its treaty status")
    dialog.adjustSize()
    dialog.show()
    QApplication.processEvents()
    save(dialog, "dlg_tax_treatment")
    dialog.reject()


# The position details window is opened from the portfolio report, on the row of one position.
def capture_position_windows(window):
    from jal.widgets.position_details import PositionDetails
    from jal.db.helpers import now_ts
    details = PositionDetails(4, 4, 2, now_ts())     # ACME held on the trading account, priced in USD
    window.ui.windowArea.addWindow(details, floating=True, size=(1100, 560))   # as holdings_menu opens it
    QApplication.processEvents()
    save(details, "position_details")
    details.close()


# The demo's WLDX is half in the 'Retirement' portfolio: the holdings by portfolio, its lots and the review list
def capture_portfolios(window):
    from jal.db.db import JalDB
    from jal.db.helpers import now_ts
    from jal.reports.portfolio import PortfolioReportWindow
    from jal.reports.portfolio_review import PortfolioReviewReportWindow
    from jal.widgets.position_details import PositionDetails
    report = PortfolioReportWindow(window.reports)
    window.ui.windowArea.addWindow(report, floating=True, size=(1120, 420))
    report.ui.GroupCombo.setCurrentIndex(report.ui.GroupCombo.findData("portfolio_id;account_id"))
    report.ui.PortfolioTreeView.expandAll()
    report.ui.PortfolioTreeView.setFocus()
    QApplication.processEvents()
    save(report, "report_portfolio_by_portfolio")
    report.close()
    wldx = JalDB._read("SELECT asset_id FROM asset_symbol WHERE symbol='WLDX'")
    details = PositionDetails(4, wldx, 2, now_ts())
    window.ui.windowArea.addWindow(details, floating=True, size=(1100, 560))
    details.resize(1300, 560)
    details.ui.PositionDetailsSplitter.setSizes([900, 400])   # room for the Portfolio column, the last one
    QApplication.processEvents()
    save(details, "position_details_portfolio")
    details.close()
    review = PortfolioReviewReportWindow(window.reports)
    window.ui.windowArea.addWindow(review, floating=True, size=(1120, 480))
    review.ui.ReportTableView.selectRow(0)
    QApplication.processEvents()
    save(review, "report_portfolio_review")
    review.close()


def capture_deposit_dialogs(window):
    from jal.widgets.deposit_dialogs import NewDepositDialog, DepositInterestDialog
    from jal.db.deposit import JalDepositBox
    from jal.db.db import JalDB
    new_deposit = NewDepositDialog(window)
    new_deposit.show()
    QApplication.processEvents()
    save(new_deposit, "dlg_deposit_new")
    new_deposit.reject()

    box_id = JalDB._read("SELECT id FROM accounts WHERE name='Isarbank 12M Savings'")
    interest = DepositInterestDialog(JalDepositBox(box_id), window)
    interest.show()
    QApplication.processEvents()
    save(interest, "dlg_deposit_interest")
    interest.reject()


def capture_tax_corrections(window):
    from decimal import Decimal
    from jal.widgets.tax_payments_dialog import TaxPaymentsDialog
    record = lambda day, amount, action: {'timestamp': to_ts(day), 'reported': to_ts("2026-02-02"),
                                          'amount': Decimal(amount), 'action_id': action}
    reason = "no single payment of that day to fall back on"
    rows = [{'records': [record("2026-02-02", '2.70', '4417'), record("2026-02-02", '-1.80', '4417')],
             'asset': "ACME (US0000000017)", 'reason': reason},
            {'records': [record("2026-02-02", '2.76', '5109'), record("2026-02-02", '-1.84', '5109')],
             'asset': "ACME (US0000000017)", 'reason': reason}]
    payment = lambda oid, day, amount, tax: {'id': oid, 'timestamp': to_ts(day), 'amount': Decimal(amount),
                                             'tax': Decimal(tax), 'number': '', 'description': "ACME quarterly dividend"}
    april, october = payment(1, "2025-04-11", '18.00', '2.70'), payment(2, "2025-10-10", '18.40', '2.76')
    dialog = TaxPaymentsDialog(rows, lambda row, picks: [[april], [october]][row], window)
    dialog.show()
    QApplication.processEvents()
    dialog._place()     # the first correction placed, the second one selected with its payment proposed
    QApplication.processEvents()
    save(dialog, "dlg_tax_corrections")
    dialog.reject()


def capture_dialogs(window):
    from jal.db.settings_registry import SettingsRegistry
    from jal.widgets.preferences_dialog import PreferencesDialog
    preferences = PreferencesDialog(window)
    preferences.show()
    QApplication.processEvents()
    save(preferences, "dlg_preferences")
    preferences.ui.PagesList.setCurrentRow(SettingsRegistry.pages().index("Currencies"))
    QApplication.processEvents()
    save(preferences, "dlg_preferences_currencies")
    preferences.ui.PagesList.setCurrentRow(SettingsRegistry.pages().index("Import"))
    QApplication.processEvents()
    save(preferences, "dlg_preferences_import")
    preferences.close()

    window.showAboutWindow()
    QApplication.processEvents()
    for child in window.children():
        if child.__class__.__name__ == "QMessageBox":
            child.adjustSize()
            QApplication.processEvents()
            save(child, "dlg_about")
            child.close()
            break

    from jal.widgets.rebuild_dialog import RebuildDialog
    rebuild = RebuildDialog(window, to_ts("2026-08-01"))
    rebuild.show()
    QApplication.processEvents()
    save(rebuild, "dlg_rebuild")
    rebuild.close()

    from jal.widgets.csv_export_dialog import CsvExportDialog
    from PySide6.QtWidgets import QDialogButtonBox
    export = CsvExportDialog(window)
    set_range(export.period, "2026-01-01", "2026-08-31")
    export.accounts.tree.topLevelItem(0).setCheckState(0, Qt.Unchecked)
    export.accounts.tree.topLevelItem(1).setExpanded(True)
    export.folder.setText("/home/user/JAL export")     # an invented folder, the button is on as if it was there
    export.buttons.button(QDialogButtonBox.Ok).setEnabled(True)
    export.resize(760, 420)
    export.show()
    QApplication.processEvents()
    save(export, "dlg_csv_export")
    export.close()

    from jal.net.downloader import QuotesUpdateDialog
    quotes = QuotesUpdateDialog(window)
    quotes.resize(330, 380)
    quotes.show()
    QApplication.processEvents()
    save(quotes, "dlg_update_quotes")
    quotes.close()



# The project README needs two pictures the manual has no use for: an account being edited over the account it
# belongs to, and the same for an asset over an investment account. Every other picture the README shows is one
# of the manual's own, referenced where it already lives.
def capture_readme(window, operations):
    from jal.widgets.account_dialog import AccountDialog
    from jal.widgets.assets_dialogs import SymbolListDialog

    operations.set_account(3)          # 'Everyday Card'
    set_range(operations.ui.DateRange, "2026-06-01", "2026-08-31")
    operations.ui.OperationsTableView.selectRow(0)
    account = AccountDialog(window)
    account.setSelectedId(3)
    account.resize(560, 400)
    account.show()
    save_over(window, account, "one_account_view", README_IMG_DIR)
    account.reject()

    operations.set_account(4)          # 'Northgate Trading'
    set_range(operations.ui.DateRange, "2025-01-01", "2026-08-31")
    operations.ui.OperationsTableView.selectRow(0)
    assets = SymbolListDialog(window)
    assets.resize(1000, 420)
    assets.show()
    save_over(window, assets, "stocks_and_investment_account", README_IMG_DIR, offset=(0.5, 0.75))
    assets.close()


# The inbox with invented receipts. What they need of the ledger is added here, so it goes after the other pictures.
def capture_receipts(window):
    from decimal import Decimal
    from jal.constants import AccountData
    from jal.data_import import receipt_codes, receipt_receive_dlg as receive_dlg
    from jal.data_import.receipt_ocr import SECOND_READING_SETTING
    from jal.data_import.receipt_queue import store_receipt
    from jal.data_import.receipt_ready_dlg import ReadyReceiptsDialog
    from jal.data_import.shop_receipt import ImportReceiptDialog, RECEIPT_INBOX_SETTING
    from jal.db.account import JalAccount
    from jal.db.db import JalDB
    from jal.db.peer import JalPeer
    from jal.db.settings import JalSettings
    folder = os.path.join(DEMO_DIR, "receipts")
    make_inbox(folder)
    receipt_codes.pyzbar = None
    JalSettings().setValue(SECOND_READING_SETTING, False)
    JalSettings().setValue(RECEIPT_INBOX_SETTING, folder)
    JalDB._exec("INSERT INTO account_data (account_id, datatype, value) VALUES (3, :type, '3092')",
                [(":type", AccountData.CardDigits)], commit=True)
    JalAccount.db_cache.update_data(JalAccount._load_account_data, (3,))
    groceries = JalDB._read("SELECT id FROM categories WHERE name='Groceries'")
    for nif, name, note, items in [("123456789", "Mercado do Largo", "Weekly shopping",
                                    ["PAO DE CENTEIO", "QUEIJO CURADO", "AZEITE 750ML", "VINHO TINTO"]),
                                   ("987654321", "Padaria Central", "Breakfast", ["CROISSANT", "CAFE EXPRESSO"])]:
        peer = JalPeer(data={'name': name}, search=True, create=True)
        store_receipt([{'name': x, 'amount': Decimal('-3'), 'category': groceries, 'tag': None, 'printed': x}
                       for x in items], to_ts("2026-08-21"), 3, peer.id(), f"NIF {nif}", f"{nif}:FS 1/1", note)
    receipt = ImportReceiptDialog(window)
    receipt.resize(1240, 660)
    receipt.show()
    while receipt._queue.work():
        pass
    ready = ReadyReceiptsDialog(receipt._ready_entries(), receipt)
    ready.resize(760, 220)
    ready.show()
    QApplication.processEvents()
    save(ready, "dlg_receipt_ready")
    ready.reject()
    receipt.ui.InboxList.setCurrentCell(0, 0)
    receipt.loadInboxReceipt()
    receipt.ui.InboxFolderLbl.setText("/home/user/receipts")     # an invented folder
    QApplication.processEvents()
    save(receipt, "dlg_receipt")
    receive_dlg.local_addresses = lambda: ["192.168.1.10"]       # an invented computer and an invented key
    receive_dlg.link_text = lambda addresses, *_: f"receiptscan:1:{addresses[0]}:48022:{'demo' * 10}key:demo-demo-demo"
    receipt.receiveFromPhone()
    QApplication.processEvents()
    save(receipt._receiver, "dlg_receipt_phone")
    receipt.close()


def main():
    prepare_environment()
    app = QApplication.instance() or QApplication([])
    from jal.db.db import JalDB, JalDBError
    error = JalDB().init_db()
    if error.code != JalDBError.NoError:
        raise RuntimeError(f"Demo database is not ready: {error.message}")
    assert_demo_database()

    from jal.widgets.main_window import MainWindow
    window = MainWindow(None)
    window.resize(*WINDOW_SIZE)
    window.show()
    QApplication.processEvents()
    operations = operations_window(window)
    operations.ui.OperationsTableView.setColumnWidth(0, 170)
    operations.ui.OperationsDetailsSplitter.setSizes([440, 260])
    QApplication.processEvents()

    capture_main_window(window, operations)
    capture_crypto_operations(operations)
    capture_operation_editors(window, operations)
    capture_menus(window)
    operations.set_account(2)
    set_range(operations.ui.DateRange, "2026-06-01", "2026-08-31")
    operations.ui.OperationsTableView.selectRow(0)
    QApplication.processEvents()
    capture_context_menu(lambda: operations.operation_context_menu(QPoint(20, 20)), "operation_context_menu")
    capture_context_menu(lambda: operations.balances_context_menu(QPoint(20, 20)), "balances_context_menu")
    capture_blank_editors(window, operations)
    capture_reference_dialogs(window)
    capture_reports(window)
    capture_edit_dialogs(window)
    capture_tax_windows(window)
    capture_position_windows(window)
    capture_portfolios(window)
    capture_deposit_dialogs(window)
    capture_tax_corrections(window)
    capture_dialogs(window)
    capture_readme(window, operations)
    capture_folded_accruals(operations)
    capture_receipts(window)
    window.close()


if __name__ == "__main__":
    main()
