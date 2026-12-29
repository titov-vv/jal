from functools import partial

from PySide6.QtCore import Qt, Slot, QObject, QModelIndex, QEvent
from PySide6.QtWidgets import QDialog, QMenu, QMessageBox
from jal.ui.reports.ui_unsettled_transfers_report import Ui_UnsettledTransfersWidget
from jal.reports.reports import Reports, ReportSection
from jal.db.bridge_matcher import BridgeMatcher
from jal.db.clock import now_dt
from jal.db.asset import JalAsset
from jal.db.operations import Transfer
from jal.models.pending_transfers_model import PendingTransfersModel
from jal.db.transfer_settlement import TransferSettlement
from jal.widgets.bridge_match_dialog import BridgeMatchDialog
from jal.widgets.leg_pairing import (TransferPairing, SwapPairing, BridgePairing, RefundPairing, HalfBridgePairing,
                                     same_transaction)
from jal.widgets.mdi import MdiWidget
from jal.widgets.transfer_assign_dialog import TransferAssignDialog
from jal.widgets.transfer_payment_dialog import TransferPaymentDialog
from jal.widgets.delegates import set_grids_metrics

JAL_REPORT_CLASS = "UnsettledTransfersReport"


# ----------------------------------------------------------------------------------------------------------------------
# Lists the transfer legs that are still waiting for their counterpart. A transfer may be recorded knowing only one
# of its two ends ("money on the way"), which replaced guessing the other end at import time; this report is what
# keeps those legs from accumulating unnoticed, and it values the money that is in flight and therefore belongs to
# no account at all.
class UnsettledTransfersReport(QObject):
    def __init__(self):
        super().__init__()
        self.name = self.tr("&Unsettled transfers")
        self.window_class = "UnsettledTransfersReportWindow"
        self.section = ReportSection.Review


