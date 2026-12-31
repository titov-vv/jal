import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from decimal import Decimal

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_ledger
from tests.test_at_qr import LIDL
from tests.test_receipt_inbox import make_jalr, FNS
from tests.test_receipt_inbox_dialog import inbox, owner, _card_account, _dialog, _listed, _load, _local, \
    _operations, _read_inbox, PHARMACY, PROVEN, UNPROVEN, NUMBER
from jal.constants import PredefinedCategory
from jal.data_import.receipt import Verdict
from jal.db.db import JalDB
from jal.db.operations import IncomeSpending
from jal.db.peer import JalPeer
from jal.db.receipt_memory import JalLedgerHistory, JalReceiptMemory, recall_item
from jal.data_import import receipt_codes
from jal.data_import.receipt_codes import CodeSearch
from jal.data_import.receipt_queue import InboxEntry, ReceiptQueue, store_receipt
from jal.data_import.receipt_ready_dlg import ReadyReceiptsDialog
from jal.widgets.theme import Theme, Meaning

CARD = "\n40 CARTAO: ****1234"
SHOP = "NIF 503340855"
PRINTED = PROVEN.replace("40 LOJA", "40 LOJA\n40 NIF: 503340855\n40 FATURA N.: FS 001/6017\n40 2026-08-14 17:23")


def _queue(folder) -> ReceiptQueue:
    queue = ReceiptQueue()
    queue.refresh(str(folder))
    while queue.work():
        pass
    return queue


def _states(queue) -> list:
    return [x.state for x in queue.entries]


def _wait_for(condition) -> bool:
    for _ in range(500):
        if condition():
            return True
        QTest.qWait(10)
    return False


# The shop of LIDL, the card and the two items of PROVEN are known to the ledger
def _know_all() -> tuple:
    account_id = _card_account()
    JalPeer(1).add_or_update_mapped_name(SHOP)
    memory = JalReceiptMemory(1)
    memory.remember("LEITE", "Milk", PredefinedCategory.Fees, None)
    memory.remember("VINHO", '', PredefinedCategory.Taxes, None)
    return account_id, 1


def _store(number: str, note: str, timestamp: int = 1786000000):
    line = {'name': "Item", 'amount': Decimal('-1'), 'category': PredefinedCategory.Fees, 'tag': None, 'printed': ''}
    store_receipt([line], timestamp, 1, 1, SHOP, number, note)


@pytest.fixture
def accepted(monkeypatch):
    shown = []

    def answer(dialog):
        shown.append([[dialog.table.item(r, c).text() for c in range(dialog.table.columnCount())]
                      for r in range(dialog.table.rowCount())])
        return QDialog.Accepted
    monkeypatch.setattr(ReadyReceiptsDialog, "exec", answer)
    return shown


# ----------------------------------------------------------------------------------------------------------------------
def test_state_of_every_kind_of_file(prepare_db_ledger, tmp_path):
    make_jalr(tmp_path, "20260814-180000-00000001.jalr", codes=[PHARMACY], text=PROVEN)
    make_jalr(tmp_path, "20260814-180000-00000002.jalr", codes=[LIDL], text=UNPROVEN)
    make_jalr(tmp_path, "20260814-180000-00000003.jalr", text=UNPROVEN.replace("11,94", "15,50"))
    make_jalr(tmp_path, "20260814-180000-00000004.jalr", text=PRINTED.replace("6017", "6018"))
    make_jalr(tmp_path, "20260814-180000-00000005.jalr", codes=[FNS])
    make_jalr(tmp_path, "20260814-180000-00000006.jalr", source="image")
    make_jalr(tmp_path, "20260814-180000-00000007.jalr", source="pdf")
    queue = ReceiptQueue()
    queue.refresh(str(tmp_path))
    assert set(_states(queue)) == {InboxEntry.WAITING, InboxEntry.UNSUPPORTED}
    while queue.work():
        pass
    assert _states(queue) == [InboxEntry.PROVEN, InboxEntry.CHECK, InboxEntry.NO_CODE, InboxEntry.PRINTED,
                              InboxEntry.DOWNLOAD, InboxEntry.UNSUPPORTED, InboxEntry.FAILED]
    proven, _check, _no_code, printed, russian, _unsupported, failed = queue.entries
    assert proven.total == printed.total == Decimal('11.94') and len(proven.lines) == 2 and proven.unknown == 2
    assert printed.timestamp == _local(2026, 8, 14, 17, 23).toSecsSinceEpoch()
    assert russian.timestamp > 0 and russian.total > 0 and russian.lines == []
    assert failed.problem


