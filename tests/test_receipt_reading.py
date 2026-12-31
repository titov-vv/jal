from decimal import Decimal as D

import pytest

from jal.data_import.receipts.blocks import PaperItem
from jal.data_import.receipts.columns import find_columns
from jal.data_import.receipts.reader import best_reading, read_paper
from jal.data_import.receipts.reconcile import Reading
from jal.data_import.receipts.roles import Role, find_sections
from jal.data_import.receipts.rows import Fragment, Line, Word, merge
from jal.data_import.receipts.stitch import Frame, join
from jal.data_import.receipts.tax_table import Signed, TableCodes, TaxRow, find_table, total_rows
from jal.data_import.receipts.tokens import Kind, QUANTITY_EXPRESSION, decimal_separator, to_amount, to_quantity, \
    to_rows, to_token, to_unit


# The printed rows of a receipt: '40 LEITE | 520 1,41 | 640 B' is a row with words at x of 40, 520 and 640.
# The content is made up, the geometry is of real receipts: 18 pixels for a character. A row after '~' is read poorly.
def rows_of(text: str, page: int = 1) -> list:
    lines = []
    for i, printed in enumerate(x.strip() for x in text.strip().splitlines()):
        y, words, confidence = 50 * (i + 1), [], 0.3 if printed.startswith('~') else 0.9
        for part in printed.lstrip('~').split(' | '):
            at, part = part.split(' ', 1)
            at = int(at)
            for word in part.split(' '):
                words.append(Word(word, confidence, (at, y, len(word) * 18, 40)))
                at += (len(word) + 1) * 18
        left, right = min(x.left for x in words), max(x.right for x in words)
        lines.append(Line(page, ' '.join(x.text for x in words), words, (left, y, right - left, 40)))
    return lines


def read(text, total: str = '', *buckets, base: str = ''):
    lines = rows_of(text) if isinstance(text, str) else text
    signed = None
    if total:
        base = D(base) if base else sum((D(x) for x, _ in buckets), D('0')) if buckets else None
        signed = Signed(D(total), base, tuple((D(x), D(y)) for x, y in buckets))
    return read_paper([Fragment(x.page, x.words, x.bbox) for x in lines], signed)


# What every item adds to the total
def effects(paper) -> list:
    return [str(paper.items.effect(i)) for i in range(len(paper.items.items))]


def of(items, name: str) -> list:
    return [str(getattr(x, name)) if isinstance(getattr(x, name), D) else getattr(x, name) for x in items]


# The amount and the VAT letter at the right edge
LIDL = """
    40 LIDL & COMPANHIA
    40 TOMATE REDONDO | 520 1,41 | 640 B
    40 LEITE MEIO GORDO | 520 4,79 | 640 B
    40 Promocao Lidl Plus | 500 -0,41 | 640 B
    40 TOTAL A PAGAR | 520 5,79
    40 Taxa Base Imp. Val.Total Val.IVA
    40 B | 120 6% | 300 5,46 | 460 5,79 | 620 0,33
    40 MULTIBANCO | 520 5,79"""

# The VAT letter first, the quantity on the item's row, a saving in parentheses under it
PINGO_DOCE = """
    40 PINGO DOCE
    40 FRUTAS E VEGETAIS
    40 C | 90 BANANA | 300 0,180 X 3,39 | 620 0,61
    90 Poupanca Imediata | 600 (0,93)
    40 Total (Euros): | 620 5,20"""

# A weighted item with its amount on the next row
CONTINENTE = """
    40 CONTINENTE
    40 (A) MACA ROYAL GALA
    90 0,624 kg x 1,99 | 620 1,24
    40 POUPANCA | 620 0,11
    40 TOTAL | 620 1,24"""

# The rows end with the VAT rate, what was paid is an inner column
PHARMACY = """
    40 FARMACIA SOUSA
    40 Data: 16/09/2026 09:43:37
    40 Produto
    115 PVP PRef Qt Liquido IVA
    60 Vigantol 0.5 mg/ml
    115 5,51 | 350 0,00 | 596 1 | 743 3,47 | 928 6%
    60 Vigantol 0.5 mg/ml
    115 5,51 | 350 0,00 | 596 1 | 743 3,47 | 928 6%
    40 Total (Euros): | 430 6,94
    40 Totais de IVA:
    46 Taxa Valor Valor IVA Liquido
    96 6% | 400 6,55 | 700 0,39 | 860 6,94"""

# Priced without VAT, the rows of the VAT table start with its name
MOLONI = """
    40 BEBE GOURMET
    40 Sopa de Legumes
    40 1 | 300 2,64€ | 500 6% | 640 2,64€
    40 Frango com Arroz
    40 1 | 300 3,54€ | 500 6% | 640 3,54€
    400 Total Ilíq. | 640 6,18€
    380 IVA Reduzido | 640 0,37€
    520 Total | 640 6,55€
    40 Impostos
    470 ValorIncidência Total
    40 IVA Reduzido | 480 6,00% | 600 6,18€ | 760 0,37€
    40 Multibanco | 640 6,55€"""


# ----------------------------------------------------------------------------------------------------------------------
# Fragments to rows
def fragment(text: str, x: int, y: int, w: int, h: int = 40, page: int = 1, confidence=None) -> Fragment:
    parts = text.split(' ')
    each = w // len(parts)
    return Fragment(page, [Word(part, confidence, (x + i * each, y, each, h)) for i, part in enumerate(parts)],
                    (x, y, w, h))


# A fragment photographed at a slant, by the height of its centre; its upright box grows by the rise
def slanted(text: str, x: int, centre: float, w: int, slope: float, h: int = 100) -> Fragment:
    y, rise = round(centre - slope * w / 2 - h / 2), round(slope * w)
    return Fragment(1, [Word(text)], (x, min(y, y + rise), w, h + abs(rise)),
                    (x, y, x + w, y + rise, x + w, y + rise + h, x, y + h))


def test_fragments_of_a_row_make_one_line():
    rows = merge([fragment("1,41", 520, 102, 90), fragment("TOMATE REDONDO", 40, 100, 300), fragment("B", 640, 101, 30)])
    assert [x.text for x in rows] == ["TOMATE REDONDO 1,41 B"]
    assert tuple(rows[0].bbox) == (40, 100, 630, 42)
    assert [x.text for x in merge([fragment("SECOND", 40, 200, 300), fragment("FIRST", 40, 100, 300)])] == ["FIRST", "SECOND"]
    # The right end is 12 pixels lower than the left one
    assert [x.text for x in merge([fragment("ARROZ", 40, 100, 300), fragment("2,19", 520, 112, 90)])] == ["ARROZ 2,19"]
    # A tall header ends where a small row starts
    assert len(merge([fragment("LIDL", 40, 100, 400, h=90), fragment("TOMATE 1,41", 40, 185, 400, h=30)])) == 2


def test_pages_are_never_merged():
    rows = merge([fragment("P2", 40, 100, 300, page=2), fragment("P1", 40, 100, 300, page=1)])
    assert [(x.text, x.page) for x in rows] == [("P1", 1), ("P2", 2)]


def test_confidence_of_a_row_is_the_average():
    rows = merge([fragment("A", 40, 100, 100, confidence=0.9), fragment("B", 300, 100, 100, confidence=0.7)])
    assert rows[0].confidence == pytest.approx(0.8)
    assert merge([fragment("A", 40, 100, 100)])[0].confidence is None


def test_rows_of_a_tilted_and_a_curled_page():
    rows = merge([slanted("SALADA", 100, 400, 1100, -0.09), slanted("COGUMELO", 100, 510, 1100, -0.09),
                  slanted("1,49", 2500, 400 - 0.09 * (2640 - 650), 280, -0.09),
                  slanted("1,89", 2500, 510 - 0.09 * (2640 - 650), 280, -0.09)])
    assert [x.text for x in rows] == ["SALADA 1,49", "COGUMELO 1,89"]
    # The names run at +0.02 and the prices, at the curled edge, at -0.10
    rows = merge([slanted("SUBTOTAL", 100, 1054.6, 460, 0.02), slanted("TOTAL", 100, 1172.5, 750, 0.02),
                  slanted("26,54", 2450, 1054.6 - 0.04 * (2620 - 330), 340, -0.10),
                  slanted("25,84", 2450, 1172.5 - 0.04 * (2620 - 475), 340, -0.10)])
    assert [x.text for x in rows] == ["SUBTOTAL 26,54", "TOTAL 25,84"]
    # One short amount came back tilted while everything around it is level
    rows = merge([slanted("1 3,99 68", 600, 2080, 1000, 0, h=80), slanted("7,98", 2480, 2080, 240, 0, h=80),
                  slanted("1 2,69 238", 600, 2300, 1000, 0, h=80), slanted("2,69", 2475, 2300, 246, -0.066, h=80),
                  slanted("1 2,49 68", 600, 2530, 1000, 0, h=80), slanted("2,49", 2476, 2530, 247, 0, h=80)])
    assert [x.text for x in rows] == ["1 3,99 68 7,98", "1 2,69 238 2,69", "1 2,49 68 2,49"]