# ----------------------------------------------------------------------------------------------------------------------
# Sent legs on the left, arrived legs on the right. A leg selected on one side ranks the other against it; a leg
# selected on each side is a pair, which the buttons under the panels make one operation. Single-leg actions act on
# the leg selected last.
class UnsettledTransfersReportWindow(MdiWidget):
    def __init__(self, parent: Reports, settings: dict = None):
        super().__init__(parent.mdi_area())
        self.ui = Ui_UnsettledTransfersWidget()
        self.ui.setupUi(self)
        set_grids_metrics(self)
        self._parent = parent
        self.name = self.tr("Unsettled transfers")

        self.sent_model = PendingTransfersModel(self.ui.SentTreeView, Transfer.Outgoing)
        self.arrived_model = PendingTransfersModel(self.ui.ArrivedTreeView, Transfer.Incoming)
        for view, model in ((self.ui.SentTreeView, self.sent_model), (self.ui.ArrivedTreeView, self.arrived_model)):
            view.setModel(model)
            # A worklist is sorted by the question asked of it; the indicator starts at the model's own order
            view.setSortingEnabled(True)
            view.sortByColumn(model.fieldIndex('timestamp'), Qt.AscendingOrder)
            view.installEventFilter(self)
        self._active = self.ui.SentTreeView      # the panel the single-leg actions act on
        self._reranking = False
        # Each pair button and the operations it performs; a half-bridge completes through its own matcher
        self._pair_buttons = {
            self.ui.MatchButton: [TransferPairing()],
            self.ui.SwapButton: [SwapPairing(), HalfBridgePairing(BridgeMatcher.SWAP)],
            self.ui.BridgeButton: [BridgePairing(), HalfBridgePairing(BridgeMatcher.BRIDGE)],
            self.ui.RefundButton: [RefundPairing()]}
        self._pairings = [p for pairings in self._pair_buttons.values() for p in pairings]
        self._half_alone = False
        self._fits = {}          # pair button -> the pairing it would commit for the selected pair
        # Assign and Dust each act in two ways, chosen from their drop-downs
        assign_menu = QMenu(self.ui.AssignButton)
        self._assign_account = assign_menu.addAction(self.tr("An account..."), self.assignAccount)
        self._assign_box = assign_menu.addAction(self.tr("A staked position..."), self.assignStakingBox)
        self.ui.AssignButton.setMenu(assign_menu)
        dust_menu = QMenu(self.ui.DustButton)
        self._dust_one = dust_menu.addAction(self.tr("This arrival..."), self.writeOffAsDust)
        self._dust_all = dust_menu.addAction('', self.writeOffPoisoning)
        self.ui.DustButton.setMenu(dust_menu)
        self.ui.GroupCombo.addItem(self.tr("Nothing"), '')
        for field, name in self.sent_model.groupings():
            self.ui.GroupCombo.addItem(name, field)

        self.ui.ReportDate.setDate(now_dt().date())
        self.ui.ReportCurrencyCombo.setIndex(JalAsset.get_base_currency())

        self.connect_signals_and_slots()
        self.updateReport()

    def connect_signals_and_slots(self):
        self.ui.ReportDate.dateChanged.connect(self.updateReport)
        self.ui.ReportCurrencyCombo.changed.connect(self.updateReport)
        self.ui.BasisGapsCheck.stateChanged.connect(self.updateReport)
        self.ui.FilterEdit.textChanged.connect(self.updateReport)
        self.ui.GroupCombo.currentIndexChanged.connect(self.updateReport)
        self.ui.UnsolicitedCheck.stateChanged.connect(self.updateReport)
        self.ui.SettleButton.pressed.connect(self.settleAll)
        self.ui.PaymentButton.pressed.connect(self.convertToPayment)
        self.ui.LegendButton.pressed.connect(self.showLegend)
        for button in self._pair_buttons:
            button.pressed.connect(partial(self.pairSelected, button))
        self.ui.BasisBox.edited.connect(self.updateButtons)
        for view in (self.ui.SentTreeView, self.ui.ArrivedTreeView):
            view.selectionModel().selectionChanged.connect(partial(self.onSelectionChanged, view))
        self.ui.SaveButton.pressed.connect(self.saveReport)

    # Called by the main window after every ledger rebuild: the legs under the report may have changed anywhere
    def refresh(self):
        self.updateReport(reload=True)

    # 'reload' re-reads the legs under unchanged parameters (see _settled)
    @Slot()
    def updateReport(self, reload: bool = False):
        grouping = self.ui.GroupCombo.currentData() or ''   # None while the chooser is still being filled
        for view in (self.ui.SentTreeView, self.ui.ArrivedTreeView):
            view.model().set_anchor(None, [])      # rebuilding a list drops its selection, and so the anchor
            view.setRootIsDecorated(bool(grouping))    # a flat list needs no expanders
            view.model().updateView(currency_id=self.ui.ReportCurrencyCombo.selected_id,
                                    date=self.ui.ReportDate.date(),
                                    with_basis_gaps=self.ui.BasisGapsCheck.isChecked(),
                                    filter_text=self.ui.FilterEdit.text(), grouping=grouping,
                                    hide_unsolicited=self.ui.UnsolicitedCheck.isChecked(), update=reload)
        self.updateButtons()

    # Runs the settlements that need nobody's judgement: the legs that one and the same transaction hash pairs, and
    # the legs that name an address an account of the user's holds. Both act on PROOF rather than on a resemblance,
    # which is why they commit without asking - the same passes an import runs, and for the same reason.
    #
    # They are reachable from here because an import is not the only thing that makes them able to settle something.
    # What they need may have appeared since: an address settles the moment an account holding it is created, and a
    # rule they follow may itself have been corrected. Without this the only way to re-run them over legs already
    # stored is to import something, which is not an answer to "why is this leg still here".
    @Slot()
    def settleAll(self):
        settled = TransferSettlement().settle_all()
        self._settled(settled > 0)
        if settled:
            message = self.tr("Transfers settled: ") + f"{settled}"
        else:
            message = self.tr("Nothing could be settled on its own - what is left needs a pair chosen or an account "
                              "assigned.")
        QMessageBox().information(self, self.name, message)

    # Makes the selected pair the operation of the pressed button
    def pairSelected(self, button):
        if button is self.ui.BridgeButton and self._half_alone:
            self.matchBridge()
            return
        pairing = self._fits.get(button)
        sent, arrived = self._pair()
        if pairing is None or sent is None:
            return
        basis = self.ui.BasisBox.value() if isinstance(pairing, TransferPairing) else None
        if not pairing.confirm(self, sent, arrived, basis):
            return
        refusal = pairing.commit(sent['oid'], arrived['oid'], basis)
        if refusal:
            QMessageBox().warning(self, self.name, self.tr("Legs are not paired: ") + refusal)
            self.refresh()
            return
        self._settled(True)

    # A leg selected on one side ranks the other side against it - unless that side is itself ranked against this
    # one, so a click never reorders the list the anchor was chosen in
    def onSelectionChanged(self, view, _selected=None, _deselected=None):
        if self._reranking:
            return
        self._active = view
        other = self._other(view)
        if not view.model().anchored():
            selected = self._selected_leg(other)
            self._reranking = True
            other.model().set_anchor(self._selected_leg(view), self._pairings)
            if selected is not None:
                self._select_leg(other, selected)
            self._reranking = False
        self.updateButtons()

    # Enter presses Match when Match is what the pair can be
    def eventFilter(self, watched, event):
        if event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Return, Qt.Key_Enter) \
                and watched in (self.ui.SentTreeView, self.ui.ArrivedTreeView) and self.ui.MatchButton.isEnabled():
            self.pairSelected(self.ui.MatchButton)
            return True
        return super().eventFilter(watched, event)

    def updateButtons(self):
        self.updateRowButtons()
        self.updatePairButtons()

    # Whether the leg selected last is one the single-leg actions can act on
    def updateRowButtons(self):
        oid = self._active_oid()
        self.ui.AssignButton.setEnabled(bool(oid))
        # Only an ARRIVAL can be unsolicited: what the user sent, the user sent
        self._dust_one.setEnabled(bool(oid and not TransferSettlement().refusal_to_mark_dust(oid)))
        poisoned = len(self.arrived_model.poisoning_oids())
        self._dust_all.setText(self.tr("All poisoning arrivals") + f" ({poisoned})...")
        self._dust_all.setEnabled(bool(poisoned))
        self.ui.DustButton.setEnabled(self._dust_one.isEnabled() or self._dust_all.isEnabled())
        self.ui.PaymentButton.setEnabled(bool(oid and not TransferSettlement().refusal_to_convert_to_income_spending(oid)))

    # Which operations the selected pair can become: a button per operation, its tooltip saying why not
    def updatePairButtons(self):
        sent, arrived = self._pair()
        self._fits = {}
        results, refused = [], []
        for button, pairings in self._pair_buttons.items():
            reasons = []
            for pairing in (p for p in pairings if sent is not None and p.applies_to(sent)):
                refusal = pairing.refusal(sent['oid'], arrived['oid'])
                if refusal:
                    reasons.append(refusal)
                else:
                    self._fits[button] = pairing
                    break
            fit = self._fits.get(button)
            if fit is not None:
                notes, _emphasize = fit.marks(sent, arrived)
                results.append('\n'.join([fit.result_text(sent, arrived)] + notes))
            elif reasons:
                refused.append(f"{pairings[0].name()}: " + "; ".join(reasons))
            button.setToolTip('\n'.join(reasons) if fit is None and reasons else '')
        # A half-bridge alone opens the cross-chain matcher, which also finds arrivals not listed here
        half = self._selected_leg(self.ui.SentTreeView)
        self._half_alone = bool(sent is None and half is not None and half.get('half', False)
                                and self._selected_leg(self.ui.ArrivedTreeView) is None)
        match = self._fits.get(self.ui.MatchButton)
        self.ui.BasisBox.set_pair(sent, arrived,
                                  match is not None and match.needs_basis(sent['oid'], arrived['oid']))
        for button in self._pair_buttons:
            missing = button is self.ui.MatchButton and self.ui.BasisBox.missing()
            button.setEnabled(button in self._fits and not missing)
        if self._half_alone:
            self.ui.BridgeButton.setEnabled(True)
            self.ui.BridgeButton.setToolTip(self.tr("Find the arrival of this cross-chain send"))
            text = self.tr("Select its arrival on the right, or press Bridge to look for it - whoever routed the "
                           "send is asked too.")
        elif sent is None:
            text = self.tr("Select a leg on each side to pair them.")
        elif results:
            text = '\n'.join(results)
        else:
            text = self.tr("These two can't be paired: ") + '\n'.join(refused)
        if sent is not None and same_transaction(sent, arrived):
            text = self.tr("Same transaction: ") + sent['number'] + '\n' + text
        self.ui.PairStatus.setText(text)

    @Slot()
    def saveReport(self):
        self._parent.save_report(self.name, [(self.tr("Sent"), self.sent_model),
                                             (self.tr("Arrived"), self.arrived_model)])

    # Names the account at the missing end of the selected leg - the settlement for a counterpart that will never be
    # imported, and so has nothing to be matched against
    @Slot()
    def assignAccount(self):
        oid = self._active_oid()
        if not oid:
            return
        dialog = TransferAssignDialog(oid, parent=self)
        dialog.exec()
        self._settled(dialog.changed)

    # Names the staked position at the missing end of the selected leg. It is the same assignment as above - a box is
    # an account and what moved into it is a transfer - offered as an action of its own because the box is hidden
    # from the ordinary chooser and because this is where a position is usually met for the first time.
    @Slot()
    def assignStakingBox(self):
        oid = self._active_oid()
        if not oid:
            return
        dialog = TransferAssignDialog(oid, parent=self, staking=True)
        dialog.exec()
        self._settled(dialog.changed)

    # Replaces the selected money leg by a spending or an income - for the leg whose other end is a person, so that
    # no account will ever be found for it
    @Slot()
    def convertToPayment(self):
        oid = self._active_oid()
        if not oid:
            return
        dialog = TransferPaymentDialog(oid, parent=self)
        dialog.exec()
        self._settled(dialog.changed)

    # Writes off a leg that arrived from nowhere. It asks first, and names what is about to happen, because this is
    # the one action here that decides an arrival was never a transfer at all - the coins stay in the account, but
    # nothing will look for the other end of them again.
    @Slot()
    def writeOffAsDust(self):
        oid = self._active_oid()
        if not oid:
            return
        refusal = TransferSettlement().refusal_to_mark_dust(oid)
        if refusal:
            QMessageBox().warning(self, self.name, self.tr("This leg can't be written off: ") + refusal)
            return
        question = self.tr("Record this as a dust attack?\n\nThe asset stays in the account it arrived on, at a cost "
                           "basis of zero, and the leg stops waiting for a sender it never had.")
        if QMessageBox().question(self, self.name, question) != QMessageBox.Yes:
            return
        refusal = TransferSettlement().mark_as_dust(oid)
        if refusal:
            QMessageBox().warning(self, self.name, self.tr("This leg can't be written off: ") + refusal)
            return
        self._settled(True)

    # Writes off every poisoning arrival at once. This is the one bulk settlement that needs nobody's judgement, and
    # for the same reason the passes behind Settle don't: a poisoning leg is identified by an address MINTED to
    # imitate one of the user's own accounts, which is a fact about the address rather than a resemblance between
    # two amounts. It is also the one that arrives in bulk - the attack is cheap to repeat, so a wallet collects
    # them by the dozen, and writing them off one dialog at a time is what leaves them sitting in the worklist.
    #
    # A suspected airdrop is never included: that IS a resemblance ("nothing else in this wallet has dealt in this
    # asset"), and a first genuine acquisition looks exactly like one until the second one happens.
    @Slot()
    def writeOffPoisoning(self):
        oids = self.arrived_model.poisoning_oids()
        if not oids:
            return
        question = self.tr("Write off every arrival from a poisoned address?") + f"\n\n{len(oids)} " \
                   + self.tr("legs are recorded as dust attacks. Each asset stays in the account it arrived on, at "
                             "a cost basis of zero, and none of them waits for a sender again.")
        if QMessageBox().question(self, self.name, question) != QMessageBox.Yes:
            return
        settlement = TransferSettlement()
        refusals = [refusal for refusal in (settlement.mark_as_dust(oid) for oid in oids) if refusal]
        self._settled(len(refusals) < len(oids))
        if refusals:
            QMessageBox().warning(self, self.name, self.tr("Some legs could not be written off: ")
                                  + f"{len(refusals)}/{len(oids)}")

    @Slot()
    def showLegend(self):
        rows = "".join(f"<tr><td style='background-color:{color.name()};width:24px;'>&nbsp;</td>"
                       f"<td>&nbsp;{caption}</td></tr>" for color, caption in self.sent_model.legend())
        QMessageBox().information(self, self.name, f"<table cellspacing='4'>{rows}</table>")

    # Completes a pending half-bridge with the dialog the Operations list opens on it, which also asks the router
    @Slot()
    def matchBridge(self):
        half = self._selected_leg(self.ui.SentTreeView)
        if half is None or not half.get('half', False):
            return
        self._settled(BridgeMatchDialog(half['oid'], self).exec() == QDialog.Accepted)

    # ------------------------------------------------------------------------------------------------------------------
    def _other(self, view):
        return self.ui.ArrivedTreeView if view is self.ui.SentTreeView else self.ui.SentTreeView

    # The leg of the selected row of a panel, None without one
    @staticmethod
    def _selected_leg(view):
        rows = view.selectionModel().selectedRows()
        return view.model().transfer_leg(rows[0]) if rows else None

    @staticmethod
    def _select_leg(view, leg) -> None:
        index = view.model().index_of(leg['oid'], leg.get('half', False))
        if index.isValid():
            view.setCurrentIndex(index)
            view.scrollTo(index)

    # The selected (sent, arrived) legs, or (None, None) unless both sides have one
    def _pair(self) -> tuple:
        sent, arrived = self._selected_leg(self.ui.SentTreeView), self._selected_leg(self.ui.ArrivedTreeView)
        return (sent, arrived) if sent is not None and arrived is not None else (None, None)

    # oid of a pending TRANSFER leg in the row - a half-bridge oid names a row of 'bridges' and must never reach a
    # transfer settlement, where the same number would settle another operation entirely
    @staticmethod
    def _leg_oid(index) -> int:
        leg = index.model().transfer_leg(index) if index.isValid() else None
        return leg['oid'] if leg is not None and not leg.get('half', False) else 0

    # The pending transfer leg selected last, which the single-leg actions act on
    def _active_oid(self) -> int:
        rows = self._active.selectionModel().selectedRows()
        return self._leg_oid(rows[0]) if rows else 0

    # What a settlement leaves behind. The leg it settled is not pending any more, so the row that offered it has to
    # go: left standing it is a worklist entry for work already done, and every action on it would be refused (which
    # is a message about the report being stale, not about the transfer).
    def _settled(self, changed: bool):
        if changed:
            # The next leg of the panel the anchor was chosen in is selected after, to keep working down the list
            view = next((v for v in (self.ui.SentTreeView, self.ui.ArrivedTreeView)
                         if self._other(v).model().anchored()), self._active)
            current = view.currentIndex()
            row = current.row() if current.isValid() and not current.parent().isValid() else -1
            # Settling writes real operations, so the ledger has to catch up before the figures shown are true again.
            # Reports is constructed by the main window, which owns the Ledger - the same one every editor uses.
            self._parent.parent.ledger.rebuild()
            # Refreshed here rather than left to the rebuild's own signal: that route runs through the main window,
            # and this report is opened in tests and reachable in ways that don't involve one.
            self.refresh()
            count = view.model().rowCount(QModelIndex())
            if row >= 0 and count:
                view.setCurrentIndex(view.model().index(min(row, count - 1), 0, QModelIndex()))
