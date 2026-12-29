from decimal import Decimal
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QMessageBox
from jal.db.bridge_matcher import BridgeMatcher, BridgeMatchError
from jal.db.helpers import remove_exponent
from jal.db.operations import Transfer
from jal.db.transfer_settlement import TransferSettlement
from jal.db.display_format import ts2dt

DAY = 86400


# ----------------------------------------------------------------------------------------------------------------------
# One operation a pair of pending legs (one sent, one arrived) can become: its refusal, its commit and its words.
# Legs are dicts of Transfer.pending_legs() shape; a pending half-bridge carries 'half': True.
class LegPairing(QObject):
    def __init__(self, settlement: TransferSettlement = None):
        super().__init__()
        self._settlement = settlement if settlement is not None else TransferSettlement()

    # The verb on the button that makes the pair into this operation
    def name(self) -> str:
        raise NotImplementedError

    # Whether this pairing applies to a pair with this sending leg at all
    def applies_to(self, sent: dict) -> bool:
        return not sent.get('half', False)

    # Why this pair can't become the operation, or '' when it can
    def refusal(self, sending_oid: int, arriving_oid: int) -> str:
        raise NotImplementedError

    # Writes the operation; '' on success, or why it was refused after all
    def commit(self, sending_oid: int, arriving_oid: int, basis=None) -> str:
        raise NotImplementedError

    # What the resulting operation will be, in one line
    def result_text(self, sent: dict, arrived: dict) -> str:
        raise NotImplementedError

    # Asks the user what the commit needs confirmed; False stops it
    def confirm(self, parent, sent: dict, arrived: dict, basis) -> bool:
        return True

    # Whether a cost basis has to be stated for the pair
    def needs_basis(self, sending_oid: int, arriving_oid: int) -> bool:
        return False

    # How near a candidate is to the anchor, smallest first
    def proximity(self, anchor: dict, leg: dict):
        return abs(leg['timestamp'] - anchor['timestamp'])

    # (notes, emphasize) about a candidate: tooltip lines, and bold for more than a resemblance
    def marks(self, anchor: dict, leg: dict) -> tuple:
        return [], False


# ----------------------------------------------------------------------------------------------------------------------
# (sending, arriving) records of the anchor and a candidate from the other side
def as_legs(anchor: dict, leg: dict) -> tuple:
    return (anchor, leg) if anchor['opart'] == Transfer.Outgoing else (leg, anchor)


def as_pair(anchor: dict, leg: dict) -> tuple:
    sent, arrived = as_legs(anchor, leg)
    return sent['oid'], arrived['oid']


def same_transaction(a: dict, b: dict) -> bool:
    return bool(a['number']) and a['number'] == b['number']


# Value gap between two legs in per cent of the larger, or None without a quote for both; legs carry 'value'
def value_gap(leg: dict, anchor: dict):
    biggest = max(abs(leg['value']), abs(anchor['value']))
    if not biggest:
        return None
    return float(abs(leg['value'] - anchor['value']) * Decimal('100') / biggest)


# Time and value together: one day apart weighs as much as one per cent apart; no quote ranks on time, after the rest
def resemblance(anchor: dict, leg: dict) -> tuple:
    gap = value_gap(leg, anchor)
    return gap is None, abs(leg['timestamp'] - anchor['timestamp']) / DAY + (gap if gap else 0)


def difference_text(anchor: dict, leg: dict, days: str) -> str:
    elapsed = (leg['timestamp'] - anchor['timestamp']) / DAY
    gap = value_gap(leg, anchor)
    text = f"{elapsed:+.1f} " + days
    return text if gap is None else text + f", {gap:.2f}%"