# ----------------------------------------------------------------------------------------------------------------------
# Pages to one receipt
def shot(page: int, *texts) -> list:
    return [Line(page, x, [], (40, 100 + i * 50, 600, 40)) for i, x in enumerate(texts)]


A, B, C, X, E, F = ("A 1,00 A", "B 2,00 A", "C 3,00 A", "D 4,00 A", "E 5,00 A", "F 6,00 A")


@pytest.mark.parametrize("first, second, joined, overlap", [
    (("LIDL", A, B, C), (A, B, C, "TOTAL 6,00"), ["LIDL", A, B, C, "TOTAL 6,00"], 3),
    # A row misread at the edge of the page is taken from the other one, a cut off one gives way to the whole
    (("PVP", "Thermoval Rapid", "11,76 0,00 1 11,76 23%", "Marimer Baby", "14,41 0,00 1 14,41 %"),
     ("Thermoval Rapid", "11,76 0,00 1 11,76 23%", "Marimer Baby", "14,41 0,00 1 14,41 6%", "Total 26,17"),
     ["PVP", "Thermoval Rapid", "11,76 0,00 1 11,76 23%", "Marimer Baby", "14,41 0,00 1 14,41 6%", "Total 26,17"], 4),
    (("LIDL", "TOMATE 1,41 B", "PAO 0,59 B", "LEITE 4,79 B", "0,99"),
     ("TOMATE 1,41 B", "PAO 0,59 B", "LEITE 4,79 B", "OVOS 0,99 B", "TOTAL 7,78"),
     ["LIDL", "TOMATE 1,41 B", "PAO 0,59 B", "LEITE 4,79 B", "OVOS 0,99 B", "TOTAL 7,78"], 3),
    # One or two rows that are alike prove nothing: both copies stay, and then the total doesn't match
    (("AGUA 0,49 B", "PAO 0,59 B", "AGUA 0,49 B"), ("AGUA 0,49 B", "SUMO 1,29 B"),
     ["AGUA 0,49 B", "PAO 0,59 B", "AGUA 0,49 B", "AGUA 0,49 B", "SUMO 1,29 B"], 0),
    (("LOJA", A, B, C), (B, C, X, "TOTAL 10,00"), ["LOJA", A, B, C, B, C, X, "TOTAL 10,00"], 0),
    ((A, B), (C, X), [A, B, C, X], 0),
    # An item that was bought twice doesn't join the pages at the wrong place
    (("AGUA 0,49 B", "PAO 0,59 B", "AGUA 0,49 B", "CAFE 2,99 B", "SUMO 1,29 B"),
     ("AGUA 0,49 B", "CAFE 2,99 B", "SUMO 1,29 B", "TOTAL 6,25"),
     ["AGUA 0,49 B", "PAO 0,59 B", "AGUA 0,49 B", "CAFE 2,99 B", "SUMO 1,29 B", "TOTAL 6,25"], 3),
    # A stray row in one of the pages needs more rows around it
    (("LIDL", A, B, C, X, E, F), (A, B, C, "a", X, E, F, "TOTAL 21,00"), ["LIDL", A, B, C, X, E, F, "TOTAL 21,00"], 7),
    (("LIDL", A, B, C), (A, "a", B, C, "TOTAL 6,00"), ["LIDL", A, B, C, A, "a", B, C, "TOTAL 6,00"], 0),
    ((A, B, C, "Itens: 10", X, E, F), (A, B, C, "Ttens: l0", X, E, F, "TOTAL 21,00"),
     [A, B, C, "Ttens: l0", X, E, F, "TOTAL 21,00"], 7),
])
def test_pages_are_joined_by_the_rows_they_share(first, second, joined, overlap):
    stitched = join(shot(1, *first) + shot(2, *second))
    assert [x.text for x in stitched.lines] == joined
    assert [(x.pages, x.rows) for x in stitched.joins] == [((1, 2), overlap)]
    assert (stitched.joins[0].similarity is None) == (overlap == 0)


def test_page_of_a_joined_row_is_the_one_it_was_taken_from():
    stitched = join(shot(1, "A", B, C, X) + shot(2, B, C, X, E))
    assert [x.page for x in stitched.lines] == [1, 1, 2, 2, 2]


def test_misread_letters_and_split_rows_do_not_break_the_join():
    stitched = join(shot(1, "ARROZ AGULHA 1,19 B", "AZEITE VIRGEM 4,99 B", "ATUM POSTA 2,49 B")
                    + shot(2, "ARROZ AGULHA 1,l9 B", "AZEITE VIRGEM 4,99 8", "ATUM POSTA 2,49 B", "TOTAL 8,67"))
    assert len(stitched.lines) == 4 and stitched.joins[0].rows == 3 and stitched.joins[0].similarity < 1
    # The header is one row on the first page and two on the second one
    stitched = join(
        shot(1, "LOJA", "Qtd. Preco IVA Total", "SOPA DE ABOBORA 2,64", "ARROZ DE PATO 3,54", "BOLONHESA 2,64",
             "CUSCUS DE PERU 3,02", "EMPADAO 2,31", "Total Iliq. 26,13")
        + shot(2, "Preco IVA Total", "Qtd.", "SOPA DE ABOBORA 2,64", "ARROZ DE PATO 3,54", "BOLONHESA 2,64",
               "CUSCUS DE PERU 3,02", "EMPADAO 2,31", "Total I1fg. 26,13", "Total 27,70"))
    texts = [x.text for x in stitched.lines]
    assert stitched.joins[0].rows == 8 and texts[-1] == "Total 27,70"
    assert sum(x.startswith("BOLONHESA") for x in texts) == sum(x.startswith("Total I") for x in texts) == 1
    # A row of the VAT table read as two, with only two more rows shared
    stitched = join(shot(1, "ALDI", "CROISSANT 2,55", "A PAGAR 2,55", "3 23,00% 2,07 0,48 2,55", "ORIGINAL",
                         "Contribuinte: Consumidor final")
                    + shot(2, "TAXA BASE IMP. VALOR", "3 23,00% 2,07", "0,48 2,55", "ORIGINAL",
                           "Contribuinte: Consumidor final", "ALDI Retail", "NIF: 516245708"))
    assert stitched.joins[0].rows == 5
    assert [x.text for x in stitched.lines].count("ORIGINAL") == 1


def test_three_pages_and_a_single_one():
    stitched = join(shot(1, "H", A, B, C) + shot(2, A, B, C, X, E, F) + shot(3, X, E, F, "TOTAL 21,00"))
    assert [x.text for x in stitched.lines] == ["H", A, B, C, X, E, F, "TOTAL 21,00"]
    assert [(x.pages, x.rows) for x in stitched.joins] == [((1, 2), 3), ((2, 3), 3)]
    alone = join(shot(1, A, B))
    assert [x.text for x in alone.lines] == [A, B] and alone.joins == []


# The second page is taken 1.1 times closer, the third one is moved by 30 pixels too
def test_framing_of_a_page_is_measured_by_the_shared_rows():
    def taken(page, scale, dx, *texts):
        lines = []
        for i, text in enumerate(texts):
            words = [Word(x, 0.9, (round(40 + j * 900 * scale) + dx, 100 + i * 50, round(200 * scale), 40))
                     for j, x in enumerate(text.split(' '))]
            lines.append(Line(page, text, words, (words[0].left, 100 + i * 50, 2000, 40)))
        return lines
    stitched = join(taken(1, 1.0, 0, "LIDL", "TOMATE 1,41 B", "PAO 0,59 B", "LEITE 4,79 B")
                    + taken(2, 1.1, 0, "TOMATE 1,41 B", "PAO 0,59 B", "LEITE 4,79 B", "OVOS 0,99 B", "ARROZ 1,19 B", "SAL 0,39 B")
                    + taken(3, 1.1, 30, "OVOS 0,99 B", "ARROZ 1,19 B", "SAL 0,39 B", "TOTAL 8,76"))
    assert stitched.frames[2].x(2020) == pytest.approx(1840, abs=1)
    assert stitched.frames[3].x(2050) == pytest.approx(1840, abs=1)
    assert 2 not in join(shot(1, "A", "B") + shot(2, "C", "D")).frames