def test_known_receipt_is_ready(prepare_db_ledger, tmp_path):
    account_id, peer_id = _know_all()
    make_jalr(tmp_path, "20260814-180000-00000001.jalr", codes=[LIDL], text=PROVEN + CARD)
    entry = _queue(tmp_path).entries[0]
    assert entry.state == InboxEntry.READY
    assert (entry.account_id, entry.peer_id, entry.number) == (account_id, peer_id, NUMBER)
    assert [(x['name'], x['amount'], x['category']) for x in entry.lines] == [
        ("Milk", Decimal('-7.34'), PredefinedCategory.Fees), ("VINHO", Decimal('-4.60'), PredefinedCategory.Taxes)]


# Anything that the user has still to say keeps the receipt out of those that are added together
@pytest.mark.parametrize("codes, text", [
    ([LIDL], PROVEN),                                            # no card, so no account
    ([PHARMACY], PROVEN + CARD),                                 # a shop that isn't known
    ([LIDL], PROVEN.replace("LEITE", "LEITE MAGRO") + CARD),     # an item like a known one is a guess
    ([LIDL], PROVEN.replace("VINHO", "QUEIJO") + CARD),          # an unknown item
    ([LIDL], UNPROVEN + CARD),
    ([], PRINTED + CARD)                                         # proven, but not by a fiscal code
])
def test_receipt_with_something_unknown_is_not_ready(prepare_db_ledger, tmp_path, codes, text):
    _know_all()
    JalPeer(1).add_or_update_mapped_name("LOJA")
    make_jalr(tmp_path, "20260814-180000-00000001.jalr", codes=codes, text=text)
    queue = _queue(tmp_path)
    assert queue.ready() == [] and queue.entries[0].state != InboxEntry.WAITING


# An identical note of the ledger is known, a similar one is a guess
def test_ledger_note_that_makes_a_line_known(prepare_db_ledger, tmp_path):
    account_id, _peer = _know_all()
    store_receipt([{'name': "QUEIJO FLAMENGO", 'amount': Decimal('-1'), 'category': PredefinedCategory.Fees,
                    'tag': None, 'printed': ''}], 1786000000, account_id, 1, "ANOTHER SHOP", '')
    history = JalLedgerHistory()
    item, how = recall_item("QUEIJO FLAMENGO", JalReceiptMemory(1), history)
    assert item['category_id'] == PredefinedCategory.Fees and how == JalLedgerHistory.SAME_NOTE
    assert recall_item("LEITE", JalReceiptMemory(1), history)[1] == JalReceiptMemory.EXACT
    assert recall_item("ZZZ", None, history) == (None, '')
    make_jalr(tmp_path, "20260814-180000-00000001.jalr", codes=[LIDL],
              text=PROVEN.replace("VINHO", "QUEIJO FLAMENGO") + CARD)
    assert _states(_queue(tmp_path)) == [InboxEntry.READY]


# ----------------------------------------------------------------------------------------------------------------------
def test_document_of_the_ledger_is_told(prepare_db_ledger, tmp_path):
    make_jalr(tmp_path, "20260814-180000-00000001.jalr", codes=[LIDL], text=PROVEN)
    make_jalr(tmp_path, "20260814-180000-00000002.jalr", text=PRINTED.replace("40 NIF: 503340855\n", ''))
    queue = _queue(tmp_path)
    assert _states(queue) == [InboxEntry.PROVEN, InboxEntry.PRINTED]
    line = {'name': 'A', 'amount': Decimal('-11.94'), 'category': PredefinedCategory.Fees, 'tag': None, 'printed': ''}
    for entry, number in zip(queue.entries, (NUMBER, "999999990:FS 001/6017")):
        store_receipt([line], entry.timestamp, 1, 1, "X", number)
    assert _states(queue) == [InboxEntry.PROVEN, InboxEntry.PRINTED]
    queue.forget()
    while queue.work():
        pass
    assert _states(queue) == [InboxEntry.IMPORTED, InboxEntry.IMPORTED]


