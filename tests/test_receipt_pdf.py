import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime, date, timedelta, timezone
from decimal import Decimal

import pytest
from PySide6.QtCore import QBuffer, QDateTime, QDate, QTime
from PySide6.QtGui import QImage, qRgb

from tests.fixtures import project_root, data_path, prepare_db
from tests.test_at_qr import LIDL
from tests.test_receipt_inbox import FNS
from jal.constants import PredefinedCategory
from jal.db.clock import local_zone
from jal.data_import.receipt import LineTrust, Verdict, parse_vat_table, parse_total, parse_card, parse_vouchers, \
    shop_profile
from jal.data_import.receipt_codes import image_codes
from jal.data_import.receipt_pdf import layout_text, pdf_codes, pdf_receipt, GenericReceipt, GenericTill, \
    generic_receipt, parse_date, money
from jal.data_import.receipt_inbox import ReceiptCode
from jal.data_import.receipt_api.pt_at_qr import AtQr
from jal.data_import.shop_receipts.lidl import ReceiptLidl
from jal.data_import.shop_receipts.pingo_doce import ReceiptPingoDoce
from jal.data_import.shop_receipts.continente import ReceiptContinente

LISBON_SUMMER = timezone(timedelta(hours=1))
CAPTURED = datetime(2026, 8, 20, 9, 5, tzinfo=LISBON_SUMMER)
QR = LIDL.replace("O:11.94", "O:4.84")
# Rows of the QR code (version 4-L) that holds the FNS code of tests.test_receipt_inbox, a bit per module
FNS_QR_ROWS = ["1fc84227f", "105ba4541", "174e44a5d", "175abd15d", "17454265d", "105474d41", "1fd55557f", "124e00",
               "1f7dbd1aa", "1a8846f67", "16cb785a0", "aae74d64", "17cb99098", "b54efef", "659e4014", "2b520ce5",
               "1f41bd018", "1a3d5a7e7", "14ece09e4", "93d50ab6", "1a6cad31b", "1dbbd2fe7", "17e02490c", "1534108a4",
               "1776ad1fa", "13c2f17", "1fdd3df5e", "104a77917", "1753bd1fa", "175e42e1c", "17552cdee", "105e30a2c",
               "1fddbd14e"]


# A one-page PDF in the standard Courier font with each piece of text where (x, y) puts it; 'form' draws the text
# inside a form XObject, the way Lidl's PDFs do; 'graphics' are drawing operators that follow the text
def make_pdf(fragments, form=False, graphics=b"") -> bytes:
    text = "".join(f"BT /F1 10 Tf {x} {y} Td ({t}) Tj ET\n" for x, y, t in fragments).encode() + graphics
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>"
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 291 841] /Contents 5 0 R /Resources << "
    if form:
        stream = b"q\nBT\n36 805 Td\nET\nQ\nq 1 0 0 1 0 0 cm /Xf1 Do Q\n"
        objects = [page + b"/XObject << /Xf1 6 0 R >> >> >>", font,
                   b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"endstream",
                   b"<< /Type /XObject /Subtype /Form /BBox [0 0 291 841] /Resources << /Font << /F1 4 0 R >> >> "
                   b"/Length %d >>\nstream\n" % len(text) + text + b"endstream"]
    else:
        objects = [page + b"/Font << /F1 4 0 R >> >> >>", font,
                   b"<< /Length %d >>\nstream\n" % len(text) + text + b"endstream"]
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"] + objects
    pdf, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1) + b"".join(b"%010d 00000 n \n" % x for x in offsets)
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return pdf


# Drawing operators of a QR code with its top left corner at (x, top): a black square per set bit of 'rows'
def qr_graphics(rows, x=96, top=300, module=3) -> bytes:
    size = len(rows)
    squares = [f"{x + column * module} {top - (row + 1) * module} {module} {module} re"
               for row, bits in enumerate(rows) for column in range(size) if int(bits, 16) >> (size - 1 - column) & 1]
    return ("\n".join(squares) + "\nf\n").encode()


# Fabricated after the layout of a real Lidl receipt: B = 1,41 - 0,41 + 1,99 = 2,99 and A = 1,70 + 0,15 = 1,85
def lidl_receipt(nif="503340855", strawberries="1,99", total="4,84"):
    return [(46, 800, "LIDL & Cia - Loja Teste"), (46, 785, f"NIF:{nif}  C.S. 498.880 EUR"),
            (10, 770, "FATURA SIMPLIFICADA"), (10, 755, "Original     Data de Venda:"), (184, 755, "2026-08-14"),
            (10, 740, "No : FS 0421/000317"), (238, 725, "EUR"),
            (10, 710, "TOMATE REDONDO"), (238, 710, "1,41"), (268, 710, "B"),
            (22, 695, "0,744"), (58, 695, "kg x"), (88, 695, "1,89"), (130, 695, "EUR/kg"),
            (22, 680, "Promocao Lidl Plus"), (232, 680, "-0,41"),
            (10, 665, "MORANGO 300G"), (238, 665, strawberries), (268, 665, "B"),
            (10, 650, "CROISSANT CHOCOLATE 80GR"),   # the count line is drawn over the name, as Lidl does
            (142, 650, "0,85"), (184, 650, "x"), (196, 650, "2"), (226, 650, "1,70"), (256, 650, "A"),
            (10, 635, "Saco de Papel"), (238, 635, "0,15"), (268, 635, "A"),
            (208, 620, "------------"), (10, 605, "Total"), (232, 605, total), (10, 590, "MULTIBANCO"), (232, 590, total),
            (22, 575, "Taxa"), (70, 575, "Base Imp."), (142, 575, "Val.Total"), (208, 575, "Val.IVA"),
            (16, 560, "A 23%"), (82, 560, "1,50"), (154, 560, "1,85"), (220, 560, "0,35"),
            (16, 545, "B  6%"), (82, 545, "2,82"), (154, 545, "2,99"), (220, 545, "0,17"),
            (100, 530, "085"), (184, 530, "14.08.26"), (256, 530, "18:53"),
            (70, 515, "ATCUD:"), (118, 515, "JFXK7T2P-317")]


