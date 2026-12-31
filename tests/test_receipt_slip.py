import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime
from decimal import Decimal

import pytest
from PySide6.QtWidgets import QMessageBox

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_ledger
from tests.test_at_qr import LIDL
from tests.test_receipt_inbox import make_jalr
from tests.test_receipt_inbox_dialog import inbox, owner, _card_account, _dialog, _listed, _load, _local, \
    _operations, _read_inbox, PROVEN, UNPROVEN
from tests.test_receipt_queue import _queue, _know_all, CARD
from jal.constants import PredefinedCategory
from jal.db.db import JalDB
from jal.db.operations import IncomeSpending, LedgerTransaction, Transfer
from jal.db.peer import JalPeer
from jal.data_import.receipt import LineTrust, Verdict
from jal.data_import.receipt_queue import InboxEntry
from jal.data_import.receipt_slip import find_slip

SCANNED = datetime(2026, 8, 15, 10, 0)

# The layouts are those of real slips, what they say is made up
CARD_SLIP = """CAFE DA PRACA
LISBOA
Ident. TPA: 01234567
26-08-14 18:42:10
Per:097 Tr:005 Mg713
VISA INTERNACIONAL
CARTAO: ****1234
TC: 1234567890ABCDEF
A0000000031010
COMPRA 11,94€
Id.Estab. :0001234567
AUT:123456 VISA DB N
CÓPIA CLIENTE
PROCESSADO POR SIBS"""
PARKING = """PARQUE CENTRAL
LISBOA
Terminal Pagamento Automatico: 01234567
2026-08-14 18:42:10 Per018 Tr063 Msg299
CARTAO: ****1234
COMPRA 2,70
Id Estab:0001234567 AUT:123456 VISA CR N"""
CASH_SLIP = """MB MULTIBANCO
N. CAIXA: 0035/0159/01 DATA: 2026-08-14
CONTA: 123456789012345 HORA: 18:42
MULTIBANCO ************1234 00
Levantamento
N. MOVIMENTO CARTAO: 53
MONTANTE: 20,00 Euro
SALDO CONTABILISTICO
EM 2026/08/14: 1.234,56 + EUR"""


# Rows as the text of a scan
def _printed(slip: str) -> str:
    return "\n".join(f"40 {x}" for x in slip.splitlines())


def _find(*texts, engines=("a", "b")):
    return find_slip([(engine, x.splitlines()) for engine, x in zip(engines, texts)], SCANNED)


# ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, amount, moment, shop, card", [
    (CARD_SLIP, "11.94", (18, 42, 10), "CAFE DA PRACA", "1234"),
    ("novobanco\n" + CARD_SLIP, "11.94", (18, 42, 10), "CAFE DA PRACA", "1234"),
    (PARKING, "2.70", (18, 42, 10), "PARQUE CENTRAL", "1234"),
    (CARD_SLIP.replace("COMPRA 11,94", "COMPRA 1.011,94"), "1011.94", (18, 42, 10), "CAFE DA PRACA", "1234"),
    (CARD_SLIP.replace("COMPRA", "DEVOLUÇÃO"), "-11.94", (18, 42, 10), "CAFE DA PRACA", "1234"),
    # ... with the usual mistakes of recognition
    (CARD_SLIP.replace("Ident. TPA", "ldent . TPA").replace("26-08-14 18:42:10", "26-08 -14 18 42:10"),
     "11.94", (18, 42, 10), "CAFE DA PRACA", "1234"),
    (CARD_SLIP.replace("CARTAO:", "CARTAO0:").replace("AUT:", "AUT;"), "11.94", (18, 42, 10), "CAFE DA PRACA", "1234"),
    (CARD_SLIP.replace("26-08-14", "26-0B-14"), "11.94", None, "CAFE DA PRACA", "1234"),
    (CARD_SLIP.replace("26-08-14", "26-09-14"), "11.94", None, "CAFE DA PRACA", "1234")     # later than the scan
])
def test_card_slip(text, amount, moment, shop, card):
    slip = _find(text)
    assert (slip.amount, slip.shop, slip.card, slip.is_cash) == (Decimal(amount), shop, card, False)
    assert slip.moment == (datetime(2026, 8, 14, *moment) if moment else None)
    assert text.splitlines()[slip.row].count(',') == 1


def test_cash_slip():
    slip = _find(CASH_SLIP)
    assert slip.is_cash and slip.amount == Decimal('20') and slip.moment == datetime(2026, 8, 14, 18, 42)