# Two files of one document: the one whose lines are proven is the original wherever it stands
@pytest.mark.parametrize("texts, codes", [
    ((PROVEN, UNPROVEN), ([LIDL], [LIDL])),
    ((PRINTED, PRINTED.replace("40 VINHO | 520 4,60", "40 VINHO | 520 4,80")), ([], [])),
    ((PROVEN, PROVEN.replace("4,60 | 640", "4,80 | 640")), ([LIDL], [])),     # no number, but the same day and total
    ((PRINTED, PRINTED.replace("NIF: 503340855", "NIF: 503340").replace("4,60 | 640", "4,80 | 640")), ([], []))
])
@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_repeated_photo(prepare_db_ledger, tmp_path, texts, codes, order):
    moment = "2026-08-14T17:23:00+01:00"
    for i, x in enumerate(order):
        make_jalr(tmp_path, f"20260814-18000{i}-0000000{i}.jalr", text=texts[x], codes=codes[x], captured_at=moment)
    queue = _queue(tmp_path)
    best = queue.entries[order.index(0)]
    other = queue.entries[order.index(1)]
    assert best.original is None and best.state in (InboxEntry.PROVEN, InboxEntry.PRINTED)
    assert other.state == InboxEntry.REPEAT and other.original is best
    os.remove(best.receipt.path)
    queue.refresh(str(tmp_path))
    assert _states(queue) != [InboxEntry.REPEAT] and queue.entries == [other]


# A photo whose lines are proven by the print takes the code of another photo of the same document
def test_proven_photo_takes_the_code_of_its_repeat(owner, inbox):
    _know_all()
    printed = PRINTED.replace("FS 001/6017", "FS 0421/000317")
    make_jalr(inbox, "20260814-180000-00000001.jalr", text=printed + CARD, captured_at="2026-08-14T17:23:00+01:00")
    make_jalr(inbox, "20260814-180000-00000002.jalr", text=UNPROVEN, codes=[LIDL])
    dialog = _dialog(owner)
    first, second = dialog._queue.entries
    assert first.state == InboxEntry.READY and first.number == NUMBER and second.original is first
    assert _listed(dialog, 1)[2].startswith("Repeats the receipt")
    _load(dialog)
    assert dialog.receipt_api.number() == NUMBER and dialog.receipt_api.verdict() == Verdict.RECONCILED


# ... but not of one that only looks the same
def test_code_isnt_taken_without_the_same_number(owner, inbox):
    make_jalr(inbox, "20260814-180000-00000001.jalr", text=PROVEN)
    make_jalr(inbox, "20260814-180000-00000002.jalr", text=UNPROVEN, codes=[LIDL])
    dialog = _dialog(owner)
    first, second = dialog._queue.entries
    assert first.state == InboxEntry.PRINTED and not first.is_coded and second.original is first
    assert _listed(dialog, 1)[2].startswith("The same day and total")


@pytest.mark.parametrize("change, moment", [
    (("11,94", "11,95"), "2026-08-14T18:42:00+01:00"),
    (("LOJA", "LOJA"), "2026-08-16T18:42:00+01:00")
])
def test_receipts_of_another_day_or_total_are_no_repeats(prepare_db_ledger, tmp_path, change, moment):
    make_jalr(tmp_path, "20260814-180000-00000001.jalr", text=UNPROVEN)
    make_jalr(tmp_path, "20260814-180000-00000002.jalr", text=UNPROVEN.replace(*change), captured_at=moment)
    assert _states(_queue(tmp_path)) == [InboxEntry.NO_CODE, InboxEntry.NO_CODE]


