import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from PySide6.QtCore import Qt, QDateTime, QDate, QTime, QBuffer, QByteArray, QRect
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QWidget, QFileDialog, QHeaderView, QInputDialog, QLineEdit, QMessageBox
from PySide6.QtTest import QTest

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_ledger
from tests.test_at_qr import LIDL
from tests.test_receipt_inbox import make_jalr, reading_of, FNS
from tests.test_receipt_reading import rows_of
from tests.test_receipt_pdf import make_pdf, lidl_receipt, QR, invoice, invoice_fragments
from jal.constants import PredefinedCategory, PredefinedAccountType, AccountData
from jal.db.account import JalAccountCreator
from jal.db.db import JalDB
from jal.db.peer import JalPeer
from jal.db.receipt_memory import JalReceiptMemory
from jal.db.clock import local_zone
from jal.db.settings import JalSettings
from jal.db.operations import IncomeSpending, LedgerTransaction
from jal.data_import.receipt_api.pt_at_qr import AtQr
from jal.data_import.receipt import LineTrust, Verdict
from jal.data_import.receipt_codes import CodeSearch
from jal.data_import.receipt_inbox import JalrFile
from jal.data_import.receipt_api.offline_receipt import ReceiptOffline, paper_lines, line_of_row
from jal.data_import.receipt_ocr import ReceiptOcr, SECOND_READING_SETTING
from jal.data_import.receipt_reader import signed
from jal.data_import.receipts.reader import read_paper
from jal.data_import.receipts.rows import Fragment
from jal.data_import.receipt_api.ru_fns import ReceiptRuFNS
from jal.data_import.shop_receipt import ImportReceiptDialog, RECEIPT_INBOX_SETTING
from jal.widgets.helpers import forget_columns
from jal.widgets.reference_dialogs import CategoryListDialog, TagsListDialog
from jal.widgets.receipt_scan_view import ReceiptScanView

LISBON_SUMMER = timezone(timedelta(hours=1))
RUB, USD, EUR = 1, 2, 3       # currency ids of the test database
NUMBER = "503340855:FS 0421/000317"

# The total and the VAT table that the LIDL code signs
TOTALS = """
    40 TOTAL A PAGAR | 520 11,94
    40 Taxa Base Imp. Val.Total Val.IVA
    40 A | 120 6% | 300 6,92 | 460 7,34 | 620 0,42
    40 C | 120 23% | 300 3,74 | 460 4,60 | 620 0,86"""
PROVEN = "40 LOJA\n40 LEITE | 520 7,34 | 640 A\n40 VINHO | 520 4,60 | 640 C" + TOTALS
UNPROVEN = "40 LOJA\n40 LEITE | 520 10,00\n~40 PAO | 520 1,00\n40 TOTAL | 520 11,94"


def _local(year, month, day, hour=0, minute=0) -> QDateTime:
    return QDateTime(QDate(year, month, day), QTime(hour, minute), local_zone())


# ----------------------------------------------------------------------------------------------------------------------
def test_tier0_is_one_negative_line_of_the_total(prepare_db):
    receipt = ReceiptOffline.from_at_qr(AtQr.parse(LIDL), datetime(2026, 8, 14, 18, 42, tzinfo=LISBON_SUMMER))
    assert receipt.slip_lines() == [{'name': "NIF 503340855", 'amount': Decimal('-11.94')}]
    assert receipt.shop_name() == "NIF 503340855"
    assert receipt.number() == NUMBER
    assert receipt.datetime() == _local(2026, 8, 14, 18, 42)


def test_tier0_scanned_on_a_later_day_has_no_time(prepare_db):
    receipt = ReceiptOffline.from_at_qr(AtQr.parse(LIDL), datetime(2026, 8, 20, 9, 5, tzinfo=LISBON_SUMMER))
    assert receipt.datetime() == _local(2026, 8, 14)


def _paper(text, qr=None):
    lines = rows_of(text)
    return read_paper([Fragment(x.page, x.words, x.bbox) for x in lines], signed(AtQr.parse(qr)) if qr else None)


@pytest.mark.parametrize("printed, captured, moment", [
    ("14/08/2026 16:25", datetime(2026, 8, 20, 9, 5, tzinfo=LISBON_SUMMER), (2026, 8, 14, 16, 25)),
    ("14/08/2026 18:37", datetime(2026, 8, 14, 18, 42, tzinfo=LISBON_SUMMER), (2026, 8, 14, 18, 37)),
    ("13/08/2026 16:25", datetime(2026, 8, 14, 18, 42, tzinfo=LISBON_SUMMER), (2026, 8, 14, 18, 42)),     # another day
    ("13/08/2026 16:25", datetime(2026, 8, 20, 9, 5, tzinfo=LISBON_SUMMER), (2026, 8, 14))])
def test_tier0_printed_time_wins_over_the_scan_time(prepare_db, printed, captured, moment):
    receipt = ReceiptOffline.from_at_qr(AtQr.parse(LIDL), captured, paper=_paper(f"40 {printed}"))
    assert receipt.datetime() == _local(*moment)


def test_tier0_credit_note_is_money_back(prepare_db):
    credit_note = AtQr.parse(LIDL.replace("D:FS", "D:NC"))
    receipt = ReceiptOffline.from_at_qr(credit_note, datetime(2026, 8, 14, 18, 42, tzinfo=LISBON_SUMMER))
    assert receipt.slip_lines()[0]['amount'] == Decimal('11.94')


# ----------------------------------------------------------------------------------------------------------------------
PHARMACY = LIDL.replace("A:503340855", "A:509103774")     # a shop without a profile


# A code of a shop without a profile, by the total and the (base, tax) at 6% and at 23%
def _qr(total, reduced, normal=None, nif="509103774", doc_type="FS") -> str:
    tax = sum(Decimal(x[1]) for x in (reduced, normal) if x)
    return f"A:{nif}*B:999999990*C:PT*D:{doc_type}*E:N*F:20260814*G:FS 0421/000317*H:JFXK7T2P-317*I1:PT" \
        f"*I3:{reduced[0]}*I4:{reduced[1]}" + (f"*I7:{normal[0]}*I8:{normal[1]}" if normal else '') \
        + f"*N:{tax}*O:{total}*Q:aB3d*R:9999"


# Lines of a scan with the code, or without any, and whether they are proven
def _lines(text, qr=None) -> tuple:
    return paper_lines(_paper(text, qr), AtQr.parse(qr) if qr else None)


def _amounts(result: tuple) -> list:
    return [str(x['amount']) for x in result[0]]


def _proven_line(name, amount, source, **kwargs) -> dict:
    return dict(name=name, amount=Decimal(amount), trust=LineTrust.PROVEN, source=source, **kwargs)


def test_paper_items_are_lines(prepare_db):
    text = "40 LOJA\n40 LEITE | 520 5,93 | 640 A\n40 BANANA | 200 0,705 x 2,00 | 520 1,41 | 640 A\n" \
           "40 VINHO | 520 4,60 | 640 C"
    assert _lines(text + TOTALS, PHARMACY) == ([
        _proven_line("LEITE", '-5.93', (1,)), _proven_line("BANANA (0.705 x 2.00)", '-1.41', (2,)),
        _proven_line("VINHO", '-4.60', (3,))], True)
    assert _amounts(_lines(PROVEN, PHARMACY.replace("D:FS", "D:NC"))) == ['7.34', '4.60']     # money back


# Lines that miss the total of the code are loaded as read, nothing folded, for the user to check
def test_lines_that_miss_the_total_are_not_proven(prepare_db):
    lines, proven = _lines("40 LOJA\n40 LEITE | 520 12,94\n40 Promo | 520 1,00\n40 TOTAL | 520 11,90",
                           _qr("11.90", ("11.23", "0.67")))
    assert not proven
    assert [(x['name'], x['amount']) for x in lines] == [("LEITE", Decimal('-12.94')), ("Promo", Decimal('1.00'))]
    assert {x['trust'] for x in lines} == {LineTrust.READ}


PINGO_DOCE = PHARMACY.replace("A:" + PHARMACY[2:11], "A:500829993")
PAYMENTS = "\n40 V. Deposito Volta | 520 0,60\n40 Multibanco | 520 11,34"


def test_paper_voucher_is_a_discount_line(owner, inbox):
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[PINGO_DOCE], text=PROVEN + PAYMENTS)
    make_jalr(inbox, "20260814-184300-00000002.jalr", codes=[PINGO_DOCE.replace("G:", "G:X")],
              text="40 Resumo\n40 TOTAL A PAGAR | 520 11,94" + PAYMENTS)
    dialog = _dialog(owner)
    voucher = {'name': "V. Deposito Volta", 'category': PredefinedCategory.Discounts, 'tag': None,
               'amount': Decimal('0.60'), 'trust': '', 'source': (), 'printed': "V. Deposito Volta", 'memory': ''}
    for row, first in ((0, "LEITE"), (1, "NIF 500829993")):     # with items, and a QR alone
        dialog.ui.InboxList.setCurrentCell(row, 0)
        dialog.loadInboxReceipt()
        lines = dialog.slip_lines.to_dict('records')
        assert lines[0]['name'] == first and lines[-1] == voucher
        assert sum(x['amount'] for x in lines) == Decimal('-11.34')
        assert dialog.ui.DifferenceLbl.text() == "Difference: 0.00"     # the voucher is off the total to pay


# Items priced net of VAT add up to the QR's base 10.66: 6% 6.92 + 0.42, 23% 3.74 + 0.86 (items' own VAT 0.87)
NET = """40 LOJA
         40 LEITE | 400 6% | 520 6,92
         40 VINHO | 400 {} | 520 1,25
         40 CERVEJA | 400 23% | 520 1,24
         40 SUMO | 400 23% | 520 1,25
         40 TOTAL A PAGAR | 520 11,94"""
NET_TABLE = """
         40 Taxa Base Imp. Val.Total Val.IVA
         40 6,00% | 300 6,92 | 460 7,34 | 620 0,42
         40 23,00% | 300 3,74 | 460 4,60 | 620 0,86"""


