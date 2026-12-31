import re
from dataclasses import dataclass
from typing import Optional
from jal.data_import.receipts.tokens import Kind, QUANTITY_EXPRESSION, Row, folded, to_code


# What a row of a receipt is
class Role:
    HEADER = "header"
    COLUMN_HEADER = "column header"      # names the columns of the items: 'Artigo Qtd Preço Valor'
    ITEM = "item"
    QUANTITY = "quantity"
    DISCOUNT = "discount"
    SUBTOTAL = "subtotal"
    TOTAL = "total"
    TAX_TABLE_HEADER = "tax table header"
    TAX_TABLE_ROW = "tax table row"
    TAX_LINE = "tax line"
    PAYMENT = "payment"
    FOOTER = "footer"

    BODY = (ITEM, QUANTITY, DISCOUNT)


# The words are of the language and not of any shop: every Portuguese receipt prints TOTAL, IVA and Poupança. What only
# one shop prints belongs to its profile.
def _words(*words) -> list:
    return [folded(x) for x in words]


_TOTAL = _words("TOTAL A PAGAR", "VALOR A PAGAR", "TOTAL (EUROS)", "TOTAL EUR", "TOTAL:", "TOTAL", "TOTAIS",
                "IMPORTANCIA", "IMPORTÂNCIA")
_SUBTOTAL = _words("SUBTOTAL", "SUB-TOTAL", "SUB TOTAL")
_BEFORE_DISCOUNT = _words("S/DES", "SEM DESC")     # 'Total s/Desconto' is a sum, which its word would make a discount
_DISCOUNT = _words("POUPAN", "PROMO", "DESCONTO", "DESC.", "DESC ", "OFERTA", "CUPAO", "CUPÃO", "VALE ")
_PAYMENT = _words("MULTIBANCO", "MB WAY", "VISA", "MASTERCARD", "MAESTRO", "NUMERARIO", "NUMERÁRIO", "DINHEIRO",
                  "TROCO", "CONTACTLESS", "CARTAO", "CARTÃO", "PAGAMENTO", "TPA ")
_PAID = _words("DEBITO", "DÉBITO", "COMPRA")       # what a card's slip has beside the amount
_TAX_HEADER = _words("TAXA", "%IVA", "COD.", "TOTAIS DE IVA", "RESUMO IVA", "INCID")
_TAX_COLUMN = _words("IVA", "BASE", "LIQUID", "LÍQUID", "VALOR", "TOTAL", "INC.", "INCID", "TRIBUT", "IMPOSTO")
# What a shop heads the columns of its items with
_COLUMN = _words("ARTIGO", "DESCRI", "DENOMINA", "DESIGNA", "PRODUTO", "QTD", "QUANT", "PRECO", "PREÇO", "PVP", "VALOR",
                 "TOTAL")
_COLUMN_WHOLE = _words("QT", "IVA", "UNI", "PR")
_HEADER_REACH = 3        # rows under a header of columns that the first amount is in
_NOT_IN_A_TABLE = (Kind.WORD, Kind.QUANTITY, Kind.UNIT)


# The roles of the rows and the places that split the receipt: the row that heads the columns of the items and the row
# of the total, or the VAT table, that closes them
@dataclass
class Sections:
    roles: list
    column_header: Optional[int]
    closing: Optional[int]


def _has(words: list, text: str) -> bool:
    return any(x in text for x in words)


# True if the text words a discount
def is_discount(text: str) -> bool:
    return _has(_DISCOUNT, folded(text))


# True if a row below the items tells of a payment
def is_payment(row: Row, role: str) -> bool:
    return role == Role.PAYMENT or role not in Role.BODY + (Role.TOTAL,) and _has(_PAID, folded(row.text))


# 'totals' are the rows that print the total of the fiscal code. A row without an amount can't be told from a header
# here: a name whose amount is on the next row is paired with it when the items are made.
def find_sections(rows: list, totals: frozenset = frozenset()) -> Sections:
    roles = [_initial(x) for x in rows]
    header = _mark_column_headers(rows, roles, totals)
    start = 0 if header is None else header + 1
    # Above the first amount is the header, after the totals nothing is an item. A pharmacy prints its total and VAT
    # table above the items: only a summary after an item closes them.
    amounts = [i for i in range(start, len(rows)) if rows[i].amounts]
    items = [i for i in range(start, len(rows)) if roles[i] == Role.ITEM]
    paid = [i for i in items if rows[i].amounts]
    by_word = [i for i in range(items[0] + 1 if items else 0, len(rows))
               if roles[i] in (Role.TOTAL, Role.TAX_TABLE_HEADER)]
    # The signed total under an item's amount is the total however it is worded: 'A PAGAR 60,46'
    by_value = [i for i in totals if paid and i > paid[0]]
    closing = min(by_word[:1] + by_value, default=None)
    if closing in by_value and roles[closing] in Role.BODY:
        roles[closing] = Role.TOTAL
    for i, role in enumerate(roles):
        below = closing is not None and i > closing
        body = bool(amounts) and i >= amounts[0] and (closing is None or i < closing)
        if role == Role.ITEM and below and _is_labelled_tax_row(rows[i]):    # 'IVA Reduzido  6,00%  26,13€  1,57€'
            roles[i] = Role.TAX_TABLE_ROW
        elif role == Role.ITEM and not body:
            roles[i] = Role.HEADER if not amounts or i < amounts[0] else Role.FOOTER
        elif role == Role.HEADER and body:       # a name, its amount is on the next row
            roles[i] = Role.ITEM
    return Sections(roles, header, closing)


