from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QTreeWidget, QTreeWidgetItem, QSplitter,
                               QWidget, QPushButton, QDialogButtonBox)
from jal.db.helpers import localize_decimal, remove_exponent
from jal.widgets.helpers import ts2d


# ----------------------------------------------------------------------------------------------------------------------
# Tax corrections of a statement that found no payment on the left, the payments the selected one may take on the
# right. 'offers(row, picks)' gives those payments with the other rows placed as 'picks' {row: payment id}.
# A placed row is greyed out; undoing it also undoes the placed rows that don't fit without it.
class TaxPaymentsDialog(QDialog):
    ROW = Qt.UserRole
    ASSET, DATE, REPORTED, TAX, ACTION, PAYMENT = range(6)       # columns of the corrections
    P_DATE, P_AMOUNT, P_TAX, P_ACTION, P_NOTE = range(5)        # columns of the payments

    def __init__(self, rows: list, offers, parent=None):
        super().__init__(parent)
        self._rows = rows
        self._offers = offers
        self._picks = {}        # row -> payment id
        self._payments = {}     # payment id -> payment, of every payment shown so far
        self.setWindowTitle(self.tr("Withholding tax corrections"))
        self.resize(1100, 480)
        layout = QVBoxLayout(self)
        prompt = QLabel(self.tr("The statement corrects withholding tax of payments it doesn't identify. Choose the "
                                "payment for each correction. A correction left without one stops the import."), self)
        prompt.setWordWrap(True)
        layout.addWidget(prompt)
        splitter = QSplitter(Qt.Horizontal, self)
        self._corrections = self._pane(splitter, self.tr("Corrections"),
                                       [self.tr("Asset"), self.tr("Date"), self.tr("Reported"), self.tr("Tax"),
                                        self.tr("Action ID"), self.tr("Payment")])
        self._undo_button = QPushButton(self.tr("Undo"), self._corrections.parentWidget())
        self._corrections.parentWidget().layout().addWidget(self._undo_button)
        self._candidates = self._pane(splitter, self.tr("Payments"),
                                      [self.tr("Date"), self.tr("Amount"), self.tr("Tax"), self.tr("Action ID"),
                                       self.tr("Note")])
        self._place_button = QPushButton(self.tr("Place"), self._candidates.parentWidget())
        self._candidates.parentWidget().layout().addWidget(self._place_button)
        layout.addWidget(splitter)
        self._status = QLabel(self)
        self._status.setWordWrap(True)
        layout.addWidget(self._status)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._corrections.itemSelectionChanged.connect(self._fill_payments)
        self._candidates.itemSelectionChanged.connect(self._update_buttons)
        self._candidates.itemDoubleClicked.connect(self._place)
        self._place_button.clicked.connect(self._place)
        self._undo_button.clicked.connect(self._undo)
        self._fill_corrections()
        self._select_row(self._next_open_row(-1))

    # The chosen payment id or None for each row
    def picks(self) -> list:
        return [self._picks.get(i) for i in range(len(self._rows))]

    def _pane(self, splitter, title: str, headers: list) -> QTreeWidget:
        pane = QWidget(splitter)
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel(title, pane))
        tree = QTreeWidget(pane)
        tree.setHeaderLabels(headers)
        tree.setRootIsDecorated(False)
        tree.setAlternatingRowColors(True)
        tree.setAllColumnsShowFocus(True)
        tree.setUniformRowHeights(True)
        tree.setSelectionMode(QTreeWidget.SingleSelection)
        layout.addWidget(tree)
        return tree

    @staticmethod
    def _number(value) -> str:
        return localize_decimal(remove_exponent(value))

    # A tax record: '+' marks tax given back
    @staticmethod
    def _amount(value) -> str:
        return ('+' if value > 0 else '') + localize_decimal(remove_exponent(value))

    def _others(self, row: int) -> dict:
        return {k: v for k, v in self._picks.items() if k != row}

    def _offered(self, row: int) -> list:
        offered = self._offers(row, self._others(row))
        self._payments.update({x['id']: x for x in offered})
        return offered

    def _fill_corrections(self) -> None:
        selected = self._selected_row()
        self._corrections.clear()
        disabled = self.palette().color(QPalette.Disabled, QPalette.Text)
        for i, row in enumerate(self._rows):
            records = row['records']
            placed = self._payments.get(self._picks.get(i))
            item = QTreeWidgetItem([row['asset'], ts2d(records[0]['timestamp']), ts2d(records[0]['reported']),
                                    ", ".join(self._amount(x['amount']) for x in records),
                                    records[0].get('action_id') or '-',
                                    f"{ts2d(placed['timestamp'])} {self._number(placed['amount'])}" if placed else ''])
            item.setData(0, self.ROW, i)
            item.setTextAlignment(self.TAX, Qt.AlignRight | Qt.AlignVCenter)
            notes = [self.tr("Not matched: ") + row['reason'],
                     self.tr("A positive tax is given back, a negative one is charged.")]
            for column in range(self._corrections.columnCount()):
                item.setToolTip(column, "\n".join(notes))
                if placed:
                    item.setForeground(column, disabled)
            if not placed and not self._offered(i):
                font = item.font(0)
                font.setItalic(True)
                for column in range(self._corrections.columnCount()):
                    item.setFont(column, font)
            self._corrections.addTopLevelItem(item)
        for column in range(self._corrections.columnCount()):
            self._corrections.resizeColumnToContents(column)
        self._select_row(selected)
        placed = len(self._picks)
        status = self.tr("Placed: ") + f"{placed} / {len(self._rows)}."
        if placed < len(self._rows):
            status += " " + self.tr("A correction left without a payment stops the import.")
        self._status.setText(status)

    def _fill_payments(self) -> None:
        self._candidates.clear()
        row = self._selected_row()
        if row is not None:
            placed = self._picks.get(row)
            payments = [self._payments[placed]] if placed is not None else self._offered(row)
            for payment in payments:
                item = QTreeWidgetItem([ts2d(payment['timestamp']), self._number(payment['amount']),
                                        self._number(payment.get('tax', 0)), payment.get('number') or '-',
                                        payment.get('description') or ''])
                item.setData(0, self.ROW, payment['id'])
                for column in (self.P_AMOUNT, self.P_TAX):
                    item.setTextAlignment(column, Qt.AlignRight | Qt.AlignVCenter)
                self._candidates.addTopLevelItem(item)
            for column in range(self._candidates.columnCount()):
                self._candidates.resizeColumnToContents(column)
            if len(payments) == 1:      # the only one is proposed; it still takes Place to choose it
                self._candidates.setCurrentItem(self._candidates.topLevelItem(0))
        self._update_buttons()

    def _update_buttons(self) -> None:
        row = self._selected_row()
        placed = row is not None and row in self._picks
        self._place_button.setEnabled(row is not None and not placed and self._selected_payment() is not None)
        self._undo_button.setEnabled(placed)

    def _selected_row(self):
        items = self._corrections.selectedItems()
        return items[0].data(0, self.ROW) if items else None

    def _selected_payment(self):
        items = self._candidates.selectedItems()
        return items[0].data(0, self.ROW) if items else None

    def _select_row(self, row) -> None:
        for i in range(self._corrections.topLevelItemCount()):
            if self._corrections.topLevelItem(i).data(0, self.ROW) == row:
                self._corrections.setCurrentItem(self._corrections.topLevelItem(i))
                return
        self._fill_payments()

    # The first row after the given one that is not placed yet, the given one if there is none
    def _next_open_row(self, row: int):
        following = [i for i in range(len(self._rows)) if i > row] + [i for i in range(len(self._rows)) if i <= row]
        return next((i for i in following if i not in self._picks), row if row >= 0 else None)

    def _place(self) -> None:
        row, payment = self._selected_row(), self._selected_payment()
        if row is None or payment is None or row in self._picks:
            return
        self._picks[row] = payment
        self._fill_corrections()
        self._select_row(self._next_open_row(row))

    def _undo(self) -> None:
        row = self._selected_row()
        if row not in self._picks:
            return
        del self._picks[row]
        dropped = True
        while dropped:      # a correction placed after this one may fit only on top of it
            dropped = False
            for other, payment in list(self._picks.items()):
                if payment not in [x['id'] for x in self._offers(other, self._others(other))]:
                    del self._picks[other]
                    dropped = True
        self._fill_corrections()
        self._select_row(row)
