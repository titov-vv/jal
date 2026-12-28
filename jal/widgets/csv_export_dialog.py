import logging
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QMessageBox

from jal.constants import AccountStatus, PredefinedAgents
from jal.data_export.csv_export import CsvExport
from jal.db.account import JalAccount
from jal.db.asset import JalAsset
from jal.db.peer import JalPeer
from jal.db.settings import FolderFor, JalSettings
from jal.widgets.custom.check_tree import CheckTree
from jal.widgets.custom.date_range_selector import DateRangeSelector
from jal.widgets.preferences_dialog import FolderSelectorWidget


# ----------------------------------------------------------------------------------------------------------------------
# Asks for the accounts, the period and the folder, and writes the CSV files there
class CsvExportDialog(QDialog):
    MAX_DETAILS_WIDTH = 160

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Export to CSV files"))
        layout = QFormLayout(self)

        self.period = DateRangeSelector(self)
        self.period.setConfig('all;this_year;last_year;YTD;QTD')
        self.period.layout.addStretch(1)
        layout.addRow(self.tr("Period"), self.period)
        self.search = QLineEdit(self)
        self.search.setPlaceholderText(self.tr("Search"))
        self.search.setClearButtonEnabled(True)
        layout.addRow(self.tr("Accounts"), self.search)
        self.accounts = CheckTree(self.tr("All shown accounts"),
                                  [self.tr("Name"), self.tr("Currency"), self.tr("Account #"),
                                   self.tr("Bank/Broker"), self.tr("Status")], self._account_groups(), self)
        tree = self.accounts.tree
        for column in range(1, tree.columnCount()):   # a few long numbers would push the rest out of sight
            tree.setColumnWidth(column, min(tree.columnWidth(column), self.MAX_DETAILS_WIDTH))
        layout.addRow(self.accounts)
        self.selected = QLabel(self)
        layout.addRow(self.selected)
        self.folder = FolderSelectorWidget(self)
        self.folder.setText(JalSettings().getRecentFolder(FolderFor.Export))
        layout.addRow(self.tr("Folder"), self.folder)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        self.buttons.button(QDialogButtonBox.Ok).setText(self.tr("Export"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addRow(self.buttons)

        self.search.textChanged.connect(self.accounts.filter)
        self.accounts.changed.connect(self._update_state)
        self.folder.name.textChanged.connect(self._update_state)
        self.resize(880, 600)
        self._update_state()

    # Accounts by type. Closed ones and the boxes of deposits and stakes are listed too: money that went there would be
    # lost otherwise.
    @staticmethod
    def _account_groups() -> list:
        groups = {}
        accounts = JalAccount.get_all_accounts(min_status=AccountStatus.Closed, include_hidden=True)
        for account in sorted(accounts, key=lambda x: (x.account_type(), x.name().casefold())):
            organization = account.organization()
            details = [account.name(), JalAsset(account.currency()).symbol(), account.number(),
                       JalPeer(organization).name() if organization != PredefinedAgents.Empty else '',
                       AccountStatus().get_name(account.status())]
            groups.setdefault(account.type_name(), []).append((account.id(), details))
        return list(groups.items())

    def _folder(self) -> str:
        return os.path.expanduser(self.folder.text().strip())

    def _update_state(self):
        selected = len(self.accounts.selected_ids())
        self.selected.setText(self.tr("Selected accounts: ") + f"{selected} / {self.accounts.count()}")
        folder = self._folder()
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(selected > 0 and os.path.isabs(folder)
                                                            and os.path.isdir(folder))

    def accept(self):
        folder = self._folder()
        export = CsvExport(self.accounts.selected_ids(), *self.period.getRange())
        refusal = export.refusal()
        if refusal:
            QMessageBox.warning(self, self.windowTitle(), refusal, QMessageBox.Ok)
            return
        existing = export.existing_files(folder)
        if existing and QMessageBox.question(self, self.windowTitle(),
                                             self.tr("The folder has these files already, replace them?") + "\n\n"
                                             + "\n".join(existing),
                                             QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            export.save(folder)
            error = ''
        except OSError as e:
            error = str(e)
        finally:
            QApplication.restoreOverrideCursor()
        if error:
            QMessageBox.warning(self, self.windowTitle(), self.tr("Can't write the files: ") + error, QMessageBox.Ok)
            return
        JalSettings().setRecentFolder(FolderFor.Export, folder)
        logging.info(self.tr("CSV files were saved to folder ") + f"'{folder}'")
        super().accept()
