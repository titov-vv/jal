import os
import json
import uuid
import shutil
import logging
import zipfile
from dataclasses import dataclass
from datetime import datetime
from typing import Optional
from jal.data_import.receipt_api.pt_at_qr import AtQr
from jal.data_import.receipts.rows import Fragment


# ----------------------------------------------------------------------------------------------------------------------
# One barcode as the phone read it
@dataclass
class ReceiptCode:
    format: str
    raw: str
    page: int = 0


# ----------------------------------------------------------------------------------------------------------------------
# A '.jalr' container written by the ReceiptScan app: a zip of 'receipt.json', the page images or 'original.pdf', and the
# readings of the images. What jal adds of its own are members under 'jal/', the app's part is never changed.
class JalrFile:
    EXTENSION = ".jalr"
    SCHEMA = "jal.receipt"
    SCHEMA_MAJOR = "2"
    CAMERA = "camera"
    IMAGE = "image"
    PDF = "pdf"
    PDF_NAME = "original.pdf"
    PHONE_READINGS = ("readings/mlkit.json", "readings/mlkit-clean.json")     # of the images as taken and cleaned
    JAL_CODES = "jal/codes.json"     # codes jal has found in the page images; an empty list if it found none
    JAL_READING = "jal/ppocr.json"   # the text jal has recognized in the page images

    # 'members' are the names of everything in the container, 'jal_codes' is the content of JAL_CODES
    def __init__(self, path: str, data: dict, members: list, jal_codes: list):
        self._path = path
        self._source = data['source']
        self._captured_at = self._timestamp(data['captured_at'])
        self._pages = [(x['page'], x.get('file')) for x in data['pages']]
        self._codes = [ReceiptCode(x.get('format', ''), x['raw'], x.get('page', 0)) for x in data['codes'] + jal_codes]
        self._members = set(members)

    # Returns None for a file that isn't a finished container (half-uploaded, not a zip) or has an unknown format
    @classmethod
    def open(cls, path: str) -> Optional['JalrFile']:
        try:
            with zipfile.ZipFile(path) as container:
                members = container.namelist()
                data = json.loads(container.read("receipt.json"))
                jal_codes = json.loads(container.read(cls.JAL_CODES)) if cls.JAL_CODES in members else []
        except (OSError, KeyError, ValueError, zipfile.BadZipFile) as e:
            logging.debug(f"Receipt file skipped, {path}: {e}")
            return None
        try:
            name, _, version = data['schema'].partition('/')
            if name != cls.SCHEMA or version.split('.')[0] != cls.SCHEMA_MAJOR:
                logging.warning(f"Receipt file has unsupported format '{data['schema']}': {path}")
                return None
            if data['source'] not in (cls.CAMERA, cls.IMAGE, cls.PDF):
                logging.warning(f"Receipt file has unknown source '{data['source']}': {path}")
                return None
            return cls(path, data, members, jal_codes)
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
    def source(self) -> str:
        return self._source

    @property
    def captured_at(self) -> datetime:
        return self._captured_at

    @property
    def codes(self) -> list:
        return self._codes

    # (page, name of its image in the container) in page order; none for a document
    @property
    def images(self) -> list:
        return sorted((page, name) for page, name in self._pages if name)

    # (page, bytes) of the page images, in page order; an image that can't be read is left out
    def page_images(self) -> list:
        images = []
        try:
            with zipfile.ZipFile(self._path) as container:
                for page, name in self.images:
                    try:
                        images.append((page, container.read(name)))
                    except KeyError:
                        logging.warning(f"Receipt file has no page image '{name}': {self._path}")
        except (OSError, zipfile.BadZipFile) as e:
            logging.warning(f"Receipt file can't be read, {self._path}: {e}")
        return images

    # True if somebody has read the text of the images
    @property
    def has_text(self) -> bool:
        return not self._members.isdisjoint(self.PHONE_READINGS + (self.JAL_READING,))

    # {'engine', 'fragments'} of every reading of the images, those of the phone first. Raises OSError if the file
    # can't be read; a malformed reading is left out
    def readings(self) -> list:
        readings = []
        try:
            with zipfile.ZipFile(self._path) as container:
                for name in self.PHONE_READINGS + (self.JAL_READING,):
                    if name not in self._members:
                        continue
                    try:
                        data = json.loads(container.read(name))
                        readings.append({'engine': data['engine'],
                                         'fragments': [Fragment.load(x) for x in data['fragments']]})
                    except (KeyError, TypeError, ValueError) as e:
                        logging.warning(f"Receipt file has a malformed '{name}', {self._path}: {e!r}")
        except zipfile.BadZipFile as e:
            raise OSError(str(e)) from e
        return readings

    # True if the page images may hold a fiscal code that neither the phone nor jal has looked for hard enough
    @property
    def codes_to_search(self) -> bool:
        return self.JAL_CODES not in self._members and bool(self.images)

    # Keeps the codes that jal has found in the page images, so they are searched once only
    def store_codes(self, codes: list):
        self._codes = self._codes + codes
        self._members.add(self.JAL_CODES)     # isn't searched again even if it can't be stored
        self._add_member(self.JAL_CODES, [{"format": x.format, "raw": x.raw, "page": x.page} for x in codes])

    # True if jal has not read the text of the page images yet
    @property
    def text_to_read(self) -> bool:
        return self.JAL_READING not in self._members and bool(self.images)

    # Keeps the text that jal has recognized in the page images: {'engine', 'fragments'}
    def store_reading(self, reading: dict):
        self._add_member(self.JAL_READING, reading)

    # Adds a member of jal's own to the container, which is replaced as a whole: it is never left half-written
    def _add_member(self, name: str, content):
        unfinished = self._path + ".part"
        try:
            shutil.copy(self._path, unfinished)
            with zipfile.ZipFile(unfinished, 'a', zipfile.ZIP_DEFLATED) as container:
                container.writestr(name, json.dumps(content, ensure_ascii=False))
            os.replace(unfinished, self._path)
            self._members.add(name)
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
    return _wrap(folder, JalrFile.PDF, [{"page": x} for x in range(1, pages + 1)], codes, JalrFile.PDF_NAME, data,
                 captured_at)


