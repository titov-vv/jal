from PySide6.QtCore import Qt
from jal.db.helpers import delocalize_decimal, reads_as_decimal
from jal.widgets.custom.elided_edit import ElidedEdit


# ----------------------------------------------------------------------------------------------------------------------
# A field for an amount, a quantity or a price
class AmountEdit(ElidedEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

    # The number in the field (0 if it is empty), None if its text isn't a number
    def number(self):
        return delocalize_decimal(self.text()) if reads_as_decimal(self.text()) else None