def test_items_net_of_vat_get_it_added(prepare_db):
    result = _lines(NET.format("23%") + NET_TABLE, PHARMACY)
    assert result[1] and _amounts(result) == ['-7.34', '-1.53', '-1.53', '-1.54']


# Lines that need a row of the VAT table for their VAT and have none stay as read
@pytest.mark.parametrize("text", [NET.format("23%"), NET.format("13%") + NET_TABLE, NET.format("6%") + NET_TABLE])
def test_items_net_of_vat_need_their_vat_table_row(prepare_db, text):
    result = _lines(text, PHARMACY)
    assert not result[1] and _amounts(result) == ['-6.92', '-1.25', '-1.24', '-1.25']


# Each item's own VAT rounding puts net items a cent off the signed base: 10.95 at 6% against 10.94 + 0.66; the cent
# goes to the largest line. One VAT row holds an item of a misread code too.
@pytest.mark.parametrize("printed, proven, amounts", [
    (("1,75", "2,64", "3,02", "3,54"), True, ['-1.86', '-2.80', '-3.20', '-3.74']),
    (("1,75", "2,64", "3,02", "3,56"), False, ['-1.75', '-2.64', '-3.02', '-3.56']),      # 3 cents over, 2 allowed
    (("1,86", "2,80", "3,20", "3,73"), False, ['-1.86', '-2.80', '-3.20', '-3.73'])])     # with VAT nothing is allowed
def test_rounding_of_items_net_of_vat(prepare_db, printed, proven, amounts):
    items = '\n'.join(f"40 ITEM{i} | 400 {code} | 520 {amount}"
                      for i, (amount, code) in enumerate(zip(printed, ("1,75%", "6%", "6%", "6%"))))
    text = f"40 LOJA\n{items}\n40 TOTAL A PAGAR | 520 11,60\n40 Taxa Base Imp. Val.Total Val.IVA\n" \
           "40 6% | 300 10,94 | 460 11,60 | 620 0,66"
    result = _lines(text, _qr("11.60", ("10.94", "0.66")))
    assert result[1] == proven and _amounts(result) == amounts


# A discount off the whole receipt: 5.00 and 7.00 less 1.00, which the VAT rows share as 0.42 and 0.58
RECEIPT_DISCOUNT = """40 LOJA
                      40 (A) LEITE | 620 5,00
                      40 (C) SALMAO | 620 7,00
                      40 SUBTOTAL | 620 12,00
                      40 Desconto Cartao | 620 1,00
                      40 TOTAL A PAGAR | 620 11,00
                      100 %IVA Total Liq. IVA Total
                      20 (A) | 100 6,00% | 320 4,32 | 520 0,26 | 640 4,58
                      20 (C) | 100 23,00% | 320 5,22 | 520 1,20 | 640 6,42"""


def _discounted_qr(**kwargs) -> str:
    return _qr("11.00", ("4.32", "0.26"), ("5.22", "1.20"), **kwargs)


def test_receipt_discount_is_a_line_of_its_own(prepare_db):
    assert _lines(RECEIPT_DISCOUNT, _discounted_qr()) == ([
        _proven_line("LEITE", '-5.00', (1,)), _proven_line("SALMAO", '-7.00', (2,)),
        _proven_line("Desconto Cartao", '1.00', (4,), category=PredefinedCategory.Discounts)], True)
    result = _lines(RECEIPT_DISCOUNT, _discounted_qr(doc_type="NC"))
    assert result[1] and _amounts(result) == ['5.00', '7.00', '-1.00']


# What was taken off an item is folded into it, money back on an item is a line, a saving that is in the price already
# is left out
def test_item_discounts_are_folded_where_the_total_proves_them(prepare_db):
    table = "\n40 Taxa Base Imp. Val.Total Val.IVA\n40 A | 120 6% | 300 10,57 | 460 11,20 | 620 0,63"
    text = "40 LOJA\n40 LEITE | 520 5,00 | 640 A\n40 Promo | 520 0,50\n40 SALMAO | 520 7,00 | 640 A\n" \
           "40 TARA | 502 -0,30 | 640 A\n40 TOTAL | 520 11,20" + table
    assert _lines(text, _qr("11.20", ("10.57", "0.63"))) == ([
        _proven_line("LEITE", '-4.50', (1, 2)), _proven_line("SALMAO", '-7.00', (3,)),
        _proven_line("TARA", '0.30', (4,))], True)
    text = "40 LOJA\n40 LEITE | 520 5,00 | 640 A\n40 POUPANCA | 520 0,22\n40 SALMAO | 520 6,20 | 640 A\n" \
           "40 TOTAL | 520 11,20" + table
    assert _lines(text, _qr("11.20", ("10.57", "0.63"))) == ([
        _proven_line("LEITE", '-5.00', (1,)), _proven_line("SALMAO", '-6.20', (3,))], True)


# A Continente receipt: POUPANCA under an item is already in its price, 'Desconto Cartao' below SUBTOTAL is money off.
# What the total proves goes over that.
CONTINENTE = "502011475"


def test_proof_is_taken_over_the_shop_profile(prepare_db):
    text = "40 LOJA\n40 (A) LEITE | 520 5,00\n40 POUPANCA | 520 0,22\n40 (A) SALMAO | 520 7,00\n" \
           "40 TOTAL | 520 11,78\n100 %IVA Total Liq. IVA Total\n20 (A) | 100 6,00% | 320 11,11 | 520 0,67 | 640 11,78"
    result = _lines(text, _qr("11.78", ("11.11", "0.67"), nif=CONTINENTE))
    assert result[1] and _amounts(result) == ['-4.78', '-7.00']


# ----------------------------------------------------------------------------------------------------------------------
# What nothing proves is loaded as read: items as spent, every discount a line of its own, each line marked by how well
# it was read
def test_unproven_lines_are_loaded_as_read_and_marked_by_confidence(prepare_db):
    text = "40 LOJA\n40 LEITE | 520 12,94\n40 Promo | 520 1,00\n~40 PAO | 520 0,50\n" \
           "40 TARA | 502 -0,30\n40 TOTAL | 520 11,94"
    assert _lines(text, PHARMACY) == ([
        {'name': "LEITE", 'amount': Decimal('-12.94'), 'source': (1,), 'trust': LineTrust.READ},
        {'name': "Promo", 'amount': Decimal('1.00'), 'category': PredefinedCategory.Discounts, 'source': (2,),
         'trust': LineTrust.READ},
        {'name': "PAO", 'amount': Decimal('-0.50'), 'source': (3,), 'trust': LineTrust.UNRELIABLE},
        {'name': "TARA", 'amount': Decimal('0.30'), 'source': (4,), 'trust': LineTrust.READ}], False)
    assert _amounts(_lines(text, PHARMACY.replace("D:FS", "D:NC"))) == ['12.94', '-1.00', '0.50', '-0.30']


# Continente prints item savings that are in the price already: its profile leaves out those under an item
def test_shop_profile_leaves_out_item_discounts_already_in_the_price(prepare_db):
    text = "40 LOJA\n40 LEITE | 520 5,00\n40 POUPANCA | 520 0,22\n40 SUBTOTAL | 520 5,00\n" \
           "40 Desconto Cartao Utilizado | 520 1,00\n40 TOTAL | 520 9,99"
    amounts = {nif: _amounts(_lines(text, _qr("9.99", ("9.42", "0.57"), nif=nif)))
               for nif in (CONTINENTE, "509103774", "503340855")}
    assert amounts == {CONTINENTE: ['-5.00', '1.00'], "509103774": ['-5.00', '0.22', '1.00'],
                       "503340855": ['-5.00', '0.22', '1.00']}          # Lidl nets its discounts


# Nothing proves a scan without a fiscal code, however well it was read, and it is a purchase
def test_scan_without_a_code_has_unreliable_lines(prepare_db):
    text = "40 LOJA\n40 LEITE | 520 13,94\n40 Promo | 520 1,00\n40 TOTAL | 520 9,99"
    for qr, trust in ((PHARMACY, LineTrust.READ), (None, LineTrust.UNRELIABLE)):
        lines, proven = _lines(text, qr)
        assert not proven and [x['amount'] for x in lines] == [Decimal('-13.94'), Decimal('1.00')]
        assert {x['trust'] for x in lines} == {trust}


# A scan priced net of VAT without a VAT table: one bucket takes the QR's own tax to its base, 18.16 + 1.09 = 19.25
def test_unproven_lines_net_of_vat_get_it_added(prepare_db):
    qr, prices = _qr("19.25", ("18.16", "1.09")), ("3,02", "2,64", "1,75", "3,54", "2,64", "1,93", "2,64")
    items = [f"40 ITEM{i} | 520 {x}" for i, x in enumerate(prices)]
    result = _lines('\n'.join(["40 LOJA"] + items + ["40 TOTAL | 520 19,25"]), qr)
    assert not result[1] and {x['trust'] for x in result[0]} == {LineTrust.READ}
    assert _amounts(result) == ['-3.20', '-2.80', '-1.86', '-3.74', '-2.80', '-2.05', '-2.80']     # 3.54 gives a cent
    result = _lines('\n'.join(["40 LOJA"] + items[:-1] + ["40 TOTAL | 520 19,25"]), qr)
    assert sum(Decimal(x) for x in _amounts(result)) == Decimal('-15.52')     # neither the base nor the total: as read


# A line whose name was read without its amount comes as 0 and is marked so, however well the name was read
def test_line_with_unread_amount_is_marked_missing(prepare_db):
    lines, proven = _lines("40 LOJA\n40 (A) LEITE | 520 10,00\n40 (A) PAO\n40 TOTAL | 520 11,94", PHARMACY)
    assert not proven and [(x['name'], x['amount'], x['trust']) for x in lines] == [
        ("LEITE", Decimal('-10.00'), LineTrust.READ), ("PAO", Decimal('0.00'), LineTrust.MISSING)]