# ----------------------------------------------------------------------------------------------------------------------
# Words to numbers
def row(text: str):
    return to_rows(rows_of("0 " + text), ',')[0]


def amounts(text: str) -> list:
    return [str(to_amount(x.text, ',')) for x in row(text).amounts]


def kinds(text: str) -> list:
    return [x.kind for x in row(text).tokens]


def test_weight_is_a_quantity():
    assert kinds("6% 0,955 Kg 1,29 1,23") == [Kind.RATE, Kind.QUANTITY, Kind.UNIT, Kind.MONEY, Kind.MONEY]
    assert kinds("1,728 K9")[:2] == [Kind.QUANTITY, Kind.UNIT]
    assert amounts("0,50 KG 1,99") == ["1.99"]
    assert amounts("2,00KG 3,98") == ["3.98"]
    assert kinds("TOMATE 400 GR 2,29") == [Kind.WORD, Kind.WORD, Kind.WORD, Kind.MONEY]
    assert kinds("LEITE 1,41 L") == [Kind.WORD, Kind.MONEY, Kind.LETTER]


def test_amount_with_something_printed_against_it():
    assert amounts("CROISSANT CHOCO E AVEL1,70 € 3") == ["1.70"]
    glued = row("COURGETE A1,10").tokens
    assert [x.kind for x in glued] == [Kind.WORD, Kind.LETTER, Kind.MONEY]
    assert glued[-1].right == 14 * 18
    assert amounts("BOIAO BIO 2,29oilibirno") == ["2.29"]
    assert amounts("PAGAR 1,70EUR") == ["1.70"]
    assert amounts("13,00% (I4)2,76uoiotiB")[0] == "2.76"
    assert amounts("0.27io 0.10o 2.16oi 0,36oD") == ["0.27", "0.10", "2.16", "0.36"]
    assert amounts("O,20 i7.98") == ["0.20", "17.98"]
    # The amount ends at its last digit, so that all of them are in one column
    assert row("30,00").tokens[0].right == row("30,00-€").tokens[0].right
    assert kinds("30,00-€") == [Kind.MONEY]
    # The digits under a barcode aren't an amount
    assert amounts("000000124,00") == amounts("2710000000124,00") == []
    assert amounts("0,20 459.100,00") == ["0.20", "459100.00"]


@pytest.mark.parametrize("text, quantity, unit, price", [
    ("2,288 Kg X 1,69 3,87", "2.288", "kg", "1,69"), ("1,728 K9 X 1,39 2,40", "1.728", "kg", "1,39"),
    ("2 X 3,99", "2", "", "3,99"), ("2 X8.49 16,98", "2", "", "8.49"), ("SACO 3 UN x 0,10 0,30", "3", "un", "0,10")])
def test_quantity_expression(text, quantity, unit, price):
    match = QUANTITY_EXPRESSION.search(text)
    assert (str(to_quantity(match[1])), to_unit(match[1], match[2]), match[3]) == (quantity, unit, price)
    assert QUANTITY_EXPRESSION.search("PACK 6 UNIDADES") is None


@pytest.mark.parametrize("text, separator, kind, amount", [
    ("(0,93)", ',', Kind.MONEY, "0.93"), ("11,60€", ',', Kind.MONEY, "11.60"), ("€11,60", ',', Kind.MONEY, "11.60"),
    ("2,70_", ',', Kind.MONEY, "2.70"), ("1.234,56", ',', Kind.MONEY, "1234.56"), ("1,234.56", '.', Kind.MONEY, "1234.56"),
    ("4,07", '.', Kind.MONEY, "4.07"), ("12.50€", ',', Kind.MONEY, "12.50"),        # the other separator
    ("0.180", ',', Kind.QUANTITY, None), ("COMPRA", ',', Kind.WORD, None)])
def test_amount_of_a_word(text, separator, kind, amount):
    token = to_token(Word(text, 0.9, (600, 100, 100, 40)), separator)
    assert token.kind == kind and token.text == text and token.parenthesised == text.startswith('(')
    assert amount is None or str(to_amount(token.text, separator)) == amount


def test_amount_split_at_its_separator():
    assert amounts("Desconto 0,70") == ["0.70"]
    split = to_rows([Line(1, '', [Word("Desconto", 1, (40, 0, 144, 40)), Word("0,", 1, (600, 0, 36, 40)),
                                  Word("70", 1, (634, 0, 36, 40))])], ',')[0]
    assert [str(to_amount(x.text, ',')) for x in split.amounts] == ["0.70"]
    assert [x.text for x in to_rows(rows_of("40 5 | 70 0,29"), ',')[0].amounts] == ["0,29"]
    assert to_rows(rows_of("40 12, | 400 50"), ',')[0].amounts == []


def test_decimal_separator_is_the_one_printed():
    assert decimal_separator(rows_of(LIDL)) == ','
    assert decimal_separator(rows_of("40 A 1.41\n40 B 4.79")) == '.'


# ----------------------------------------------------------------------------------------------------------------------
# What the rows are
def roles(text: str, total: str = '') -> list:
    rows = to_rows(rows_of(text), decimal_separator(rows_of(text)))
    return find_sections(rows, total_rows(rows, ',', Signed(D(total))) if total else frozenset()).roles


@pytest.mark.parametrize("text, total, expected", [
    (LIDL, '', [Role.HEADER, Role.ITEM, Role.ITEM, Role.DISCOUNT, Role.TOTAL, Role.TAX_TABLE_HEADER, Role.TAX_TABLE_ROW,
                Role.PAYMENT]),
    (PINGO_DOCE, '', [Role.HEADER, Role.HEADER, Role.ITEM, Role.DISCOUNT, Role.TOTAL]),
    (CONTINENTE, '', [Role.HEADER, Role.HEADER, Role.QUANTITY, Role.DISCOUNT, Role.TOTAL]),
    (PHARMACY, '', [Role.HEADER, Role.HEADER, Role.HEADER, Role.COLUMN_HEADER, Role.HEADER, Role.ITEM, Role.ITEM,
                    Role.ITEM, Role.TOTAL, Role.HEADER, Role.TAX_TABLE_HEADER, Role.TAX_TABLE_ROW]),
    (MOLONI, '', [Role.HEADER, Role.HEADER, Role.ITEM, Role.ITEM, Role.ITEM, Role.TOTAL, Role.TAX_LINE, Role.TOTAL,
                  Role.HEADER, Role.TAX_TABLE_HEADER, Role.TAX_TABLE_ROW, Role.PAYMENT]),
    # The sum before a discount is no discount
    ("40 LOJA\n40 ARTIGO | 620 14,20\n40 Total s/Desconto | 620 14,20\n40 Desconto Global | 620 2,84\n40 Total | 620 11,36",
     '', [Role.HEADER, Role.ITEM, Role.SUBTOTAL, Role.DISCOUNT, Role.TOTAL]),
    # The header of the items isn't one of a VAT table
    ("40 TAXA QUANT UNID. TOTAL TOTAL\n40 ARTIGO | 640 1.00€\n40 TAXA IVA INCID.\n40 Taxa B.Tributavel Imposto Total",
     '', [Role.COLUMN_HEADER, Role.ITEM, Role.TAX_TABLE_HEADER, Role.TAX_TABLE_HEADER]),
    # The signed total closes the items however it is called; by the words alone they run on through the card slip
    ("40 DENOMINAÇÃO PREÇO IVA\n40 CROISSANT | 520 2,55 | 640 3\n40 A PAGAR | 520 2,55\n40 COMPRA | 300 2,55€",
     '', [Role.COLUMN_HEADER, Role.ITEM, Role.ITEM, Role.ITEM]),
    ("40 DENOMINAÇÃO PREÇO IVA\n40 CROISSANT | 520 2,55 | 640 3\n40 A PAGAR | 520 2,55\n40 COMPRA | 300 2,55€",
     '2.55', [Role.COLUMN_HEADER, Role.ITEM, Role.TOTAL, Role.FOOTER]),
    # The share capital above the header of the columns is no item
    ("40 NIF: 500271119 C. Social: | 520 431959,60\n40 Quant. Pr. Unit. Iva Desc. Total\n40 CARCAÇA\n"
     "40 2,000 | 200 0,250 | 400 6 | 520 0,50\n40 Total: | 520 0,50",
     '', [Role.HEADER, Role.COLUMN_HEADER, Role.HEADER, Role.ITEM, Role.TOTAL]),
    # The header of the VAT table is under the total
    ("40 0594177 86 Azul | 520 9,06\n40 1248021 22/24 Bege | 520 4,99\n40 Total | 520 14,05\n40 IVA% IVA Líquido Total\n"
     "40 23,00 | 200 2,63 | 360 11,42 | 520 14,05",
     '14.05', [Role.ITEM, Role.ITEM, Role.TOTAL, Role.HEADER, Role.FOOTER])])
