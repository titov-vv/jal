import os
from decimal import Decimal
from typing import Optional
from PySide6.QtCore import QDateTime, QObject, QTimer, Signal
from jal.data_import.receipt import LineTrust, Verdict
from jal.data_import.receipt_api.receipt_api import ReceiptAPI
from jal.data_import.receipt_api.ru_fns import ReceiptRuFNS
from jal.data_import.receipt_inbox import JalrFile, Route, move_done, route, scan_inbox
from jal.data_import.receipt_reader import read_receipt, receipt_card
from jal.data_import.receipts.tokens import folded_code
from jal.db.account import JalAccount
from jal.db.asset import JalAsset
from jal.db.clock import local_zone
from jal.db.operations import IncomeSpending, LedgerTransaction, Transfer
from jal.db.peer import JalPeer
from jal.db.receipt_memory import JalLedgerHistory, JalReceiptMemory, recall_item

DAY = 86400
SAME_PAYMENT = 4 * 3600      # seconds between two records of one payment, at most


# The account whose card has these last digits, 0 if there is none; 'currency' is a code, any currency if empty
def account_by_card(digits: Optional[str], currency: str) -> int:
    currency_id = next((x.id() for x in JalAsset.get_currencies() if x.symbol() == currency), 0) if currency else 0
    if not digits or (currency and not currency_id):     # a currency the ledger doesn't have holds no account
        return 0
    return JalAccount.find_by_card(digits, currency_id).id()


# True if the ledger has the document; 'is_printed' tells that its number was read off the paper and not off a code
def is_imported(number: str, timestamp: int, is_printed: bool) -> bool:
    return bool(IncomeSpending.find_by_number(number)
                or is_printed and IncomeSpending.find_by_printed_number(number, timestamp))


# The operation that may be of the same payment: it has the same amount and is close in time. A receipt with a number
# isn't one of those that have another. 'content' is a ReceiptAPI; 0 if there is none.
def similar_operation(content: ReceiptAPI, amount: Decimal, timestamp: int) -> int:
    if not amount:
        return 0
    if content.verdict() == Verdict.CASH:
        return Transfer.find_withdrawal(abs(amount), timestamp, SAME_PAYMENT)
    return IncomeSpending.find_by_amount(amount, timestamp, SAME_PAYMENT, unnumbered=bool(content.number()))


# Writes a receipt into the ledger and remembers the shop and what its items became. 'lines' are {'name', 'amount',
# 'category', 'tag', 'printed'}, the last one is the name as printed or ''
def store_receipt(lines: list, timestamp: int, account_id: int, peer_id: int, shop_name: str, number: str,
                  note: str = ''):
    operation = {
        "timestamp": timestamp,
        "account_id": account_id,
        "peer_id": peer_id,
        "number": number,
        "lines": [{"category_id": x['category'], "tag_id": x['tag'] or None,     # a tag cleared in the editor is 0
                   "amount": x['amount'], "note": x['name']} for x in lines]
    }
    if note:
        operation["note"] = note
    LedgerTransaction.create_new(LedgerTransaction.IncomeSpending, operation)
    JalPeer(peer_id).add_or_update_mapped_name(shop_name)
    memory = JalReceiptMemory(peer_id)
    for x in lines:
        if x['printed']:
            memory.remember(x['printed'], x['name'] if x['name'] != x['printed'] else '', int(x['category']),
                            x['tag'] or None)