# ----------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def owner(prepare_db_ledger):
    parent = QWidget()
    yield parent
    parent.deleteLater()


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    folder = tmp_path / "inbox"
    folder.mkdir()
    JalSettings().setValue(RECEIPT_INBOX_SETTING, str(folder))
    JalSettings().setValue(SECOND_READING_SETTING, False)
    monkeypatch.setattr(CodeSearch, "enabled", staticmethod(lambda: False))
    return folder


# The window with all the files of its inbox read
def _dialog(owner) -> ImportReceiptDialog:
    dialog = ImportReceiptDialog(owner)
    _read_inbox(dialog)
    return dialog


def _read_inbox(dialog):
    while dialog._queue.work():
        pass


# What the list says of a file: (shop, total, state)
def _listed(dialog, row=0) -> tuple:
    return tuple(dialog.ui.InboxList.item(row, x).text() for x in (dialog.SHOP, dialog.TOTAL, dialog.STATE))


def _load_and_add(dialog, row=0):
    dialog.ui.InboxList.setCurrentCell(row, 0)
    dialog.loadInboxReceipt()
    dialog.ui.AccountEdit.selected_id = 1
    dialog.ui.PeerEdit.selected_id = 1
    dialog.slip_lines['category'] = PredefinedCategory.Fees
    dialog.addOperation()


def _operations() -> int:
    return JalDB._read("SELECT COUNT(*) FROM actions")


def test_no_inbox_folder(owner):
    dialog = _dialog(owner)
    assert dialog.ui.InboxList.rowCount() == 0
    assert not dialog.ui.InboxLoadBtn.isEnabled()
    assert not dialog.ui.InboxAddFilesBtn.isEnabled()
    assert "Preferences" in dialog.ui.InboxFolderLbl.text()


def test_inbox_is_listed(owner, inbox):
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL])
    make_jalr(inbox, "20260814-184300-00000002.jalr", source="image")
    dialog = _dialog(owner)
    assert dialog.ui.InboxFolderLbl.text() == str(inbox)
    assert dialog.ui.InboxList.rowCount() == 2
    assert dialog.ui.InboxList.item(0, dialog.SOURCE).text() == "Paper scan"
    assert _listed(dialog)[:2] == ("NIF 503340855", "11.94")
    assert _listed(dialog, 1)[2].startswith("Unsupported: no QR code found")


def test_image_imported_days_later_takes_the_printed_time(owner, inbox):
    make_jalr(inbox, "20260818-103810-00000001.jalr", source="image", codes=[LIDL],
              captured_at="2026-08-18T10:38:10+01:00", text="40 14/08/2026 16:25:09")
    dialog = _dialog(owner)
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    assert dialog.ui.SlipDateTime.dateTime() == QDateTime(QDate(2026, 8, 14), QTime(16, 25, 9), local_zone())


def test_paper_scan_is_imported_and_leaves_the_inbox(owner, inbox):
    path = make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL])
    dialog = _dialog(owner)
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    assert dialog.ui.SlipShopName.text() == "NIF 503340855"
    assert dialog.ui.SlipDateTime.dateTime() == _local(2026, 8, 14, 18, 42)
    assert dialog.slip_lines['amount'].tolist() == [Decimal('-11.94')]

    dialog.ui.AccountEdit.selected_id = 1
    dialog.ui.PeerEdit.selected_id = 1
    dialog.slip_lines['category'] = PredefinedCategory.Fees
    dialog.addOperation()
    oid = IncomeSpending.find_by_number(NUMBER)
    assert oid
    operation = IncomeSpending(oid)
    assert operation.amount() == Decimal('-11.94')
    assert operation.timestamp() == _local(2026, 8, 14, 18, 42).toSecsSinceEpoch()
    assert not os.path.exists(path)
    assert os.path.isfile(inbox / "done" / "20260814-184200-00000001.jalr")
    assert dialog.ui.InboxList.rowCount() == 0


def test_note_goes_to_the_operation_and_is_not_reused(owner, inbox):
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL])
    make_jalr(inbox, "20260814-184300-00000002.jalr", codes=[PHARMACY])
    dialog = _dialog(owner)
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    dialog.ui.NoteEdit.setText(" Weekly shopping ")
    dialog.ui.AccountEdit.selected_id = 1
    dialog.ui.PeerEdit.selected_id = 1
    dialog.slip_lines['category'] = PredefinedCategory.Fees
    dialog.addOperation()
    assert dialog.ui.NoteEdit.text() == ''
    _load_and_add(dialog)                     # the second receipt, without a note
    notes = JalDB._read_to_list("SELECT number, note, note IS NULL FROM actions WHERE number!='' ORDER BY oid")
    assert notes == [[NUMBER, "Weekly shopping", 0], [NUMBER.replace("503340855", "509103774"), '', 1]]


def test_category_is_set_for_lines_without_one(owner, inbox, monkeypatch):
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], text=PROVEN)
    dialog = _dialog(owner)
    assert not dialog.ui.AssignCategoryBtn.isEnabled()   # nothing to categorize yet
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    dialog.model.setData(dialog.model.index(0, 1), PredefinedCategory.Fees)

    def choose(category_dialog, enable_selection=False, selected=0):
        category_dialog.selected_id = PredefinedCategory.Taxes
        return choose.accepted
    monkeypatch.setattr(CategoryListDialog, "exec", choose)
    choose.accepted = False                              # a cancelled choice changes nothing
    dialog.ui.AssignCategoryBtn.click()
    assert dialog.slip_lines['category'].tolist() == [PredefinedCategory.Fees, 0]
    choose.accepted = True
    dialog.ui.AssignCategoryBtn.click()
    assert dialog.slip_lines['category'].tolist() == [PredefinedCategory.Fees, PredefinedCategory.Taxes]


def test_tag_is_set_for_lines_without_one(owner, inbox, monkeypatch):
    JalDB._exec("INSERT INTO tags (id, tag) VALUES (101, 'Trip')", commit=True)
    JalDB._exec("INSERT INTO tags (id, tag) VALUES (102, 'Gift')", commit=True)
    tag_id = 101
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], text=PROVEN)
    dialog = _dialog(owner)
    assert not dialog.ui.AssignTagBtn.isEnabled()        # nothing to tag yet
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    assert dialog.ui.AssignTagBtn.isEnabled()

    def choose(tags_dialog, enable_selection=False, selected=0):
        tags_dialog.selected_id = tag_id
        return choose.accepted
    monkeypatch.setattr(TagsListDialog, "exec", choose)
    choose.accepted = False                              # a cancelled choice changes nothing
    dialog.ui.AssignTagBtn.click()
    assert dialog.slip_lines['tag'].tolist() == [None, None]
    choose.accepted = True
    dialog.model.setData(dialog.model.index(0, 2), 102)  # a line that has its tag keeps it
    dialog.ui.AssignTagBtn.click()
    assert dialog.slip_lines['tag'].tolist() == [102, tag_id]
    dialog.model.setData(dialog.model.index(0, 2), tag_id)

    dialog.model.setData(dialog.model.index(1, 2), 0)    # the tag of a line is cleared in its editor
    dialog.ui.AccountEdit.selected_id = 1
    dialog.ui.PeerEdit.selected_id = 1
    dialog.slip_lines['category'] = PredefinedCategory.Fees
    dialog.addOperation()
    oid = IncomeSpending.find_by_number(NUMBER)
    tags = JalDB._read_to_list("SELECT tag_id, tag_id IS NULL FROM action_details WHERE pid=:oid ORDER BY id",
                               [(":oid", oid)])
    assert tags == [[tag_id, 0], ['', 1]]


def test_the_same_receipt_twice_is_refused(owner, inbox):
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL])
    make_jalr(inbox, "20260814-190000-00000002.jalr", source="image", codes=[LIDL])   # its screenshot as well
    dialog = _dialog(owner)
    before = _operations()
    _load_and_add(dialog)
    assert _operations() == before + 1
    _load_and_add(dialog)
    assert _operations() == before + 1
    assert sorted(os.listdir(inbox / "done")) == ["20260814-184200-00000001.jalr", "20260814-190000-00000002.jalr"]


def test_cleared_receipt_stays_in_the_inbox(owner, inbox):
    path = make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL])
    dialog = _dialog(owner)
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    dialog.clearSlipData()
    dialog.addOperation()                     # nothing is loaded any more
    assert os.path.isfile(path)
    assert IncomeSpending.find_by_number(NUMBER) == 0


def test_peer_of_the_last_receipt_is_not_reused(owner, inbox):
    JalPeer(1).add_or_update_mapped_name("NIF 503340855")
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL])
    make_jalr(inbox, "20260814-184300-00000002.jalr", codes=[LIDL.replace("A:503340855", "A:509999999")])
    dialog = _dialog(owner)
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    assert dialog.ui.PeerEdit.selected_id == 1
    dialog.ui.InboxList.setCurrentCell(1, 0)
    dialog.loadInboxReceipt()
    assert dialog.ui.PeerEdit.selected_id == 0


def test_unsupported_file_loads_nothing(owner, inbox, monkeypatch):
    path = make_jalr(inbox, "20260814-184300-00000002.jalr", source="image")
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda box, parent, title, text, *args: shown.append(text))
    dialog = _dialog(owner)
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    assert dialog.slip_lines is None and len(shown) == 1
    assert os.path.isfile(path)


# ----------------------------------------------------------------------------------------------------------------------
FNS_NUMBER = "7380440700000000:12345:1234567890"
# What FNS returns for a receipt, trimmed to the keys the dialog reads; amounts are in kopecks
FNS_SLIP = {'dateTime': 1705343400, 'operationType': 1, 'user': 'ООО "Магазин"',
            'items': [{'name': 'Хлеб', 'quantity': 1, 'price': 5990, 'sum': 5990},
                      {'name': 'Молоко', 'quantity': 2, 'price': 8990, 'sum': 17980}]}


def test_fns_number_comes_from_the_qr(owner):
    assert ReceiptRuFNS(qr_text=FNS).number() == FNS_NUMBER