# The receipt above with a card discount below a 'Subtotal' row, shared by its VAT table as A 0,10 and B 0,40
def lidl_receipt_with_card_discount(b_total="2,59"):
    vat = {"1,85": "1,75", "2,99": b_total}
    fragments = [(x, y, vat.get(t, t) if y in (560, 545) else t)
                 for x, y, t in lidl_receipt(total="4,34") if t != "------------"]
    return fragments + [(10, 626, "Subtotal"), (232, 626, "4,84"), (22, 616, "Promocao Cartao"), (232, 616, "-0,50")]


# ----------------------------------------------------------------------------------------------------------------------
def test_layout_puts_text_in_its_columns():
    for form in (False, True):
        lines = layout_text(make_pdf(lidl_receipt(), form=form))
        assert "TOMATE REDONDO                         1,41 B" in lines
        assert "  0,744  kg x 1,89   EUR/kg" in lines
        assert lines[0] == "      LIDL & Cia - Loja Teste"      # nothing of the form's text is repeated


def test_layout_moves_overprinted_text_to_a_line_of_its_own():
    lines = layout_text(make_pdf(lidl_receipt()))
    at = lines.index("CROISSANT CHOCOLATE 80GR")
    assert lines[at + 1] == "                      0,85    x 2    1,70 A"


def test_lidl_items_add_up():
    receipt = ReceiptLidl(layout_text(make_pdf(lidl_receipt())))
    assert receipt.problems() == []
    assert [(x.name, receipt.paid(x), x.vat) for x in receipt.items] == [
        ("TOMATE REDONDO", Decimal('1.00'), 'B'), ("MORANGO 300G", Decimal('1.99'), 'B'),
        ("CROISSANT CHOCOLATE 80GR", Decimal('1.70'), 'A'), ("Saco de Papel", Decimal('0.15'), 'A')]
    tomato, croissant = receipt.items[0], receipt.items[2]
    assert (tomato.qty, tomato.price, tomato.discounts) == (Decimal('0.744'), Decimal('1.89'),
                                                            [("Promocao Lidl Plus", Decimal('0.41'))])
    assert (croissant.qty, croissant.price) == (Decimal('2'), Decimal('0.85'))
    assert receipt.total == Decimal('4.84')
    assert receipt.timestamp == datetime(2026, 8, 14, 18, 53)
    assert receipt.header == {'nif': "503340855", 'doc': "FS 0421/000317", 'atcud': "JFXK7T2P-317"}


def test_lidl_items_indented_by_a_card_slip():
    fragments = [(x + 18, y, t) for x, y, t in lidl_receipt()] + [(10, 480, "CARTAO: ****9915")]
    lines = layout_text(make_pdf(fragments))
    assert "   TOMATE REDONDO                         1,41 B" in lines
    receipt = ReceiptLidl(lines)
    assert receipt.problems() == []
    assert [(x.name, receipt.paid(x), x.vat) for x in receipt.items] == [
        ("TOMATE REDONDO", Decimal('1.00'), 'B'), ("MORANGO 300G", Decimal('1.99'), 'B'),
        ("CROISSANT CHOCOLATE 80GR", Decimal('1.70'), 'A'), ("Saco de Papel", Decimal('0.15'), 'A')]


def test_a_misread_item_is_caught():
    receipt = ReceiptLidl(layout_text(make_pdf(lidl_receipt(strawberries="2,09"))))
    assert receipt.problems() == ["VAT B: items 3.09, table 2.99", "total: items 4.94, receipt 4.84"]


def test_discount_below_subtotal_is_the_receipts():
    receipt = ReceiptLidl(layout_text(make_pdf(lidl_receipt_with_card_discount())))
    assert receipt.problems() == []
    assert receipt.discounts == [("Promocao Cartao", Decimal('0.50'))]
    assert receipt.items[0].discounts == [("Promocao Lidl Plus", Decimal('0.41'))]
    assert receipt.items[-1].discounts == []


def test_receipt_discount_must_be_shared_by_the_vat_table():
    receipt = ReceiptLidl(layout_text(make_pdf(lidl_receipt_with_card_discount(b_total="2,69"))))
    assert receipt.problems() == ["VAT: items less table A 0.10, B 0.30, receipt discount 0.50"]


def test_vat_columns_follow_the_table_header():
    pingo_doce = ["  Taxa     Valor s/IVA   Valor IVA   Valor c/IVA",
                  "  C  6%          2,45        0,15          2,60",
                  "  E 23%          3,07        0,71          3,78"]
    assert parse_vat_table(pingo_doce) == {'C': {'rate': 6, 'total': Decimal('2.60')},
                                           'E': {'rate': 23, 'total': Decimal('3.78')}}
    without_total = ["Cod.  Taxa   Liquido    IVA",
                     " 0    23%     67,45    15,51"]
    assert parse_vat_table(without_total) == {'0': {'rate': 23, 'total': Decimal('82.96')}}


def test_total_to_pay_wins_over_a_plain_total():
    assert parse_total(["Total      9,99", "TOTAL A PAGAR   8,99"]) == Decimal('8.99')
    assert parse_total(["Total de artigos 14"]) is None


def test_card_digits_as_printed_and_as_misread():
    assert parse_card(["MULTIBANCO   21,49", "VISA INTERNACIONAL", "CARTAO: ****1234     TC:9E1F0B3C"]) == "1234"
    assert parse_card(["CARTA0: ****5678"]) == "5678"             # OCR: letter O read as zero
    assert parse_card(["CARTAO: #***34l6"]) == "3416"             # OCR: '*' as '#', '1' as 'l'
    assert parse_card(["Cartão: **** 9O12"]) == "9012"
    assert parse_card(["Mastercard - 4321          August 18, 2026        EUR 43.05"]) == "4321"