# ----------------------------------------------------------------------------------------------------------------------
# The list is filled without a click, and a file that didn't change isn't read again
def test_files_are_read_in_the_background(prepare_db_ledger, tmp_path, monkeypatch):
    read = []
    original = InboxEntry.read
    monkeypatch.setattr(InboxEntry, "read", lambda entry: read.append(entry.receipt.name) or original(entry))
    first = make_jalr(tmp_path, "20260814-180000-00000001.jalr", codes=[LIDL], text=PROVEN)
    queue = ReceiptQueue()
    queue.refresh(str(tmp_path))
    assert _wait_for(lambda: _states(queue) == [InboxEntry.PROVEN])
    second = make_jalr(tmp_path, "20260814-180000-00000002.jalr", codes=[PHARMACY], text=PROVEN)
    queue.refresh(str(tmp_path))
    assert _wait_for(lambda: _states(queue) == [InboxEntry.PROVEN, InboxEntry.PROVEN])
    assert read == [os.path.basename(first), os.path.basename(second)]
    make_jalr(tmp_path, "20260814-180000-00000001.jalr", codes=[LIDL], text=UNPROVEN)
    os.utime(first, (1786000000, 1786000000))
    queue.refresh(str(tmp_path))
    assert _wait_for(lambda: _states(queue) == [InboxEntry.CHECK, InboxEntry.PROVEN])
    assert len(read) == 3
    queue.stop()


def test_missed_codes_are_searched_in_a_thread(owner, inbox, monkeypatch):
    searched = []
    monkeypatch.setattr(CodeSearch, "enabled", staticmethod(lambda: True))
    monkeypatch.setattr(receipt_codes, "pyzbar", True)
    monkeypatch.setattr(receipt_codes, "image_codes",
                        lambda pages, is_stopped: searched.append(len(pages)) or [(1, LIDL)])
    make_jalr(inbox, "20260814-180000-00000001.jalr", text=PROVEN)
    make_jalr(inbox, "20260814-180000-00000002.jalr", codes=[PHARMACY], text=PROVEN)
    dialog = _dialog(owner)
    entry = dialog._queue.entries[0]
    assert _wait_for(lambda: entry.route.at_qr is not None and entry.is_judged)
    assert entry.number == NUMBER and _listed(dialog)[:2] == (SHOP, "11.94")
    dialog.refreshInbox()
    QApplication.processEvents()
    assert searched == [1]                          # the file keeps the code, and the other one has its own
    dialog.close()


# ----------------------------------------------------------------------------------------------------------------------
def test_list_tells_what_a_proven_receipt_lacks(owner, inbox):
    make_jalr(inbox, "20260814-180000-00000001.jalr", codes=[LIDL], text=PROVEN + CARD)
    dialog = _dialog(owner)
    assert _listed(dialog) == (SHOP, "11.94", "Proven, to be set: shop, account, categories (2)")
    assert dialog.ui.InboxList.item(0, dialog.LINES).text() == "2"
    assert not dialog.ui.InboxAddReadyBtn.isEnabled()
    _know_all()
    dialog._queue.forget()
    _read_inbox(dialog)
    assert _listed(dialog)[2] == "Ready to be added"
    assert dialog.ui.InboxAddReadyBtn.isEnabled() and dialog.ui.InboxAddReadyBtn.text().endswith("(1)")


def test_ready_receipts_are_added_together(owner, inbox, accepted):
    account_id, peer_id = _know_all()
    ready = make_jalr(inbox, "20260814-180000-00000001.jalr", codes=[LIDL], text=PROVEN + CARD)
    other = make_jalr(inbox, "20260814-180000-00000002.jalr", codes=[PHARMACY], text=PROVEN + CARD)
    dialog = _dialog(owner)
    dialog.addReadyReceipts()
    assert len(accepted) == 1 and len(accepted[0]) == 1
    row = accepted[0][0]
    assert row[1] == JalPeer(peer_id).name() and row[2] == '' and row[4:6] == ["11.94", "2"] and "7.34" in row[6] and "4.60" in row[6]
    assert _operations() == 1
    assert JalDB._read("SELECT number, account_id, peer_id FROM actions") == [NUMBER, account_id, peer_id]
    assert JalDB._read_to_list("SELECT note, amount FROM action_details", cast=[str, Decimal]) \
        == [["Milk", Decimal('-7.34')], ["VINHO", Decimal('-4.6')]]
    assert not os.path.exists(ready) and os.path.exists(other)
    _read_inbox(dialog)
    assert dialog.ui.InboxList.rowCount() == 1 and not dialog.ui.InboxAddReadyBtn.isEnabled()


def test_ready_receipt_shows_and_gets_the_note_of_the_last_one(owner, inbox, accepted):
    account_id, peer_id = _know_all()
    _store("503340855:FS 1/1", "Weekly shopping")
    make_jalr(inbox, "20260814-180000-00000001.jalr", codes=[LIDL], text=PROVEN + CARD)
    _dialog(owner).addReadyReceipts()
    assert accepted[0][0][2] == "Weekly shopping"
    assert JalDB._read("SELECT note FROM actions WHERE number=:number", [(":number", NUMBER)]) == "Weekly shopping"


