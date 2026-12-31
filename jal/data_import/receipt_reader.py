from typing import Optional
from jal.data_import.receipt import Verdict
from jal.data_import.receipt_api.offline_receipt import ReceiptOffline, paper_lines
from jal.data_import.receipt_inbox import JalrFile, Route
from jal.data_import.receipt_pdf import layout_text, pdf_receipt


# The receipt that an inbox file holds, read from the file alone; None if it takes the tax service (Route.FNS) or can't
# be imported. Raises OSError if the file can't be read and ValueError if it holds no receipt.
def read_receipt(receipt: JalrFile, receipt_route: Route) -> Optional[ReceiptOffline]:
    at_qr = receipt_route.at_qr
    if receipt_route.kind == Route.PT_QR:
        return ReceiptOffline.from_at_qr(at_qr, receipt.captured_at, text=receipt.ocr_texts,
                                         printed_at=receipt.printed_at)
    if receipt_route.kind == Route.PT_ITEMS:
        lines, proven = paper_lines(receipt, at_qr)
        return ReceiptOffline.from_at_qr(at_qr, receipt.captured_at, lines, receipt.ocr_texts,
                                         Verdict.RECONCILED if proven else Verdict.NOT_RECONCILED, receipt.printed_at)
    if receipt_route.kind == Route.UNVERIFIED:
        lines, _ = paper_lines(receipt, None)
        return ReceiptOffline.unverified(receipt, lines)
    if receipt_route.kind == Route.PDF:
        return pdf_receipt(receipt.pdf_bytes(), at_qr, receipt.captured_at)
    return None


# Everything printed on the receipt, a string per row
def receipt_text(receipt: JalrFile) -> list:
    return layout_text(receipt.pdf_bytes()) if receipt.kind == JalrFile.PDF_IMPORT else receipt.ocr_texts
