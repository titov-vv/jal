from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QLabel, QTreeWidget, QTreeWidgetItem, QDialogButtonBox,
                               QMessageBox)
from jal.db.asset import JalAsset
from jal.db.helpers import localize_decimal, remove_exponent
from jal.db.operations import Transfer
from jal.widgets.cost_basis_box import CostBasisBox
from jal.db.display_format import ts2dt
from jal.widgets.leg_pairing import LegPairing, as_legs, as_pair, difference_text


# ----------------------------------------------------------------------------------------------------------------------
# Pairs the pending leg it is opened on with a leg of the other side, into the operation of its LegPairing.
# Candidates are ranked by the pairing; the ones it refuses sink to the bottom in italics, with the reason.
class LegPairDialog(QDialog):
    OID = Qt.UserRole

    def __init__(self, oid: int, parent=None):
        super().__init__(parent)
        self.changed = False    # the caller rebuilds the ledger on it - pairing writes real operations
        self._pairing = self.pairing()
        self.prepare()
        self._currency = JalAsset.get_base_currency()
        self.setWindowTitle(self.title())
        self.resize(820, 440)
        self._legs = {}
        for leg in Transfer.pending_legs():
            # Valued at its own moment, as a matching hint only - stored nowhere
            leg['value'] = leg['qty'] * leg['asset'].quote(leg['timestamp'], self._currency)[1]
            self._legs[leg['oid']] = leg
        self._anchor = self._legs.get(oid)
        layout = QVBoxLayout(self)
        self._prompt = QLabel(self.prompt(), self)
        self._prompt.setWordWrap(True)
        layout.addWidget(self._prompt)
        self._candidates = QTreeWidget(self)
        self._candidates.setHeaderLabels([self.tr("Date"), self.tr("Account"), self.tr("Qty"), self.tr("Asset"),
                                          JalAsset(self._currency).symbol(), self.tr("Difference")])
        self._candidates.setRootIsDecorated(False)
        self._candidates.setAlternatingRowColors(True)
        self._candidates.setAllColumnsShowFocus(True)
        self._candidates.setUniformRowHeights(True)
        self._candidates.setSelectionMode(QTreeWidget.SingleSelection)
        layout.addWidget(self._candidates)
        self._basis = CostBasisBox(self)
        self._basis.edited.connect(self._update_ok_button)
        layout.addWidget(self._basis)
        self._status = QLabel()
        self._status.setWordWrap(True)
        layout.addWidget(self._status)
        self._buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Close, self)
        self._buttons.button(QDialogButtonBox.Ok).setText(self.ok_text())
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        layout.addWidget(self._buttons)
        self._allowed = False
        self._fill()
        self._candidates.itemSelectionChanged.connect(self._selection_changed)
        self._selection_changed()

    # ------------------------------------------------------------------------------------------------------------------
    # What a subclass supplies
    def pairing(self) -> LegPairing:
        raise NotImplementedError

    def title(self) -> str:
        raise NotImplementedError

    def ok_text(self) -> str:
        raise NotImplementedError

    # The line above the list, describing the leg the user came from
    def prompt(self) -> str:
        raise NotImplementedError

    # Runs before the legs are read
    def prepare(self) -> None:
        pass

    # ------------------------------------------------------------------------------------------------------------------
    def anchor(self) -> dict:
        return self._anchor

    def marks(self, leg: dict) -> tuple:
        return self._pairing.marks(self._anchor, leg)

    # The anchor described as the start of a sentence the subclass finishes
    def anchor_text(self) -> str:
        return f"{remove_exponent(self._anchor['qty'])} {Transfer.leg_symbol(self._anchor)} " \
               + self._anchor['account'].name() + ", " + ts2dt(self._anchor['timestamp'])

    def _ranked(self) -> list:
        if self._anchor is None:
            return []
        opposite = Transfer.Incoming if self._anchor['opart'] == Transfer.Outgoing else Transfer.Outgoing
        candidates = [(leg, self._pairing.refusal(*as_pair(self._anchor, leg)))
                      for leg in self._legs.values() if leg['opart'] == opposite]
        return sorted(candidates, key=lambda x: (bool(x[1]), self._pairing.proximity(self._anchor, x[0]),
                                                 x[0]['oid']))

    def _fill(self) -> None:
        self._candidates.clear()
        for leg, refusal in self._ranked():
            item = QTreeWidgetItem([ts2dt(leg['timestamp']), leg['account'].name(),
                                    localize_decimal(remove_exponent(leg['qty'])), Transfer.leg_symbol(leg),
                                    localize_decimal(leg['value'], precision=2),
                                    difference_text(self._anchor, leg, self.tr("days"))])
            item.setData(0, self.OID, leg['oid'])
            notes, emphasize = self.marks(leg)
            if refusal:
                notes = [self.tr("Not usable here: ") + refusal] + notes
                emphasize = False
            item.setToolTip(0, '\n'.join(notes + self._description(leg)))
            if refusal or emphasize:
                font = item.font(0)
                font.setItalic(bool(refusal))
                font.setBold(bool(emphasize))
                for column in range(self._candidates.columnCount()):
                    item.setFont(column, font)
            for column in (2, 4):
                item.setTextAlignment(column, Qt.AlignRight | Qt.AlignVCenter)
            self._candidates.addTopLevelItem(item)
        for column in range(self._candidates.columnCount()):
            self._candidates.resizeColumnToContents(column)

    def _description(self, leg) -> list:
        parts = [self.tr("Reference: ") + leg['number'] if leg['number'] else '',
                 self.tr("Counterparty address: ") + leg['address'] if leg['address'] else '',
                 leg['note'] if leg['note'] else '']
        return [x for x in parts if x]

    def _selected_oid(self) -> int:
        items = self._candidates.selectedItems()
        return items[0].data(0, self.OID) if items else 0

    def _select(self, oid: int) -> None:
        for i in range(self._candidates.topLevelItemCount()):
            if self._candidates.topLevelItem(i).data(0, self.OID) == oid:
                self._candidates.setCurrentItem(self._candidates.topLevelItem(i))
                return

    def _selection_changed(self) -> None:
        oid = self._selected_oid()
        sent, arrived = as_legs(self._anchor, self._legs[oid]) if oid else (None, None)
        refusal = self._pairing.refusal(sent['oid'], arrived['oid']) if oid else ''
        if not oid:
            self._status.setText(self.tr("Choose the other half of the movement."))
        elif refusal:
            self._status.setText(self.tr("These two can't be one operation: ") + refusal)
        else:
            notes, _emphasize = self.marks(self._legs[oid])
            self._status.setText('\n'.join([self._pairing.result_text(sent, arrived)] + notes))
        self._allowed = bool(oid and not refusal)
        self._basis.set_pair(sent, arrived,
                             self._allowed and self._pairing.needs_basis(sent['oid'], arrived['oid']))
        self._update_ok_button()

    def _update_ok_button(self) -> None:
        self._buttons.button(QDialogButtonBox.Ok).setEnabled(self._allowed and not self._basis.missing())

    def accept(self):
        oid = self._selected_oid()
        if not oid:
            return
        sent, arrived = as_legs(self._anchor, self._legs[oid])
        basis = self._basis.value()
        if not self._pairing.confirm(self, sent, arrived, basis):
            return
        refusal = self._pairing.commit(sent['oid'], arrived['oid'], basis)
        if refusal:
            QMessageBox().warning(self, self.tr("Legs are not paired"), refusal)
            return
        self.changed = True
        super().accept()