def test_card_digits_not_found():
    assert parse_card(["Multibanco 21,49"]) is None
    assert parse_card(["Cartao Frota: 704236123456789012"]) is None    # no mask: a fleet card, not a payment card
    assert parse_card(["CARTAO: ****12345"]) is None
    assert parse_card(["CARTAO: ****1234", "CARTAO: ****5678"]) is None   # split payment: no single card
    assert parse_card(["CARTAO: ****1234", "CARTA0: ****1234"]) == "1234"


def test_pingo_doce_items_add_up():
    receipt = ReceiptPingoDoce(["PINGO DOCE",
                                "NIF: 500829993",
                                "PADARIA/PASTELARIA",
                                " C PAO DE MISTURA               1,29",
                                "FRUTAS E VEGETAIS",
                                " C BANANA           0,980 X 1,39  1,36",
                                "   Poupanca Imediata         (0,05)",
                                "TOTAL A PAGAR                   2,60",
                                "  Taxa     Valor s/IVA   Valor IVA   Valor c/IVA",
                                "  C  6%          2,45        0,15          2,60",
                                "        004292 2026-08-23 19:32 0770 0070 0391"])
    assert receipt.problems() == []
    assert [(x.department, x.name, receipt.paid(x)) for x in receipt.items] == [
        ("PADARIA/PASTELARIA", "PAO DE MISTURA", Decimal('1.29')), ("FRUTAS E VEGETAIS", "BANANA", Decimal('1.31'))]
    assert receipt.timestamp == datetime(2026, 8, 23, 19, 32)


# Fabricated after the layout of a real Pingo Doce receipt, paid partly with a bottle deposit voucher
PINGO_DOCE_VOUCHER = ["Registo C.R.C. Lisboa-Matricula/NIPC: 500829993",
                      "MERCEARIA + PET FOOD",
                      " E CHOCOLATE 3X50G                          3,29",
                      "PADARIA/PASTELARIA",
                      " C PAO TRIGO 400G         1,000 X 2,49     2,49",
                      "       Poupanca Imediata                  (0,50)",
                      "                                  Resumo",
                      "TOTAL                                      5,78",
                      "TOTAL POUPANCA                            (0,50)",
                      "TOTAL A PAGAR      5,28",
                      "TOTAL PAGO                                 5,28",
                      " V. Deposito Volta                         0,60",
                      "   9800000000000000000000000000",
                      " Multibanco                                4,68",
                      "Taxa      Valor s/IVA    Valor IVA  Valor c/IVA",
                      " C  6%           1,88         0,11         1,99",
                      " E 23%           2,67         0,62         3,29",
                      "           004292 2026-09-27 19:49 0768 0068 0391",
                      "Fatura Simplificada  FS 0391068260618/007693"]


def test_pingo_doce_voucher_is_not_part_of_the_items():
    receipt = ReceiptPingoDoce(PINGO_DOCE_VOUCHER)
    assert receipt.problems() == []
    assert receipt.items[0].department == "MERCEARIA + PET FOOD"
    assert parse_vouchers(PINGO_DOCE_VOUCHER, ReceiptPingoDoce.VoucherLabel, receipt.total) == \
        ([("V. Deposito Volta", Decimal('0.60'))], [])


# Fabricated after the layout of a real Pingo Doce receipt, with loyalty balance spent under 'Descontos Extra'
PINGO_DOCE_BALANCE = ["Registo C.R.C. Lisboa-Matricula/NIPC: 500829993",
                      "MERCEARIA + PET FOOD",
                      " E TABLETE EXCELLE 100G                    5,49",
                      "       Poupanca Imediata                  (1,40)",
                      "FRUTAS E VEGETAIS",
                      " C MACA GALA KG           0,925 X 1,99     1,84",
                      "       Poupanca Imediata                  (0,18)",
                      " C KIWI SUNGOLD ZESPRI                     3,99",
                      "Descontos Extra",
                      "       Saldo Pingo Doce                   (4,00)",
                      "                                  Resumo",
                      "TOTAL                                     11,32",
                      "TOTAL POUPANCA                            (5,58)",
                      "TOTAL A PAGAR       5,74",
                      "TOTAL PAGO                                 5,74",
                      " Multibanco                                5,64",
                      " Saldo Deposito Volta                      0,10",
                      "Taxa      Valor s/IVA    Valor IVA  Valor c/IVA",
                      " C  6%           3,14         0,19         3,33",
                      " E 23%           1,96         0,45         2,41",
                      "Utilizou do seu saldo 4,10",
                      "           007880 2026-08-26 18:10 0766 0066 0391"]


def test_pingo_doce_balance_is_a_receipt_discount():
    receipt = ReceiptPingoDoce(PINGO_DOCE_BALANCE)
    assert receipt.problems() == []
    assert [(x.name, receipt.paid(x), x.vat) for x in receipt.items] == [
        ("TABLETE EXCELLE 100G", Decimal('4.09'), 'E'), ("MACA GALA KG", Decimal('1.66'), 'C'),
        ("KIWI SUNGOLD ZESPRI", Decimal('3.99'), 'C')]
    assert receipt.discounts == [("Saldo Pingo Doce", Decimal('4.00'))]
    assert parse_vouchers(PINGO_DOCE_BALANCE, ReceiptPingoDoce.VoucherLabel, receipt.total) == \
        ([("Saldo Deposito Volta", Decimal('0.10'))], [])


def test_pdf_receipt_balance_and_voucher_are_discount_lines(prepare_db):
    at_qr = AtQr.parse(QR.replace("A:503340855", "A:500829993").replace("O:4.84", "O:5.74"))
    fragments = [(10, 800 - 15 * i, line) for i, line in enumerate(PINGO_DOCE_BALANCE)]
    lines = pdf_receipt(make_pdf(fragments), at_qr, CAPTURED).slip_lines()
    assert lines[-2:] == [
        {'name': "Saldo Pingo Doce", 'amount': Decimal('4.00'), 'category': PredefinedCategory.Discounts,
         'trust': LineTrust.PROVEN},
        {'name': "Saldo Deposito Volta", 'amount': Decimal('0.10'), 'category': PredefinedCategory.Discounts}]
    assert sum(x['amount'] for x in lines) == Decimal('-5.64')     # what the card paid