def test_roles_of_rows(text, total, expected):
    assert roles(text, total) == expected


def test_totais_closes_the_items():
    assert roles("40 LOJA\n40 CENOURA BIO - KG\n40 1 | 200 0.500 | 480 2.00 | 640 1.00€\n"
                 "40 TOTAIS | 300 1.00 | 480 0.00 | 640 1.00€\n40 Pagamento | 640 1.00€")[3] == Role.TOTAL


# ----------------------------------------------------------------------------------------------------------------------
# The VAT table
def table(text: str, total: str = '', *buckets) -> list:
    return [(x.code, None if x.rate is None else str(x.rate), str(x.base), str(x.tax), str(x.total))
            for x in read(text, total, *buckets).tax_table]


@pytest.mark.parametrize("text, expected", [
    (LIDL, [("B", "6.00", "5.46", "0.33", "5.79")]),
    (PHARMACY, [("6%", "6.00", "6.55", "0.39", "6.94")]),        # 'Líquido' is the total here
    (MOLONI, [("6,00%", "6.00", "6.18", "0.37", "6.55")]),
    # ... and the base here, with no column of totals
    ("40 IKEA\n40 ARTIGO | 620 12,30\n40 TOTAL | 620 12,30\n40 Cod. Taxa Liquido IVA\n40 0 | 150 23% | 400 10,00 | 620 2,30",
     [("0", "23.00", "10.00", "2.30", "12.30")]),
    # Only the rate tells which is the base
    ("40 SHOP\n40 ARTIGO | 620 12,30\n40 Taxa Valor Valor\n40 23% | 300 2,30 | 500 10,00 | 700 12,30",
     [("23%", "23.00", "10.00", "2.30", "12.30")]),
    ("40 CONTINENTE\n40 (A) LEITE | 620 18,46\n40 (C) SALMAO | 620 7,38\n100 %IVA Total Liq. IVA Total\n"
     "20 (A) | 100 6,00% | 320 17,42 | 520 1,04 | 640 18,46\n20 (C) | 100 23,00% | 320 6,00 | 520 1,38 | 640 7,38",
     [("A", "6.00", "17.42", "1.04", "18.46"), ("C", "23.00", "6.00", "1.38", "7.38")]),
    ("40 ARTIGO | 640 10.60€\n40 TOTAIS | 640 10.60€\n40 Taxa B.Tributavel Imposto Total\n"
     "40 1 | 100 6.00% | 300 10.00 | 480 0.60 | 640 10.60", [("1", "6.00", "10.00", "0.60", "10.60")]),
    ("40 ARTIGO | 620 11,30\n40 TAXA IVA INCID.\n40 13% | 480 1,30 | 620 10,00\n40 23% | 480 0,46 | 620 2,00",
     [("13%", "13.00", "10.00", "1.30", "11.30"), ("23%", "23.00", "2.00", "0.46", "2.46")]),
    ("40 SHOP\n40 ARTIGO | 620 1,00", [])])
def test_vat_table_is_read_by_its_arithmetic(text, expected):
    assert table(text) == expected


def test_percent_sign_read_as_a_digit():
    text = "40 LOJA\n40 ARTIGO | 620 3,36\n40 TOTAL | 620 3,36\n40 Taxa Valor Iva Base Imp. Valor Total\n" \
           "40 238 | 200 {} | 400 2,73 | 620 3,36"
    assert table(text.format("0,63")) == [("23%", "23.00", "2.73", "0.63", "3.36")]
    assert table(text.format("0,93")) == []                   # it isn't 23% of 2,73


# The rows of the table by the figures of the fiscal code, where the header and the shape don't tell them
@pytest.mark.parametrize("text, total, buckets, expected", [
    # No '%'
    ("40 Artigo Qtd Preço Valor\n40 Banana\n40 6% | 150 0,955 | 260 Kg | 400 1,29 | 520 7,84\n40 TOTAL: | 520 7,84\n"
     "40 Taxa % Sujeito IVA Total\n40 6,00 | 200 7,40 | 360 0,44 | 520 7,84",
     "7.84", [("7.40", "0.44")], [("6%", "6.00", "7.40", "0.44", "7.84")]),
    ("40 PAO | 520 19,25\n40 Total | 520 19,25\n40 IVA Reduzido 6,008 | 400 18,16€ | 520 1,09:",
     "19.25", [("18.16", "1.09")], [("6%", "6.00", "18.16", "1.09", "19.25")]),
    # The rate is on the row under the amounts
    ("40 Quant. Pr. Unit. Iva Desc. Total\n40 CARCAÇA | 520 10,60\n40 saqueta | 520 6,15\n40 Total: | 520 16,75\n"
     "40 Val. Iva Base Inc. Total\n200 0,60 | 360 10,00 | 520 10,60\n40 6\n200 1,15 | 360 5,00 | 520 6,15\n40 23",
     "16.75", [("10.00", "0.60"), ("5.00", "1.15")],
     [("6%", "6.00", "10.00", "0.60", "10.60"), ("23%", "23.00", "5.00", "1.15", "6.15")]),
    # The tax can't be read: it is the printed base at the printed rate, and nothing without a rate
    ("40 PAO | 520 27,70\n40 Total | 520 27,70\n40 IVA Reduzido 6,00% | 400 26,13e | 520 1,572",
     "27.70", [("26.13", "1.57")], [("6,00%", "6.00", "26.13", "1.57", "27.70")]),
    ("40 PAO | 520 27,70\n40 Total | 520 27,70\n40 Incidencia | 400 26,13", "27.70", [("26.13", "1.57")], []),
    # The code doesn't add up to its own total
    ("40 PAO | 520 59,33\n40 TOTAL | 520 59,33\n40 23 | 200 16,08 | 360 3,70", "59.33", [("16.08", "3.70")], []),
    ("40 PAO | 520 1,00\n40 TOTAL | 520 1,00", "1.00", [("0.94", "0.06")], []),
    # A signed bucket that isn't printed: the table stays as it was read
    (LIDL, "15.57", [("5.46", "0.33"), ("7.95", "1.83")], [("B", "6.00", "5.46", "0.33", "5.79")]),
    # A bucket without tax is its base on a row that names it
    ("40 PAO | 520 10,70\n40 TOTAL | 520 10,70\n40 06,00% | 160 (I1) | 300 10,00 | 420 0,60\n40 00,00% | 160 (I8) | 300 0,10",
     "10.70", [("10.00", "0.60"), ("0.10", "0.00")],
     [("I1", "6.00", "10.00", "0.60", "10.60"), ("I8", "0.00", "0.10", "0.00", "0.10")])])
def test_vat_table_by_the_signed_figures(text, total, buckets, expected):
    assert table(text, total, *buckets) == expected


def test_item_is_never_a_row_of_the_vat_table():
    text = "40 Artigo Qtd Preço Valor\n40 CAFE | 300 0,81 | 400 0,19 | 520 1,00\n40 TOTAL | 520 1,00\n40 23 | 200 0,81 | 360 0,19"
    assert [x.row for x in read(text, "1.00", ("0.81", "0.19")).tax_table] == [3]
    rows = to_rows(rows_of("40 PAO | 520 1,00\n40 TOTAL | 520 1,00"), ',')
    assert find_table(rows, [Role.ITEM, Role.TOTAL], ',', Signed(D("1.00"), D("0.94"), ((D("0.94"), D("0.06")),))) is None