# ... and an image, whose codes and text are looked for later. 'extension' is the image's own one.
def wrap_image(folder: str, data: bytes, extension: str, width: int, height: int, captured_at: datetime) -> str:
    name = f"scan-1.{extension}"
    return _wrap(folder, JalrFile.IMAGE, [{"page": 1, "file": name, "width": width, "height": height}], [], name, data,
                 captured_at)


def _wrap(folder: str, source: str, pages: list, codes: list, name: str, data: bytes, captured_at: datetime) -> str:
    receipt_id = str(uuid.uuid4())
    content = {
        "schema": f"{JalrFile.SCHEMA}/{JalrFile.SCHEMA_MAJOR}",
        "id": receipt_id,
        "captured_at": captured_at.isoformat(timespec='seconds'),
        "device": {"model": "jal"},
        "source": source,
        "pages": pages,
        "codes": [{"format": x.format, "raw": x.raw, "page": x.page} for x in codes]
    }
    path = os.path.join(folder, f"{captured_at.strftime('%Y%m%d-%H%M%S')}-{receipt_id[:8]}{JalrFile.EXTENSION}")
    unfinished = path + ".part"     # scan_inbox() lists a file only under its final name
    with zipfile.ZipFile(unfinished, 'w', zipfile.ZIP_DEFLATED) as container:
        container.writestr("receipt.json", json.dumps(content))
        container.writestr(name, data)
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
    PT_QR = "pt_qr"              # a scan with the Portuguese QR, which gives the date, the shop and the total
    UNVERIFIED = "unverified"    # a scan with text but no fiscal code, imported on confirmation only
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
    if receipt.source == JalrFile.PDF:
        return Route(Route.PDF, at_qr=at_qr)
    if at_qr is None:
        if receipt.has_text:
            return Route(Route.UNVERIFIED)
        return Route(Route.UNSUPPORTED, reason=Route.UNKNOWN_CODE if receipt.codes else Route.NO_CODE)
    if at_qr.total == 0:
        return Route(Route.UNSUPPORTED, reason=Route.NO_VALUE, at_qr=at_qr)
    if at_qr.doc_type not in AtQr.PURCHASES + AtQr.RETURNS:
        return Route(Route.UNSUPPORTED, reason=Route.DOCUMENT_TYPE, at_qr=at_qr)
    if at_qr.status != AtQr.NORMAL:
        return Route(Route.UNSUPPORTED, reason=Route.DOCUMENT_STATUS, at_qr=at_qr)
    return Route(Route.PT_QR, at_qr=at_qr)
