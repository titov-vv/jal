from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QDialogButtonBox
from jal.constants import PredefinedAccountType
from jal.db.common_models import AccountListModel
from jal.widgets.reference_dialogs import AccountListDialog
from jal.widgets.reference_selector import ReferenceSelectorWidget


# ----------------------------------------------------------------------------------------------------------------------
# Asks which account a statement product goes into when no account is marked with its import ID yet.
# 'box' narrows the choice to deposit boxes, which every other account picker hides.
class ImportAccountDialog(QDialog):
    def __init__(self, text: str, box: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Choose an account"))
        layout = QVBoxLayout(self)
        label = QLabel(text, self)
        label.setWordWrap(True)
        layout.addWidget(label)
        self._account = ReferenceSelectorWidget(self)
        dialog_args = {'include_hidden': box}
        if box:   # the filter of the "..." list has to survive its re-filtering, see TransferAssignDialog
            dialog_args.update(filter_field="accounts.account_type", filter_value=PredefinedAccountType.Deposit)
        self._account.setup_selector(AccountListModel, AccountListDialog, self,
                                     model_args={'include_hidden': box}, dialog_args=dialog_args)
        if box:
            box_only = f"accounts.account_type={PredefinedAccountType.Deposit}"
            self._account.model().setFilter(box_only)
            self._account.model().completion_model.setFilter(box_only)
        layout.addWidget(self._account)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setMinimumWidth(480)

    def account_id(self) -> int:
        return self._account.selected_id
