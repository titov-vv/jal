import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from PySide6.QtCore import Qt, QDateTime, QDate, QTime, QBuffer, QByteArray, QRect
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QWidget, QFileDialog, QHeaderView, QLineEdit, QMessageBox
from PySide6.QtTest import QTest

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_ledger
from tests.test_at_qr import LIDL
from tests.test_receipt_inbox import make_jalr, paper_scan, FNS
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
from jal.data_import.receipt_inbox import JalrFile
from jal.data_import.receipt_api.offline_receipt import ReceiptOffline, paper_lines, line_of_row
from jal.data_import.receipt_api.ru_fns import ReceiptRuFNS
from jal.data_import.shop_receipt import ImportReceiptDialog, RECEIPT_INBOX_SETTING
from jal.widgets.reference_dialogs import CategoryListDialog, TagsListDialog
from jal.widgets.receipt_scan_view import ReceiptScanView

LISBON_SUMMER = timezone(timedelta(hours=1))
RUB, USD, EUR = 1, 2, 3       # currency ids of the test database
NUMBER = "503340855:FS 0421/000317"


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


def test_tier0_printed_time_wins_over_the_scan_time(prepare_db):
    later = datetime(2026, 8, 20, 9, 5, tzinfo=LISBON_SUMMER)
    receipt = ReceiptOffline.from_at_qr(AtQr.parse(LIDL), later, printed_at=datetime(2026, 8, 14, 16, 25, 9))
    assert receipt.datetime() == QDateTime(QDate(2026, 8, 14), QTime(16, 25, 9), local_zone())
    same_day = datetime(2026, 8, 14, 18, 42, tzinfo=LISBON_SUMMER)
    receipt = ReceiptOffline.from_at_qr(AtQr.parse(LIDL), same_day, printed_at=datetime(2026, 8, 14, 18, 37))
    assert receipt.datetime() == _local(2026, 8, 14, 18, 37)


def test_tier0_printed_time_of_another_day_is_ignored(prepare_db):
    same_day = datetime(2026, 8, 14, 18, 42, tzinfo=LISBON_SUMMER)
    receipt = ReceiptOffline.from_at_qr(AtQr.parse(LIDL), same_day, printed_at=datetime(2026, 8, 13, 16, 25))
    assert receipt.datetime() == _local(2026, 8, 14, 18, 42)
    later = datetime(2026, 8, 20, 9, 5, tzinfo=LISBON_SUMMER)
    receipt = ReceiptOffline.from_at_qr(AtQr.parse(LIDL), later, printed_at=datetime(2026, 8, 13, 16, 25))
    assert receipt.datetime() == _local(2026, 8, 14)


def test_tier0_credit_note_is_money_back(prepare_db):
    credit_note = AtQr.parse(LIDL.replace("D:FS", "D:NC"))
    receipt = ReceiptOffline.from_at_qr(credit_note, datetime(2026, 8, 14, 18, 42, tzinfo=LISBON_SUMMER))
    assert receipt.slip_lines()[0]['amount'] == Decimal('11.94')


# ----------------------------------------------------------------------------------------------------------------------
PHARMACY = LIDL.replace("A:503340855", "A:509103774")     # a shop without a profile


# Lines of a GREEN scan whose items say what they did ('effect'), and whether they are proven
def _proven(tmp_path, qr, items, total=None, tax_table=()) -> tuple:
    qr = qr if total is None else qr.replace("O:11.94", f"O:{total}")
    extra = paper_scan(items, tax_table=tax_table, effect=True)
    return paper_lines(JalrFile.open(make_jalr(tmp_path, "a.jalr", codes=[qr], extra=extra)), AtQr.parse(qr))


def _amounts(result: tuple) -> list:
    return [x['amount'] for x in result[0]]


def _proven_line(name, amount, **kwargs) -> dict:
    return dict(name=name, amount=Decimal(amount), trust=LineTrust.PROVEN, **kwargs)


def test_paper_items_are_lines(prepare_db, tmp_path):
    items = [{"role": "item", "text": "BANANA", "amount": "1.41", "sign_printed": "positive", "quantity": "0.705",
              "unit_price": "2.00", "tax_code": "A"},
             ("item", "LEITE", "10.53")]
    assert _proven(tmp_path, PHARMACY, items) == (
        [_proven_line("BANANA (0.705 x 2.00)", '-1.41'), _proven_line("LEITE", '-10.53')], True)


def test_paper_items_of_a_credit_note_are_money_back(prepare_db, tmp_path):
    assert _proven(tmp_path, PHARMACY.replace("D:FS", "D:NC"), [("item", "LEITE", "11.94")]) == \
        ([_proven_line("LEITE", '11.94')], True)


# Lines that say what they did but miss the QR's total are loaded as read, nothing folded, for the user to check
def test_effect_lines_that_miss_the_total_are_not_proven(prepare_db, tmp_path):
    items = [("item", "LEITE", "12.94"), ("discount", "Promo", "1.00")]
    lines, proven = _proven(tmp_path, PHARMACY, items, total="11.90")
    assert not proven
    assert [(x['name'], x['amount']) for x in lines] == [("LEITE", Decimal('-12.94')), ("Promo", Decimal('1.00'))]
    assert {x['trust'] for x in lines} == {LineTrust.UNRELIABLE}      # the fixture gives no OCR confidence


PINGO_DOCE = PHARMACY.replace("A:" + PHARMACY[2:11], "A:500829993")
PAYMENTS = {"ocr": {"lines": [{"text": x} for x in ("Resumo", "TOTAL A PAGAR 11,94", "V. Deposito Volta 0,60",
                                                    "Multibanco 11,34")]}}


