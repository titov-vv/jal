from decimal import Decimal
from jal.db.helpers import remove_exponent
from jal.db.operations import Transfer
from jal.widgets.helpers import ts2dt
from jal.widgets.leg_convert_dialog import LegConvertDialog


# ----------------------------------------------------------------------------------------------------------------------
# Turns a pending leg that left an account and the refund that came back to it into one failed transaction.
# What didn't come back becomes its fee. See TransferSettlement.convert_to_refund().
class RefundConvertDialog(LegConvertDialog):
    def title(self) -> str:
        return self.tr("Record transfer legs as a failed transaction")

    def ok_text(self) -> str:
        return self.tr("Convert")

    def prompt(self) -> str:
        anchor = self.anchor()
        if anchor is None:
            return self.tr("This leg is not waiting for a counterpart any more.")
        side = self.tr("left and came back as") if anchor['opart'] == Transfer.Outgoing \
            else self.tr("came back as a refund of")
        return f"{remove_exponent(anchor['qty'])} {Transfer.leg_symbol(anchor)} " \
               + anchor['account'].name() + ", " + ts2dt(anchor['timestamp']) + " — " + side + ":"

    def refusal(self, sending_oid: int, arriving_oid: int) -> str:
        return self._settlement.refusal_to_refund(sending_oid, arriving_oid)

    def commit(self, sending_oid: int, arriving_oid: int) -> str:
        return self._settlement.convert_to_refund(sending_oid, arriving_oid)

    # A refund returns to the account it left, soon after, and a little short of what left
    def proximity(self, leg: dict):
        anchor = self.anchor()
        return (leg['account'].id() != anchor['account'].id(), abs(leg['timestamp'] - anchor['timestamp']))

    def result_text(self, sent: dict, arrived: dict) -> str:
        text = self.tr("Both transfers are replaced by one failed transaction: ") \
               + f"{remove_exponent(sent['qty'])} {Transfer.leg_symbol(sent)} " + self.tr("left") + ", " \
               + f"{remove_exponent(arrived['qty'])} " + self.tr("came back")
        lost = sent['qty'] - arrived['qty']
        if lost > Decimal('0'):
            text += ", " + f"{remove_exponent(lost)} {Transfer.leg_symbol(sent)} " + self.tr("is its fee")
        return text