def test_fns_file_goes_to_the_fns_download(owner, inbox, monkeypatch):
    path = make_jalr(inbox, "20240115-183000-00000003.jalr", codes=["4607035400014", FNS])
    dialog = _dialog(owner)
    assert _listed(dialog)[2] == "Russian receipt, its lines are downloaded"
    monkeypatch.setattr(dialog, "downloadSlipJSON", lambda: None)   # FNS itself is not asked
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    assert isinstance(dialog.receipt_api, ReceiptRuFNS)
    dialog.receipt_api.slip_json = FNS_SLIP
    dialog.slip_loaded()
    assert dialog.ui.SlipShopName.text() == 'ООО "Магазин"'
    assert dialog.slip_lines['amount'].tolist() == [Decimal('-59.9'), Decimal('-179.8')]

    dialog.ui.AccountEdit.selected_id = 1
    dialog.ui.PeerEdit.selected_id = 1
    dialog.slip_lines['category'] = PredefinedCategory.Fees
    dialog.addOperation()
    oid = IncomeSpending.find_by_number(FNS_NUMBER)
    assert oid
    assert IncomeSpending(oid).amount() == Decimal('-239.7')
    assert not os.path.exists(path)


def test_failed_fns_download_is_shown_and_clears_the_form(owner, inbox, monkeypatch):
    make_jalr(inbox, "20240114-120000-00000001.jalr", codes=[LIDL])
    path = make_jalr(inbox, "20240115-183000-00000003.jalr", codes=[FNS])
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda box, parent, title, text, *args: shown.append(text))
    monkeypatch.setattr(ReceiptRuFNS, "activate_session",
                        lambda self: (self.slip_load_failed.emit("FNS API failed with: 408/"), False)[1])
    dialog = _dialog(owner)
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    assert dialog.slip_lines is not None
    dialog.ui.InboxList.setCurrentCell(1, 0)
    dialog.loadInboxReceipt()
    assert shown == ["FNS API failed with: 408/"]
    assert dialog.slip_lines is None and dialog.receipt_api is None and dialog._inbox_file == ''
    assert os.path.isfile(path)


def test_malformed_fns_code_loads_nothing(owner, inbox, monkeypatch):
    path = make_jalr(inbox, "20240115-183000-00000004.jalr", codes=["t=yesterday&s=1&fn=1&i=1&fp=1&n=1"])
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda box, parent, title, text, *args: shown.append(text))
    dialog = _dialog(owner)
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    assert dialog.receipt_api is None and dialog.slip_lines is None
    assert len(shown) == 1 and "20240115-183000-00000004.jalr" in shown[0] and "pattern isn't recognized" in shown[0]
    assert os.path.isfile(path)


def test_file_that_fails_to_load_is_shown_and_keeps_the_form(owner, inbox, monkeypatch):
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL])
    make_jalr(inbox, "20260814-184300-00000002.jalr", source="pdf", pdf=b"%PDF-1.3 truncated")
    make_jalr(inbox, "20260814-184400-00000003.jalr", source="image")
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda box, parent, title, text, *args: shown.append(text))
    dialog = _dialog(owner)
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    loaded = dialog.receipt_api
    for row in (1, 2):
        dialog.ui.InboxList.setCurrentCell(row, 0)
        dialog.loadInboxReceipt()
    assert len(shown) == 2
    assert "20260814-184300-00000002.jalr" in shown[0] and "Receipt PDF can't be read" in shown[0]
    assert "20260814-184400-00000003.jalr" in shown[1] and "Unsupported: no QR code found" in shown[1]
    assert dialog.receipt_api is loaded and dialog._inbox_file.endswith("20260814-184200-00000001.jalr")


# ----------------------------------------------------------------------------------------------------------------------
def test_pdf_file_brings_its_items(owner, inbox):
    path = make_jalr(inbox, "20260814-190000-00000005.jalr", source="pdf", codes=[QR],
                     pdf=make_pdf(lidl_receipt(), form=True))
    dialog = _dialog(owner)
    assert _listed(dialog)[2].startswith("Proven")
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    assert dialog.slip_lines['name'].tolist() == ["TOMATE REDONDO (0.744 x 1.89)", "MORANGO 300G",
                                                  "CROISSANT CHOCOLATE 80GR (2 x 0.85)", "Saco de Papel"]
    assert sum(dialog.slip_lines['amount'].tolist()) == Decimal('-4.84')
    assert dialog.ui.SlipDateTime.dateTime() == _local(2026, 8, 14, 18, 53)

    dialog.ui.AccountEdit.selected_id = 1
    dialog.ui.PeerEdit.selected_id = 1
    dialog.slip_lines['category'] = PredefinedCategory.Fees
    dialog.addOperation()
    oid = IncomeSpending.find_by_number(NUMBER)
    assert oid and IncomeSpending(oid).amount() == Decimal('-4.84') and len(IncomeSpending(oid).lines()) == 4
    assert not os.path.exists(path)


def test_paper_scan_of_a_receipt_imported_as_pdf_is_refused(owner, inbox):
    make_jalr(inbox, "20260814-190000-00000005.jalr", source="pdf", pdf=make_pdf(lidl_receipt()))  # no QR read
    make_jalr(inbox, "20260814-190100-00000006.jalr", codes=[QR])
    dialog = _dialog(owner)
    before = _operations()
    _load_and_add(dialog)
    _load_and_add(dialog)
    assert _operations() == before + 1
    assert len(os.listdir(inbox / "done")) == 2


def test_unreadable_pdf_loads_nothing(owner, inbox, monkeypatch):
    path = make_jalr(inbox, "20260814-190000-00000007.jalr", source="pdf")
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda box, parent, title, text, *args: shown.append(text))
    dialog = _dialog(owner)
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    assert dialog.receipt_api is None and dialog.slip_lines is None
    assert len(shown) == 1 and "Receipt PDF can't be read" in shown[0]
    assert os.path.isfile(path)


# ----------------------------------------------------------------------------------------------------------------------
def test_green_paper_scan_brings_its_items(owner, inbox):
    text = PROVEN.replace("40 LEITE | 520 7,34 | 640 A",
                          "40 LEITE | 520 8,34 | 640 A\n40 Promoção Lidl Plus | 502 -1,00 | 640 A")
    path = make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], text=text)
    dialog = _dialog(owner)
    assert _listed(dialog)[:2] == ("NIF 503340855", "11.94")
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    assert dialog.slip_lines['name'].tolist() == ["LEITE", "VINHO"]
    assert dialog.slip_lines['amount'].tolist() == [Decimal('-7.34'), Decimal('-4.60')]
    assert dialog.slip_lines['trust'].tolist() == [LineTrust.PROVEN, LineTrust.PROVEN]
    assert dialog.ui.SlipDateTime.dateTime() == _local(2026, 8, 14, 18, 42)
    assert dialog.ui.VerdictLbl.text() == "Proven: the lines add up to the receipt's total"
    assert dialog.ui.TotalsLbl.text() == "Lines: -11.94    Receipt total: -11.94"
    assert dialog.ui.DifferenceLbl.text() == "Difference: 0.00"

    dialog.ui.AccountEdit.selected_id = 1
    dialog.ui.PeerEdit.selected_id = 1
    dialog.slip_lines['category'] = PredefinedCategory.Fees
    dialog.addOperation()
    oid = IncomeSpending.find_by_number(NUMBER)
    assert oid and IncomeSpending(oid).amount() == Decimal('-11.94')
    assert not os.path.exists(path)
    assert dialog.ui.VerdictLbl.text() == '' and dialog.ui.TotalsLbl.text() == ''     # nothing is loaded any more


def test_green_shared_image_brings_its_items(owner, inbox):
    make_jalr(inbox, "20260814-184200-00000001.jalr", source="image", codes=[LIDL], text=PROVEN)
    dialog = _dialog(owner)
    assert _listed(dialog)[:2] == ("NIF 503340855", "11.94")
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    assert dialog.slip_lines['name'].tolist() == ["LEITE", "VINHO"]
    assert dialog.slip_lines['trust'].tolist() == [LineTrust.PROVEN, LineTrust.PROVEN]
    assert dialog.ui.VerdictLbl.text() == "Proven: the lines add up to the receipt's total"


def test_receipt_discount_line_comes_with_its_category(owner, inbox):
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[_discounted_qr()], text=RECEIPT_DISCOUNT)
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.slip_lines['category'].tolist() == [0, 0, PredefinedCategory.Discounts]


def test_scan_without_items_is_one_line_of_the_total(owner, inbox):
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], text="40 LOJA")
    dialog = _dialog(owner)
    assert _listed(dialog)[:2] == ("NIF 503340855", "11.94")
    _load(dialog)
    assert dialog.slip_lines['name'].tolist() == ["NIF 503340855"]
    assert dialog.slip_lines['amount'].tolist() == [Decimal('-11.94')]
    assert dialog.slip_lines['trust'].tolist() == ['']
    assert dialog.ui.VerdictLbl.text() == "Check the lines: they don't add up to the total"


def _unreconciled(inbox, codes=(LIDL,), shop="LOJA") -> str:
    return make_jalr(inbox, "20260814-184200-00000001.jalr", codes=list(codes), text=UNPROVEN.replace("LOJA", shop))


def test_amber_paper_scan_brings_its_lines_to_check(owner, inbox):
    _unreconciled(inbox)
    dialog = _dialog(owner)
    assert _listed(dialog)[:2] == ("NIF 503340855", "11.94")
    assert not dialog.ui.AddLineBtn.isEnabled() and not dialog.ui.DeleteLineBtn.isEnabled()
    _load(dialog)
    assert dialog.slip_lines['amount'].tolist() == [Decimal('-10.00'), Decimal('-1.00')]
    assert dialog.slip_lines['trust'].tolist() == [LineTrust.READ, LineTrust.UNRELIABLE]
    assert dialog.ui.VerdictLbl.text() == "Check the lines: they don't add up to the total"
    assert dialog.ui.TotalsLbl.text() == "Lines: -11.00    Receipt total: -11.94"
    assert dialog.ui.DifferenceLbl.text() == "Difference: 0.94"
    assert dialog.ui.AddLineBtn.isEnabled() and dialog.ui.DeleteLineBtn.isEnabled()
    assert "Read well" in dialog.model.data(dialog.model.index(0, 0), Qt.ToolTipRole)
    assert "Check it" in dialog.model.data(dialog.model.index(1, 3), Qt.ToolTipRole)