# ----------------------------------------------------------------------------------------------------------------------
# What is known of a receipt file before it is loaded
class InboxEntry:
    WAITING = "waiting"            # not read yet
    READY = "ready"                # proven by its fiscal code, and all that its operation needs is known
    PROVEN = "proven"              # ... but the user has something to set
    PRINTED = "printed"            # proven by its print alone, so its number is to be confirmed
    CHECK = "check"
    NO_CODE = "no_code"
    DOWNLOAD = "download"          # its lines come from the tax service
    SLIP = "slip"                  # of a card terminal: the payment without its items
    CASH = "cash"                  # of a cash machine: not imported
    IMPORTED = "imported"          # its document is in the ledger
    REPEAT = "repeat"              # another file of the inbox has the same document
    UNSUPPORTED = "unsupported"
    FAILED = "failed"

    def __init__(self, receipt: JalrFile):
        self.receipt = receipt
        self.content: Optional[ReceiptAPI] = None
        self.problem = ''                              # why there is no content
        self.original: Optional['InboxEntry'] = None   # the better file of the same document
        self.imported = False
        self.similar = 0                               # the operation of the ledger that may be of the same payment
        self.account_id = self.peer_id = 0
        self.note = ''                                 # what the seller's last receipt has
        self.lines = []                                # as store_receipt() takes them
        self.unknown = 0                               # lines whose category is a guess at most
        self.card = None
        self.reopen()

    # The file has got something new to read
    def reopen(self):
        self.route = route(self.receipt)
        self.stamp = self._stamp(self.receipt.path)
        self.is_read = self.is_judged = False

    # Takes the fiscal code of another photo of the same document
    def take_code(self, other: 'InboxEntry'):
        self.route = Route(Route.PDF if self.route.kind == Route.PDF else Route.PT_QR, at_qr=other.route.at_qr)
        self.is_read = self.is_judged = False

    # The file was changed by jal itself, and there is nothing new to read
    def stamp_again(self):
        self.stamp = self._stamp(self.receipt.path)

    @staticmethod
    def _stamp(path: str) -> int:
        return os.stat(path).st_mtime_ns if os.path.exists(path) else 0

    def is_changed(self) -> bool:
        return self.stamp != self._stamp(self.receipt.path)

    # Reads the file, which takes up to a second
    def read(self):
        self.is_read, self.content, self.problem = True, None, ''
        if self.route.kind == Route.UNSUPPORTED:
            return
        try:
            if self.route.kind == Route.FNS:
                self.content = ReceiptRuFNS(qr_text=self.route.code)
            else:
                self.content = read_receipt(self.receipt, self.route)
            self.card = receipt_card(self.receipt, self.content)
        except (OSError, ValueError) as e:
            self.content, self.problem = None, str(e)

    # Finds in the ledger all that it tells of the receipt
    def judge(self, history: JalLedgerHistory):
        self.is_judged, self.imported, self.lines, self.unknown = True, False, [], 0
        self.account_id = self.peer_id = self.similar = 0
        self.note = IncomeSpending.last_note_of_seller(self.number)
        if self.content is None:
            return
        self.imported = is_imported(self.number, self.timestamp, not self.is_coded)
        if self.total is not None:
            is_return = self.content.total() is not None and self.content.total() > 0
            self.similar = similar_operation(self.content, self.total if is_return else -self.total, self.timestamp)
        self.peer_id = JalPeer.get_id_by_mapped_name(self.content.shop_name()) or 0
        self.account_id = account_by_card(self.card, self.route.currency or self.content.currency())
        if self.route.kind == Route.FNS:
            return
        memory = JalReceiptMemory(self.peer_id) if self.peer_id else None
        for x in self.content.slip_lines():
            line = {'name': x['name'], 'amount': x['amount'], 'category': x.get('category', 0), 'tag': None,
                    'printed': x['name'], 'trust': x.get('trust', '')}
            if not line['category']:
                item, how = recall_item(x['name'], memory, history)
                if how in (JalReceiptMemory.EXACT, JalLedgerHistory.SAME_NOTE):
                    line.update(name=item['name'] or x['name'], category=item['category_id'], tag=item['tag_id'])
                else:
                    self.unknown += 1
            self.lines.append(line)

    @property
    def is_coded(self) -> bool:
        return self.route.at_qr is not None or self.route.kind == Route.FNS

    @property
    def number(self) -> str:
        if self.route.at_qr is not None:
            return self.route.at_qr.number
        return self.content.number() if self.content is not None else ''

    # When it was printed, 0 if that isn't known
    @property
    def timestamp(self) -> int:
        if self.content is None:
            return 0
        if self.route.kind == Route.FNS:         # the receipt itself isn't downloaded yet
            moment = QDateTime.fromString(self.content.date_time, "yyyyMMddThhmmss")
            moment.setTimeZone(local_zone())
            return moment.toSecsSinceEpoch()
        return self.content.datetime().toSecsSinceEpoch()

    # What was paid as far as anything confirms it, None if nothing does
    @property
    def total(self) -> Optional[Decimal]:
        if self.route.at_qr is not None:
            return self.route.at_qr.total
        if self.route.kind == Route.FNS:
            return self.content.amount if self.content is not None else None
        if self.content is None:
            return None
        if self.content.total() is not None:
            return abs(self.content.total())
        return self.content.paper().printed if self.content.paper() is not None else None

    @property
    def is_slip(self) -> bool:
        return self.content is not None and self.content.verdict() in (Verdict.SLIP, Verdict.CASH)

    @property
    def is_proven(self) -> bool:
        return self.content is not None and self.content.verdict() == Verdict.RECONCILED

    @property
    def state(self) -> str:
        if self.route.kind == Route.UNSUPPORTED:
            return self.UNSUPPORTED
        if not self.is_read or not self.is_judged:
            return self.WAITING
        if self.content is None:
            return self.FAILED
        if self.imported:
            return self.IMPORTED
        if self.original is not None:
            return self.REPEAT
        if self.route.kind == Route.FNS:
            return self.DOWNLOAD
        if self.is_proven:
            return self.READY if self._is_ready() else self.PROVEN
        return {Verdict.PRINTED: self.PRINTED, Verdict.NO_CODE: self.NO_CODE, Verdict.SLIP: self.SLIP,
                Verdict.CASH: self.CASH}.get(self.content.verdict(), self.CHECK)

    def _is_ready(self) -> bool:
        return self.route.at_qr is not None and self.account_id and self.peer_id and self.lines and not self.unknown \
            and not self.similar and not any(x['trust'] == LineTrust.MISSING for x in self.lines) \
            and sum((x['amount'] for x in self.lines), Decimal('0')) == self.content.total()

    # True if both files are of one document. A number that was read off the paper may have misread characters or no tax
    # number; where there is none the same total on the same day tells it. A slip belongs to a receipt of its time.
    def is_same(self, other: 'InboxEntry') -> bool:
        if self.is_coded and other.is_coded:
            return self.number == other.number
        slips = self.is_slip + other.is_slip
        if abs(self.timestamp - other.timestamp) >= (DAY, SAME_PAYMENT, 60)[slips]:
            return False
        if self.number and other.number:
            return self.has_number_of(other)
        return self.total is not None and self.total == other.total

    def has_number_of(self, other: 'InboxEntry') -> bool:
        documents = [folded_code(x.number.split(':', 1)[-1]) for x in (self, other)]
        return documents[0] != '' and documents[0] == documents[1]

    # Which of the files of one document is the one to import: the one whose lines are proven
    def rank(self) -> tuple:
        return self.is_proven, self.content.verdict() == Verdict.PRINTED, self.is_coded, not self.is_slip

    def store(self):
        store_receipt(self.lines, self.timestamp, self.account_id, self.peer_id, self.content.shop_name(), self.number,
                      self.note)
        move_done(self.receipt.path)


