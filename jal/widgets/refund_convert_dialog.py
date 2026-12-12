from jal.db.operations import Transfer
from jal.widgets.leg_pair_dialog import LegPairDialog
from jal.widgets.leg_pairing import RefundPairing


# ----------------------------------------------------------------------------------------------------------------------
# Turns a pending leg that left an account and the refund that came back to it into one failed transaction
class RefundConvertDialog(LegPairDialog):
    def pairing(self):
        return RefundPairing()

    def title(self) -> str:
        return self.tr("Record transfer legs as a failed transaction")

    def ok_text(self) -> str:
        return self.tr("Convert")

    def prompt(self) -> str:
        if self.anchor() is None:
            return self.tr("This leg is not waiting for a counterpart any more.")
        side = self.tr("left and came back as") if self.anchor()['opart'] == Transfer.Outgoing \
            else self.tr("came back as a refund of")
        return self.anchor_text() + " — " + side + ":"
