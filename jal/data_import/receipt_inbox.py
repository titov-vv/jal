import os
import re
import json
import uuid
import shutil
import logging
import zipfile
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Optional
from jal.data_import.receipt_api.pt_at_qr import AtQr


# ----------------------------------------------------------------------------------------------------------------------
# One barcode as the phone read it
@dataclass
class ReceiptCode:
    format: str
    raw: str
    page: int = 0


# One item or discount line of 'paper.items': as printed, the amount is always positive
@dataclass
class PaperItem:
    ITEM = "item"
    DISCOUNT = "discount"
    UNDER_ITEM = "item"          # 'scope' of a discount printed under an item
    RECEIPT = "receipt"          # 'scope' of a discount printed below a subtotal row: off the whole receipt
    POSITIVE = "positive"        # 'sign_printed' of an amount printed without a minus or parentheses
    CHARGE = "charge"            # 'effect' values, written by the phone on GREEN files only
    DEDUCTION = "deduction"
    NO_EFFECT = "none"
    UNREAD = "unread"            # 'amount_source' of a named line whose amount wasn't read: it comes as 0.00

    role: str
    text: str
    amount: Decimal
    sign_printed: str
    quantity: Optional[Decimal] = None
    unit_price: Optional[Decimal] = None
    unit: str = ''
    tax_code: str = ''
    department: str = ''
    source_lines: tuple = ()     # indexes of its rows in 'ocr.lines'
    scope: str = ''              # of a discount: 'item' or 'receipt'; '' in files written before the phone told
    effect: str = ''             # what the line did to the total, proven by the phone; '' unless the file is GREEN
    confidence: Optional[Decimal] = None     # of the OCR, 0..1; None where the recognizer gave none
    amount_source: str = ''      # '' for an amount as printed, else how the phone came by it


def _money(value) -> Optional[Decimal]:
    return None if value is None else Decimal(value)