def test_lines_are_fixed_by_hand_until_they_add_up(owner, inbox):
    _unreconciled(inbox)
    dialog = _dialog(owner)
    _load(dialog)
    model, delegate, editor = dialog.model, dialog.delegate, QLineEdit(dialog)
    editor.setText("1,44")                                    # PAO was misread: -1.44 would do, the sign is the user's
    delegate.setModelData(editor, model, model.index(1, 3))
    assert dialog.slip_lines['amount'].tolist() == [Decimal('-10.00'), Decimal('1.44')]
    assert dialog.slip_lines['trust'].tolist() == [LineTrust.READ, '']     # the user's amount carries no mark
    assert dialog.ui.DifferenceLbl.text() == "Difference: 3.38"
    editor.setText("one euro")                                # not an amount: the line stays
    delegate.setModelData(editor, model, model.index(1, 3))
    editor.setText("NaN")
    delegate.setModelData(editor, model, model.index(1, 3))
    assert dialog.slip_lines['amount'].tolist() == [Decimal('-10.00'), Decimal('1.44')]
    editor.setText("-1.44")
    delegate.setModelData(editor, model, model.index(1, 3))
    editor.setText(" PAO DE FORMA ")
    delegate.setModelData(editor, model, model.index(1, 0))
    assert dialog.slip_lines['name'].tolist() == ["LEITE", "PAO DE FORMA"]

    dialog.addLine()                                          # an item the phone missed
    assert model.rowCount() == 3 and dialog.slip_lines.iloc[2].tolist() == ['', 0, None, Decimal('0'), '', (), '', '']
    assert dialog.slip_lines['category'].dtype == int
    model.setData(model.index(2, 0), "SACO")
    model.setData(model.index(2, 3), Decimal('-0.60'))
    dialog.addLine()                                          # and a line added by mistake
    dialog.ui.LinesTableView.setCurrentIndex(model.index(3, 0))
    dialog.deleteLine()
    assert dialog.slip_lines['name'].tolist() == ["LEITE", "PAO DE FORMA", "SACO"]
    assert dialog.ui.TotalsLbl.text() == "Lines: -12.04    Receipt total: -11.94"
    assert dialog.ui.DifferenceLbl.text() == "Difference: -0.10"
    dialog.ui.LinesTableView.setCurrentIndex(model.index(2, 0))
    dialog.deleteLine()
    model.setData(model.index(0, 3), Decimal('-10.50'))
    assert dialog.ui.DifferenceLbl.text() == "Difference: 0.00"


# ----------------------------------------------------------------------------------------------------------------------
def _jpeg(width=200, height=300) -> bytes:
    image, data = QImage(width, height, QImage.Format_RGB32), QByteArray()
    image.fill(Qt.white)
    buffer = QBuffer(data)
    buffer.open(QBuffer.WriteOnly)
    assert image.save(buffer, "JPG")
    return bytes(data)


# LEITE is read, PAO only by its name; SACO and the coupon aren't in the column of the amounts and are read as no item
SCAN = """40 SHOP
          40 (A) LEITE | 520 10,00
          40 (A) PAO DE FORMA
          40 SACO | 300 0,10 | 400 A
          40 Desc. cupao | 260 -0,50
          40 TOTAL | 520 11,94"""


# A scan with its page image
def _scan_with_picture(inbox, text=SCAN) -> str:
    return make_jalr(inbox, "20260814-184200-8f2a1c44.jalr", codes=[LIDL], text=text, image=_jpeg(700, 500))


# Rows of the scan that are marked on its picture
def _marked(view, text=SCAN) -> list:
    boxes = [x.bbox for x in rows_of(text)]
    return [boxes.index(tuple(int(v) for v in x.rect().getRect())) for x in view._marks]


def test_scan_is_shown_beside_the_lines_and_the_selected_line_is_marked(owner, inbox):
    _scan_with_picture(inbox)
    dialog = _dialog(owner)
    view = dialog.ui.ScanView
    assert view.isHidden() and not view.has_pages()
    _load(dialog)
    assert not view.isHidden() and view.has_pages()
    assert view.scene().sceneRect().size().toTuple() == (700, 500)
    assert view.offered_rows() == [3, 4]                               # the body rows that are no line
    dialog.ui.LinesTableView.setCurrentIndex(dialog.model.index(0, 0))
    assert _marked(view) == [1]
    dialog.ui.LinesTableView.setCurrentIndex(dialog.model.index(1, 0))
    assert _marked(view) == [2]
    dialog.clearSlipData()
    assert view.isHidden() and not view.has_pages()


# The scan pane widens the window and gives the width back; the form keeps its width, the pane's is remembered
def test_scan_pane_widens_the_window(owner, inbox, monkeypatch):
    _scan_with_picture(inbox)
    monkeypatch.setattr(ImportReceiptDialog, "screen", lambda _self: _Screen(3000))    # the test screen is 800 wide
    JalSettings().setValue(ImportReceiptDialog.SCAN_WIDTH_KEY, 260)
    dialog = _shown_dialog(owner)
    window, form = dialog.width(), dialog.ui.FormPane.width()
    _load(dialog)
    QTest.qWait(200)
    assert dialog.ui.ScanView.width() == 260 and abs(dialog.ui.FormPane.width() - form) <= 3
    assert dialog.width() == window + dialog.ui.ScanSplitter.handleWidth() + 260
    dialog.ui.ScanSplitter.setSizes([form - 20, 280])
    QTest.qWait(200)
    dialog.clearSlipData()
    QTest.qWait(200)
    assert dialog.ui.ScanView.isHidden() and dialog.width() == window - 20
    _load(dialog)
    dialog.close()      # with the pane shown, and its geometry is stored without it
    assert dialog.width() == window - 20 and JalSettings().getInt(ImportReceiptDialog.SCAN_WIDTH_KEY) == 280
    reopened = _shown_dialog(owner)
    _load(reopened)
    QTest.qWait(200)
    assert reopened.ui.ScanView.width() == 280
    reopened.close()


# A window the screen has no room to widen takes the scan pane from the form, and gives it back
def test_scan_pane_of_a_window_as_wide_as_the_screen(owner, inbox, monkeypatch):
    monkeypatch.setattr(ImportReceiptDialog, "screen", lambda _self: _Screen(1000))   # fits the form in any font
    _scan_with_picture(inbox)
    dialog = _shown_dialog(owner, width=1000)
    window, form = dialog.width(), dialog.ui.FormPane.width()
    _load(dialog)
    QTest.qWait(200)
    assert dialog.width() == window and dialog.ui.FormPane.width() < form
    dialog.clearSlipData()
    QTest.qWait(200)
    assert dialog.width() == window and abs(dialog.ui.FormPane.width() - form) <= 3
    dialog.close()


def test_a_long_inbox_path_does_not_widen_the_window(owner, inbox):
    width = _dialog(owner).minimumSizeHint().width()
    folder = inbox / ('x' * 200)
    folder.mkdir()
    JalSettings().setValue(RECEIPT_INBOX_SETTING, str(folder))
    dialog = _dialog(owner)
    assert dialog.minimumSizeHint().width() == width
    assert dialog.ui.InboxFolderLbl.toolTip() == str(folder)


class _Screen:
    def __init__(self, width: int):
        self._width = width

    def availableGeometry(self):
        return QRect(0, 0, self._width, 1000)


def _shown_dialog(owner, width=None) -> ImportReceiptDialog:
    dialog = _dialog(owner)
    if width is not None:
        dialog.resize(width, dialog.height())
    dialog.show()
    QTest.qWait(200)
    return dialog


# A fitted picture about as tall as the view used to toggle the scroll bar on every resize, forever
def test_scan_view_width_does_not_depend_on_the_picture(owner):
    owner.resize(400, 600)
    view = ReceiptScanView(owner)
    view.resize(400, 600)
    owner.show()
    QTest.qWait(200)
    widths = []
    for height in (100, 5000):
        view.set_pages([(1, _jpeg(200, height))])
        QApplication.processEvents()
        widths.append(view.viewport().width())
    assert widths[0] == widths[1]


def test_scan_without_a_readable_picture_and_a_pdf_show_no_pane(owner, inbox):
    make_jalr(inbox, "20260814-184200-8f2a1c44.jalr", codes=[LIDL], text=PROVEN)
    make_jalr(inbox, "20260814-190000-ab12cd34.jalr", source="pdf", pdf=make_pdf(lidl_receipt()))
    dialog = _dialog(owner)
    for row in (0, 1):
        _load(dialog, row)
        assert dialog.slip_lines is not None and dialog.ui.ScanView.isHidden()


def test_proven_scan_offers_no_rows(owner, inbox):
    _scan_with_picture(inbox, text=PROVEN)
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.ui.VerdictLbl.text() == "Proven: the lines add up to the receipt's total"
    assert dialog.ui.ScanView.has_pages() and dialog.ui.ScanView.offered_rows() == []


def test_row_of_the_scan_becomes_a_line(owner, inbox):
    _scan_with_picture(inbox)
    dialog = _dialog(owner)
    _load(dialog)
    view = dialog.ui.ScanView
    view.row_activated.emit(3)
    view.row_activated.emit(4)
    assert dialog.slip_lines[['name', 'amount', 'trust', 'source']].values.tolist()[2:] == [
        ["SACO", Decimal('-0.10'), LineTrust.UNRELIABLE, (3,)],
        ["Desc. cupao", Decimal('0.50'), LineTrust.UNRELIABLE, (4,)]]
    assert dialog.slip_lines['category'].dtype == int
    assert view.offered_rows() == [] and dialog.ui.LinesTableView.currentIndex().row() == 3
    assert _marked(view) == [4]