# ----------------------------------------------------------------------------------------------------------------------
# Two sightings of one movement folded into one transfer (TransferSettlement.settle_linked)
class TransferPairing(LegPairing):
    def name(self) -> str:
        return self.tr("Match")

    # override=True: an arrival dated before its departure is confirmed rather than refused
    def refusal(self, sending_oid: int, arriving_oid: int) -> str:
        return self._settlement.refusal_for(sending_oid, arriving_oid, override=True)

    def commit(self, sending_oid: int, arriving_oid: int, basis=None) -> str:
        return self._settlement.settle_linked(sending_oid, arriving_oid, override=True, basis=basis)

    def needs_basis(self, sending_oid: int, arriving_oid: int) -> bool:
        return self._settlement.basis_needed_for(sending_oid, arriving_oid)

    def proximity(self, anchor: dict, leg: dict):
        return resemblance(anchor, leg)

    def result_text(self, sent: dict, arrived: dict) -> str:
        pair = f"{remove_exponent(sent['qty'])} {Transfer.leg_symbol(sent)} " \
               + sent['account'].name() + " -> " + arrived['account'].name()
        moment = self._settlement.agreed_moment_for(sent['oid'], arrived['oid'])
        if moment:
            return self.tr("These two disagree about when it happened - the arrival is dated before the "
                           "departure. Matching stamps both ends with ") + ts2dt(moment) + ": " + pair
        return self.tr("Matching makes these one transfer: ") + pair

    def confirm(self, parent, sent: dict, arrived: dict, basis) -> bool:
        moment = self._settlement.agreed_moment_for(sent['oid'], arrived['oid'])
        if moment and QMessageBox().warning(
                parent, self.tr("Legs disagree about the time"),
                self.tr("The arrival is dated before the departure, so the two sources disagree about when this "
                        "movement happened.\n\nMatch them anyway and stamp both ends with ") + ts2dt(moment) + "?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return False
        if basis == Decimal('0') and QMessageBox().warning(
                parent, self.tr("No value is stated"),
                self.tr("The asset will open at a cost basis of zero, and everything it is sold for later will count "
                        "as gain. Match them anyway?"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return False
        return True


# ----------------------------------------------------------------------------------------------------------------------
# One asset given and another received: one Swap operation (TransferSettlement.convert_to_swap)
class SwapPairing(LegPairing):
    def name(self) -> str:
        return self.tr("Swap")

    def refusal(self, sending_oid: int, arriving_oid: int) -> str:
        return self._settlement.refusal_to_convert(sending_oid, arriving_oid)

    def commit(self, sending_oid: int, arriving_oid: int, basis=None) -> str:
        return self._settlement.convert_to_swap(sending_oid, arriving_oid)

    # A leg of the same transaction comes first
    def proximity(self, anchor: dict, leg: dict):
        return not same_transaction(anchor, leg), abs(leg['timestamp'] - anchor['timestamp'])

    def marks(self, anchor: dict, leg: dict) -> tuple:
        if not same_transaction(anchor, leg):
            return [], False
        return [self.tr("Same transaction: ") + leg['number']], True

    def result_text(self, sent: dict, arrived: dict) -> str:
        return self.tr("Both transfers are replaced by one swap: ") \
               + f"{remove_exponent(sent['qty'])} {Transfer.leg_symbol(sent)} -> " \
               + f"{remove_exponent(arrived['qty'])} {Transfer.leg_symbol(arrived)}"


# ----------------------------------------------------------------------------------------------------------------------
# One asset crossing chains, both ends imported as plain transfers: one Bridge (TransferSettlement.convert_to_bridge)
class BridgePairing(LegPairing):
    def __init__(self, settlement: TransferSettlement = None):
        super().__init__(settlement)
        self._matcher = BridgeMatcher()
        self._claimed = {}     # arriving leg oid -> pending half-bridges that could claim it instead

    def name(self) -> str:
        return self.tr("Bridge")

    def refusal(self, sending_oid: int, arriving_oid: int) -> str:
        return self._settlement.refusal_to_bridge(sending_oid, arriving_oid)

    def commit(self, sending_oid: int, arriving_oid: int, basis=None) -> str:
        return self._settlement.convert_to_bridge(sending_oid, arriving_oid)

    # How soon the money turned up, then how little the crossing kept
    def proximity(self, anchor: dict, leg: dict):
        sent, arrived = as_legs(anchor, leg)
        kept = sent['qty'] - arrived['qty']
        share = float(kept / sent['qty']) if sent['qty'] and kept >= 0 else 1.0
        return abs(leg['timestamp'] - anchor['timestamp']), share

    # An arrival a pending half-bridge also waits for: taking it here would record the crossing twice
    def marks(self, anchor: dict, leg: dict) -> tuple:
        arriving = as_pair(anchor, leg)[1]
        if arriving not in self._claimed:
            self._claimed[arriving] = self._matcher.halves_claiming(arriving)
        halves = self._claimed[arriving]
        if not halves:
            return [], False
        return [self.tr("Careful: a cross-chain send already recorded as a pending bridge could be waiting for this "
                        "arrival (operation #") + f"{halves[0]}"
                + self.tr("). If it is the one, complete it instead - Operations, right-click it, "
                          "'Match cross-chain legs...' - or this crossing ends up recorded twice.")], False

    def result_text(self, sent: dict, arrived: dict) -> str:
        text = self.tr("Both transfers are replaced by one bridge: ") \
               + f"{remove_exponent(sent['qty'])} {Transfer.leg_symbol(sent)} " + sent['account'].name() \
               + " -> " + f"{remove_exponent(arrived['qty'])} {Transfer.leg_symbol(arrived)} " \
               + arrived['account'].name()
        kept = sent['qty'] - arrived['qty']
        if kept > Decimal('0'):
            text += self.tr(", the crossing kept ") + f"{remove_exponent(kept)} {Transfer.leg_symbol(sent)}"
        return text


# ----------------------------------------------------------------------------------------------------------------------
# A send and the refund that came back: one failed transaction (TransferSettlement.convert_to_refund)
class RefundPairing(LegPairing):
    def name(self) -> str:
        return self.tr("Refund")

    def refusal(self, sending_oid: int, arriving_oid: int) -> str:
        return self._settlement.refusal_to_refund(sending_oid, arriving_oid)

    def commit(self, sending_oid: int, arriving_oid: int, basis=None) -> str:
        return self._settlement.convert_to_refund(sending_oid, arriving_oid)

    # The same account first, then the soonest
    def proximity(self, anchor: dict, leg: dict):
        return leg['account'].id() != anchor['account'].id(), abs(leg['timestamp'] - anchor['timestamp'])

    def result_text(self, sent: dict, arrived: dict) -> str:
        text = self.tr("Both transfers are replaced by one failed transaction: ") \
               + f"{remove_exponent(sent['qty'])} {Transfer.leg_symbol(sent)} " + self.tr("left") + ", " \
               + f"{remove_exponent(arrived['qty'])} " + self.tr("came back")
        lost = sent['qty'] - arrived['qty']
        if lost > Decimal('0'):
            text += ", " + f"{remove_exponent(lost)} {Transfer.leg_symbol(sent)} " + self.tr("is its fee")
        return text


# ----------------------------------------------------------------------------------------------------------------------
# A pending half-bridge completed by a pending arrival (BridgeMatcher.match_with_transfer); 'kind' is what it becomes
class HalfBridgePairing(LegPairing):
    def __init__(self, kind: str = BridgeMatcher.BRIDGE, settlement: TransferSettlement = None):
        super().__init__(settlement)
        self._kind = kind
        self._matcher = BridgeMatcher()

    def name(self) -> str:
        return self.tr("Bridge") if self._kind == BridgeMatcher.BRIDGE else self.tr("Swap")

    def applies_to(self, sent: dict) -> bool:
        return sent.get('half', False)

    def refusal(self, sending_oid: int, arriving_oid: int) -> str:
        kind = self._matcher.pair_kind(sending_oid, arriving_oid)
        if kind == self._kind:
            return ''
        if kind is None:
            return self.tr("this arrival can't complete the cross-chain send")
        return self.tr("the asset changed on the way, so this is a swap") if kind == BridgeMatcher.SWAP \
            else self.tr("the same asset arrived, so this is a bridge")

    def commit(self, sending_oid: int, arriving_oid: int, basis=None) -> str:
        try:
            self._matcher.match_with_transfer(sending_oid, arriving_oid)
        except BridgeMatchError as e:
            return str(e)
        return ''

    def result_text(self, sent: dict, arrived: dict) -> str:
        operation = self.tr("bridge") if self._kind == BridgeMatcher.BRIDGE else self.tr("cross-chain swap")
        return self.tr("The pending cross-chain send is completed as a ") + operation + ": " \
               + f"{remove_exponent(sent['qty'])} {Transfer.leg_symbol(sent)} " + sent['account'].name() \
               + " -> " + f"{remove_exponent(arrived['qty'])} {Transfer.leg_symbol(arrived)} " \
               + arrived['account'].name()