def test_codes_of_the_vat_table():
    def codes(*printed):
        return TableCodes([TaxRow(x, None, D(0), D(0), D(0)) for x in printed])
    # '(I1)' of the table was read as '(I)'
    assert [codes("I", "I2").printed(x) for x in ("I1", "II", "12", "I2", "PAO", "I1.")] == ["I", "I", "I2", "I2", None, "I"]
    assert codes("I", "I2").shaped("14")
    assert codes("1", "3").printed("12") is None


# ----------------------------------------------------------------------------------------------------------------------
# Columns of amounts
def test_columns_of_amounts():
    rows = to_rows(rows_of(LIDL), ',')
    assert [x.text for _, x in sorted(find_columns(rows, {})[0].amounts.items())] == ["1,41", "4,79", "-0,41", "5,79", "5,79"]
    columns = find_columns(to_rows(rows_of(PHARMACY), ','), {})
    assert any("3,47" in [x.text for x in column.amounts.values()] for column in columns)
    assert "3,47" not in [x.text for x in max(columns, key=lambda x: x.right).amounts.values()]


def test_columns_of_pages_taken_from_different_distances():
    def line(page, right):
        return Line(page, '', [Word("A", 1, (40, 100, 18, 40)), Word("1,41", 1, (right - 80, 100, 80, 40))])
    assert len(find_columns(to_rows([line(1, 600), line(1, 607), line(1, 594)], ','), {})[0].amounts) == 3
    rows = to_rows([line(1, 600), line(1, 602), line(2, 851)], ',')
    assert len(find_columns(rows, {})) == 2
    assert [len(x.amounts) for x in find_columns(rows, {2: Frame(0.7, 5.0)})] == [3]


# ----------------------------------------------------------------------------------------------------------------------
# Items
def test_name_is_on_the_row_above_the_numbers():
    paper = read("""40 Artigo Qtd Preço Valor
                    40 Banana
                    40 6% | 150 0,955 | 260 Kg | 400 1,29 | 520 1,23
                    40 Manga aviao
                    40 6% | 150 0,545 | 260 Kg | 400 4,99 | 520 2,72
                    40 TOTAL: | 520 3,95""", "3.95")
    assert of(paper.items.items, "text") == ["Banana", "Manga aviao"]
    assert of(paper.items.items, "tax_code") == ["6%", "6%"]
    assert of(paper.items.items, "rows") == [(1, 2), (3, 4)]


@pytest.mark.parametrize("text, total, names", [
    # The first name may take as many rows as the others do
    ("""40 Qtd. Preco IVA Total
        40 PCC011 Cuscus de Frango com Vegetais - ING
        40 BIO
        40 1 | 300 3,54€ | 500 6% | 640 3,54€
        40 SCC047 Sopa de Curgete e Batata-doce com
        40 Borrego - ING BIO
        40 1 | 300 2,83€ | 500 6% | 640 2,83€
        40 Total | 640 6,37€""", "6.37",
     ["PCC011 Cuscus de Frango com Vegetais - ING BIO", "SCC047 Sopa de Curgete e Batata-doce com Borrego - ING BIO"]),
    # ... and so it doesn't take the second row of the header here
    ("""115 PVP PRef Qt Liquido IVA
        115 XCompE CompE CompT
        60 Deltius Blister
        115 14,10 | 350 0,00 | 596 1 | 743 8,88 | 928 6%
        60 Fenyrox Blister
        115 13,00 | 350 0,00 | 596 1 | 743 8,19 | 928 6%
        40 Total (Euros): | 430 17,07""", "17.07", ["Deltius Blister", "Fenyrox Blister"]),
    # The header is printed again on the next page
    ("""40 Qtd. Preco IVA Total
        40 PCC015 Empadão de Peru
        40 1 | 300 2,64€ | 500 6% | 640 2,64€
        40 Preço IVA Total s/
        40 Qtd.
        40 SCC047 Sopa de Curgete
        40 1 | 300 2,83€ | 500 6% | 640 2,83€
        40 Total | 640 5,47€""", "5.47", ["PCC015 Empadão de Peru", "SCC047 Sopa de Curgete"]),
    # A heading in capitals is no part of the name under it
    ("""40 SHOP
        40 Pao | 620 1,00
        40 LACTICINIOS
        40 Leite Meio Gordo
        40 UHT 1L
        90 2 x 0,50 | 620 1,00
        40 TOTAL | 620 2,00""", "2.00", ["Pao", "Leite Meio Gordo UHT 1L"]),
    # An amount in the header of the receipt doesn't pull it into the first name
    ("""40 FARMACIA CENTRAL
        40 Capital Soc.: 459.100,00 Euros
        40 Data: 16/09/2026 09:43:37
        40 Produto
        40 PVP PRef Qt Líquido IVA
        40 Alpha 20 mg
        60 5,51 | 300 0,00 | 500 1 | 640 3,47 | 800 6%
        40 Beta 10 mg
        60 5,51 | 300 0,00 | 500 1 | 640 3,47 | 800 6%
        40 Total (Euros): | 640 6,94""", "6.94", ["Alpha 20 mg", "Beta 10 mg"])])
def test_name_over_several_rows(text, total, names):
    paper = read(text, total)
    assert paper.items.reconciled
    assert of(paper.items.items, "text") == names


def test_heading_is_the_department_and_the_vat_code_leaves_the_name():
    paper = read("""40 IVA ARTIGO/QT/LT PRECO VALOR
                    40 Mercearia Doce
                    40 I2 CADBURY MILK | 520 5,99
                    40 Frutas e Verduras
                    40 II LARANJA KG
                    40 2,288 Kg X 1,69 | 520 3,87
                    40 I| MINI PEPINO | 520 1,99
                    40 TOTAL PAGO | 520 11,85
                    40 TAXA BASE VALOR
                    40 06,00% | 160 (I1) | 300 5,53 | 420 0,33
                    40 23,00% | 160 (I2) | 300 4,87 | 420 1,12""", "11.85", ("5.53", "0.33"), ("4.87", "1.12"))
    items = paper.items.items
    assert paper.proven
    assert of(items, "text") == ["CADBURY MILK", "LARANJA KG", "MINI PEPINO"]
    assert of(items, "tax_code") == ["I2", "I1", "I1"]
    assert of(items, "department") == ["Mercearia Doce", "Frutas e Verduras", "Frutas e Verduras"]
    assert (str(items[1].quantity), items[1].unit, str(items[1].unit_price), items[1].rows) == ("2.288", "kg", "1.69", (4, 5))


def test_quantity_is_of_the_item_it_multiplies_to():
    # The quantity is printed above its item
    items = read("""40 DENOMINAÇÃO PREÇO IVA
                    40 ARLA QUEIJO COTTAGE | 520 1,99 | 610 € | 660 1
                    40 2 x | 300 0,85 | 390 €
                    40 CROISSANT CHOCO E | 448 AVEL1,70 | 610 € | 660 3
                    40 A PAGAR | 520 3,69 | 610 €""", "3.69").items.items
    assert of(items, "text") == ["ARLA QUEIJO COTTAGE", "CROISSANT CHOCO E AVEL"]
    assert of(items, "quantity") == [None, "2"]
    assert of(items, "rows") == [(1,), (2, 3)]
    assert of(items, "tax_code") == ["1", "3"]
    # A quantity that gives another amount isn't kept
    items = read("40 BATATA\n40 9 X 1,39 | 520 2,40\n40 TOTAL | 520 2,40", "2.40").items.items
    assert of(items, "text") == ["BATATA"] and items[0].quantity is None


AUCHAN_TABLE = "\n40 TAXA BASE VALOR\n40 06,00% | 160 (I1) | 300 20,00 | 420 1,20\n40 23,00% | 160 (I2) | 300 10,00 | 420 2,30"


def test_amount_that_was_not_read_is_what_the_row_multiplies_to():
    paper = read("""40 IVA ARTIGO/QT/LT PRECO VALOR
                    40 I1 CAFE TORRADO
                    40 2 X 3,99
                    40 I1 LEITE PASTEURIZADO
                    40 2 X 1,08y | 484 202.16
                    40 I1 ALHO SECO
                    40 0,264 Kg X 6,69psteioy
                    40 I1 PAO RICO | 520 9,29k
                    40 I2 DETERGENTE | 502 12,30
                    40 TOTAL PAGO | 502 33,50""" + AUCHAN_TABLE, "33.50", ("20.00", "1.20"), ("10.00", "2.30"))
    items = paper.items.items
    assert paper.proven
    assert of(items, "text") == ["CAFE TORRADO", "LEITE PASTEURIZADO", "ALHO SECO", "PAO RICO", "DETERGENTE"]
    assert effects(paper) == of(items, "amount") == ["7.98", "2.16", "1.77", "9.29", "12.30"]
    assert of(items, "source") == [PaperItem.BY_QUANTITY] * 3 + ['', '']