def test_row_of_the_scan_is_read_for_its_amount():
    minus = Decimal('-1')
    assert line_of_row("SACO 0,10 A", minus) == {'name': "SACO", 'amount': Decimal('-0.10'), 'trust': LineTrust.UNRELIABLE}
    assert line_of_row("Desc. cupao - 0.50", minus)['amount'] == Decimal('0.50')
    assert line_of_row("SACO 0,10", Decimal('1'))['amount'] == Decimal('0.10')             # a credit note
    for text in ("PAO DE FORMA", "IVA 23, 00%", "2 x 0,50 LEITE", "0,10"):                 # no amount at the row's end
        assert line_of_row(text, minus) == {'name': text, 'amount': Decimal('0'), 'trust': LineTrust.MISSING}


# The line of an amount the phone couldn't read: it is offered what makes the lines add up, and stops the import
def test_missing_amount_is_offered_the_difference(owner, inbox):
    _scan_with_picture(inbox)
    dialog = _dialog(owner)
    _load(dialog)
    model, delegate, editor = dialog.model, dialog.delegate, QLineEdit(dialog)
    assert dialog.slip_lines['trust'].tolist() == [LineTrust.READ, LineTrust.MISSING]
    assert dialog.ui.DifferenceLbl.text() == "Difference: 1.94"
    assert "wasn't read" in model.data(model.index(1, 3), Qt.ToolTipRole)
    operations = _operations()
    dialog.ui.AccountEdit.selected_id = 1
    dialog.ui.PeerEdit.selected_id = 1
    dialog.slip_lines['category'] = PredefinedCategory.Fees
    dialog.addOperation()
    assert _operations() == operations and dialog.slip_lines is not None      # refused with an amount missing
    delegate.setEditorData(editor, model.index(0, 3))
    assert editor.text() == "-10.00"                                          # a read line keeps its own amount
    delegate.setEditorData(editor, model.index(1, 3))
    assert editor.text() == "-1.94"
    delegate.setModelData(editor, model, model.index(1, 3))
    assert dialog.slip_lines['trust'].tolist() == [LineTrust.READ, '']
    assert dialog.ui.DifferenceLbl.text() == "Difference: 0.00"
    dialog.addOperation()
    assert _operations() == operations + 1


# ----------------------------------------------------------------------------------------------------------------------
# What a receipt's lines became is remembered per peer and comes back with the shop's next receipt
def _visit(inbox, name, number, *rows) -> str:
    qr = LIDL.replace("G:FS 0421/000317", f"G:FS 0421/{number}")
    return make_jalr(inbox, name, codes=[qr], text='\n'.join(("40 LOJA",) + rows + ("40 TOTAL | 520 11,94",)))


def test_item_names_and_categories_are_remembered_per_peer(owner, inbox):
    _visit(inbox, "20260814-184200-00000001.jalr", "000317", "40 BANANA KG | 260 0,705 x 2,00 | 520 1,41",
           "40 HUGGS CUECAS T5 24U | 502 10,53")
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.slip_lines['category'].tolist() == [0, 0] and dialog.slip_lines['memory'].tolist() == ['', '']
    model = dialog.model
    model.setData(model.index(0, 1), PredefinedCategory.Fees)          # the banana keeps its printed name
    model.setData(model.index(1, 0), "diapers")
    model.setData(model.index(1, 1), PredefinedCategory.Taxes)
    model.setData(model.index(1, 2), 1)
    dialog.ui.AccountEdit.selected_id = 1
    dialog.ui.PeerEdit.selected_id = 1
    dialog.addOperation()
    assert _operations() == 1

    # the next visit: another weight of bananas, the diapers read a letter off, and a new item
    _visit(inbox, "20260821-184200-00000002.jalr", "000400", "40 BANANA KG | 260 1,500 x 2,00 | 520 3,00",
           "40 HUGS CUECAS T5 24U | 520 8,44", "40 LEITE | 520 0,50")
    dialog.refreshInbox()
    _load(dialog)                                                      # the peer is known by the shop's name
    assert dialog.slip_lines[['name', 'category', 'tag', 'memory']].values.tolist() == [
        ["BANANA KG (1.5 x 2.00)", PredefinedCategory.Fees, None, JalReceiptMemory.EXACT],
        ["diapers", PredefinedCategory.Taxes, 1, JalReceiptMemory.GUESS],
        ["LEITE", 0, None, '']]
    assert "printed as 'BANANA KG (1.5 x 2.00)'" in dialog.model.data(dialog.model.index(0, 0), Qt.ToolTipRole)
    assert "A guess" in dialog.model.data(dialog.model.index(1, 1), Qt.ToolTipRole)
    assert "printed as" not in dialog.model.data(dialog.model.index(2, 0), Qt.ToolTipRole)
    dialog.model.setData(dialog.model.index(1, 1), PredefinedCategory.Fees)     # the guess is corrected
    assert dialog.slip_lines['memory'].tolist() == [JalReceiptMemory.EXACT, '', '']
    dialog.model.setData(dialog.model.index(2, 1), PredefinedCategory.Fees)
    dialog.ui.AccountEdit.selected_id = 1
    dialog.addOperation()
    assert _operations() == 2
    memory = JalReceiptMemory(1)
    assert memory.find("HUGS CUECAS T5 24U") == (
        {'printed': "HUGS CUECAS T5 24U", 'name': "diapers", 'category_id': PredefinedCategory.Fees, 'tag_id': 1},
        JalReceiptMemory.EXACT)
    assert memory.find("LEITE")[0]['name'] == ''                       # kept as printed
    assert JalReceiptMemory(2).find("LEITE") == (None, '')             # another peer remembers nothing


# A receipt of a shop met for the first time is recalled once its peer is chosen; lines with a category keep it
def test_lines_are_recalled_when_the_peer_is_chosen(owner, inbox):
    JalReceiptMemory(1).remember("LEITE", "milk", PredefinedCategory.Taxes, None)
    JalReceiptMemory(1).remember("PAO", "", PredefinedCategory.Taxes, None)
    _visit(inbox, "20260814-184200-00000001.jalr", "000317", "40 LEITE | 520 1,41", "40 PAO | 502 10,53")
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.ui.PeerEdit.selected_id == 0 and dialog.slip_lines['category'].tolist() == [0, 0]
    dialog.model.setData(dialog.model.index(1, 1), PredefinedCategory.Fees)
    dialog.ui.PeerEdit.selected_id = 1
    dialog.ui.PeerEdit.changed.emit()                                  # as the selector does on the user's choice
    assert dialog.slip_lines[['name', 'category', 'memory']].values.tolist() == [
        ["milk", PredefinedCategory.Taxes, JalReceiptMemory.EXACT], ["PAO", PredefinedCategory.Fees, '']]


def test_lines_that_dont_add_up_are_added_on_confirmation_only(owner, inbox, monkeypatch):
    path = _unreconciled(inbox)
    dialog = _dialog(owner)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args: asked.append(args[3]) or QMessageBox.No)
    _load_and_add(dialog)
    assert len(asked) == 1 and "0.94" in asked[0]
    assert _operations() == 0 and os.path.exists(path) and dialog.slip_lines is not None
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    dialog.addOperation()
    assert IncomeSpending(IncomeSpending.find_by_number(NUMBER)).amount() == Decimal('-11.00')
    assert not os.path.exists(path)


def test_receipt_without_lines_is_not_added(owner, inbox):
    _unreconciled(inbox)
    dialog = _dialog(owner)
    _load(dialog)
    dialog.model.removeRows(0, 2)
    assert dialog.ui.TotalsLbl.text() == "Lines: 0.00    Receipt total: -11.94"
    dialog.ui.AccountEdit.selected_id = 1
    dialog.ui.PeerEdit.selected_id = 1
    dialog.addOperation()
    assert _operations() == 0


def test_green_items_that_dont_add_up_are_loaded_as_read(owner, inbox):
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], text="40 LEITE | 520 1,94\n40 TOTAL | 520 11,94")
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.slip_lines['amount'].tolist() == [Decimal('-1.94')]
    assert dialog.ui.VerdictLbl.text() == "Check the lines: they don't add up to the total"
    assert dialog.ui.DifferenceLbl.text() == "Difference: 10.00"


# The page images of a scan without a code are searched for it when it is loaded, once per file
def test_code_missed_by_the_phone_is_found_on_load(owner, inbox, monkeypatch):
    path = _unreconciled(inbox, codes=())
    searched, asked = [], []
    monkeypatch.setattr("jal.data_import.receipt_codes.pyzbar", True)
    monkeypatch.setattr("jal.data_import.receipt_codes.image_codes", lambda pages: searched.append(pages) or [(1, LIDL)])
    monkeypatch.setattr(QMessageBox, "question", lambda *args: asked.append(1) or QMessageBox.No)
    dialog = _dialog(owner)
    assert _listed(dialog)[2] == "Check the lines, there is no fiscal code"
    _load(dialog)
    _read_inbox(dialog)
    assert _listed(dialog) == ("NIF 503340855", "11.94", "Check the lines")
    assert dialog.receipt_api.number() == NUMBER and not asked
    dialog = _dialog(owner)                                   # the file keeps what was found
    assert _listed(dialog) == ("NIF 503340855", "11.94", "Check the lines")
    path = _unreconciled(inbox, codes=())      # ... and that nothing was
    monkeypatch.setattr("jal.data_import.receipt_codes.image_codes", lambda pages: searched.append(pages) or [])
    dialog.refreshInbox()
    _load(dialog)
    dialog.refreshInbox()
    _load(dialog)
    assert len(searched) == 2 and len(asked) == 2 and not JalrFile.open(path).codes_to_search


# A slip without a code is dated by what it prints
def test_scan_without_a_code_takes_its_printed_time(owner, inbox, monkeypatch):
    make_jalr(inbox, "20260814-184200-00000001.jalr", text="40 PARQUE\n40 26-08-12 17:23:58\n40 COMPRA | 520 2,70")
    monkeypatch.setattr("jal.data_import.receipt_codes.pyzbar", None)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.ui.SlipDateTime.dateTime() == _local(2026, 8, 12, 17, 23).addSecs(58)