# As a phone reads a paper receipt: label and amount one space apart, '€' read as 'E'
OCR_PAYMENTS = ["Resumo", "TOTAL A PAGAR 5,28", "V. Deposito Volta 0,60E", "Multibanco 4.68"]


def test_voucher_as_ocr_reads_it():
    assert parse_vouchers(OCR_PAYMENTS, ReceiptPingoDoce.VoucherLabel, Decimal('5.28')) == \
        ([("V. Deposito Volta", Decimal('0.60'))], [])


def test_voucher_that_leaves_an_amount_no_payment_shows_is_not_trusted():
    misread = [x.replace("0,60E", "6,60E") for x in OCR_PAYMENTS]
    for text, total in ((misread, Decimal('5.28')), (OCR_PAYMENTS, Decimal('5.38')), (OCR_PAYMENTS, None)):
        vouchers, problems = parse_vouchers(text, ReceiptPingoDoce.VoucherLabel, total)
        assert vouchers == [] and problems


def test_voucher_without_an_amount_is_not_trusted():
    text = OCR_PAYMENTS[:2] + ["V. Deposito Volta 0, 60", "Multibanco 4,68"]
    vouchers, problems = parse_vouchers(text, ReceiptPingoDoce.VoucherLabel, Decimal('5.28'))
    assert vouchers == [] and problems == ["no amount in 'V. Deposito Volta 0, 60'"]


def test_voucher_paying_everything_needs_no_other_payment():
    assert parse_vouchers(["TOTAL 0,60", "V. Deposito Volta 0,60"], ReceiptPingoDoce.VoucherLabel,
                          Decimal('0.60')) == ([("V. Deposito Volta", Decimal('0.60'))], [])


def test_voucher_label_among_the_items_is_not_a_payment():
    assert parse_vouchers([" C V. ITEM 1,00", "TOTAL 1,00"], ReceiptPingoDoce.VoucherLabel, Decimal('1.00')) == ([], [])


def test_continente_items_add_up():
    receipt = ReceiptContinente(["NIF:   PT502011475|C.S:403.827.000,00|EUR",
                                 "         Nro:FS AMO201/000001 26/09/2026 14:22",
                                 "IVA   DESCRICAO                                  VALOR",
                                 "Laticinios/Beb. Veg.:",
                                 "(A)   LEITE PAST GORDO 1L                        1,19",
                                 "Charcutaria&Queijos:",
                                 "(C)   SALMAO FUMADO  200G                        6,99",
                                 "Padaria:",
                                 "     POUPANCA                                0,22",     # already in its price
                                 "(A)   PAO DE QUEIJO UN",
                                 "      5 X 0,29                                    1,45",
                                 "(A)   PESSEGO VERMELHO",
                                 "      0,705 X 2,49                                1,76",
                                 "SUBTOTAL                                    11,39",
                                 "Desconto Cartao Utilizado                         0,70",
                                 "TOTAL A PAGAR                                10,69",
                                 "Cartao Credito                                   10,69",
                                 "Total de descontos e poupancas                    0,92",
                                 "         %IVA          Total Liq.      IVA       Total",
                                 "(A)       6,00%           3,93         0,24       4,17",
                                 "(C)      23,00%           5,24         1,28       6,52"])
    assert receipt.problems() == []
    assert [(x.department, x.name, x.vat, receipt.paid(x)) for x in receipt.items] == [
        ("Laticinios/Beb. Veg.", "LEITE PAST GORDO 1L", "A", Decimal('1.19')),
        ("Charcutaria&Queijos", "SALMAO FUMADO  200G", "C", Decimal('6.99')),
        ("Padaria", "PAO DE QUEIJO UN", "A", Decimal('1.45')),
        ("Padaria", "PESSEGO VERMELHO", "A", Decimal('1.76'))]
    assert (receipt.items[2].qty, receipt.items[2].price) == (Decimal('5'), Decimal('0.29'))
    assert (receipt.items[3].qty, receipt.items[3].price) == (Decimal('0.705'), Decimal('2.49'))
    assert receipt.discounts == [("Desconto Cartao Utilizado", Decimal('0.70'))]
    assert receipt.timestamp == datetime(2026, 9, 26, 14, 22)


# Fabricated after the layout of a real Note! receipt with its card slip: 1,99 + 1,95 = 3,94, the 0,39 is a loyalty credit
NOTE_RECEIPT = [" NIF:      PT517309505|C.S:721.530,00|EUR SIRPEEE:-",
                "         Nro:FS AAA001/000001 14/08/2026 18:18",
                "                 NIF: Consumidor Final",
                "IVA  DESCRICAO                                   VALOR",
                "Cultura:",
                "(C)  GIZ TESTE                                   1,99",
                "    ACUMULA EM CARTAO                        0,19",
                "Presentes e Servicos:",
                "(C)  POSTAL TESTE                                1,95",
                "    ACUMULA EM CARTAO                        0,20",
                "TOTAL A PAGAR                                  3,94",
                "Cartao Credito                                    3,94",
                "         %IVA          Total Liq.      IVA       Total",
                "(C)      23,00%          3,20          0,74       3,94",
                "        26-08-14  18:18:42   Per021 Tr074 Msg393",
                "        CARTAO: ****1234     TC:0000000000000000",
                "ACUMULOU NO SEU CARTAO                           0,39",
                "SALDO NO CARTAO                                  0,39"]


def test_note_loyalty_credit_is_not_an_item():
    receipt = ReceiptContinente(NOTE_RECEIPT)
    assert receipt.problems() == []
    assert [(x.department, x.name, x.vat, receipt.paid(x)) for x in receipt.items] == [
        ("Cultura", "GIZ TESTE", "C", Decimal('1.99')), ("Presentes e Servicos", "POSTAL TESTE", "C", Decimal('1.95'))]
    assert receipt.discounts == []


def test_time_of_a_card_slip_wins_and_the_document_time_is_the_fallback():
    assert ReceiptContinente(NOTE_RECEIPT).timestamp == datetime(2026, 8, 14, 18, 18, 42)
    paid_in_cash = [x for x in NOTE_RECEIPT if "Per021" not in x]
    assert ReceiptContinente(paid_in_cash).timestamp == datetime(2026, 8, 14, 18, 18)


