from collections import Counter
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QDialog, QDialogButtonBox, QHeaderView, QLabel, QTableWidget, \
    QTableWidgetItem, QVBoxLayout
from jal.db.account import JalAccount
from jal.db.category import JalCategory
from jal.db.display_format import ts2dt
from jal.db.helpers import localize_decimal
from jal.db.peer import JalPeer


# ----------------------------------------------------------------------------------------------------------------------
# Shows the receipts that may be added without a look at their lines, for the user to say which of them are
class ReadyReceiptsDialog(QDialog):
    # 'entries' are InboxEntry
    def __init__(self, entries: list, parent=None):
        super().__init__(parent)
        self._entries = entries
        self.setWindowTitle(self.tr("Add receipts"))
        self.table = QTableWidget(len(entries), 7, self)
        self.table.setHorizontalHeaderLabels([self.tr("Date"), self.tr("Shop"), self.tr("Note"), self.tr("Account"),
                                              self.tr("Total"), self.tr("Lines"), self.tr("Categories")])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        for row, entry in enumerate(entries):
            spent = Counter()
            for x in entry.lines:
                spent[x['category']] += x['amount']
            categories = ", ".join(f"{JalCategory(category).name()} {localize_decimal(-amount, 2)}"
                                   for category, amount in sorted(spent.items(), key=lambda x: x[1]))
            texts = [ts2dt(entry.timestamp), JalPeer(entry.peer_id).name(), entry.note,
                     JalAccount(entry.account_id).name(), localize_decimal(-entry.content.total(), 2),
                     str(len(entry.lines)), categories]
            for column, text in enumerate(texts):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if column == 0:
                    item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                    item.setCheckState(Qt.Checked)
                if column in (4, 5):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(row, column, item)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        self.buttons.button(QDialogButtonBox.Ok).setText(self.tr("Add"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        text = self.tr("These receipts are proven by their fiscal codes, and their accounts, shops and categories are "
                       "known. The checked ones are added to the ledger:")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(text, self))
        layout.addWidget(self.table)
        layout.addWidget(self.buttons)
        self.resize(900, 400)

    def chosen(self) -> list:
        return [x for i, x in enumerate(self._entries) if self.table.item(i, 0).checkState() == Qt.Checked]