def test_misread_digit_of_a_quantity_row_is_corrected_only_if_that_gives_the_total():
    text = """40 IVA ARTIGO/QT/LT PRECO VALOR
              40 I1 DOCE LARANJA | 502 2,39
              40 I1 NATA FRS CULINARIA
              40 2 X 2,19 | 502 {}
              40 TOTAL PAGO | 502 6,77
              40 TAXA BASE VALOR
              40 06,00% | 160 (I1) | 300 6,39 | 420 0,38"""
    repaired = read(text.format("4,36"), "6.77", ("6.39", "0.38"))
    assert repaired.proven
    assert of(repaired.items.items, "amount") == ["2.39", "4.38"]
    assert of(repaired.items.items, "source") == ['', PaperItem.BY_QUANTITY]
    assert of(read(text.format("4,38"), "6.77", ("6.39", "0.38")).items.items, "source") == ['', '']
    neither = read(text.format("4,36"), "9.99", ("9.42", "0.57"))
    assert not neither.items.reconciled
    assert of(neither.items.items, "amount") == ["2.39", "4.36"]


def test_item_without_an_amount_is_listed_only_if_nothing_adds_up():
    text = """40 IVA ARTIGO/QT/LT PRECO VALOR
              40 I1 ATUM FILETE | 502 21,20
              40 I1 SARDINHA TOMATE
              40 Drogaria
              40 I2 DETERGENTE | 502 12,30
              40 TOTAL PAGO | 502 {}""" + AUCHAN_TABLE
    items = read(text.format("35,29"), "35.29", ("21.69", "1.30"), ("10.00", "2.30")).items.items
    assert of(items, "text") == ["ATUM FILETE", "SARDINHA TOMATE", "DETERGENTE"]
    assert of(items, "amount") == ["21.20", "0.00", "12.30"]
    assert of(items, "source") == ['', PaperItem.UNREAD, '']
    assert items[1].tax_code == "I1" and items[2].department == "Drogaria"
    items = read(text.format("33,50"), "33.50", ("20.00", "1.20"), ("10.00", "2.30")).items.items
    assert of(items, "text") == ["ATUM FILETE", "DETERGENTE"]


# ----------------------------------------------------------------------------------------------------------------------
# Items against the signed figures
def test_discounts_are_subtracted():
    paper = read(LIDL, "5.79", ("5.46", "0.33"))
    assert paper.proven and paper.items.reading == Reading.NETTED and paper.shop_name == "LIDL & COMPANHIA"
    assert of(paper.items.items, "text") == ["TOMATE REDONDO", "LEITE MEIO GORDO", "Promocao Lidl Plus"]
    assert of(paper.items.items, "role") == [PaperItem.ITEM, PaperItem.ITEM, PaperItem.DISCOUNT]
    assert of(paper.items.items, "negative") == [False, False, True]
    assert effects(paper) == ["1.41", "4.79", "-0.41"]


def test_saving_that_is_in_the_price_already():
    paper = read(CONTINENTE, "1.24")
    assert paper.items.reading == Reading.INFORMATIONAL
    assert effects(paper) == ["1.24", "0"]
    item = paper.items.items[0]
    assert (item.text, str(item.quantity), str(item.unit_price), item.unit) == ("MACA ROYAL GALA", "0.624", "1.99", "kg")
    assert item.tax_code == "A" and item.rows == (1, 2)


def test_saving_as_it_is_printed():
    item, saving = read(PINGO_DOCE, "5.20").items.items
    assert (saving.role, str(saving.amount), saving.negative) == (PaperItem.DISCOUNT, "0.93", True)
    assert (item.tax_code, item.department) == ("C", "FRUTAS E VEGETAIS")


def test_card_discount_beside_savings_of_items():
    text = """40 CONTINENTE
              40 (A) LEITE | 620 5,00
              60 POUPANCA | 620 0,22
              40 (C) SALMAO | 620 7,00
              40 SUBTOTAL | 620 12,00
              40 Desconto Cartao Utilizado | 620 1,00
              40 TOTAL A PAGAR | 620 11,00"""
    paper = read(text, "11.00")
    assert paper.items.reading == Reading.RECEIPT_NETTED
    assert effects(paper) == ["5.00", "0", "7.00", "-1.00"]
    assert of(paper.items.items, "scope") == ['', PaperItem.UNDER_ITEM, '', PaperItem.RECEIPT]
    paper = read(text, "10.78")
    assert paper.items.reading == Reading.NETTED
    assert effects(paper) == ["5.00", "-0.22", "7.00", "-1.00"]


def test_signed_total_tells_the_column_that_was_paid():
    paper = read(PHARMACY, "6.94", ("6.55", "0.39"))
    assert paper.proven and paper.items.reading == Reading.NO_DISCOUNTS
    assert of(paper.items.items, "amount") == ["3.47", "3.47"]
    assert of(paper.items.items, "tax_code") == ["6%", "6%"]
    # The total and the VAT table are above the items, and one amount has the other separator
    paper = read("""600 ORIGINAL
                    40 FARMACIA CENTRAL
                    40 Total: | 160 10.98€
                    40 IVA B.Incid.(€) Val. IVA(€)
                    40 6% | 250 10.36 | 450 0.62
                    40 PVP(€) Qtd Compart.(€/%) IVA Total(€)
                    40 ALPHA 20MG
                    40 5.49 | 250 1 | 400 1.74/31.69 | 700 6% | 900 3.75
                    40 BETA 10MG
                    40 4.33 | 250 1 | 400 1.17/27.02 | 700 6% | 900 3.16
                    40 GAMMA 500MG
                    40 11.36 | 250 1 | 400 7.29/64.17 | 700 6% | 900 4,07
                    40 Valor a Pagar: | 400 10.98€
                    40 Multibanco | 400 10.98€""", "10.98")
    assert paper.items.reconciled and paper.shop_name == "FARMACIA CENTRAL"
    assert of(paper.items.items, "text") == ["ALPHA 20MG", "BETA 10MG", "GAMMA 500MG"]
    assert of(paper.items.items, "amount") == ["3.75", "3.16", "4.07"]


def test_nothing_is_decided_without_the_total_or_a_match():
    paper = read('\n'.join(LIDL.strip().splitlines()[:5]))
    assert not paper.items.reconciled and not paper.proven and len(paper.items.items) == 3
    paper = read("40 LIDL\n40 TOMATE REDONDO | 520 1,41 | 640 B\n40 Promocao | 500 -0,41 | 640 B\n40 TOTAL A PAGAR | 520 5,79", "5.79")
    assert not paper.items.reconciled and paper.items.reading == ''


def test_items_priced_without_vat():
    paper = read(MOLONI, "6.55", ("6.18", "0.37"))
    assert paper.proven and paper.items.net_of_vat
    assert of(paper.items.items, "tax_code") == ["6%", "6%"]        # and not the quantity, '1'
    # Nothing closes the items before the VAT table, and its own line would come close to the total
    paper = read("""40 BEBE GOURMET
                    40 Sopa de Legumes
                    40 1 | 300 2,64€ | 500 6% | 640 2,64€
                    40 Frango com Arroz
                    40 1 | 300 3,54€ | 500 6% | 640 3,54€
                    400 Total Ilíq. | 640 6,184
                    380 IVA Reduzido | 640 0,36€
                    520 Total | 640 6,55%
                    470 ValorIncidência Total
                    40 IVA Reduzido | 480 6,00% | 600 6,18€ | 760 0,37€""", "6.55", base="6.18")
    assert paper.items.reconciled and paper.items.net_of_vat
    assert of(paper.items.items, "amount") == ["2.64", "3.54"]


def test_prices_with_vat_add_up_to_the_cent():
    text = '\n'.join(f"40 ARTIGO {x} | 520 1,00" for x in range(1, 40)) + "\n40 TOTAL | 520 38,81"
    assert not read(text, "38.81").items.reconciled
    assert read(text, "39.00").items.reconciled
    net = read(text, "47.74", base="38.81")
    assert net.items.reconciled and net.items.net_of_vat