# ----------------------------------------------------------------------------------------------------------------------
# A '.jalr' container written by the ReceiptScan app: a zip of 'receipt.json' plus page images or 'original.pdf'.
# What jal itself reads off the images is added as members of its own under 'jal/', the app's part is never changed.
class JalrFile:
    EXTENSION = ".jalr"
    SCHEMA = "jal.receipt"
    SCHEMA_MAJOR = "1"
    PAPER_SCAN = "paper_scan"
    IMAGE_IMPORT = "image_import"
    PDF_IMPORT = "pdf_import"
    PDF_NAME = "original.pdf"
    JAL_CODES = "jal/codes.json"     # codes jal has found in the page images; an empty list if it found none
    GREEN = "green"
    RED = "red"
    NO_VALUE = "no_value"
    UNCHECKED = "unchecked"
    _PRINTED_AT = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?')

    # 'jal_codes' is the content of JAL_CODES, None if jal hasn't searched the images
    def __init__(self, path: str, data: dict, jal_codes: Optional[list] = None):
        self._path = path
        self._data = data
        self._kind = data['source']['kind']
        self._captured_at = self._timestamp(data['captured_at'])
        self._codes = [ReceiptCode(x.get('format', ''), x['raw'], x.get('page', 0))
                       for x in data['codes'] + (jal_codes or [])]
        self._codes_searched = jal_codes is not None
        self._paper_items, self._tax_table = self._read_paper(path, data.get('paper') or {})
        self._shop_name = (data.get('paper') or {}).get('shop_name') or ''

    # A malformed 'paper' block is dropped rather than the file: the fiscal code alone still imports it
    @staticmethod
    def _read_paper(path: str, paper: dict) -> tuple:
        try:
            items = [PaperItem(role=x['role'], text=x['text'], amount=Decimal(x['amount']),
                               sign_printed=x['sign_printed'], quantity=_money(x.get('quantity')),
                               unit_price=_money(x.get('unit_price')), unit=x.get('unit') or '',
                               tax_code=x.get('tax_code') or '', department=x.get('department') or '',
                               source_lines=tuple(x.get('source_lines') or ()), scope=x.get('scope') or '',
                               effect=x.get('effect') or '', confidence=_money(x.get('confidence')),
                               amount_source=x.get('amount_source') or '')
                     for x in paper.get('items') or []]
            tax_table = [{'code': x['code'], 'rate': _money(x.get('rate')), 'base': _money(x.get('base')),
                          'tax': _money(x.get('tax')), 'total': _money(x.get('total'))}
                         for x in paper.get('tax_table') or []]
        except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError) as e:
            logging.warning(f"Receipt file has malformed 'paper' block, it is ignored, {path}: {e!r}")
            return [], []
        return items, tax_table

    # Returns None for a file that isn't a finished container (half-uploaded, not a zip) or has an unknown format
    @classmethod
    def open(cls, path: str) -> Optional['JalrFile']:
        try:
            with zipfile.ZipFile(path) as container:
                data = json.loads(container.read("receipt.json"), parse_float=Decimal)
                searched = cls.JAL_CODES in container.namelist()
                jal_codes = json.loads(container.read(cls.JAL_CODES)) if searched else None
        except (OSError, KeyError, ValueError, zipfile.BadZipFile) as e:
            logging.debug(f"Receipt file skipped, {path}: {e}")
            return None
        try:
            name, _, version = data['schema'].partition('/')
            if name != cls.SCHEMA or version.split('.')[0] != cls.SCHEMA_MAJOR:
                logging.warning(f"Receipt file has unsupported format '{data['schema']}': {path}")
                return None
            if data['source']['kind'] not in (cls.PAPER_SCAN, cls.IMAGE_IMPORT, cls.PDF_IMPORT):
                logging.warning(f"Receipt file has unknown source '{data['source']['kind']}': {path}")
                return None
            return cls(path, data, jal_codes)
        except (AttributeError, KeyError, TypeError, ValueError) as e:
            logging.warning(f"Receipt file is malformed, {path}: {e!r}")
            return None

    # RFC 3339; datetime.fromisoformat() before Python 3.11 doesn't take 'Z', which the phone writes for UTC+0
    @staticmethod
    def _timestamp(text: str) -> datetime:
        if text.endswith('Z'):
            text = text[:-1] + "+00:00"
        timestamp = datetime.fromisoformat(text)
        if timestamp.tzinfo is None:
            raise ValueError(f"'captured_at' has no time zone: {text}")
        return timestamp

    @property
    def path(self) -> str:
        return self._path

    @property
    def name(self) -> str:
        return os.path.basename(self._path)

    @property
    def kind(self) -> str:
        return self._kind

    @property
    def captured_at(self) -> datetime:
        return self._captured_at

    @property
    def codes(self) -> list:
        return self._codes

    @property
    def pages(self) -> int:
        return self._data['source'].get('pages', 0)

    @property
    def image_names(self) -> list:
        return [x['file'] for x in self._data['source'].get('images', [])]

    @property
    def paper_items(self) -> list:
        return self._paper_items

    @property
    def tax_table(self) -> list:
        return self._tax_table

    @property
    def validation_status(self) -> str:
        return (self._data.get('validation') or {}).get('status') or ''

    # Text of every printed row the phone's OCR read, in reading order; empty for a file made without OCR
    @property
    def ocr_texts(self) -> list:
        return [x.get('text', '') for x in (self._data.get('ocr') or {}).get('lines') or []]

    # (page, [x, y, width, height]) of every row of 'ocr.lines' in the pixels of its page image; None for a row
    # without a usable box
    @property
    def ocr_boxes(self) -> list:
        boxes = []
        for x in (self._data.get('ocr') or {}).get('lines') or []:
            box = x.get('bbox')
            usable = isinstance(x.get('page'), int) and isinstance(box, list) and len(box) == 4 \
                and all(isinstance(v, (int, Decimal)) for v in box)
            boxes.append((x['page'], [float(v) for v in box]) if usable else None)
        return boxes

    # Indexes in 'ocr.lines' of the rows of the receipt's body that the phone read as no item ('paper.layout');
    # empty in files written before the phone told the body
    @property
    def unread_body_rows(self) -> list:
        body = ((self._data.get('paper') or {}).get('layout') or {}).get('body')
        if not isinstance(body, list) or len(body) != 2 or not all(isinstance(x, int) for x in body):
            return []
        used = {i for x in self._paper_items for i in x.source_lines}
        return [i for i in range(max(body[0], 0), min(body[1] + 1, len(self.ocr_texts))) if i not in used]

    # (page, bytes) of the page images, in page order; an image that can't be read is left out
    def page_images(self) -> list:
        images = []
        try:
            with zipfile.ZipFile(self._path) as container:
                for x in sorted(self._data['source'].get('images', []), key=lambda x: x.get('page', 0)):
                    try:
                        images.append((x.get('page', 0), container.read(x['file'])))
                    except KeyError:
                        logging.warning(f"Receipt file has no page image '{x.get('file')}': {self._path}")
        except (OSError, zipfile.BadZipFile) as e:
            logging.warning(f"Receipt file can't be read, {self._path}: {e}")
        return images

    # Shop name as printed in the header of a paper receipt
    @property
    def shop_name(self) -> str:
        return self._shop_name

    # Moment printed on the receipt, on the shop's clock; None unless the phone wrote it as 'YYYY-MM-DDTHH:MM[:SS]'
    @property
    def printed_at(self) -> Optional[datetime]:
        text = (self._data.get('paper') or {}).get('printed_at')
        if not isinstance(text, str) or not self._PRINTED_AT.fullmatch(text):
            return None
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            return None

    # True if the page images may hold a fiscal code that neither the phone nor jal has looked for hard enough
    @property
    def codes_to_search(self) -> bool:
        return not self._codes_searched and bool(self.image_names)

    # Keeps the codes that jal has found in the page images, so they are searched once only
    def store_codes(self, codes: list):
        self._codes = self._codes + codes
        self._codes_searched = True
        self._add_member(self.JAL_CODES, [{"format": x.format, "raw": x.raw, "page": x.page} for x in codes])

    # Adds a member of jal's own to the container, which is replaced as a whole: it is never left half-written
    def _add_member(self, name: str, content):
        unfinished = self._path + ".part"
        try:
            shutil.copy(self._path, unfinished)
            with zipfile.ZipFile(unfinished, 'a', zipfile.ZIP_DEFLATED) as container:
                container.writestr(name, json.dumps(content, ensure_ascii=False))
            os.replace(unfinished, self._path)
        except OSError:
            if os.path.exists(unfinished):
                os.remove(unfinished)
            raise

    # Raises OSError if there is no document to read
    def pdf_bytes(self) -> bytes:
        try:
            with zipfile.ZipFile(self._path) as container:
                return container.read(self.PDF_NAME)
        except (KeyError, zipfile.BadZipFile) as e:
            raise OSError(str(e)) from e