# A line no receipt of the shop had takes the category of the ledger's similar notes, as a guess that gives way to
# what the shop's receipts remember
def test_category_is_guessed_by_the_ledger(owner, inbox):
    LedgerTransaction.create_new(LedgerTransaction.IncomeSpending, {
        "timestamp": 1785542400, "account_id": 1, "peer_id": 1, "lines": [
            {"category_id": PredefinedCategory.Fees, "amount": "-1.00", "note": "Leite meio gordo 1L"}]})
    JalReceiptMemory(1).remember("LEITE MEIO GORDO", "milk", PredefinedCategory.Taxes, None)
    _visit(inbox, "20260814-184200-00000001.jalr", "000317", "40 LEITE MEIO GORDO | 520 1,41",
           "40 PARAFUSOS | 502 10,53")
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.slip_lines[['name', 'category', 'memory']].values.tolist() == [
        ["LEITE MEIO GORDO", PredefinedCategory.Fees, "ledger"], ["PARAFUSOS", 0, '']]
    assert "guess by similar notes" in dialog.model.data(dialog.model.index(0, 1), Qt.ToolTipRole)
    dialog.ui.PeerEdit.selected_id = 1
    dialog.ui.PeerEdit.changed.emit()
    assert dialog.slip_lines[['name', 'category', 'memory']].values.tolist() == [
        ["milk", PredefinedCategory.Taxes, JalReceiptMemory.EXACT], ["PARAFUSOS", 0, '']]


# Without a code there is no total, no date and no document number: the scan's own time, and what the user tells
def test_red_scan_without_a_code_brings_its_lines_alone(owner, inbox, monkeypatch):
    path = _unreconciled(inbox, codes=(), shop="MERCADO DA ESQUINA")
    dialog = _dialog(owner)
    assert _listed(dialog)[2] == "Check the lines, there is no fiscal code"
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args: asked.append(args[3]) or QMessageBox.Yes)
    _load(dialog)
    assert dialog.ui.SlipShopName.text() == "MERCADO DA ESQUINA"
    assert dialog.ui.SlipDateTime.dateTime() == _local(2026, 8, 14, 18, 42)
    assert dialog.ui.VerdictLbl.text() == "Check the lines: there is no usable fiscal code, a rescan is recommended"
    assert dialog.ui.TotalsLbl.text() == "Lines: -11.00" and dialog.ui.DifferenceLbl.text() == ''
    dialog.ui.AccountEdit.selected_id = 1
    dialog.ui.PeerEdit.selected_id = 1
    dialog.slip_lines['category'] = PredefinedCategory.Fees
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: ('', False))
    dialog.addOperation()
    assert _operations() == 0                                 # not confirmed
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: ('', True))
    dialog.addOperation()
    assert len(asked) == 1                                    # the load was confirmed; there is no total to differ from
    assert _operations() == 1 and not os.path.exists(path)
    assert JalDB._read("SELECT number FROM actions") == ''


# The lines give the total that the receipt prints twice: nothing to ask before, and the user confirms the document
def test_scan_without_a_code_is_proven_by_its_printed_total(owner, inbox, monkeypatch):
    printed = PROVEN.replace("40 LOJA", "40 LOJA\n40 NIF: 503340855\n40 FATURA N.: FS 001/6017\n40 2026-08-14 17:23")
    paths = [make_jalr(inbox, f"20260814-18420{i}-0000000{i}.jalr", text=printed) for i in (1, 2)]
    asked = []
    monkeypatch.setattr("jal.data_import.receipt_codes.pyzbar", None)
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: asked.append(args[2:]) or (args[4], True))
    dialog = _dialog(owner)
    for path in paths:
        _load(dialog)
        assert dialog.slip_lines['trust'].tolist() == [LineTrust.PROVEN, LineTrust.PROVEN]
        verdict = "This receipt is in the ledger already" if _operations() else "Proven by the printed total"
        assert verdict in dialog.ui.VerdictLbl.text()
        assert dialog.ui.DifferenceLbl.text() == "Difference: 0.00"
        dialog.ui.AccountEdit.selected_id = dialog.ui.PeerEdit.selected_id = 1
        dialog.slip_lines['category'] = PredefinedCategory.Fees
        dialog.addOperation()
        assert not os.path.exists(path)
    text, _mode, number = asked[0]
    assert "Shop: LOJA" in text and "14/08/2026 17:23" in text and number == "503340855:FS 001/6017"
    assert _operations() == 1                                 # the second scan is of the same document


def test_skipped_file_leaves_the_inbox_without_an_operation(owner, inbox):
    first = make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL])
    second = make_jalr(inbox, "20260814-184300-00000002.jalr", source="image")
    dialog = _dialog(owner)
    before = _operations()
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.skipInboxReceipt()
    assert dialog.slip_lines is None                      # the skipped receipt was the loaded one
    assert not os.path.exists(first) and os.path.isfile(inbox / "done" / "20260814-184200-00000001.jalr")
    assert dialog.ui.InboxList.rowCount() == 1
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.skipInboxReceipt()                             # an unsupported file can be skipped too
    assert not os.path.exists(second)
    assert dialog.ui.InboxList.rowCount() == 0 and not dialog.ui.InboxSkipBtn.isEnabled()
    assert _operations() == before


# ----------------------------------------------------------------------------------------------------------------------
# Widths of the two columns that the user can drag, the others always fit their texts
def _widths(dialog) -> tuple:
    return tuple(dialog.ui.InboxList.columnWidth(x) for x in (dialog.SHOP, dialog.STATE))


# Column layouts are kept between windows, and no other test should get those set here
@pytest.fixture
def no_layouts():
    forget_columns()
    yield
    forget_columns()


def test_width_set_by_the_user_outlives_a_reload(owner, inbox, no_layouts):
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL])
    make_jalr(inbox, "20260814-184300-00000002.jalr", source="image")
    dialog = _dialog(owner)
    dialog.show()
    dialog.ui.InboxList.setColumnWidth(dialog.SHOP, 260)
    dialog.ui.InboxList.setColumnWidth(dialog.STATE, 333)
    dialog.refreshInbox()
    assert _widths(dialog) == (260, 333)
    _load_and_add(dialog)
    assert dialog.ui.InboxList.rowCount() == 1 and _widths(dialog) == (260, 333)
    dialog.close()
    forget_columns()                                      # they have to come back from the database
    reopened = _dialog(owner)
    reopened.show()
    assert _widths(reopened) == (260, 333)
    reopened.refreshInbox()
    assert _widths(reopened) == (260, 333)


def test_columns_fit_their_texts_until_the_user_sets_a_width(owner, inbox, no_layouts):
    dialog = _dialog(owner)
    dialog.show()
    empty = _widths(dialog)
    dialog.resize(dialog.width() + 200, dialog.height())  # not a width of a column
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL])
    make_jalr(inbox, "20260814-184300-00000002.jalr", source="image")
    dialog.refreshInbox()
    _read_inbox(dialog)
    filled = _widths(dialog)
    assert filled[0] > empty[0] and filled[1] > empty[1]
    _load_and_add(dialog)
    dialog.skipInboxReceipt()
    assert dialog.ui.InboxList.rowCount() == 0 and _widths(dialog) == empty
    dialog.close()
    make_jalr(inbox, "20260814-184400-00000003.jalr", source="image")
    reopened = _dialog(owner)                             # widths of the empty list aren't kept
    assert _widths(reopened)[1] == filled[1]


# ----------------------------------------------------------------------------------------------------------------------
def _card_account(cards="1234", currency_id=EUR, name='Card bank') -> int:
    account = JalAccountCreator(currency_id=currency_id, number='', name=name,
                                account_type=PredefinedAccountType.Bank).commit()
    account.set_data(AccountData.CardDigits, cards)
    return account.id()


def _load(dialog, row=0):
    dialog.ui.InboxList.setCurrentCell(row, 0)
    dialog.loadInboxReceipt()


def test_account_is_chosen_by_the_card_a_pdf_prints(owner, inbox):
    account_id = _card_account()
    make_jalr(inbox, "20260814-190000-00000005.jalr", source="pdf", codes=[QR],
              pdf=make_pdf(lidl_receipt() + [(10, 500, "CARTAO: ****1234     TC:9E1F0B3C")], form=True))
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.ui.AccountEdit.selected_id == account_id


def test_account_is_chosen_by_the_card_a_paper_scan_reads(owner, inbox):
    account_id = _card_account()
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL],
              text="40 MULTIBANCO | 520 11,94\n40 CARTA0: ****1234")
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.ui.AccountEdit.selected_id == account_id


def test_card_account_is_the_one_in_the_currency_of_the_qr(owner, inbox, monkeypatch):
    _card_account(currency_id=USD, name='Card.USD')
    eur_id = _card_account(currency_id=EUR, name='Card.EUR')
    rub_id = _card_account(currency_id=RUB, name='Card.RUB')
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], text="40 CARTAO: ****1234")
    make_jalr(inbox, "20260814-184300-00000002.jalr", codes=[FNS], text="40 CARTAO: ****1234")
    make_jalr(inbox, "20260814-184400-00000003.jalr", source="pdf",
              pdf=make_pdf(lidl_receipt() + [(10, 500, "CARTAO: ****1234")]))       # no QR read: any currency
    dialog = _dialog(owner)
    monkeypatch.setattr(dialog, "downloadSlipJSON", lambda: None)   # FNS itself is not asked
    _load(dialog, 0)
    assert dialog.ui.AccountEdit.selected_id == eur_id
    _load(dialog, 1)
    assert dialog.ui.AccountEdit.selected_id == rub_id
    _load(dialog, 2)
    assert dialog.ui.AccountEdit.selected_id == 0          # three accounts hold the card


def test_card_account_is_the_one_in_the_currency_a_pdf_without_a_code_prints(owner, inbox):
    _card_account(cards="4321", currency_id=USD, name='Card.USD')
    eur_id = _card_account(cards="4321", currency_id=EUR, name='Card.EUR')
    make_jalr(inbox, "20260820-090500-00000001.jalr", source="pdf", pdf=make_pdf(invoice_fragments(invoice())))
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.ui.AccountEdit.selected_id == eur_id
    assert dialog.ui.SlipShopName.text() == "VAT IE1234567AB"