def test_pdf_receipt_of_note_has_no_loyalty_lines_and_keeps_its_time(prepare_db):
    at_qr = AtQr.parse(QR.replace("A:503340855", "A:517309505").replace("O:4.84", "O:3.94"))
    fragments = [(10, 800 - 15 * i, line) for i, line in enumerate(NOTE_RECEIPT)]
    receipt = pdf_receipt(make_pdf(fragments), at_qr, CAPTURED)
    assert receipt.slip_lines() == [dict(x, trust=LineTrust.PROVEN) for x in (
        {'name': "GIZ TESTE", 'amount': Decimal('-1.99')}, {'name': "POSTAL TESTE", 'amount': Decimal('-1.95')})]
    assert receipt.verdict() == Verdict.RECONCILED and receipt.total() == Decimal('-3.94')
    assert receipt.datetime() == QDateTime(QDate(2026, 8, 14), QTime(18, 18, 42), local_zone())


def test_profiles_are_found_by_nif():
    assert shop_profile("503340855") is ReceiptLidl
    assert shop_profile("500829993") is ReceiptPingoDoce
    assert shop_profile("502011475") is ReceiptContinente
    assert shop_profile("517309505") is ReceiptContinente
    assert shop_profile("999999990") is None


# ----------------------------------------------------------------------------------------------------------------------
def test_pdf_receipt_brings_every_item(prepare_db):
    receipt = pdf_receipt(make_pdf(lidl_receipt(), form=True), AtQr.parse(QR), CAPTURED)
    assert receipt.slip_lines() == [dict(x, trust=LineTrust.PROVEN) for x in (
        {'name': "TOMATE REDONDO (0.744 x 1.89)", 'amount': Decimal('-1.00')},
        {'name': "MORANGO 300G", 'amount': Decimal('-1.99')},
        {'name': "CROISSANT CHOCOLATE 80GR (2 x 0.85)", 'amount': Decimal('-1.70')},
        {'name': "Saco de Papel", 'amount': Decimal('-0.15')})]
    assert receipt.verdict() == Verdict.RECONCILED and receipt.total() == Decimal('-4.84')
    assert receipt.shop_name() == "NIF 503340855"
    assert receipt.number() == "503340855:FS 0421/000317"
    assert receipt.datetime() == QDateTime(QDate(2026, 8, 14), QTime(18, 53), local_zone())


def test_pdf_receipt_discount_is_a_line_of_its_own(prepare_db):
    at_qr = AtQr.parse(LIDL.replace("O:11.94", "O:4.34"))
    lines = pdf_receipt(make_pdf(lidl_receipt_with_card_discount()), at_qr, CAPTURED).slip_lines()
    assert lines[-1] == {'name': "Promocao Cartao", 'amount': Decimal('0.50'), 'category': PredefinedCategory.Discounts,
                         'trust': LineTrust.PROVEN}
    assert sum(x['amount'] for x in lines) == Decimal('-4.34')


# Items that don't add up are still loaded, never collapsed into one line: the user checks them against the total
def test_pdf_receipt_that_does_not_add_up_keeps_its_lines_unproven(prepare_db):
    receipt = pdf_receipt(make_pdf(lidl_receipt(strawberries="2,09")), AtQr.parse(QR), CAPTURED)
    lines = receipt.slip_lines()
    assert [x['amount'] for x in lines] == [Decimal('-1.00'), Decimal('-2.09'), Decimal('-1.70'), Decimal('-0.15')]
    assert {x['trust'] for x in lines} == {LineTrust.READ}
    assert receipt.verdict() == Verdict.NOT_RECONCILED and receipt.total() == Decimal('-4.84')


def test_pdf_receipt_whose_total_differs_from_the_qr_is_checked_against_the_qr(prepare_db):
    receipt = pdf_receipt(make_pdf(lidl_receipt()), AtQr.parse(LIDL), CAPTURED)     # the QR says 11.94
    assert sum(x['amount'] for x in receipt.slip_lines()) == Decimal('-4.84')
    assert receipt.verdict() == Verdict.NOT_RECONCILED and receipt.total() == Decimal('-11.94')


def test_pdf_receipt_without_qr_reads_the_shop_and_number_from_the_text(prepare_db):
    receipt = pdf_receipt(make_pdf(lidl_receipt()), None, CAPTURED)
    assert len(receipt.slip_lines()) == 4
    assert receipt.number() == "503340855:FS 0421/000317"


def test_pdf_receipt_of_an_unknown_shop_is_read_as_a_till_receipt(prepare_db):
    receipt = pdf_receipt(make_pdf(lidl_receipt(nif="509999999")), None, CAPTURED)
    assert receipt.slip_lines() == [dict(x, trust=LineTrust.PROVEN) for x in (
        {'name': "TOMATE REDONDO", 'amount': Decimal('-1.41')},
        {'name': "Promocao Lidl Plus", 'amount': Decimal('0.41'), 'category': PredefinedCategory.Discounts},
        {'name': "MORANGO 300G", 'amount': Decimal('-1.99')},
        {'name': "CROISSANT CHOCOLATE 80GR", 'amount': Decimal('-1.70')},
        {'name': "Saco de Papel", 'amount': Decimal('-0.15')})]
    assert receipt.verdict() == Verdict.RECONCILED and receipt.total() == Decimal('-4.84')
    assert receipt.number() == "509999999:FS 0421/000317"


def test_pdf_receipt_of_an_unknown_shop_without_items_is_one_line_of_its_total(prepare_db):
    fragments = [(46, 800, "Loja Teste"), (46, 785, "NIF:509999999"), (10, 770, "No : FS 0421/000317"),
                 (10, 755, "Total"), (232, 755, "4,84")]
    receipt = pdf_receipt(make_pdf(fragments), None, CAPTURED)
    assert receipt.slip_lines() == [{'name': "NIF 509999999", 'amount': Decimal('-4.84')}]
    assert receipt.verdict() == Verdict.NOT_RECONCILED and receipt.total() == Decimal('-4.84')
    assert receipt.number() == "509999999:FS 0421/000317"
    assert receipt.datetime() == QDateTime(QDate(2026, 8, 20), QTime(9, 5), local_zone())   # no date read: capture