# ----------------------------------------------------------------------------------------------------------------------
# Returns the finished receipt files of the inbox folder, oldest first (names start with the capture time)
def scan_inbox(folder: str) -> list:
    if not folder or not os.path.isdir(folder):
        return []
    names = sorted(x for x in os.listdir(folder) if x.endswith(JalrFile.EXTENSION))
    files = [JalrFile.open(os.path.join(folder, x)) for x in names if os.path.isfile(os.path.join(folder, x))]
    return [x for x in files if x is not None]


# Wraps a PDF into a '.jalr' container in 'folder' the way the phone does for a shared PDF and returns its path.
# 'codes' are the ReceiptCode read from it, 'captured_at' carries a time zone
def wrap_pdf(folder: str, data: bytes, codes: list, pages: int, captured_at: datetime) -> str:
    receipt_id = str(uuid.uuid4())
    content = {
        "schema": f"{JalrFile.SCHEMA}/{JalrFile.SCHEMA_MAJOR}",
        "id": receipt_id,
        "captured_at": captured_at.isoformat(timespec='seconds'),
        "device": {"model": "jal"},
        "source": {"kind": JalrFile.PDF_IMPORT, "pages": pages},
        "codes": [{"format": x.format, "raw": x.raw, "page": x.page} for x in codes],
        "receipt": {"country": None, "total": None, "tax_lines": []},
        "validation": {"status": JalrFile.UNCHECKED, "checks": []}
    }
    path = os.path.join(folder, f"{captured_at.strftime('%Y%m%d-%H%M%S')}-{receipt_id[:8]}{JalrFile.EXTENSION}")
    unfinished = path + ".part"     # scan_inbox() lists a file only under its final name
    with zipfile.ZipFile(unfinished, 'w', zipfile.ZIP_DEFLATED) as container:
        container.writestr("receipt.json", json.dumps(content))
        container.writestr(JalrFile.PDF_NAME, data)
    os.replace(unfinished, path)
    return path