def test_reading_that_fits_the_vat_table_is_preferred():
    # The discount is printed under its item and again below the total
    paper = read("""40 DENOMINAÇÃO PREÇO IVA
                    40 COZINHA DE MADEIRA | 520 69,99 | 660 3
                    40 DESCONTO | 520 30,00-€
                    40 ARLA QUEIJO COTTAGE | 520 1,99 | 660 1
                    40 A PAGAR | 520 41,98
                    40 TAXA BASE IMP. VALOR IVA TOTAL
                    40 1 | 100 6,00% | 300 1,88 | 420 0,11 | 540 1,99
                    40 3 | 100 23,00% | 300 32,51 | 420 7,48 | 540 39,99
                    40 Desconto total: | 520 30,00""", "41.98", ("1.88", "0.11"), ("32.51", "7.48"))
    assert paper.proven and paper.items.reading == Reading.NETTED
    assert effects(paper) == ["69.99", "-30.00", "1.99"]


# 10,00 + 6,00 at 6% and 4,00 at 23%, a card discount of 1,00 without a code is shared as 0,80 and 0,20
SHARED = """40 CONTINENTE
            40 (A) ARROZ | 620 {}
            60 POUPANCA | 620 0,50
            40 (A) LEITE | 620 6,00
            40 (C) SALMAO | 620 {}
            40 SUBTOTAL | 620 20,00
            40 Desconto Cartao Utilizado | 620 1,00
            40 TOTAL A PAGAR | 620 19,00
            100 %IVA Total Liq. IVA Total
            20 (A) | 100 6,00% | 320 14,34 | 520 0,86 | 640 15,20
            20 (C) | 100 23,00% | 320 3,09 | 520 0,71 | 640 3,80"""


def test_discount_of_the_whole_receipt_is_shared_by_the_vat_rates():
    buckets = (("14.34", "0.86"), ("3.09", "0.71"))
    paper = read(SHARED.format("10,00", "4,00"), "19.00", *buckets)
    assert paper.proven and paper.items.reading == Reading.RECEIPT_NETTED
    # Two misread amounts that still give the total don't give the buckets
    paper = read(SHARED.format("9,50", "4,50"), "19.00", *buckets)
    assert paper.items.reconciled and not paper.items.buckets.matched and not paper.proven
    # A negative line without a code is shared too
    paper = read("""40 IVA ARTIGO/QT/LT PRECO VALOR
                    40 I1 FRALDAS | 484 100,00
                    40 I2 DETERGENTE | 502 50,00
                    40 Saldo Auchan utiliz. | 484 -15,00
                    40 TOTAL PAGO | 484 135,00
                    40 TAXA BASE VALOR
                    40 06,00% | 160 (I1) | 300 84,91 | 420 5,09
                    40 23,00% | 160 (I2) | 300 36,59 | 420 8,41""", "135.00", ("84.91", "5.09"), ("36.59", "8.41"))
    assert paper.proven and effects(paper) == ["100.00", "50.00", "-15.00"]


def test_saving_is_not_counted_in_a_single_vat_row():
    paper = read("""40 CONTINENTE
                    40 (A) MACA | 620 1,24
                    60 POUPANCA | 620 0,11
                    40 TOTAL A PAGAR | 620 1,24
                    100 %IVA Total Liq. IVA Total
                    20 (A) | 100 6,00% | 320 1,17 | 520 0,07 | 640 1,24""", "1.24", ("1.17", "0.07"))
    assert paper.proven and paper.items.reading == Reading.INFORMATIONAL


def test_rates_match_however_they_are_printed():
    paper = read("""40 BEBE GOURMET
                    40 Sopa de Legumes
                    40 1 | 300 2,64€ | 500 6% | 640 2,64€
                    40 Babete
                    40 1 | 300 10,00€ | 500 23% | 640 10,00€
                    400 Total Ilíq. | 640 12,64€
                    520 Total | 640 15,10€
                    40 Impostos
                    470 ValorIncidência Total
                    40 IVA Reduzido | 480 6,00% | 600 2,64€ | 760 0,16€
                    40 IVA Normal | 480 23,00% | 600 10,00€ | 760 2,30€""", "15.10", ("2.64", "0.16"), ("10.00", "2.30"))
    assert paper.proven and paper.items.net_of_vat


# '%' is read as '8' everywhere, '0' as 'O', and the rate of the first item is glued to its price
MISREAD = """40 MERCADO
             40 Quant. Pr. Unit. IVA Desc. Total
             40 Sacos
             60 1 | 200 O,20238 | 620 O, | 656 {}
             40 Queijo
             60 1 | 200 10,00 | 400 68 | 620 {}
             40 Doce
             60 1 | 200 4,00 | 400 238 | 620 4,00
             40 Total s/Desconto | 500 14,20 EUR
             40 Desconto Global | 518 2,84 EUR
             40 Total | 500 11,36 EUR
             40 Taxa Valor Iva Base Imp. Valor Total
             40 238 | 200 0,63 | 400 2,73 | 620 3,36
             40 68 | 200 0,45 | 400 7,55 | 620 8,00"""


def test_item_of_an_unread_rate_is_of_the_only_vat_row_it_fits():
    buckets = (("7.55", "0.45"), ("2.73", "0.63"))
    paper = read(MISREAD.format("20", "10,00"), "11.36", *buckets)
    assert paper.proven and paper.items.reading == Reading.NETTED
    assert of(paper.items.items, "text") == ["Sacos", "Queijo", "Doce", "Desconto Global EUR"]
    assert of(paper.items.items, "tax_code") == ['', "6%", "23%", '']
    assert effects(paper) == ["0.20", "10.00", "4.00", "-2.84"]
    # 0,10 moved from one item to another: the total is right and no VAT row takes the first item
    paper = read(MISREAD.format("30", "9,90"), "11.36", *buckets)
    assert paper.items.reconciled and not paper.proven


# Dot matrix print with the other side showing through
AUCHAN = """40 Auchan
            40 I1 ARROZ | 602 i0,00
            40 II LEITE | 620 6,00
            40 PROMO 0 | 620 1,00
            40 I| LARANJA KG
            80 2,000 Kg X 1,50 | 620 3,00
            40 12 SACO | 620 {}
            40 {} | 602 22,00
            40 Cupao Auchan | 620 0,10
            40 Visa | 602 21,90
            100 TAXA BASE UALOR
            40 IVA Liquidado
            100 06,00% | 240 (I) | 320 16,98hees | 520 1,02
            100 23,00% | 240 (I2) | 320 3,25 | 520 0,75"""


def test_misread_codes_and_a_coupon_below_the_total():
    buckets = (("16.98", "1.02"), ("3.25", "0.75"))
    paper = read(AUCHAN.format("4,00", "rOTAL PAG0"), "22.00", *buckets)
    assert paper.proven
    assert of(paper.items.items, "text") == ["ARROZ", "LEITE", "PROMO", "LARANJA KG", "SACO"]
    assert paper.items.items[-1].tax_code == "I2"
    assert not read(AUCHAN.format("4,30", "TOTAL PAGO"), "22.00", *buckets).items.reconciled


def test_best_of_several_readings():
    buckets = (("16.98", "1.02"), ("3.25", "0.75"))
    signed = Signed(D("22.00"), D("20.23"), tuple((D(x), D(y)) for x, y in buckets))
    right = read(AUCHAN.format("4,00", "TOTAL PAGO"), "22.00", *buckets)
    near = read(AUCHAN.format("4,30", "TOTAL PAGO"), "22.00", *buckets)
    far = read(AUCHAN.format("9,30", "TOTAL PAGO"), "22.00", *buckets)
    empty = read("40 Auchan", "22.00", *buckets)
    assert best_reading([far, near, right], signed) is right
    assert best_reading([empty, far, near], signed) is near
    assert best_reading([near, near], signed) is near
    assert best_reading([far, near], None) is far and best_reading([far, right], None) is right