def test_paper_voucher_is_a_discount_line(owner, inbox):
    extra = dict(paper_scan([("item", "LEITE", "11.94")], effect=True), **PAYMENTS)
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[PINGO_DOCE], extra=extra)
    make_jalr(inbox, "20260814-184300-00000002.jalr", codes=[PINGO_DOCE.replace("G:", "G:X")], extra=PAYMENTS)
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
NET_TAX_TABLE = [{"code": "6,00%", "rate": "6.00", "base": "6.92", "tax": "0.42", "total": "7.34"},
                 {"code": "23,00%", "rate": "23.00", "base": "3.74", "tax": "0.86", "total": "4.60"}]


def _net_scan(tmp_path, tax_table=NET_TAX_TABLE, codes=("6%", "23%", "23%", "23%")) -> tuple:
    items = [dict(role="item", text=text, amount=amount, sign_printed="positive", tax_code=code)
             for text, amount, code in zip(("LEITE", "VINHO", "CERVEJA", "SUMO"), ("6.92", "1.25", "1.24", "1.25"),
                                           codes)]
    return _proven(tmp_path, PHARMACY, items, tax_table=tax_table)


def test_items_net_of_vat_get_it_added(prepare_db, tmp_path):
    result = _net_scan(tmp_path)
    assert result[1] and _amounts(result) == [Decimal('-7.34'), Decimal('-1.53'), Decimal('-1.53'), Decimal('-1.54')]


def test_items_net_of_vat_need_their_vat_table_row(prepare_db, tmp_path):
    net = [Decimal('-6.92'), Decimal('-1.25'), Decimal('-1.24'), Decimal('-1.25')]     # as read, VAT not added
    for result in (_net_scan(tmp_path, tax_table=()), _net_scan(tmp_path, codes=("6%", "13%", "23%", "23%")),
                   _net_scan(tmp_path, codes=("23%", "6%", "23%", "23%"))):     # the last: rows' bases don't match
        assert not result[1] and _amounts(result) == net


# Each item's own VAT rounding puts net items a cent off the signed base (the phone passes half a cent an item):
# 10.95 at 6% against the QR's 10.94 + 0.66; the cent goes to the largest line. One VAT row holds a misread code too.
ROUNDED_QR = PHARMACY.replace("I3:6.92*I4:0.42*I7:3.74*I8:0.86*N:1.28", "I3:10.94*I4:0.66*N:0.66")
ROUNDED_TAX_TABLE = [{"code": "6%", "rate": "6.00", "base": "10.94", "tax": "0.66", "total": "11.60"}]


def _rounded_scan(tmp_path, amounts=("1.75", "2.64", "3.02", "3.54"), total="11.60") -> tuple:
    items = [dict(role="item", text=f"ITEM{i}", amount=amount, sign_printed="positive", tax_code=code)
             for i, (amount, code) in enumerate(zip(amounts, ("1,75%", "6%", "6%", "6%")))]
    return _proven(tmp_path, ROUNDED_QR, items, total=total, tax_table=ROUNDED_TAX_TABLE)


def test_items_net_of_vat_within_the_rounding_allowance_are_proven(prepare_db, tmp_path):
    result = _rounded_scan(tmp_path)
    assert result[1] and _amounts(result) == [Decimal('-1.86'), Decimal('-2.80'), Decimal('-3.20'), Decimal('-3.74')]


def test_items_net_of_vat_beyond_the_rounding_allowance_are_not_proven(prepare_db, tmp_path):
    result = _rounded_scan(tmp_path, amounts=("1.75", "2.64", "3.02", "3.56"))     # 3 cents over, 2 allowed for 4 items
    assert not result[1] and _amounts(result) == [Decimal('-1.75'), Decimal('-2.64'), Decimal('-3.02'), Decimal('-3.56')]


# Items priced with VAT get no allowance: a cent off the QR's total isn't proven
def test_items_with_vat_must_add_up_to_the_cent(prepare_db, tmp_path):
    result = _rounded_scan(tmp_path, amounts=("1.86", "2.80", "3.20", "3.73"))
    assert not result[1]


# A fabricated shop that prints a discount off the whole receipt: A = 5.00 - 0.60, C = 7.00 - 0.40
def _receipt_discount(qr=PHARMACY, vat=("4.40", "6.60")) -> tuple:
    items = [dict(role="item", text="LEITE", amount="5.00", sign_printed="positive", tax_code="A", source_lines=[1]),
             dict(role="item", text="SALMAO", amount="7.00", sign_printed="positive", tax_code="C", source_lines=[2]),
             dict(role="discount", text="Desconto Cartao", amount="1.00", sign_printed="positive", source_lines=[4],
                  scope="receipt")]
    tax_table = [{"code": "A", "total": vat[0]}, {"code": "C", "total": vat[1]}]
    extra = paper_scan(items, tax_table=tax_table, effect=True)
    extra.update(_ocr("SHOP", "(A) LEITE 5,00", "(C) SALMAO 7,00", "SUBTOTAL 12,00", "Desconto Cartao 1,00",
                      "TOTAL A PAGAR 11,00"))
    return qr.replace("O:11.94", "O:11.00"), extra


def _receipt_discount_scan(tmp_path, **kwargs) -> tuple:
    qr, extra = _receipt_discount(**kwargs)
    return paper_lines(JalrFile.open(make_jalr(tmp_path, "a.jalr", codes=[qr], extra=extra)), AtQr.parse(qr))