def test_account_of_the_previous_receipt_is_not_kept(owner, inbox):
    _card_account()
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], text="40 MULTIBANCO | 520 11,94")
    make_jalr(inbox, "20260814-184300-00000002.jalr", codes=[PHARMACY], text="40 CARTAO: ****9999")
    dialog = _dialog(owner)
    for row in (0, 1):                     # no card printed; a card no account holds
        dialog.ui.AccountEdit.selected_id = 1
        _load(dialog, row)
        assert dialog.ui.AccountEdit.selected_id == 0


def test_window_size_and_line_columns_are_kept(owner, inbox):
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL])
    make_jalr(inbox, "20260814-184300-00000002.jalr", codes=[PHARMACY])
    dialog = _dialog(owner)
    dialog.show()
    dialog.resize(700, 700)               # the fonts of macOS need more than 600
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    dialog.ui.LinesTableView.setColumnWidth(1, 250)
    dialog.clearSlipData()
    dialog.reject()                            # Esc: no close event, and the lines table is empty by now
    dialog = _dialog(owner)
    dialog.show()
    assert (dialog.width(), dialog.height()) == (700, 700)
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    header = dialog.ui.LinesTableView.horizontalHeader()
    assert header.sectionSize(1) == 250
    assert header.sectionResizeMode(0) == QHeaderView.Stretch
    dialog.close()


# A resize just before 'Add' captures the layout after the model is gone; the next receipt keeps all its columns
def test_line_columns_survive_a_resize_before_add(owner, inbox):
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL])
    make_jalr(inbox, "20260814-184300-00000002.jalr", codes=[PHARMACY])
    dialog = _shown_dialog(owner)
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    dialog.ui.LinesTableView.setColumnWidth(1, 250)
    QTest.qWait(50)
    header = dialog.ui.LinesTableView.horizontalHeader()
    header.sectionResized.emit(0, 1, 2)        # as a window resize delivers it within clearSlipData()
    _load_and_add(dialog)
    QTest.qWait(50)
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    QTest.qWait(50)
    assert header.count() == 4
    assert header.length() == sum(header.sectionSize(i) for i in range(header.count()))
    assert header.sectionSize(1) == 250
    dialog.close()


def test_pdf_of_the_computer_joins_the_inbox(owner, inbox, tmp_path, monkeypatch):
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL])
    source = tmp_path / "receipt.pdf"
    source.write_bytes(make_pdf(lidl_receipt(), form=True))
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf")
    os.utime(source, (1786000000, 1786000000))     # 6 Aug 2026, before the file the inbox has
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *args, **kwargs: ([str(broken), str(source)], ''))
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda box, parent, title, text, *args: shown.append(text))
    dialog = _dialog(owner)
    assert dialog.ui.InboxAddFilesBtn.isEnabled()
    dialog.selectFiles()
    _read_inbox(dialog)
    assert len(shown) == 1 and f"{broken}: File isn't a readable PDF, JPG or PNG" in shown[0] and str(source) not in shown[0]
    assert dialog.ui.InboxList.rowCount() == 2 and dialog.ui.InboxList.currentRow() == 0
    assert dialog.ui.InboxList.item(0, dialog.SOURCE).text() == "PDF"
    assert _listed(dialog)[2].startswith("Proven")
    assert source.exists()
    dialog.loadInboxReceipt()
    assert dialog.receipt_api.slip_lines()[0]["name"].startswith("TOMATE REDONDO")
    assert dialog._inbox_file.startswith(str(inbox))


# ----------------------------------------------------------------------------------------------------------------------
# A second reading of the scans that is never made: the tests give its results
@pytest.fixture
def second_reading(monkeypatch):
    monkeypatch.setattr(ReceiptOcr, "enabled", staticmethod(lambda: True))
    monkeypatch.setattr(ReceiptOcr, "_start", lambda self: None)

    def give(dialog, path, text=None):
        dialog._ocr._queue = [x for x in dialog._ocr._queue if x["file"] != path]
        if text is None:
            dialog._ocr.failed.emit(path, "no reason")
        else:
            dialog._ocr.read.emit(path, reading_of(text, engine="second"))
    return give


def test_second_reading_replaces_the_lines_it_proves(owner, inbox, second_reading):
    make_jalr(inbox, "20260814-184100-00000000.jalr", source="pdf", pdf=make_pdf(lidl_receipt()))
    other = make_jalr(inbox, "20260814-184100-00000001.jalr", codes=[PHARMACY], text=PROVEN)
    path = make_jalr(inbox, "20260814-184200-00000002.jalr", codes=[LIDL], text=UNPROVEN)
    dialog = _dialog(owner)
    assert dialog._ocr.waits(path) and dialog._ocr.waits(other) and len(dialog._ocr._queue) == 2     # not the PDF
    _load(dialog, 2)
    assert dialog.ui.VerdictLbl.text() == "Check the lines: they don't add up to the total. The scan is being read once more"
    dialog.ui.AccountEdit.selected_id = 1
    dialog.ui.PeerEdit.selected_id = 1
    dialog.ui.NoteEdit.setText("Weekly shopping")
    second_reading(dialog, path, PROVEN)
    assert dialog.slip_lines['name'].tolist() == ["LEITE", "VINHO"]
    assert dialog.ui.VerdictLbl.text() == "Proven: the lines add up to the receipt's total"
    assert dialog.ui.AccountEdit.selected_id == dialog.ui.PeerEdit.selected_id == 1     # what the user has set stays
    assert dialog.ui.NoteEdit.text() == "Weekly shopping"
    assert not JalrFile.open(path).text_to_read
    dialog.refreshInbox()
    assert not dialog._ocr.waits(path)


# Only the lines that the readings disagree on are for the user to check
def test_second_reading_marks_what_it_disagrees_on(owner, inbox, second_reading):
    text = "40 LOJA\n40 LEITE | 520 10,00\n40 PAO | 520 {}\n40 QUEIJO | 520 3,00\n40 TOTAL | 520 11,94"
    path = make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], text=text.format("1,00"))
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.slip_lines['trust'].tolist() == [LineTrust.READ] * 3
    second_reading(dialog, path, text.format("1,06"))
    assert dialog.slip_lines['amount'].tolist() == [Decimal('-10.00'), Decimal('-1.00'), Decimal('-3.00')]
    assert dialog.slip_lines['trust'].tolist() == [LineTrust.READ, LineTrust.UNRELIABLE, LineTrust.READ]


# A few cents that both readings leave are the till's rounding, if the user says so
@pytest.mark.parametrize("second, amount, offered", [("1,97", "1,97", True), ("1,96", "1,97", False), ("2,97", "2,97", False)])
def test_till_rounding_is_offered(owner, inbox, second_reading, second, amount, offered):
    text = "40 LOJA\n40 LEITE | 520 10,00\n40 PAO | 520 {}\n40 TOTAL | 520 11,94"
    path = make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], text=text.format(amount))
    dialog = _dialog(owner)
    _load(dialog)
    assert "add as till rounding" not in dialog.ui.DifferenceLbl.text()       # a single engine may be wrong twice
    second_reading(dialog, path, text.format(second))
    assert ("add as till rounding" in dialog.ui.DifferenceLbl.text()) == offered
    dialog.ui.DifferenceLbl.linkActivated.emit('#')
    assert dialog.model.rowCount() == (3 if offered else 2)
    if offered:
        assert dialog.slip_lines.iloc[2][['name', 'category', 'amount']].tolist() == [
            "Till rounding", PredefinedCategory.Discounts, Decimal('0.03')]
        assert dialog.ui.DifferenceLbl.text() == "Difference: 0.00"


def test_second_reading_leaves_the_lines_the_user_works_on(owner, inbox, second_reading):
    path = make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], text=UNPROVEN)
    dialog = _dialog(owner)
    _load(dialog)
    dialog.model.setData(dialog.model.index(0, 0), "milk")
    second_reading(dialog, path, PROVEN)
    assert dialog.slip_lines['name'].tolist() == ["milk", "PAO"]
    assert "There is a better reading" in dialog.ui.VerdictLbl.text()
    _load(dialog)
    assert dialog.slip_lines['name'].tolist() == ["LEITE", "VINHO"]
    assert dialog.ui.VerdictLbl.text() == "Proven: the lines add up to the receipt's total"


def test_second_reading_that_is_no_better_or_fails(owner, inbox, second_reading):
    path = make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], text=UNPROVEN)
    dialog = _dialog(owner)
    _load(dialog)
    second_reading(dialog, path, "40 LOJA")
    assert dialog.slip_lines['name'].tolist() == ["LEITE", "PAO"]
    assert dialog.ui.VerdictLbl.text() == "Check the lines: they don't add up to the total"
    path = make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], text=UNPROVEN)
    dialog.refreshInbox()
    _load(dialog)
    assert dialog._ocr.waits(path)
    second_reading(dialog, path)
    assert dialog.ui.VerdictLbl.text() == "Check the lines: they don't add up to the total"
    dialog.refreshInbox()
    assert not dialog._ocr.waits(path)                        # it isn't tried again
    path = make_jalr(inbox, "20260814-184300-00000002.jalr", codes=[PHARMACY], text=UNPROVEN)
    dialog.refreshInbox()
    os.remove(path)
    second_reading(dialog, path, PROVEN)                      # a file that has gone meanwhile
    assert dialog.ui.VerdictLbl.text() == "Check the lines: they don't add up to the total"


# A scan that nobody has read yet can be imported once it has a reading
def test_scan_without_text_is_read_by_jal(owner, inbox, second_reading):
    path = make_jalr(inbox, "20260814-184200-00000001.jalr", source="image")
    dialog = _dialog(owner)
    assert _listed(dialog) == ('', '', "The text of the image is being read")
    second_reading(dialog, path, UNPROVEN)
    _read_inbox(dialog)
    assert _listed(dialog)[2] == "Check the lines, there is no fiscal code"
