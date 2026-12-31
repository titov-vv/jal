from decimal import Decimal
from typing import Optional
from PySide6.QtCore import QObject, Signal, QDateTime
from PySide6.QtWidgets import QApplication


#-----------------------------------------------------------------------------------------------------------------------
# Base parent class for various API used by JAL for downloading information about purchases (slips)
class ReceiptAPI(QObject):
    slip_load_failed = Signal(str)     # the reason, as text for the user
    slip_load_ok = Signal()

    def __init__(self):
        super().__init__()

    @staticmethod
    def tr(text):
        return QApplication.translate("ReceiptAPI", text)

    # Method performs required actions to have active API session that may be used for queries
    # Returns True after successful activation and False otherwise
    def activate_session(self) -> bool:
        raise NotImplementedError(f"activate_session() method is not implemented in {type(self).__name__}")

    # Request slip data via API
    def query_slip(self):
        raise NotImplementedError(f"query_slip() method is not implemented in {type(self).__name__}")

    # Returns a list of purchased items (as dictionaries with name, price, amount, etc)
    def slip_lines(self) -> list:
        raise NotImplementedError(f"slip_lines() method is not implemented in {type(self).__name__}")

    # Returns a shop name where purchase was done (if it is possible to get)
    def shop_name(self) -> str:
        raise NotImplementedError(f"shop_name() method is not implemented in {type(self).__name__}")

    # Returns data/time of the operation from the receipt
    def datetime(self) -> QDateTime:
        raise NotImplementedError(f"datetime() method is not implemented in {type(self).__name__}")

    # Returns the fiscal document id that identifies the receipt, empty if the source gives none
    def number(self) -> str:
        return ''

    # Returns the amount the lines should add up to, in their sign; None if the source gives nothing to check against
    def total(self) -> Optional[Decimal]:
        return None

    # Returns what is known about the receipt as a whole (a Verdict value), empty if the source gives no verdict
    def verdict(self) -> str:
        return ''

    # Returns the code of the currency the receipt itself prints, empty if it prints none
    def currency(self) -> str:
        return ''

    # Returns the last digits of the card that paid if the source has them apart from its text, empty if it doesn't
    def card(self) -> str:
        return ''

    # Returns what the lines were read from on a scan (a PaperRead), None if they come from anything else
    def paper(self):
        return None