def test_receipt_discount_is_a_line_of_its_own(prepare_db, tmp_path):
    assert _receipt_discount_scan(tmp_path) == ([
        _proven_line("LEITE", '-5.00', source=(1,)), _proven_line("SALMAO", '-7.00', source=(2,)),
        _proven_line("Desconto Cartao", '1.00', category=PredefinedCategory.Discounts, source=(4,))], True)
    result = _receipt_discount_scan(tmp_path, qr=PHARMACY.replace("D:FS", "D:NC"))
    assert result[1] and _amounts(result) == [Decimal('5.00'), Decimal('7.00'), Decimal('-1.00')]


# SACO's VAT code wasn't read: its 0.20 may be in either row, the rest must still add up to the discount
def test_item_without_vat_code_beside_a_receipt_discount(prepare_db, tmp_path):
    def scan(vat):
        qr, extra = _receipt_discount(vat=vat)
        extra['paper']['items'].insert(0, dict(role="item", text="SACO", amount="0.20", sign_printed="positive",
                                               source_lines=[0], effect="charge"))
        qr = qr.replace("O:11.00", "O:11.20")
        return paper_lines(JalrFile.open(make_jalr(tmp_path, "a.jalr", codes=[qr], extra=extra)), AtQr.parse(qr))
    amounts = [Decimal('-0.20'), Decimal('-5.00'), Decimal('-7.00'), Decimal('1.00')]
    result = scan(("4.60", "6.60"))
    assert result[1] and _amounts(result) == amounts
    result = scan(("4.40", "6.60"))      # the table is 0.20 short of the items less the discount
    assert not result[1] and _amounts(result) == amounts


def test_receipt_discount_must_be_shared_by_the_vat_table(prepare_db, tmp_path):
    assert not _receipt_discount_scan(tmp_path, vat=("3.90", "7.10"))[1]      # C would be dearer than its items
    assert not _receipt_discount_scan(tmp_path, vat=("4.50", "6.60"))[1]      # the shares make 0.90, not 1.00


def test_receipt_discount_shared_by_vat_rows_of_the_items_rates(prepare_db, tmp_path):
    qr, extra = _receipt_discount()
    for item, code in zip(extra['paper']['items'], ("6%", "23%")):
        item['tax_code'] = code
    extra['paper']['tax_table'] = [{"code": "6,00%", "rate": "6.00", "total": "4.40"},
                                   {"code": "23,00%", "rate": "23.00", "total": "6.60"}]
    result = paper_lines(JalrFile.open(make_jalr(tmp_path, "a.jalr", codes=[qr], extra=extra)), AtQr.parse(qr))
    assert result[1] and _amounts(result) == [Decimal('-5.00'), Decimal('-7.00'), Decimal('1.00')]


# A GREEN file says what each line did ('effect'); jal follows it with no reading, no subtotal words and no profile
def _effect_scan(tmp_path, qr, lines, total) -> tuple:
    items = [dict(role=role, text=text, amount=amount, sign_printed="negative" if role == "item" and effect == "deduction"
                  else "positive", effect=effect, source_lines=[n], **({"scope": scope} if scope else {}))
             for n, (role, text, amount, effect, scope) in enumerate(lines)]
    qr = qr.replace("O:11.94", f"O:{total}")
    return paper_lines(JalrFile.open(make_jalr(tmp_path, "a.jalr", codes=[qr], extra=paper_scan(items))),
                       AtQr.parse(qr))


def test_effect_folds_item_deductions_and_keeps_receipt_ones(prepare_db, tmp_path):
    lines = [("item", "LEITE", "5.00", "charge", None),
             ("discount", "Promo", "0.50", "deduction", "item"),
             ("item", "SALMAO", "7.00", "charge", None),
             ("discount", "POUPANCA", "0.22", "none", "item"),          # already in SALMAO's price
             ("item", "TARA", "0.30", "deduction", None),               # money back on an item line
             ("discount", "Desconto Global", "1.00", "deduction", "receipt")]
    assert _effect_scan(tmp_path, PHARMACY, lines, "10.20") == ([
        _proven_line("LEITE", '-4.50', source=(0, 1)), _proven_line("SALMAO", '-7.00', source=(2,)),      # LEITE with Promo
        _proven_line("TARA", '0.30', source=(4,)),
        _proven_line("Desconto Global", '1.00', category=PredefinedCategory.Discounts, source=(5,))], True)
    result = _effect_scan(tmp_path, PHARMACY, lines, "10.42")     # lines that don't give the QR total: all six as read
    assert not result[1] and _amounts(result) == [Decimal('-5.00'), Decimal('0.50'), Decimal('-7.00'), Decimal('0.22'),
                                                  Decimal('0.30'), Decimal('1.00')]


# A Continente scan: POUPANCA under an item is already in its price, 'Desconto Cartao' below SUBTOTAL is money off
CONTINENTE = PHARMACY.replace("A:" + PHARMACY[2:11], "A:502011475")


def test_effect_is_taken_over_the_shop_profile(prepare_db, tmp_path):
    lines = [("item", "LEITE", "5.00", "charge", None), ("discount", "POUPANCA", "0.22", "deduction", "item"),
             ("item", "SALMAO", "7.00", "charge", None)]
    assert _effect_scan(tmp_path, CONTINENTE, lines, "11.78") == (          # Continente's profile wouldn't net it
        [_proven_line("LEITE", '-4.78', source=(0, 1)), _proven_line("SALMAO", '-7.00', source=(2,))], True)


# ----------------------------------------------------------------------------------------------------------------------
# A file without 'effect' (AMBER, RED, or written before the phone stamped it) is loaded as read: items as spent,
# every discount a line of its own, each line marked by how well it was read
def _as_read(tmp_path, qr, items, status="amber") -> tuple:
    jalr = JalrFile.open(make_jalr(tmp_path, "a.jalr", codes=[qr] if qr else [], extra=paper_scan(items, status)))
    return paper_lines(jalr, AtQr.parse(qr) if qr else None)