def test_pdf_receipt_of_a_broken_file_raises(prepare_db):
    with pytest.raises(ValueError, match="Receipt PDF can't be read"):
        pdf_receipt(b"%PDF-1.4 truncated", None, CAPTURED)


def test_pdf_receipt_voucher_is_a_discount_line(prepare_db):
    at_qr = AtQr.parse(QR.replace("A:503340855", "A:500829993").replace("O:4.84", "O:5.28"))
    fragments = [(10, 800 - 15 * i, line) for i, line in enumerate(PINGO_DOCE_VOUCHER)]
    lines = pdf_receipt(make_pdf(fragments), at_qr, CAPTURED).slip_lines()
    assert lines[-1] == {'name': "V. Deposito Volta", 'amount': Decimal('0.60'), 'category': PredefinedCategory.Discounts}
    assert sum(x['amount'] for x in lines) == Decimal('-4.68')     # what the card paid


def test_pdf_receipt_voucher_is_taken_off_the_total_the_unproven_lines_are_checked_against(prepare_db):
    at_qr = AtQr.parse(QR.replace("A:503340855", "A:500829993").replace("O:4.84", "O:5.28"))
    text = [x.replace("2,49     2,49", "2,49     2,59") for x in PINGO_DOCE_VOUCHER]    # a misread item
    fragments = [(10, 800 - 15 * i, line) for i, line in enumerate(text)]
    receipt = pdf_receipt(make_pdf(fragments), at_qr, CAPTURED)
    lines = receipt.slip_lines()
    assert lines[-1]['amount'] == Decimal('0.60') and 'trust' not in lines[-1]
    assert sum(x['amount'] for x in lines) == Decimal('-4.78')     # the misread item is 0.10 dearer
    assert receipt.verdict() == Verdict.NOT_RECONCILED and receipt.total() == Decimal('-4.68')


# ----------------------------------------------------------------------------------------------------------------------
# Fabricated after the layout of an online subscription receipt: items priced net of a 23% tax, 20.00 + 15.00 = 35.00
def invoice(rate="23%", tax="8.05", total="43.05", issued="August 18, 2026"):
    return ["Receipt",
            "Invoice number    ABCD1234\x000007",
            "Date paid         " + issued,
            "VAT Registration  EU VAT  IE1234567AB",
            "Example Software, Inc.                Bill to",
            "Description                               Qty    Unit price     Tax      Amount",
            "Team plan                                  2       €10.00       " + rate + "      €20.00",
            "Aug 18\x00Sep 18, 2026",
            "Extra storage                              1       €15.00       " + rate + "      €15.00",
            "                             Subtotal                                    €35.00",
            "                             Total excluding tax                         €35.00",
            "                             VAT - Portugal " + rate + " on €35.00                €" + tax,
            "                             Total                                       €" + total,
            "                             Amount paid                                 €" + total,
            "Payment history",
            "Payment method               Date                 Amount paid     Receipt number",
            "Mastercard - 4321            " + issued + "      €" + total + "      1111\x002222"]


def test_money_in_either_decimal_convention():
    assert money("€18.00") == (Decimal('18.00'), "EUR")
    assert money("1.234,56 €") == (Decimal('1234.56'), "EUR")
    assert money("GBP 1,234.56") == (Decimal('1234.56'), "GBP")
    assert money("-$5.00") == (Decimal('-5.00'), '')              # a dollar of which country is not printed
    assert money("23%") is None and money("1") is None and money("1.234") is None


def test_date_with_a_month_name_is_taken_at_any_age():
    assert parse_date("August 18, 2026", date(2027, 3, 1)) == datetime(2026, 8, 18)
    assert parse_date("18 Aug 2026", date(2027, 3, 1)) == datetime(2026, 8, 18)
    assert parse_date("2026-08-18", date(2027, 3, 1)) == datetime(2026, 8, 18)
    assert parse_date("Augustus 18", date(2026, 8, 20)) is None


def test_date_of_digits_is_the_reading_within_a_week_of_the_capture():
    assert parse_date("03/08/2026", date(2026, 8, 5)) == datetime(2026, 8, 3)       # day first
    assert parse_date("08/03/2026", date(2026, 8, 5)) == datetime(2026, 8, 3)       # month first
    assert parse_date("18.08.26", date(2026, 8, 20)) == datetime(2026, 8, 18)
    assert parse_date("21/08/2026", date(2026, 8, 20)) == datetime(2026, 8, 21)     # the seller's day is ahead
    assert parse_date("03/08/2026", date(2026, 8, 20)) is None                      # neither reading is recent
    assert parse_date("03/08/2026", date(2026, 3, 9)) == datetime(2026, 3, 8)


def test_date_with_a_two_digit_year_first_is_the_last_reading():
    assert parse_date("26-11-01", date(2026, 11, 1)) == datetime(2026, 11, 1)
    assert parse_date("01-11-26", date(2026, 11, 1)) == datetime(2026, 11, 1)
    assert parse_date("26-11-01", date(2026, 12, 1)) is None


def test_till_receipt_time_is_read_next_to_its_date():
    today = date(2026, 8, 14)
    assert GenericTill(["14/08/2026 18:18", "x 26-08-14  18:18:42  Per021"], today).timestamp == \
        datetime(2026, 8, 14, 18, 18, 42)                                                         # seconds are preferred
    assert GenericTill(["Nro:FS 1 14/08/2026 18:18"], today).timestamp == datetime(2026, 8, 14, 18, 18)
    assert GenericTill(["14.08.26      18:53"], today).timestamp == datetime(2026, 8, 14, 18, 53)
    assert GenericTill(["2026-08-14 19:32 0770"], today).timestamp == datetime(2026, 8, 14, 19, 32)
    assert GenericTill(["14/08/2026", "18:18"], today).timestamp is None                          # not next to a date
    assert GenericTill(["14/08/2026 25:18"], today).timestamp is None
    assert GenericTill(["01/01/2020 18:18"], today).timestamp is None                             # not this purchase