# A receipt with a slip under its items is a receipt, and one mark or two amounts are not enough for a slip
@pytest.mark.parametrize("text", [
    "LEITE 11,94 A\nTOTAL 11,94\nIVA 23% 2,23\n" + CARD_SLIP,
    "Fatura Simplificada FS 1/23\n" + CARD_SLIP,
    CARD_SLIP + "\n" + CARD_SLIP,
    "CAFE DA PRACA\nCOMPRA 11,94€\nAUT:123456",
    CARD_SLIP.replace("COMPRA 11,94€", "COMPRA"),
    CASH_SLIP.replace("MONTANTE: 20,00 Euro", ''),
    ''
])
def test_what_is_no_slip(text):
    assert _find(text) is None


# The amount is printed once, so what tells a misread one is that the engines read it differently
def test_recognitions_of_a_slip_are_compared():
    misread = CARD_SLIP.replace("11,94", "11,84")
    assert _find(CARD_SLIP, CARD_SLIP).agreed
    slip = _find(misread, CARD_SLIP, CARD_SLIP, engines=("a", "a", "b"))
    assert slip.amount == Decimal('11.94') and slip.reading == 1 and not slip.agreed
    assert not _find(CARD_SLIP, "ILLEGIBLE").agreed                       # the other engine doesn't confirm it
    slip = _find(CARD_SLIP.replace("****1234", ''), CARD_SLIP)
    assert slip.reading == 0 and slip.card == "1234"


# ----------------------------------------------------------------------------------------------------------------------
def _spend(amounts, timestamp, number='') -> int:
    LedgerTransaction.create_new(LedgerTransaction.IncomeSpending, {
        "timestamp": timestamp, "account_id": 1, "peer_id": 1, "number": number,
        "lines": [{"category_id": PredefinedCategory.Fees, "amount": Decimal(x)} for x in amounts]})
    return JalDB._read("SELECT MAX(oid) FROM actions")