def _read_item(role, text, amount, confidence=None, sign="positive", scope=None) -> dict:
    item = dict(role=role, text=text, amount=amount, sign_printed=sign, confidence=confidence)
    return dict(item, scope=scope) if scope else item


def test_unproven_lines_are_loaded_as_read_and_marked_by_confidence(prepare_db, tmp_path):
    items = [_read_item("item", "LEITE", "12.94", 0.9), _read_item("discount", "Promo", "1.00", 0.5, scope="item"),
             _read_item("item", "PAO", "0.50", 0.49), _read_item("item", "TARA", "0.30", 0.8, sign="negative"),
             _read_item("item", "SACO", "0.10")]
    assert _as_read(tmp_path, PHARMACY, items) == ([
        {'name': "LEITE", 'amount': Decimal('-12.94'), 'trust': LineTrust.READ},
        {'name': "Promo", 'amount': Decimal('1.00'), 'category': PredefinedCategory.Discounts, 'trust': LineTrust.READ},
        {'name': "PAO", 'amount': Decimal('-0.50'), 'trust': LineTrust.UNRELIABLE},
        {'name': "TARA", 'amount': Decimal('0.30'), 'trust': LineTrust.READ},
        {'name': "SACO", 'amount': Decimal('-0.10'), 'trust': LineTrust.UNRELIABLE}], False)     # confidence unknown
    result = _as_read(tmp_path, PHARMACY.replace("D:FS", "D:NC"), items)
    assert _amounts(result) == [Decimal('12.94'), Decimal('-1.00'), Decimal('0.50'), Decimal('-0.30'), Decimal('0.10')]


# A GREEN file older than 'effect' is not proven to jal either, though its lines happen to add up
def test_green_file_without_effect_is_loaded_as_read(prepare_db, tmp_path):
    lines, proven = _as_read(tmp_path, PHARMACY, [_read_item("item", "LEITE", "11.94", 0.9)], status="green")
    assert not proven and lines == [{'name': "LEITE", 'amount': Decimal('-11.94'), 'trust': LineTrust.READ}]


# Continente prints item savings that are already in the price: its profile leaves them out, but only where the
# phone says the discount was printed under an item
def test_shop_profile_leaves_out_item_discounts_already_in_the_price(prepare_db, tmp_path):
    items = [_read_item("item", "LEITE", "5.00", 0.9), _read_item("discount", "POUPANCA", "0.22", 0.9, scope="item"),
             _read_item("discount", "Desconto Cartao Utilizado", "1.00", 0.9, scope="receipt"),
             _read_item("discount", "Desconto", "0.10", 0.9)]
    assert _amounts(_as_read(tmp_path, CONTINENTE, items)) == [Decimal('-5.00'), Decimal('1.00'), Decimal('0.10')]
    assert _amounts(_as_read(tmp_path, PHARMACY, items)) == \
        [Decimal('-5.00'), Decimal('0.22'), Decimal('1.00'), Decimal('0.10')]
    assert _amounts(_as_read(tmp_path, LIDL, items)) == \
        [Decimal('-5.00'), Decimal('0.22'), Decimal('1.00'), Decimal('0.10')]          # Lidl nets its discounts


# Nothing proves a scan without a fiscal code, however well it was read, and it is a purchase; a RED scan with one is
# checked against its total like any other
def test_scan_without_a_code_has_unreliable_lines(prepare_db, tmp_path):
    items = [_read_item("item", "LEITE", "12.94", 0.95), _read_item("discount", "Promo", "1.00", 0.95)]
    for qr, trust in ((PHARMACY, LineTrust.READ), (None, LineTrust.UNRELIABLE)):
        lines, proven = _as_read(tmp_path, qr, items, status="red")
        assert not proven and [x['amount'] for x in lines] == [Decimal('-12.94'), Decimal('1.00')]
        assert {x['trust'] for x in lines} == {trust}


# An AMBER scan priced net of VAT: its lines give the QR's base, so the VAT is added and they give what was paid.
# One bucket takes the QR's own tax to base: 18.16 + 1.09 = 19.25
NET_QR = PHARMACY.replace("I3:6.92*I4:0.42*I7:3.74*I8:0.86*N:1.28", "I3:18.16*I4:1.09*N:1.09").replace("O:11.94", "O:19.25")
NET_AMOUNTS = ("3.02", "2.64", "1.75", "3.54", "2.64", "1.93", "2.64")


def test_unproven_lines_net_of_vat_get_it_added(prepare_db, tmp_path):
    items = [_read_item("item", f"ITEM{i}", amount, 0.9) for i, amount in enumerate(NET_AMOUNTS)]
    lines, proven = _as_read(tmp_path, NET_QR, items)
    assert not proven and {x['trust'] for x in lines} == {LineTrust.READ}
    assert [x['amount'] for x in lines] == [Decimal(x) for x in ("-3.20", "-2.80", "-1.86", "-3.74", "-2.80", "-2.05",
                                                                 "-2.80")]     # lines' own VAT 1.10: 3.54 gives a cent
    assert sum(x['amount'] for x in lines) == Decimal('-19.25')


# Lines that are neither the QR's base nor its total stay as read
def test_unproven_lines_that_are_not_the_base_get_no_vat(prepare_db, tmp_path):
    items = [_read_item("item", f"ITEM{i}", amount, 0.9) for i, amount in enumerate(NET_AMOUNTS[:-1])]
    assert sum(_amounts(_as_read(tmp_path, NET_QR, items))) == Decimal('-15.52')