# ----------------------------------------------------------------------------------------------------------------------
# Two items and a VAT table, whose codes are what the parameters say
def coded(first: str, second: str, prices=("7,34", "4,60")) -> str:
    return f"""40 LOJA
               40 LEITE | 520 {prices[0]}{first}
               40 VINHO | 520 {prices[1]}{second}
               40 TOTAL A PAGAR | 520 11,94
               40 Taxa Base Imp. Val.Total Val.IVA
               40 A | 120 6% | 300 6,92 | 460 7,34 | 620 0,42
               40 C | 120 23% | 300 3,74 | 460 4,60 | 620 0,86"""


@pytest.mark.parametrize("text, proven", [
    (coded(" | 640 A", " | 640 C"), True),
    (coded("", ""), True),
    (coded(" | 640 A", ""), True),
    (coded(" | 640 X", " | 640 C"), True),                          # a code that is of no row
    ('\n'.join(coded("", "").splitlines()[:4]), True),              # no VAT table at all
    (coded(" | 640 C", " | 640 A"), False),                         # the codes tell of other items
    (coded("", "", ("7,30", "4,64")), False),                       # ... and so do the rows that no item fits
    (coded(" | 640 A", "", ("7,30", "4,64")), False),
    (coded("", "", ("7,34", "4,64")), False),                       # not the total
])
def test_vat_codes_that_were_not_read_do_not_block_a_proof(text, proven):
    paper = read(text, "11.94", ("6.92", "0.42"), ("3.74", "0.86"))
    assert paper.proven == proven


def test_single_item_must_be_more_than_the_total():
    text = "40 LOJA\n40 {}\n40 TOTAL | 520 11,16\n40 TAXA BASE IVA TOTAL\n40 6,00% | 200 10,53 | 360 0,63 | 520 11,16"
    for row, proven in (("ZOVIRAX | 520 11,16", False), ("ZOVIRAX | 520 11,16 | 640 6%", True),
                        ("ZOVIRAX 2 X 5,58 | 520 11,16", True), ("ZOVIRAX | 520 11,16 | 640 23%", False)):
        paper = read(text.format(row), "11.16", ("10.53", "0.63"))
        assert paper.items.reconciled and paper.proven == proven, row


def test_discounts_that_are_left_out_need_the_vat_table():
    text = """40 CONTINENTE
              40 (A) LEITE | 620 5,00
              60 POUPANCA | 620 0,22
              40 (C) SALMAO | 620 7,00
              40 TOTAL A PAGAR | 620 12,00"""
    paper = read(text, "12.00")
    assert paper.items.reading == Reading.INFORMATIONAL and not paper.proven
    table = """
              100 %IVA Total Liq. IVA Total
              20 (A) | 100 6,00% | 320 4,72 | 520 0,28 | 640 5,00
              20 (C) | 100 23,00% | 320 5,69 | 520 1,31 | 640 7,00"""
    assert read(text + table, "12.00", ("4.72", "0.28"), ("5.69", "1.31")).proven


def test_vat_row_among_the_items_is_no_proof():
    text = """40 BEBE GOURMET
              40 Sopa de Legumes | 640 10,60€
              40 Babete | 640 7,56€
              40 Reduzido | 640 1,09€
              40 Total | 640 19,25€"""
    paper = read(text, "19.25", ("18.16", "1.09"))
    assert paper.items.reconciled and not paper.proven


def test_misread_digit_is_no_price_without_vat():
    table = "\n40 TAXA BASE IVA TOTAL\n40 6% | 200 6,55 | 360 0,39 | 520 6,94"
    text = "40 FARMACIA\n40 ALPHA | 520 3,47 | 640 6%\n40 BETA | 520 {} | 640 6%\n40 TOTAL | 520 6,94" + table
    assert read(text.format("3,47"), "6.94", ("6.55", "0.39")).proven
    paper = read(text.format("3,07"), "6.94", ("6.55", "0.39"))
    assert paper.items.net_of_vat and not paper.proven


# The discounts are printed under the items and summed up again under the total
RECAP = """40 AUCHAN
           40 IVA ARTIGO/QT/LT PRECO VALOR
           40 I1 CARNE | 484 7,59
           40 PROMO | 466 -0,61
           40 I2 PATANISCAS | 484 8,19
           40 Desc Clube | 466 -0,82
           40 TOTAL PAGO | 484 {}
           40 GANHOU NESTA COMPRA
           40 Descontos Imediatos | 484 0,61
           40 Desc. Cliente | 484 0,82"""


def test_recap_of_the_discounts_counts_once():
    paper = read(RECAP.format("14,35"), "14.35")
    assert paper.proven and effects(paper) == ["7.59", "-0.61", "8.19", "-0.82"]
    # They count once in a receipt that doesn't add up too
    paper = read(RECAP.format("14,30"), "14.30")
    assert not paper.items.reconciled and effects(paper) == ["7.59", "-0.61", "8.19", "-0.82"]
    # One that is off the whole receipt is printed under the last item, and the recap tells it isn't of that item
    paper = read("""40 AUCHAN
                    40 IVA ARTIGO/QT/LT PRECO VALOR
                    40 I2 GEL | 484 6,88
                    40 I1 KEFIR | 484 2,00
                    40 Desc. Cliente | 466 -5,00
                    40 TOTAL PAGO | 484 3,88
                    40 Desc. Cliente | 484 5,00
                    40 TAXA BASE VALOR
                    40 06,00% | 160 (I1) | 300 0,83 | 420 0,05
                    40 23,00% | 160 (I2) | 300 2,44 | 420 0,56""", "3.88", ("0.83", "0.05"), ("2.44", "0.56"))
    assert paper.proven and paper.items.reading == Reading.RECEIPT_NETTED


def test_vat_letter_between_the_quantity_and_the_amount():
    paper = read("""40 EL CORTE INGLES
                    40 PEPINO BABY 1 A | 520 2,49
                    40 SNACK CHOCOLA 1C | 520 3,39
                    40 VITAMINA C | 520 4,00
                    40 TOTAL | 520 9,88
                    40 (A) IMP | 200 6,00% | 340 2,35 | 440 0,14 | 540 2,49
                    40 (C) IMP | 200 23,00% | 340 6,01 | 440 1,38 | 540 7,39""", "9.88")
    assert of(paper.items.items, "tax_code") == ["A", "C", ""]
    assert of(paper.items.items, "text")[:2] == ["PEPINO BABY", "SNACK CHOCOLA"]


# ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("closing, proven", [
    ("40 TOTAL | 520 5,79\n40 Multibanco | 520 5,79", True),
    ("40 TOTAL | 520 5,79\n40 COMPRA | 520 5,79€", True),
    ("40 TOTAL | 520 5,79\n40 TAXA BASE IVA TOTAL\n40 6% | 200 5,46 | 360 0,33 | 520 5,79", True),
    ("40 TOTAL | 520 5,79", False),                                     # printed once
    ("40 TOTAL | 520 5,79\n40 DINHEIRO | 520 10,00\n40 TROCO | 520 4,21", False),
    ("40 TOTAL | 520 5,99\n40 Multibanco | 520 5,99", False),           # not what the items give
])
def test_total_that_is_printed_twice_proves_the_items(closing, proven):
    paper = read("40 LOJA\n40 TOMATE | 520 1,00\n40 LEITE | 520 4,79\n" + closing)
    assert paper.proven == proven
    # A slip has the amount alone, which may be anything
    assert not read("40 LOJA\n40 TOMATE | 520 5,79\n" + closing).proven


def test_items_that_two_readings_agree_on():
    signed, text = Signed(D("9.00")), "40 LOJA\n40 LEITE | 520 {}\n40 PAO | 520 2,00\n40 VINHO | 520 3,00\n40 TOTAL | 520 9,00"
    first, again, other = [read(text.format(x), "9.00") for x in ("1,00", "1,00", "1,80")]
    for x, engine in ((first, "phone"), (again, "phone"), (other, "pc")):
        x.engine = engine
    best = best_reading([first, again], signed)
    assert of(best.items.items, "agreed") == [True, True, True] and not best.confirmed      # one engine errs twice
    best = best_reading([first, again, other], signed)
    assert best is other and of(best.items.items, "agreed") == [False, True, True] and not best.confirmed
    again.engine = "pc"
    assert best_reading([first, again], signed).confirmed


def test_row_of_noise_is_no_item():
    paper = read("40 LOJA\n40 LEITE | 520 1,00\n60 0,00K | 520 0,00\n40 PAO | 520 2,00\n40 TOTAL | 520 3,00", "3.00")
    assert paper.proven and of(paper.items.items, "amount") == ["1.00", "2.00"]