# ----------------------------------------------------------------------------------------------------------------------
# The receipt files of the inbox. They are read one by one while the user does something else
class ReceiptQueue(QObject):
    changed = Signal()       # something more is known of the entries

    PAUSE = 10               # milliseconds between two files, the window answers to the user in them

    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries = []
        self._history = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.PAUSE)
        self._timer.timeout.connect(self._go_on)

    # Lists the files of the folder; what is known of those that didn't change is kept
    def refresh(self, folder: str):
        known = {x.receipt.path: x for x in self.entries if not x.is_changed()}
        self.entries = [known.get(x.path) or InboxEntry(x) for x in scan_inbox(folder)]
        self._match()
        self._timer.start()

    def stop(self):
        self._timer.stop()

    def find(self, path: str) -> int:
        return next((i for i, x in enumerate(self.entries) if x.receipt.path == path), -1)

    # The file has got a code or a reading more
    def reopen(self, entry: InboxEntry):
        entry.reopen()
        self._timer.start()

    # What the notes of the ledger tell, read once it is needed
    def history(self) -> JalLedgerHistory:
        if self._history is None:
            self._history = JalLedgerHistory()
        return self._history

    # The ledger has changed
    def forget(self):
        self._history = None
        for x in self.entries:
            x.is_judged = False
        self._timer.start()

    def ready(self) -> list:
        return [x for x in self.entries if x.state == InboxEntry.READY]

    # Does what is next, returns False if there is nothing left to do
    def work(self) -> bool:
        entry = next((x for x in self.entries if not x.is_read), None)
        if entry is not None:
            entry.read()
        else:
            entry = next((x for x in self.entries if not x.is_judged), None)
            if entry is None:
                return False
        entry.judge(self.history())
        self._match()
        self.changed.emit()
        return True

    def _go_on(self):
        if self.work():
            self._timer.start()

    # Finds the files of the same document, all but the best of which are repeats. The best one may lack the fiscal code
    # that a repeat has.
    def _match(self):
        read = sorted((x for x in self.entries if x.is_read and x.content is not None),
                      key=lambda x: x.rank(), reverse=True)
        for i, entry in enumerate(read):
            entry.original = next((x for x in read[:i] if x.original is None and x.is_same(entry)), None)
        for entry in read:
            best = entry.original
            if best is not None and not best.is_coded and entry.route.kind == Route.PT_QR \
                    and entry.has_number_of(best) and entry.total == best.total:
                best.take_code(entry)