# A document of several VAT buckets needs the VAT table and each line's row in it
def test_unproven_lines_net_of_vat_of_two_buckets_need_the_vat_table(prepare_db, tmp_path):
    qr = PHARMACY                 # 6.92 + 0.42 and 3.74 + 0.86
    items = [dict(_read_item("item", text, amount, 0.9), tax_code=code) for text, amount, code in
             zip(("LEITE", "VINHO", "CERVEJA", "SUMO"), ("6.92", "1.25", "1.24", "1.25"), ("6%", "23%", "23%", "23%"))]
    net = [Decimal('-6.92'), Decimal('-1.25'), Decimal('-1.24'), Decimal('-1.25')]
    assert _amounts(_as_read(tmp_path, qr, items)) == net                     # no VAT table
    extra = paper_scan(items, status="amber", tax_table=NET_TAX_TABLE)
    result = paper_lines(JalrFile.open(make_jalr(tmp_path, "a.jalr", codes=[qr], extra=extra)), AtQr.parse(qr))
    assert _amounts(result) == [Decimal('-7.34'), Decimal('-1.53'), Decimal('-1.53'), Decimal('-1.54')]
    items[1]['tax_code'] = ''
    extra = paper_scan(items, status="amber", tax_table=NET_TAX_TABLE)
    result = paper_lines(JalrFile.open(make_jalr(tmp_path, "a.jalr", codes=[qr], extra=extra)), AtQr.parse(qr))
    assert _amounts(result) == net                                            # a line without its row


# A line the phone named without reading its amount comes as 0 and is marked so, however well its name was read
def test_line_with_unread_amount_is_marked_missing(prepare_db, tmp_path):
    items = [_read_item("item", "LEITE", "10.00", 0.9),
             dict(_read_item("item", "PAO", "0.00", 0.9), amount_source="unread"),
             dict(_read_item("item", "SUMO", "1.00", 0.9), amount_source="quantity")]
    lines, proven = _as_read(tmp_path, PHARMACY, items)
    assert not proven and [(x['amount'], x['trust']) for x in lines] == [
        (Decimal('-10.00'), LineTrust.READ), (Decimal('0.00'), LineTrust.MISSING), (Decimal('-1.00'), LineTrust.READ)]


# ----------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def owner(prepare_db_ledger):
    parent = QWidget()
    yield parent
    parent.deleteLater()


@pytest.fixture
def inbox(tmp_path):
    folder = tmp_path / "inbox"
    folder.mkdir()
    JalSettings().setValue(RECEIPT_INBOX_SETTING, str(folder))
    return folder


def _dialog(owner) -> ImportReceiptDialog:
    return ImportReceiptDialog(owner)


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
    assert not dialog.ui.InboxAddPdfBtn.isEnabled()
    assert "Preferences" in dialog.ui.InboxFolderLbl.text()


def test_inbox_is_listed(owner, inbox):
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL])
    make_jalr(inbox, "20260814-184300-00000002.jalr", kind="image_import")
    dialog = _dialog(owner)
    assert dialog.ui.InboxFolderLbl.text() == str(inbox)
    assert dialog.ui.InboxList.rowCount() == 2
    assert dialog.ui.InboxList.item(0, 1).text() == "Paper scan"
    assert dialog.ui.InboxList.item(0, 2).text() == "Portuguese QR: NIF 503340855, 11.94"
    assert dialog.ui.InboxList.item(1, 2).text() == "Unsupported: no QR code found"


def test_image_imported_days_later_takes_the_printed_time(owner, inbox):
    extra = {"paper": {"shop_name": None, "printed_at": "2026-08-14T16:25:09", "tax_table": [], "items": []}}
    make_jalr(inbox, "20260818-103810-00000001.jalr", kind="image_import", codes=[LIDL],
              captured_at="2026-08-18T10:38:10+01:00", extra=extra)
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
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL],
              extra=paper_scan([("item", "LEITE", "1.41"), ("item", "PAO", "10.53")], effect=True))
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
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL],
              extra=paper_scan([("item", "LEITE", "1.41"), ("item", "PAO", "10.53")], effect=True))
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
    make_jalr(inbox, "20260814-190000-00000002.jalr", kind="image_import", codes=[LIDL])   # its screenshot as well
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
    path = make_jalr(inbox, "20260814-184300-00000002.jalr", kind="image_import")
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
    assert dialog.ui.InboxList.item(0, 2).text() == "Russian QR"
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
    make_jalr(inbox, "20260814-184300-00000002.jalr", kind="pdf_import", pdf=b"%PDF-1.3 truncated")
    make_jalr(inbox, "20260814-184400-00000003.jalr", kind="image_import")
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
    path = make_jalr(inbox, "20260814-190000-00000005.jalr", kind="pdf_import", codes=[QR],
                     pdf=make_pdf(lidl_receipt(), form=True))
    dialog = _dialog(owner)
    assert dialog.ui.InboxList.item(0, 2).text() == "PDF document"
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
    make_jalr(inbox, "20260814-190000-00000005.jalr", kind="pdf_import", pdf=make_pdf(lidl_receipt()))  # no QR read
    make_jalr(inbox, "20260814-190100-00000006.jalr", codes=[QR])
    dialog = _dialog(owner)
    before = _operations()
    _load_and_add(dialog)
    _load_and_add(dialog)
    assert _operations() == before + 1
    assert len(os.listdir(inbox / "done")) == 2


