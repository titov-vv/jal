from jal.db.operations import Transfer
from jal.widgets.leg_pair_dialog import LegPairDialog
from jal.widgets.leg_pairing import SwapPairing


# ----------------------------------------------------------------------------------------------------------------------
# Turns two pending transfer legs into the Swap operation they always were - one asset given, another received
class SwapConvertDialog(LegPairDialog):
    def pairing(self):
        return SwapPairing()

    def title(self) -> str:
        return self.tr("Convert transfer legs into a swap")

    def ok_text(self) -> str:
        return self.tr("Convert")

    def prompt(self) -> str:
        if self.anchor() is None:
            return self.tr("This leg is not waiting for a counterpart any more.")
        side = self.tr("was exchanged for") if self.anchor()['opart'] == Transfer.Outgoing \
            else self.tr("was received in exchange for")
        return self.anchor_text() + " — " + side + ":"
