from jal.db.operations import Transfer
from jal.db.transfer_settlement import TransferSettlement
from jal.widgets.leg_pair_dialog import LegPairDialog
from jal.widgets.leg_pairing import TransferPairing


# ----------------------------------------------------------------------------------------------------------------------
# Pairs by hand two sightings of one movement that nothing could pair on proof, into one transfer
class TransferMatchDialog(LegPairDialog):
    def pairing(self):
        return TransferPairing()

    # What an address names settles first: the account holding it may have been added since the last import
    def prepare(self) -> None:
        self._settled = TransferSettlement().settle_by_address()
        self.changed = self._settled > 0

    def title(self) -> str:
        return self.tr("Match transfer legs")

    def ok_text(self) -> str:
        return self.tr("Match")

    def prompt(self) -> str:
        settled = (self.tr("Settled from the address they recorded: ") + f"{self._settled}\n") if self._settled else ''
        if self.anchor() is None:
            return settled + self.tr("This leg is not waiting for a counterpart any more.")
        side = self.tr("was sent, and arrived as") if self.anchor()['opart'] == Transfer.Outgoing \
            else self.tr("arrived, having been sent as")
        return settled + self.anchor_text() + " — " + side + ":"