def test_unreadable_pdf_loads_nothing(owner, inbox, monkeypatch):
    path = make_jalr(inbox, "20260814-190000-00000007.jalr", kind="pdf_import")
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
    items = [("item", "LEITE", "12.94"), dict(role="discount", text="Promoção Lidl Plus", amount="1.00",
                                              sign_printed="negative", scope="item")]
    path = make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], extra=paper_scan(items, effect=True))
    dialog = _dialog(owner)
    assert dialog.ui.InboxList.item(0, 2).text() == "Portuguese QR and items: NIF 503340855, 11.94"
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    assert dialog.slip_lines['name'].tolist() == ["LEITE"]
    assert dialog.slip_lines['amount'].tolist() == [Decimal('-11.94')]
    assert dialog.slip_lines['trust'].tolist() == [LineTrust.PROVEN]
    assert dialog.ui.SlipDateTime.dateTime() == _local(2026, 8, 14, 18, 42)
    assert dialog.ui.VerdictLbl.text() == "Reconciled automatically"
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
    items = [("item", "LEITE", "11.94")]
    make_jalr(inbox, "20260814-184200-00000001.jalr", kind="image_import", codes=[LIDL],
              extra=paper_scan(items, effect=True))
    dialog = _dialog(owner)
    assert dialog.ui.InboxList.item(0, 2).text() == "Portuguese QR and items: NIF 503340855, 11.94"
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    assert dialog.slip_lines['name'].tolist() == ["LEITE"]
    assert dialog.slip_lines['trust'].tolist() == [LineTrust.PROVEN]
    assert dialog.ui.VerdictLbl.text() == "Reconciled automatically"


def test_receipt_discount_line_comes_with_its_category(owner, inbox):
    qr, extra = _receipt_discount()
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[qr], extra=extra)
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.slip_lines['category'].tolist() == [0, 0, PredefinedCategory.Discounts]


def test_scan_without_items_is_one_line_of_the_total(owner, inbox):
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], extra=paper_scan([], status="amber"))
    dialog = _dialog(owner)
    assert dialog.ui.InboxList.item(0, 2).text() == "Portuguese QR: NIF 503340855, 11.94"
    _load(dialog)
    assert dialog.slip_lines['name'].tolist() == ["NIF 503340855"]
    assert dialog.slip_lines['amount'].tolist() == [Decimal('-11.94')]
    assert dialog.slip_lines['trust'].tolist() == ['']
    assert dialog.ui.VerdictLbl.text() == "Not reconciled, check the lines"


def _unreconciled(inbox, status="amber", codes=(LIDL,), **kwargs) -> str:
    items = [_read_item("item", "LEITE", "10.00", 0.9), _read_item("item", "PAO", "1.00", 0.3)]
    return make_jalr(inbox, "20260814-184200-00000001.jalr", codes=list(codes),
                     extra=paper_scan(items, status=status, **kwargs))


def test_amber_paper_scan_brings_its_lines_to_check(owner, inbox):
    _unreconciled(inbox)
    dialog = _dialog(owner)
    assert dialog.ui.InboxList.item(0, 2).text() == "Portuguese QR and items: NIF 503340855, 11.94"
    assert not dialog.ui.AddLineBtn.isEnabled() and not dialog.ui.DeleteLineBtn.isEnabled()
    _load(dialog)
    assert dialog.slip_lines['amount'].tolist() == [Decimal('-10.00'), Decimal('-1.00')]
    assert dialog.slip_lines['trust'].tolist() == [LineTrust.READ, LineTrust.UNRELIABLE]
    assert dialog.ui.VerdictLbl.text() == "Not reconciled, check the lines"
    assert dialog.ui.TotalsLbl.text() == "Lines: -11.00    Receipt total: -11.94"
    assert dialog.ui.DifferenceLbl.text() == "Difference: 0.94"
    assert dialog.ui.AddLineBtn.isEnabled() and dialog.ui.DeleteLineBtn.isEnabled()
    assert "Read confidently" in dialog.model.data(dialog.model.index(0, 0), Qt.ToolTipRole)
    assert "Unreliable" in dialog.model.data(dialog.model.index(1, 3), Qt.ToolTipRole)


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


SCAN_ROWS = ("SHOP", "LEITE 10,00", "PAO DE FORMA", "SACO 0,10 A", "Desc. cupao -0,50", "TOTAL 11,94")


# An AMBER scan with its page image: LEITE was read, PAO only by name, SACO and the coupon as no item
def _scan_with_picture(inbox, items=None, status="amber") -> str:
    items = items or [dict(_read_item("item", "LEITE", "10.00", 0.9), source_lines=[1]),
                      dict(_read_item("item", "PAO DE FORMA", "0.00", 0.9), source_lines=[2], amount_source="unread")]
    extra = paper_scan(items, status=status)
    extra["paper"]["layout"] = {"body": [1, 4], "total": 5}
    extra["ocr"] = {"engine": "test", "lines": [{"page": 1, "text": x, "bbox": [10, 40 * i, 150, 30]}
                                                for i, x in enumerate(SCAN_ROWS)]}
    return make_jalr(inbox, "20260814-184200-8f2a1c44.jalr", codes=[LIDL], extra=extra, image=_jpeg())


def test_scan_is_shown_beside_the_lines_and_the_selected_line_is_marked(owner, inbox):
    _scan_with_picture(inbox)
    dialog = _dialog(owner)
    view = dialog.ui.ScanView
    assert view.isHidden() and not view.has_pages()
    _load(dialog)
    assert not view.isHidden() and view.has_pages()
    assert view.scene().sceneRect().size().toTuple() == (200, 300)
    assert view.offered_rows() == [3, 4]                               # the body rows that are no line
    dialog.ui.LinesTableView.setCurrentIndex(dialog.model.index(0, 0))
    assert [x.rect().getRect() for x in view._marks] == [(10, 40, 150, 30)]
    dialog.ui.LinesTableView.setCurrentIndex(dialog.model.index(1, 0))
    assert [x.rect().getRect() for x in view._marks] == [(10, 80, 150, 30)]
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
    make_jalr(inbox, "20260814-184200-8f2a1c44.jalr", codes=[LIDL], extra=paper_scan([("item", "LEITE", "11.94")]))
    make_jalr(inbox, "20260814-190000-ab12cd34.jalr", kind="pdf_import", pdf=make_pdf(lidl_receipt()))
    dialog = _dialog(owner)
    for row in (0, 1):
        _load(dialog, row)
        assert dialog.slip_lines is not None and dialog.ui.ScanView.isHidden()