def test_note_of_the_sellers_last_operation(prepare_db_ledger):
    day = 86400
    _store("503340855:FS 1/2", "Second", 2 * day)
    _store("503340855:FS 1/1", "First", day)
    _store("50334085:FS 1/3", "Another seller", 3 * day)
    _store("FS 1/4", "No tax number", 4 * day)
    assert IncomeSpending.last_note_of_seller("503340855:FS 9/9") == "Second"
    assert [IncomeSpending.last_note_of_seller(x) for x in ("509103774:FS 1/1", "FS 1/5", ":FS 1/1", '')] == [''] * 4
    _store("503340855:FS 1/5", '', 5 * day)             # the user left it out, so it isn't offered again
    assert IncomeSpending.last_note_of_seller("503340855:FS 9/9") == ''


def test_offered_note_is_coloured_until_it_is_changed(owner, inbox):
    _know_all()
    _store("503340855:FS 1/1", "Weekly shopping")
    make_jalr(inbox, "20260814-180000-00000001.jalr", codes=[LIDL], text=PROVEN + CARD)
    make_jalr(inbox, "20260814-180000-00000002.jalr", codes=[PHARMACY], text=PROVEN + CARD)
    dialog = _dialog(owner)
    note, plain = dialog.ui.NoteEdit, dialog.ui.PeerEdit.palette().text().color()
    offered = Theme.text(Meaning.INFO)
    _load(dialog)
    assert note.text() == "Weekly shopping" and note.toolTip() and note.palette().text().color() == offered != plain
    QTest.keyClicks(note, "!")
    assert note.text() == "Weekly shopping!" and not note.toolTip() and note.palette().text().color() == plain
    dialog.ui.InboxList.setCurrentCell(1, 0)
    dialog.loadInboxReceipt()
    assert note.text() == '' and note.palette().text().color() == plain       # of a shop that has no receipts yet


# Nothing is stored without the click, and a receipt that was unchecked stays in the inbox
def test_ready_receipts_are_for_the_user_to_choose(owner, inbox, monkeypatch):
    _know_all()
    other = LIDL.replace("FS 0421/000317", "FS 0421/000318")
    paths = [make_jalr(inbox, f"20260814-18000{i}-0000000{i}.jalr", codes=[x], text=PROVEN + CARD)
             for i, x in enumerate((LIDL, other))]
    dialog = _dialog(owner)
    monkeypatch.setattr(ReadyReceiptsDialog, "exec", lambda window: QDialog.Rejected)
    dialog.addReadyReceipts()
    assert _operations() == 0

    def uncheck_first(window):
        window.table.item(0, 0).setCheckState(Qt.Unchecked)
        return QDialog.Accepted
    monkeypatch.setattr(ReadyReceiptsDialog, "exec", uncheck_first)
    dialog.addReadyReceipts()
    assert _operations() == 1 and [os.path.exists(x) for x in paths] == [True, False]


# The receipt in the form may have been changed there, so it is added on its own
def test_loaded_receipt_isnt_added_with_the_ready_ones(owner, inbox, accepted):
    _know_all()
    other = LIDL.replace("FS 0421/000317", "FS 0421/000318")
    paths = [make_jalr(inbox, f"20260814-18000{i}-0000000{i}.jalr", codes=[x], text=PROVEN + CARD)
             for i, x in enumerate((LIDL, other))]
    dialog = _dialog(owner)
    assert dialog.ui.InboxAddReadyBtn.text().endswith("(2)")
    _load(dialog)
    assert dialog.ui.InboxAddReadyBtn.text().endswith("(1)")
    dialog.addReadyReceipts()
    assert _operations() == 1 and [os.path.exists(x) for x in paths] == [True, False]
    assert dialog.receipt_api.number() == NUMBER and len(dialog.slip_lines) == 2
    _read_inbox(dialog)
    assert not dialog.ui.InboxAddReadyBtn.isEnabled()
    dialog.clearSlipData()
    assert dialog.ui.InboxAddReadyBtn.text().endswith("(1)")
