from decimal import Decimal
from typing import Optional
from jal.data_import.receipt import Verdict
from jal.data_import.receipt_api.offline_receipt import ReceiptOffline, paper_lines
from jal.data_import.receipt_api.pt_at_qr import AtQr
from jal.data_import.receipt_api.receipt_api import ReceiptAPI
from jal.data_import.receipt_inbox import JalrFile, Route
from jal.data_import.receipt_pdf import layout_text, pdf_receipt
from jal.data_import.receipts.reader import PaperRead, best_reading, read_paper
from jal.data_import.receipts.tax_table import Signed


# The receipt that an inbox file holds, read from the file alone; None if it takes the tax service (Route.FNS) or can't
# be imported. Raises OSError if the file can't be read and ValueError if it holds no receipt.
def read_receipt(receipt: JalrFile, receipt_route: Route) -> Optional[ReceiptOffline]:
    at_qr = receipt_route.at_qr
    if receipt_route.kind == Route.PDF:
        return pdf_receipt(receipt.pdf_bytes(), at_qr, receipt.captured_at)
    if receipt_route.kind not in (Route.PT_QR, Route.UNVERIFIED):
        return None
    paper = read_scan(receipt, at_qr)
    lines, proven = paper_lines(paper, at_qr) if paper is not None else ([], False)
    if at_qr is not None:
        return ReceiptOffline.from_at_qr(at_qr, receipt.captured_at, lines, paper,
                                         Verdict.RECONCILED if proven else Verdict.NOT_RECONCILED)
    if not lines:
        raise ValueError(ReceiptAPI.tr("Nothing could be read on the scan"))
    return ReceiptOffline.unverified(receipt.captured_at, lines, paper)


# What is printed on a scan, by the best of its readings; None if there are none
def read_scan(receipt: JalrFile, at_qr: Optional[AtQr]) -> Optional[PaperRead]:
    figures = signed(at_qr) if at_qr is not None else None
    reads = [read_paper(x['fragments'], figures, x['engine']) for x in receipt.readings()]
    return best_reading(reads, figures) if reads else None


def signed(at_qr: AtQr) -> Signed:
    buckets = tuple(at_qr.tax_lines)
    base = sum((x for x, _ in buckets), Decimal('0')) if buckets else at_qr.total - at_qr.tax_total
    return Signed(at_qr.total, base, buckets)


# Everything printed on the receipt, a string per row
def receipt_text(receipt: JalrFile, content: ReceiptAPI) -> list:
    if receipt.source == JalrFile.PDF:
        return layout_text(receipt.pdf_bytes())
    paper = content.paper() or read_scan(receipt, None)       # the lines of a Russian receipt aren't from its scan
    return paper.texts if paper is not None else []