def test_proven_scan_offers_no_rows(owner, inbox):
    _scan_with_picture(inbox, items=[dict(role="item", text="LEITE", amount="11.94", sign_printed="positive",
                                          effect="charge", source_lines=[1])], status="green")
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.ui.VerdictLbl.text() == "Reconciled automatically"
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
    assert [x.rect().getRect() for x in view._marks] == [(10, 160, 150, 30)]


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
def _visit(inbox, name, number, items) -> str:
    qr = LIDL.replace("G:FS 0421/000317", f"G:FS 0421/{number}")
    return make_jalr(inbox, name, codes=[qr], extra=paper_scan(items, effect=True))


def test_item_names_and_categories_are_remembered_per_peer(owner, inbox):
    banana = {"role": "item", "text": "BANANA KG", "amount": "1.41", "sign_printed": "positive", "quantity": "0.705",
              "unit_price": "2.00", "tax_code": "A"}
    _visit(inbox, "20260814-184200-00000001.jalr", "000317", [banana, ("item", "HUGGS CUECAS T5 24U", "10.53")])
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
    banana = dict(banana, amount="3.00", quantity="1.500")
    _visit(inbox, "20260821-184200-00000002.jalr", "000400",
           [banana, ("item", "HUGS CUECAS T5 24U", "8.44"), ("item", "LEITE", "0.50")])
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
    _visit(inbox, "20260814-184200-00000001.jalr", "000317", [("item", "LEITE", "1.41"), ("item", "PAO", "10.53")])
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
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL],
              extra=paper_scan([("item", "LEITE", "1.94")], effect=True))
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.slip_lines['amount'].tolist() == [Decimal('-1.94')]
    assert dialog.ui.VerdictLbl.text() == "Not reconciled, check the lines"
    assert dialog.ui.DifferenceLbl.text() == "Difference: 10.00"


# A RED scan whose code jal can parse (its VAT parts may not add up) is checked against the code's total, unasked
def test_red_scan_with_a_code_is_checked_against_its_total(owner, inbox):
    _unreconciled(inbox, status="red")
    dialog = _dialog(owner)
    assert dialog.ui.InboxList.item(0, 2).text() == "Portuguese QR and items: NIF 503340855, 11.94"
    _load(dialog)
    assert dialog.slip_lines['amount'].tolist() == [Decimal('-10.00'), Decimal('-1.00')]
    assert dialog.ui.VerdictLbl.text() == "Not reconciled, check the lines"
    assert dialog.ui.DifferenceLbl.text() == "Difference: 0.94"


# The page images of a scan without a code are searched for it when it is loaded, once per file
def test_code_missed_by_the_phone_is_found_on_load(owner, inbox, monkeypatch):
    path = _unreconciled(inbox, status="red", codes=())
    searched, asked = [], []
    monkeypatch.setattr("jal.data_import.receipt_codes.pyzbar", True)
    monkeypatch.setattr("jal.data_import.receipt_codes.image_codes", lambda pages: searched.append(pages) or [(1, LIDL)])
    monkeypatch.setattr(QMessageBox, "question", lambda *args: asked.append(1) or QMessageBox.No)
    dialog = _dialog(owner)
    assert dialog.ui.InboxList.item(0, 2).text() == "Not verified, no fiscal code"
    _load(dialog)
    assert dialog.ui.InboxList.item(0, 2).text() == "Portuguese QR and items: NIF 503340855, 11.94"
    assert dialog.receipt_api.number() == NUMBER and not asked
    dialog.refreshInbox()                                     # the file keeps what was found
    assert dialog.ui.InboxList.item(0, 2).text() == "Portuguese QR and items: NIF 503340855, 11.94"
    path = _unreconciled(inbox, status="red", codes=())      # ... and that nothing was
    monkeypatch.setattr("jal.data_import.receipt_codes.image_codes", lambda pages: searched.append(pages) or [])
    dialog.refreshInbox()
    _load(dialog)
    dialog.refreshInbox()
    _load(dialog)
    assert len(searched) == 2 and len(asked) == 2 and not JalrFile.open(path).codes_to_search


# A slip without a code is dated by what it prints
def test_scan_without_a_code_takes_its_printed_time(owner, inbox, monkeypatch):
    rows = [{"page": 1, "text": x} for x in ("PARQUE", "26-08-12 17:23:58", "COMPRA 2,70")]
    make_jalr(inbox, "20260814-184200-00000001.jalr",
              extra=dict(paper_scan([("item", "COMPRA", "2.70")], "red"), ocr={"lines": rows}))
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
    _visit(inbox, "20260814-184200-00000001.jalr", "000317",
           [("item", "LEITE MEIO GORDO", "1.41"), ("item", "PARAFUSOS", "10.53")])
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.slip_lines[['name', 'category', 'memory']].values.tolist() == [
        ["LEITE MEIO GORDO", PredefinedCategory.Fees, "ledger"], ["PARAFUSOS", 0, '']]
    assert "guess by similar notes" in dialog.model.data(dialog.model.index(0, 1), Qt.ToolTipRole)
    dialog.ui.PeerEdit.selected_id = 1
    dialog.ui.PeerEdit.changed.emit()
    assert dialog.slip_lines[['name', 'category', 'memory']].values.tolist() == [
        ["milk", PredefinedCategory.Taxes, JalReceiptMemory.EXACT], ["PARAFUSOS", 0, '']]