# Moves a processed file into 'done/' beside it and returns the new path
def move_done(path: str) -> str:
    done = os.path.join(os.path.dirname(path), "done")
    os.makedirs(done, exist_ok=True)
    target = os.path.join(done, os.path.basename(path))
    if os.path.exists(target):
        raise FileExistsError(f"Receipt file is already in 'done': {target}")
    os.replace(path, target)
    return target


# ----------------------------------------------------------------------------------------------------------------------
# Russian FNS receipt QR: 't=20240101T1200&s=100.00&fn=...&i=...&fp=...&n=1'
def is_fns_qr(raw: str) -> bool:
    return all(x in raw for x in ["i=", "n=", "s=", "t=", "fn=", "fp="])


@dataclass
class Route:
    FNS = "fns"                  # Russian QR: the receipt is downloaded from FNS
    PDF = "pdf"                  # the document itself is parsed by a shop profile
    PT_QR = "pt_qr"              # only the Portuguese QR is readable: date, shop and total
    PT_ITEMS = "pt_items"        # Portuguese QR plus the items the phone read
    UNVERIFIED = "unverified"    # a scan with items but no fiscal code, imported on confirmation only
    UNSUPPORTED = "unsupported"
    NO_CODE = "no_code"                   # reasons for UNSUPPORTED
    UNKNOWN_CODE = "unknown_code"
    DOCUMENT_TYPE = "document_type"
    DOCUMENT_STATUS = "document_status"
    NO_VALUE = "no_value"

    kind: str
    reason: str = ''
    code: str = ''                       # raw FNS code
    at_qr: Optional[AtQr] = None

    # Currency the fiscal code implies: Portugal's AT QR is in euros, Russia's FNS QR in roubles; '' without a code
    @property
    def currency(self) -> str:
        if self.at_qr is not None:
            return "EUR"
        return "RUB" if self.kind == Route.FNS else ''


# Decides how a receipt file may be imported
def route(receipt: JalrFile) -> Route:
    for code in receipt.codes:
        if is_fns_qr(code.raw):
            return Route(Route.FNS, code=code.raw)
    at_qr = next((x for x in (AtQr.parse(c.raw) for c in receipt.codes) if x is not None), None)
    if receipt.kind == JalrFile.PDF_IMPORT:
        return Route(Route.PDF, at_qr=at_qr)
    has_items = any(x.role == PaperItem.ITEM for x in receipt.paper_items)
    if at_qr is None:
        if has_items:
            return Route(Route.UNVERIFIED)
        return Route(Route.UNSUPPORTED, reason=Route.UNKNOWN_CODE if receipt.codes else Route.NO_CODE)
    if at_qr.total == 0:     # decided by the QR itself, so files older than the phone's 'no_value' status agree
        return Route(Route.UNSUPPORTED, reason=Route.NO_VALUE, at_qr=at_qr)
    if receipt.validation_status == JalrFile.NO_VALUE:
        logging.warning(f"Receipt file is marked 'no_value' but its QR total is {at_qr.total}: {receipt.path}")
    if at_qr.doc_type not in AtQr.PURCHASES + AtQr.RETURNS:
        return Route(Route.UNSUPPORTED, reason=Route.DOCUMENT_TYPE, at_qr=at_qr)
    if at_qr.status != AtQr.NORMAL:
        return Route(Route.UNSUPPORTED, reason=Route.DOCUMENT_STATUS, at_qr=at_qr)
    return Route(Route.PT_ITEMS if has_items else Route.PT_QR, at_qr=at_qr)
