from decimal import Decimal
from typing import Optional
from jal.data_import.receipt import Verdict, parse_card
from jal.data_import.receipt_api.offline_receipt import ReceiptOffline, paper_lines
from jal.data_import.receipt_api.pt_at_qr import AtQr
from jal.data_import.receipt_api.receipt_api import ReceiptAPI
from jal.data_import.receipt_inbox import JalrFile, Route
from jal.data_import.receipt_pdf import layout_text, pdf_receipt
from jal.data_import.receipt_slip import find_slip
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
    reads = _read_all(receipt, at_qr)
    if at_qr is None:
        slip = find_slip([(x.engine, x.texts) for x in reads], receipt.captured_at)
        if slip is not None:
            return ReceiptOffline.from_slip(slip, receipt.captured_at, reads[slip.reading])
    paper = _best(reads, at_qr)
    lines, proven = paper_lines(paper, at_qr) if paper is not None else ([], False)
    if at_qr is not None:
        return ReceiptOffline.from_at_qr(at_qr, receipt.captured_at, lines, paper,
                                         Verdict.RECONCILED if proven else Verdict.NOT_RECONCILED)
    if not lines:
        raise ValueError(ReceiptAPI.tr("Nothing could be read on the scan"))
    return ReceiptOffline.unverified(receipt.captured_at, lines, paper)


# What is printed on a scan, by the best of its readings; None if there are none
def read_scan(receipt: JalrFile, at_qr: Optional[AtQr]) -> Optional[PaperRead]:
    return _best(_read_all(receipt, at_qr), at_qr)


def _read_all(receipt: JalrFile, at_qr: Optional[AtQr]) -> list:
    figures = signed(at_qr) if at_qr is not None else None
    return [read_paper(x['fragments'], figures, x['engine']) for x in receipt.readings()]


def _best(reads: list, at_qr: Optional[AtQr]) -> Optional[PaperRead]:
    return best_reading(reads, signed(at_qr) if at_qr is not None else None) if reads else None


def signed(at_qr: AtQr) -> Signed:
    buckets = tuple(at_qr.tax_lines)
    base = sum((x for x, _ in buckets), Decimal('0')) if buckets else at_qr.total - at_qr.tax_total
    return Signed(at_qr.total, base, buckets)


# Last digits of the card that the receipt was paid with, None if they aren't printed or can't be read
def receipt_card(receipt: JalrFile, content: ReceiptAPI) -> Optional[str]:
    if receipt.source == JalrFile.PDF:
        return parse_card(layout_text(receipt.pdf_bytes()))
    if content.card():
        return content.card()
    paper = content.paper() or read_scan(receipt, None)       # the lines of a Russian receipt aren't from its scan
    return parse_card(paper.texts) if paper is not None else None