def test_pdf_receipt_of_an_unknown_shop_keeps_the_printed_time(prepare_db):
    at_qr = AtQr.parse(QR.replace("A:503340855", "A:509999999"))
    late = CAPTURED + timedelta(days=60)     # the age of a date is counted from the QR's date
    assert pdf_receipt(make_pdf(lidl_receipt(nif="509999999")), at_qr, late).datetime() == \
        QDateTime(QDate(2026, 8, 14), QTime(18, 53), local_zone())


def test_generic_receipt_adds_the_tax_to_items_priced_net_of_it():
    receipt = GenericReceipt(invoice(), date(2026, 8, 20))
    assert [x.name for x in receipt.items] == ["Team plan Aug 18-Sep 18, 2026", "Extra storage"]
    assert receipt.items[0].qty == 2 and receipt.items[0].price == Decimal('10.00')
    assert receipt.problems() == []
    assert [receipt.paid(x) for x in receipt.items] == [Decimal('24.60'), Decimal('18.45')]
    assert receipt.total == Decimal('43.05') and receipt.currency == "EUR"
    assert receipt.timestamp == datetime(2026, 8, 18)
    assert receipt.shop == "VAT IE1234567AB" and receipt.number == "IE1234567AB:ABCD1234-0007"
    text = [x.replace("VAT Registration  EU VAT  IE1234567AB", "IE VAT  IE1234567AB") for x in invoice()]
    assert GenericReceipt(text, date(2026, 8, 20)).number == "IE1234567AB:ABCD1234-0007"


def test_generic_receipt_gives_the_rounding_of_the_tax_to_the_largest_item():
    receipt = GenericReceipt(invoice(rate="6%", tax="2.10", total="37.10"), date(2026, 8, 20))
    assert receipt.problems() == []
    assert [receipt.paid(x) for x in receipt.items] == [Decimal('21.20'), Decimal('15.90')]


def test_generic_receipt_whose_tax_is_in_the_prices_is_left_as_printed():
    text = [x for x in invoice(total="35.00") if "Total excluding tax" not in x and "VAT - Portugal" not in x]
    receipt = GenericReceipt(text, date(2026, 8, 20))
    assert receipt.problems() == []
    assert [receipt.paid(x) for x in receipt.items] == [Decimal('20.00'), Decimal('15.00')]


def test_generic_receipt_that_does_not_add_up_is_caught():
    assert GenericReceipt(invoice(total="43.15"), date(2026, 8, 20)).problems() == [
        "total: items 35.00, tax 8.05, receipt 43.15"]
    assert GenericReceipt(invoice(tax="8.15", total="43.15"), date(2026, 8, 20)).problems() == [
        "net of VAT: VAT 23% items' tax 8.05, table 8.15", "total: items 35.00, tax 8.15, receipt 43.15"]
    text = [x.replace("€15.00       23%      €15.00", "€15.00       23%      €16.00") for x in invoice()]
    assert "subtotal: items 36.00, receipt 35.00" in GenericReceipt(text, date(2026, 8, 20)).problems()


def test_generic_receipt_without_a_table_of_items_has_none():
    receipt = GenericReceipt(["Example shop", "Total      9,99"], date(2026, 8, 20))
    assert receipt.items == [] and receipt.total == Decimal('9.99')
    assert receipt.problems() == ["no items found", "total: items 0, tax 0, receipt 9.99"]


# Fabricated after the layout of a real DIY shop receipt: the name is above the line of its VAT code, EAN and amount
def till(hose="12.40", total="18.09"):
    return ["              LOJA DE TESTE",
            "             TEL: 210 000 000",
            "FACTURA SIMPLIFICADA",
            "No: FS 20260000001/000042    06/10/2026",
            "_________________________________________",
            "DESENTUPIDOR 3M D.6MM",
            "J   1234567890123                            5.69",
            "MANGUEIRA 15M",
            "J   1234567890456                           " + hose,
            "--------",
            "SUB  TOTAL                                  18.09",
            "TOTAL (EUR)                                 " + total,
            "CARTAO         (EUR)                        " + total,
            "IVA J a 23.00 %        3.38       SI :      14.71",
            "                    NIPC 509999999"]


def test_till_receipt_names_an_item_by_the_line_above_its_codes():
    receipt = GenericTill(till(), date(2026, 10, 6))
    assert [(x.name, x.amount) for x in receipt.items] == [("DESENTUPIDOR 3M D.6MM", Decimal('5.69')),
                                                           ("MANGUEIRA 15M", Decimal('12.40'))]
    assert receipt.total == Decimal('18.09') and receipt.currency == "EUR"
    assert receipt.problems() == []


def test_till_receipt_that_does_not_add_up_is_caught():
    assert GenericTill(till(hose="12.90"), date(2026, 10, 6)).problems() == ["total: items 18.59, receipt 18.09"]
    assert GenericTill(till()[:10], date(2026, 10, 6)).problems() == ["no items found", "total: items 0, receipt None"]


# Fabricated after the layout of a real furniture shop receipt: the amount is on a line of its own, before a VAT code
# that is a digit
def test_till_receipt_reads_an_amount_followed_by_a_numeric_vat_code():
    receipt = GenericTill([" Art/EAN 10000001       20143",
                           " CAIXA cx 3 17x27x17 verde",
                           "                                          11,99   0",
                           " Art/EAN 20000002",
                           " BOLACHA aveia 600g",
                           "                                           6,50   0",
                           "                                  -------------",
                           " Total                      18,49",
                           " Total de artigos     2",
                           "  Cod.   Taxa       Liquido     IVA",
                           "   0  23,00 % de     15,03     3,46"], date(2026, 10, 6))
    assert [(x.name, x.amount) for x in receipt.items] == [("CAIXA cx 3 17x27x17 verde", Decimal('11.99')),
                                                           ("BOLACHA aveia 600g", Decimal('6.50'))]
    assert receipt.total == Decimal('18.49') and receipt.problems() == []


