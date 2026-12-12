from jal.db.operations import Transfer
from jal.widgets.leg_pair_dialog import LegPairDialog
from jal.widgets.leg_pairing import BridgePairing


# ----------------------------------------------------------------------------------------------------------------------
# Turns two pending transfer legs into the Bridge operation they always were - one asset crossing chains
class BridgeConvertDialog(LegPairDialog):
    def pairing(self):
        return BridgePairing()

    def title(self) -> str:
        return self.tr("Convert transfer legs into a bridge")

    def ok_text(self) -> str:
        return self.tr("Convert")

    def prompt(self) -> str:
        if self.anchor() is None:
            return self.tr("This leg is not waiting for a counterpart any more.")
        side = self.tr("crossed chains and arrived as") if self.anchor()['opart'] == Transfer.Outgoing \
            else self.tr("arrived, having crossed chains from")
        return self.anchor_text() + " — " + side + ":"
