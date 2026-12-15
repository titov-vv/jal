from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QInputDialog
from jal.constants import AssetLocation
from jal.data_import.statement import Statement, ImportQuestions
from jal.widgets.token_select import SelectTokenActionDialog
from jal.widgets.import_account_dialog import ImportAccountDialog
from jal.widgets.card_import_dialog import CardImportDialog
from jal.widgets.tax_payments_dialog import TaxPaymentsDialog


# ----------------------------------------------------------------------------------------------------------------------
# Asks the questions of an import with dialogs
class ImportDialogs(ImportQuestions):
    def ask_older_statement(self, title: str, text: str) -> bool:
        return QMessageBox().warning(None, title, text, QMessageBox.Yes, QMessageBox.No) == QMessageBox.Yes

    def ask_same_security(self, title: str, text: str) -> bool:
        return QMessageBox().question(None, title, text, QMessageBox.Yes, QMessageBox.No) == QMessageBox.Yes

    def ask_rename(self, title: str, text: str) -> bool:
        return QMessageBox().question(None, title, text, QMessageBox.Yes, QMessageBox.No) == QMessageBox.Yes

    def ask_token_action(self, name: str, ticker: str, chain: str, address: str, options: list, suggested: int,
                         cross_chain: set, occupied: set) -> tuple:
        dialog = SelectTokenActionDialog(name, ticker, chain, address, options, suggested=suggested,
                                         cross_chain=cross_chain, occupied=occupied)
        if dialog.exec() != QDialog.Accepted:
            return Statement.TOKEN_CREATE_NEW, 0   # closing the dialog never silently merges or discards
        mapping = {SelectTokenActionDialog.Merge: Statement.TOKEN_MERGE,
                   SelectTokenActionDialog.CreateNew: Statement.TOKEN_CREATE_NEW,
                   SelectTokenActionDialog.Discard: Statement.TOKEN_DISCARD}
        return mapping[dialog.action], dialog.target_asset_id

    def ask_import_account(self, identity: int, text: str, box: bool) -> int:
        dialog = ImportAccountDialog(text, box, QApplication.activeWindow())
        return dialog.account_id() if dialog.exec() else 0

    def ask_venue(self, title: str, text: str, venues: list, names: list) -> int:
        name, accepted = QInputDialog.getItem(None, title, text, names, 0, False)
        return venues[names.index(name)] if accepted and name in names[:-1] else AssetLocation.UNDEFINED

    def ask_venue_fill(self, title: str, text: str) -> bool:
        return QMessageBox().question(None, title, text, QMessageBox.Yes, QMessageBox.No) == QMessageBox.Yes

    def ask_card_decisions(self, title: str, rows: list, proposal: list):
        dialog = CardImportDialog(rows, proposal, QApplication.activeWindow(), title=title)
        return dialog.decisions() if dialog.exec() else None

    def ask_tax_payments(self, rows: list, offers):
        dialog = TaxPaymentsDialog(rows, offers, QApplication.activeWindow())
        return dialog.picks() if dialog.exec() else None