# Finds the row that heads the columns of the items and marks it, and its later copies. Nothing above it is an item,
# whatever amounts the shop prints about itself. Returns the last row of the header.
def _mark_column_headers(rows: list, roles: list, totals: frozenset) -> Optional[int]:
    header = next((i for i in range(len(rows)) if _is_column_header(rows, roles, totals, i)), None)
    if header is None:
        return None
    for i in range(header):
        if roles[i] in Role.BODY:
            roles[i] = Role.HEADER
    roles[header] = Role.COLUMN_HEADER
    while header + 1 < len(rows) and _names_columns_only(rows[header + 1]):      # a header read as two rows
        header += 1
        roles[header] = Role.COLUMN_HEADER
    for i in range(header + 1, len(rows)):       # printed again on a page that was shot without an overlap
        named, count = _column_words(rows[i])
        again = roles[i] == Role.HEADER and not rows[i].amounts and named >= 2 and named >= count - 1 \
            and not _is_under_a_total(rows, roles, totals, i)
        if again or roles[i - 1] == Role.COLUMN_HEADER and i - 1 > header and _names_columns_only(rows[i]):
            roles[i] = Role.COLUMN_HEADER
    return header


# A row of column names with an amount within a few rows under it. Not one under a total that closed an item, which is
# the header of the VAT table: 'IVA% IVA Líquido Total'
def _is_column_header(rows: list, roles: list, totals: frozenset, index: int) -> bool:
    return roles[index] == Role.HEADER and not _is_under_a_total(rows, roles, totals, index) \
        and _column_words(rows[index])[0] >= 2 and any(x.amounts for x in rows[index + 1:index + 1 + _HEADER_REACH])


def _is_under_a_total(rows: list, roles: list, totals: frozenset, index: int) -> bool:
    paid = next((i for i in range(index) if roles[i] == Role.ITEM and rows[i].amounts), None)
    return paid is not None and any(roles[i] == Role.TOTAL or i in totals for i in range(paid + 1, index))


# (how many words of the row name a column, how many words it has)
def _column_words(row: Row) -> tuple:
    words = re.findall(r'[^\W\d_]+', folded(row.text))
    return sum(any(x.startswith(c) for c in _COLUMN) or x in _COLUMN_WHOLE for x in words), len(words)


def _names_columns_only(row: Row) -> bool:
    named, count = _column_words(row)
    return not row.amounts and 0 < named == count


# The role that a row has by itself
def _initial(row: Row) -> str:
    text, has_amount = folded(row.text), bool(row.amounts)
    if _has(_TAX_HEADER, text) and sum(x in text for x in _TAX_COLUMN) >= 2 and not has_amount:
        return Role.TAX_TABLE_HEADER
    if _is_tax_table_row(row):
        return Role.TAX_TABLE_ROW
    if _is_tax_line(row):
        return Role.TAX_LINE
    if _has(_BEFORE_DISCOUNT, text) and has_amount:
        return Role.SUBTOTAL
    if _has(_DISCOUNT, text) and has_amount:
        return Role.DISCOUNT
    if _has(_SUBTOTAL, text):
        return Role.SUBTOTAL
    if has_amount and (_has(_TOTAL, text) or any(_is_nearly_total(x) for x in text.split(' '))):
        return Role.TOTAL
    if _has(_PAYMENT, text):
        return Role.PAYMENT
    # It starts with the quantity, '0,624 kg x 1,99  1,24', while an item starts with a name or a VAT letter
    if QUANTITY_EXPRESSION.search(row.text) and row.text[:1].isdigit():
        return Role.QUANTITY
    return Role.ITEM if has_amount else Role.HEADER


# 'TOTAL' with one letter misread must still close the items: 'rOTAL PAG0 108,21'
def _is_nearly_total(word: str) -> bool:
    return len(word) == 5 and sum(a != b for a, b in zip(word, "TOTAL")) == 1


# An optional code, then the rate, then the amounts, and no words: '(A) 6,00% 18,16 1,09'. The rate comes before the
# amounts, as an item has a rate too: '1 1 1,75 6% 1,75'. The code may follow the rate: '23,00% (I2) 17,35 3,99'.
def _is_tax_table_row(row: Row) -> bool:
    tokens = list(row.tokens)
    while tokens and tokens[0].kind == Kind.LETTER:
        tokens.pop(0)
    return bool(tokens) and tokens[0].kind == Kind.RATE and len(row.amounts) >= 2 \
        and not any(x.kind in _NOT_IN_A_TABLE and to_code(x) is None for x in tokens)


# One VAT amount among the totals: 'IVA Reduzido 1,08€' under 'Total Ilíq.'
def _is_tax_line(row: Row) -> bool:
    return bool(row.tokens) and row.tokens[0].kind == Kind.WORD and folded(row.tokens[0].text).rstrip(':.') == "IVA" \
        and bool(row.amounts) and not _is_labelled_tax_row(row)


# Words, the rate, and then only amounts: a row of the table that names what it is of
def _is_labelled_tax_row(row: Row) -> bool:
    kinds = [x.kind for x in row.tokens]
    kinds = kinds[kinds.index(Kind.RATE):] if Kind.RATE in kinds else []
    return kinds.count(Kind.MONEY) >= 2 and not any(x in _NOT_IN_A_TABLE for x in kinds)