def test_receipt_of_no_profile_is_an_invoice_by_its_table_and_a_till_receipt_without_one():
    assert isinstance(generic_receipt(invoice(), date(2026, 8, 20)), GenericReceipt)
    assert isinstance(generic_receipt(till(), date(2026, 10, 6)), GenericTill)
    assert isinstance(generic_receipt(["Example shop", "Total      9,99"], date(2026, 8, 20)), GenericReceipt)


# Courier of the test PDF has no euro sign: the currency is printed as its code
def invoice_fragments(lines):
    return [(10 + 6 * (len(x) - len(x.lstrip())), 800 - 15 * i, x.strip().replace("€", "EUR ").replace("\x00", "-"))
            for i, x in enumerate(lines)]


def test_pdf_receipt_of_no_profile_is_read_by_its_labels(prepare_db):
    receipt = pdf_receipt(make_pdf(invoice_fragments(invoice())), None, CAPTURED)
    assert receipt.slip_lines() == [dict(x, trust=LineTrust.PROVEN) for x in (
        {'name': "Team plan Aug 18-Sep 18, 2026 (2 x 10.00)", 'amount': Decimal('-24.60')},
        {'name': "Extra storage", 'amount': Decimal('-18.45')})]
    assert receipt.verdict() == Verdict.RECONCILED and receipt.total() == Decimal('-43.05')
    assert receipt.shop_name() == "VAT IE1234567AB" and receipt.number() == "IE1234567AB:ABCD1234-0007"
    assert receipt.currency() == "EUR"
    assert receipt.datetime() == QDateTime(QDate(2026, 8, 18), QTime(0, 0), local_zone())


def test_pdf_receipt_of_no_profile_that_does_not_add_up_keeps_its_lines_unproven(prepare_db):
    receipt = pdf_receipt(make_pdf(invoice_fragments(invoice(total="43.15"))), None, CAPTURED)
    lines = receipt.slip_lines()
    assert [x['amount'] for x in lines] == [Decimal('-20.00'), Decimal('-15.00')]
    assert {x['trust'] for x in lines} == {LineTrust.READ}
    assert receipt.verdict() == Verdict.NOT_RECONCILED and receipt.total() == Decimal('-43.15')


def test_pdf_codes_are_the_qr_codes_drawn_on_its_pages(prepare_db):
    pytest.importorskip("pyzbar.pyzbar", exc_type=ImportError)
    pdf = make_pdf(lidl_receipt(), graphics=qr_graphics(FNS_QR_ROWS))
    assert pdf_codes(pdf) == ([ReceiptCode("QR_CODE", FNS, 1)], 1)
    assert pdf_codes(make_pdf(lidl_receipt())) == ([], 1)


def test_pdf_codes_of_a_file_that_is_not_a_pdf(prepare_db):
    assert pdf_codes(b"not a pdf") == ([], 0)


# A code under a shadow that a phone's reader gave up on
def test_code_of_a_shaded_page_image(prepare_db):
    pytest.importorskip("pyzbar.pyzbar", exc_type=ImportError)
    side, cell = 33, 12
    image = QImage(cell * (side + 8), cell * (side + 8), QImage.Format_Grayscale8)
    for y in range(image.height()):
        for x in range(image.width()):
            row, column = y // cell - 4, x // cell - 4
            ink = 0 <= row < side and 0 <= column < side and int(FNS_QR_ROWS[row], 16) >> (side - 1 - column) & 1
            shade = 60 + 170 * x // image.width()
            image.setPixel(x, y, qRgb(*[shade - 40 if ink else shade] * 3))
    buffer = QBuffer()
    buffer.open(QBuffer.WriteOnly)
    image.save(buffer, "PNG")
    data = bytes(buffer.data())
    assert image_codes([(1, data), (2, b"not an image")]) == [(1, FNS)]


def test_pdf_codes_without_pyzbar_are_none(prepare_db, monkeypatch):
    monkeypatch.setattr("jal.data_import.receipt_codes.pyzbar", None)
    assert pdf_codes(make_pdf(lidl_receipt(), graphics=qr_graphics(FNS_QR_ROWS))) == ([], 1)


# Fabricated after the layout of a department store's e-mailed receipt, whose columns are one space apart
STORE_TILL = ["Data / Hora: 2026-12-12 15:00:22",
              " Produtos Preço unitário Tipo imposto Quantidade TOTAL",
              " FUNCHO RAMA 2                    1,99 € A 1                    1,99 €",
              " IOGURTE GREGO                    3,45 € A 2                    6,90 €",
              " TORRÃO JIJONA                    4,99 € C 1                    4,99 €",
              "                                                       TOTAL: 13,88 €",
              "       Detalhe por tipo de imposto:",
              "       IMP 6,00% Base 11,22 € Valor 0,67 € Total 11,89 €",
              "                                                TOTAL COMPRA: 13,88 €"]


def test_till_item_price_code_and_quantity_are_taken_off_its_name():
    receipt = GenericTill(STORE_TILL, date(2026, 12, 12))
    assert [(x.name, x.amount, x.vat, x.qty, x.price) for x in receipt.items] == [
        ("FUNCHO RAMA 2", Decimal('1.99'), 'A', Decimal('1'), Decimal('1.99')),
        ("IOGURTE GREGO", Decimal('6.90'), 'A', Decimal('2'), Decimal('3.45')),
        ("TORRÃO JIJONA", Decimal('4.99'), 'C', Decimal('1'), Decimal('4.99'))]
    assert receipt.total == Decimal('13.88') and receipt.currency == "EUR" and receipt.problems() == []
    assert receipt.timestamp == datetime(2026, 12, 12, 15, 0, 22)


def test_till_item_name_is_kept_where_price_and_quantity_dont_make_its_amount():
    lines = [x.replace("3,45 € A 2", "3,45 € A 3") for x in STORE_TILL]
    assert GenericTill(lines, date(2026, 12, 12)).items[1].name == "IOGURTE GREGO 3,45 € A 3"
