from decimal import Decimal
from PySide6.QtCore import Signal, QEvent
from PySide6.QtWidgets import QGroupBox, QGridLayout, QLabel
from jal.db.asset import JalAsset
from jal.db.helpers import localize_decimal, delocalize_decimal
from jal.db.transfer_settlement import TransferSettlement
from jal.widgets.custom.amount_edit import AmountEdit
from jal.widgets.transfer_assign_dialog import show_rate


# ----------------------------------------------------------------------------------------------------------------------
# What a matched asset cost, asked for a pair across account currencies; prefilled from the send, kept once typed
class CostBasisBox(QGroupBox):
    edited = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle(self.tr("Cost basis"))
        self._settlement = TransferSettlement()
        layout = QGridLayout(self)
        self._paid_label = QLabel()
        layout.addWidget(self._paid_label, 0, 0, 1, 3)
        self._rate_label = QLabel()
        self._rate_label.setWordWrap(True)
        layout.addWidget(self._rate_label, 1, 0, 1, 3)
        layout.addWidget(QLabel(self.tr("Cost basis to record:")), 2, 0)
        self._basis = AmountEdit(self)
        self._basis.textEdited.connect(self._typed)
        layout.addWidget(self._basis, 2, 1)
        self._currency = QLabel()
        layout.addWidget(self._currency, 2, 2)
        layout.setColumnStretch(1, 1)
        self._shown = False     # kept here: a widget of a window not shown yet reports itself invisible
        self._pair = None       # (sent, arrived) records the field was filled for
        self._oids = None
        self._user_typed = False
        self.setVisible(False)

    # Shows the box for a pair that needs a basis stated, hides it otherwise
    def set_pair(self, sent, arrived, needed: bool) -> None:
        oids = (sent['oid'], arrived['oid']) if sent and arrived else None
        if oids != self._oids:
            self._user_typed = False    # a number typed for one pair says nothing about another
        self._oids = oids
        self._pair = (sent, arrived) if oids else None
        self._shown = bool(oids and needed)
        self.setVisible(self._shown)
        if self._shown:
            self._fill()

    def shown(self) -> bool:
        return self._shown

    def missing(self) -> bool:
        return self._shown and not self._basis.text().strip()

    # The basis to record, or None when the pair needs none
    def value(self):
        return delocalize_decimal(self._basis.text()) if self._shown else None

    def _fill(self) -> None:
        sent, arrived = self._pair
        source, destination = sent['account'], arrived['account']
        self._currency.setText(JalAsset(destination.currency()).symbol())
        basis = self._settlement.sent_basis(sent['oid'], destination.currency())
        if basis is None:
            self._paid_label.setText(self.tr("The ledger hasn't reached this send yet, so what it cost isn't known."))
            self._rate_label.setText('')
            self._offer(Decimal('0'), False)
            return
        paid = localize_decimal(basis['basis'], precision=2) + ' ' + JalAsset(basis['currency']).symbol()
        self._paid_label.setText(self.tr("{} paid {} for it, over {} lot(s).").format(source.name(), paid,
                                                                                      basis['lots']))
        show_rate(self._rate_label, basis['currency'], destination.currency(), basis['rate'],
                  basis['rate_timestamp'], sent['timestamp'])
        self._offer(basis['value'], basis['complete'])

    def _offer(self, value: Decimal, usable: bool) -> None:
        if not self._user_typed:
            self._basis.setText(localize_decimal(value, precision=2) if usable else '')

    def _typed(self, _text: str) -> None:
        self._user_typed = True
        self.edited.emit()

    # The rate line is painted with a palette-derived color, so a theme switch redoes it
    def changeEvent(self, event):
        if event.type() == QEvent.ApplicationPaletteChange and self._shown:
            self._fill()
        super().changeEvent(event)