def test_operation_of_the_same_amount_is_found(prepare_db_ledger):
    at, hours = 1786000000, 3600
    far = _spend(["-7.34", "-4.60"], at + 3 * hours)
    near = _spend(["-11.94"], at - hours, "A:1")
    _spend(["11.94"], at)
    _spend(["-11.95"], at)
    assert IncomeSpending.find_by_amount(Decimal('-11.94'), at, 4 * hours) == near
    assert IncomeSpending.find_by_amount(Decimal('-11.94'), at, 4 * hours, unnumbered=True) == far
    assert IncomeSpending.find_by_amount(Decimal('-11.94'), at, hours // 2) == 0
    assert IncomeSpending.find_by_amount(Decimal('-11.94'), at + 7 * hours, 4 * hours) == far     # to the second


def test_empty_shop_name_maps_to_no_peer(prepare_db_ledger):
    JalPeer(1).add_or_update_mapped_name('')
    assert JalDB._read("SELECT COUNT(*) FROM map_peer WHERE value=''") == 0
    JalDB._exec("INSERT INTO map_peer (value, mapped_to) VALUES ('', 1)", commit=True)
    assert JalPeer.get_id_by_mapped_name('') == 0


def test_last_chosen_peer_of_a_shop_is_remembered(prepare_db_ledger):
    other = JalPeer(data={'name': 'Another shop', 'parent': 0}, create=True)
    for peer in (JalPeer(1), other):
        peer.add_or_update_mapped_name("NIF 503340855")
        assert JalPeer.get_id_by_mapped_name("NIF 503340855") == peer.id()
    assert JalDB._read("SELECT COUNT(*) FROM map_peer WHERE value='NIF 503340855'") == 1


def test_slip_is_one_line_at_its_printed_time(owner, inbox):
    account_id = _card_account()
    make_jalr(inbox, "20260814-190000-00000001.jalr", text=_printed(CARD_SLIP), captured_at="2026-08-15T10:00:00+01:00")
    dialog = _dialog(owner)
    assert _listed(dialog) == ("CAFE DA PRACA", "11.94", "Card slip")
    _load(dialog)                                                           # nothing is asked
    assert dialog.ui.VerdictLbl.text() == "Card slip: one line of what was paid, the items aren't known"
    assert dialog.ui.SlipDateTime.dateTime() == _local(2026, 8, 14, 18, 42).addSecs(10)
    assert dialog.ui.AccountEdit.selected_id == account_id
    assert dialog.slip_lines['amount'].tolist() == [Decimal('-11.94')]
    assert dialog.slip_lines['trust'].tolist() == [LineTrust.READ]
    dialog.ui.PeerEdit.selected_id = 1
    dialog.slip_lines['category'] = PredefinedCategory.Fees
    dialog.addOperation()
    assert _operations() == 1 and dialog.ui.InboxList.rowCount() == 0
    assert JalDB._read("SELECT number FROM actions") == ''
    assert JalPeer.get_id_by_mapped_name("CAFE DA PRACA") == 1


# The payment may be in the ledger by its receipt, or the receipt comes after its slip: the user is warned and asked
@pytest.mark.parametrize("known, codes, text", [
    ("503340855:FS 1/2", [], _printed(CARD_SLIP)),
    ('', [], _printed(CARD_SLIP)),
    ('', [LIDL], PROVEN + CARD)
])
def test_payment_that_the_ledger_may_have(owner, inbox, monkeypatch, known, codes, text):
    _know_all()
    _spend(["-11.94"], _local(2026, 8, 14, 17, 0).toSecsSinceEpoch(), known)
    path = make_jalr(inbox, "20260814-190000-00000001.jalr", codes=codes, text=text)
    dialog = _dialog(owner)
    assert "The ledger has the same amount: 14/08/2026 17:00" in _listed(dialog)[2]
    assert not dialog.ui.InboxAddReadyBtn.isEnabled()
    _load(dialog)
    assert "The ledger has the same amount: 14/08/2026 17:00" in dialog.ui.VerdictLbl.text()
    dialog.ui.AccountEdit.selected_id = dialog.ui.PeerEdit.selected_id = 1
    dialog.slip_lines['category'] = PredefinedCategory.Fees
    answers = [QMessageBox.Yes, QMessageBox.No]
    monkeypatch.setattr(QMessageBox, "question", lambda *args: answers.pop())
    dialog.addOperation()
    assert _operations() == 1 and os.path.exists(path)
    dialog.addOperation()
    assert _operations() == 2 and not os.path.exists(path) and not answers


# Another receipt of the same amount has a number of its own
def test_receipt_isnt_compared_with_other_receipts(prepare_db_ledger, tmp_path):
    _spend(["-11.94"], _local(2026, 8, 14, 17, 0).toSecsSinceEpoch(), "503340855:FS 1/2")
    make_jalr(tmp_path, "20260814-190000-00000001.jalr", codes=[LIDL], text=PROVEN)
    assert _queue(tmp_path).entries[0].similar == 0


# A slip that waits together with its receipt repeats it, whichever of them is read first
@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
@pytest.mark.parametrize("receipt", [PROVEN, UNPROVEN])
def test_slip_repeats_its_receipt(prepare_db_ledger, tmp_path, order, receipt):
    for i, x in enumerate(order):
        make_jalr(tmp_path, f"20260814-19000{i}-0000000{i}.jalr", codes=[[LIDL], []][x],
                  text=[receipt, _printed(CARD_SLIP)][x])
    entries = _queue(tmp_path).entries
    slip, paper = entries[order.index(1)], entries[order.index(0)]
    assert slip.state == InboxEntry.REPEAT and slip.original is paper and paper.original is None


def test_two_payments_of_one_amount_are_two(prepare_db_ledger, tmp_path):
    for i, x in enumerate(("18:42:10", "19:02:10", "19:02:10")):
        make_jalr(tmp_path, f"20260814-19300{i}-0000000{i}.jalr", text=_printed(CARD_SLIP.replace("18:42:10", x)),
                  captured_at="2026-08-14T19:30:00+01:00")
    assert [x.state for x in _queue(tmp_path).entries] == [InboxEntry.SLIP, InboxEntry.SLIP, InboxEntry.REPEAT]


# ----------------------------------------------------------------------------------------------------------------------
# Taken cash is compared with the transfers of the user, and nothing is made of the slip
def test_cash_slip_is_only_compared(owner, inbox, monkeypatch):
    make_jalr(inbox, "20260814-190000-00000001.jalr", text=_printed(CASH_SLIP), captured_at="2026-08-15T10:00:00+01:00")
    dialog = _dialog(owner)
    assert _listed(dialog)[1:] == ("20.00", "Cash withdrawal, the ledger has no transfer of this amount at that time")
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: shown.append(args[3]))
    _load(dialog)
    assert len(shown) == 1 and "cash machine" in shown[0] and dialog.slip_lines is None
    at = _local(2026, 8, 14, 17, 0).toSecsSinceEpoch()
    account_id = _card_account()
    LedgerTransaction.create_new(LedgerTransaction.Transfer, {
        'withdrawal_timestamp': at, 'withdrawal_account': account_id, 'withdrawal': Decimal('20'),
        'deposit_timestamp': at, 'deposit_account': 1, 'deposit': Decimal('20')})
    dialog._queue.forget()
    _read_inbox(dialog)
    assert _listed(dialog)[2] == "Cash withdrawal, the ledger has its transfer"
    assert Transfer.find_withdrawal(Decimal('20'), at, 60) and not Transfer.find_withdrawal(Decimal('21'), at, 60)
    assert not Transfer.find_withdrawal(Decimal('20'), at + 120, 60)
    assert _operations() == 0