# Without a code there is no total, no date and no document number: the scan's own time, and no second-import guard
def test_red_scan_without_a_code_brings_its_lines_alone(owner, inbox, monkeypatch):
    path = _unreconciled(inbox, status="red", codes=(), shop_name="MERCADO DA ESQUINA")
    dialog = _dialog(owner)
    assert dialog.ui.InboxList.item(0, 2).text() == "Not verified, no fiscal code"
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args: asked.append(args[3]) or QMessageBox.Yes)
    _load(dialog)
    assert dialog.ui.SlipShopName.text() == "MERCADO DA ESQUINA"
    assert dialog.ui.SlipDateTime.dateTime() == _local(2026, 8, 14, 18, 42)
    assert dialog.ui.VerdictLbl.text() == "No usable fiscal code, rescan recommended"
    assert dialog.ui.TotalsLbl.text() == "Lines: -11.00" and dialog.ui.DifferenceLbl.text() == ''
    dialog.ui.AccountEdit.selected_id = 1
    dialog.ui.PeerEdit.selected_id = 1
    dialog.slip_lines['category'] = PredefinedCategory.Fees
    dialog.addOperation()
    assert len(asked) == 1                                    # the load was confirmed; there is no total to differ from
    assert _operations() == 1 and not os.path.exists(path)
    assert JalDB._read("SELECT number FROM actions") == ''


def test_skipped_file_leaves_the_inbox_without_an_operation(owner, inbox):
    first = make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL])
    second = make_jalr(inbox, "20260814-184300-00000002.jalr", kind="image_import")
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
def _card_account(cards="1234", currency_id=EUR, name='Card bank') -> int:
    account = JalAccountCreator(currency_id=currency_id, number='', name=name,
                                account_type=PredefinedAccountType.Bank).commit()
    account.set_data(AccountData.CardDigits, cards)
    return account.id()


def _ocr(*rows) -> dict:
    return {"ocr": {"engine": "test", "lines": [{"page": 1, "text": x} for x in rows]}}


def _load(dialog, row=0):
    dialog.ui.InboxList.setCurrentCell(row, 0)
    dialog.loadInboxReceipt()


def test_account_is_chosen_by_the_card_a_pdf_prints(owner, inbox):
    account_id = _card_account()
    make_jalr(inbox, "20260814-190000-00000005.jalr", kind="pdf_import", codes=[QR],
              pdf=make_pdf(lidl_receipt() + [(10, 500, "CARTAO: ****1234     TC:9E1F0B3C")], form=True))
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.ui.AccountEdit.selected_id == account_id


def test_account_is_chosen_by_the_card_a_paper_scan_reads(owner, inbox):
    account_id = _card_account()
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], extra=_ocr("MULTIBANCO 11,94", "CARTA0: ****1234"))
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.ui.AccountEdit.selected_id == account_id


def test_card_account_is_the_one_in_the_currency_of_the_qr(owner, inbox, monkeypatch):
    _card_account(currency_id=USD, name='Card.USD')
    eur_id = _card_account(currency_id=EUR, name='Card.EUR')
    rub_id = _card_account(currency_id=RUB, name='Card.RUB')
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], extra=_ocr("CARTAO: ****1234"))
    make_jalr(inbox, "20260814-184300-00000002.jalr", codes=[FNS], extra=_ocr("CARTAO: ****1234"))
    make_jalr(inbox, "20260814-184400-00000003.jalr", kind="pdf_import",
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
    make_jalr(inbox, "20260820-090500-00000001.jalr", kind="pdf_import", pdf=make_pdf(invoice_fragments(invoice())))
    dialog = _dialog(owner)
    _load(dialog)
    assert dialog.ui.AccountEdit.selected_id == eur_id
    assert dialog.ui.SlipShopName.text() == "VAT IE1234567AB"


def test_account_of_the_previous_receipt_is_not_kept(owner, inbox):
    _card_account()
    make_jalr(inbox, "20260814-184200-00000001.jalr", codes=[LIDL], extra=_ocr("MULTIBANCO 11,94"))
    make_jalr(inbox, "20260814-184300-00000002.jalr", codes=[PHARMACY], extra=_ocr("CARTAO: ****9999"))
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
    dialog.resize(700, 600)
    dialog.ui.InboxList.setCurrentCell(0, 0)
    dialog.loadInboxReceipt()
    dialog.ui.LinesTableView.setColumnWidth(1, 250)
    dialog.clearSlipData()
    dialog.reject()                            # Esc: no close event, and the lines table is empty by now
    dialog = _dialog(owner)
    dialog.show()
    assert (dialog.width(), dialog.height()) == (700, 600)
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
    assert dialog.ui.InboxAddPdfBtn.isEnabled()
    dialog.addPdfReceipts()
    assert len(shown) == 1 and f"{broken}: File isn't a readable PDF" in shown[0] and str(source) not in shown[0]
    assert dialog.ui.InboxList.rowCount() == 2 and dialog.ui.InboxList.currentRow() == 0
    assert dialog.ui.InboxList.item(0, 1).text() == "PDF"
    assert dialog.ui.InboxList.item(0, 2).text() == "PDF document"
    assert source.exists()
    dialog.loadInboxReceipt()
    assert dialog.receipt_api.slip_lines()[0]["name"].startswith("TOMATE REDONDO")
    assert dialog._inbox_file.startswith(str(inbox))
