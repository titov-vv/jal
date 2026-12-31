import re
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional
from jal.data_import.receipts.columns import Column
from jal.data_import.receipts.roles import Role, Sections, is_discount
from jal.data_import.receipts.tax_table import CENT, TableCodes
from jal.data_import.receipts.tokens import Kind, QUANTITY_EXPRESSION, Row, Token, digits, strip_marks, to_amount, \
    to_letter, to_quantity, to_unit

_PRICE = re.compile(r'\d+[.,]\d{2}')
_WORD = re.compile(r'[^\W\d_]{2,}')


# An item or a discount as it is printed, the amount is positive
@dataclass
class PaperItem:
    ITEM = "item"
    DISCOUNT = "discount"
    UNDER_ITEM = "item"           # scope of a discount that is printed under an item
    RECEIPT = "receipt"           # scope of a discount below a subtotal or the total: off the whole receipt
    BY_QUANTITY = "quantity"      # source of an amount that is quantity x price, as the amount itself wasn't read
    UNREAD = "unread"             # source of the 0.00 of a named row whose amount wasn't read

    role: str
    text: str
    amount: Decimal
    negative: bool = False        # printed with a minus or in parentheses
    source: str = ''              # '' for an amount as printed
    scope: str = ''
    quantity: Optional[Decimal] = None
    unit_price: Optional[Decimal] = None
    unit: str = ''
    tax_code: str = ''
    department: str = ''
    rows: tuple = ()              # the rows that it was read from
    confidence: Optional[float] = None
    agreed: Optional[bool] = None     # True if another reading of the receipt has it too, None if there is no other

    @property
    def is_deduction(self) -> bool:
        return self.role == self.DISCOUNT or self.negative


# The printed rows with what is known of them, that items are made from
@dataclass
class Paper:
    rows: list
    sections: Sections
    separator: str
    frames: dict = field(default_factory=dict)

    def __post_init__(self):
        self.roles = self.sections.roles
        body = [i for i, x in enumerate(self.roles) if x in Role.BODY]
        self._body = (body[0], body[-1]) if body else None

    # Between the first and the last row that has an item, a quantity or a discount
    def is_body(self, index: int) -> bool:
        return self._body is not None and self._body[0] <= index <= self._body[1]

    # ... or the row above them, where a heading of a department may be
    def is_department_place(self, index: int) -> bool:
        return self._body is not None and self._body[0] - 1 <= index <= self._body[1]


# The items by one column of amounts, with the indices of the discounts off the whole receipt, and the rows that start
# an item but have no amount, as items of 0.00
@dataclass
class Blocks:
    items: list
    receipt_wide: frozenset
    unread: list


# An amount that is an item's or a discount's, and the rows around it that belong to it
@dataclass
class _Entry:
    row: Row
    token: Optional[Token]           # None if the amount wasn't read
    role: str
    receipt_wide: bool
    amount: Decimal
    source: str = ''
    name: Optional[str] = None
    name_rows: list = field(default_factory=list)
    quantity_row: Optional[Row] = None

    # All its rows from the top
    @property
    def rows(self) -> list:
        rows = {x.index: x for x in [self.row] + self.name_rows + ([self.quantity_row] if self.quantity_row else [])}
        return [rows[x] for x in sorted(rows)]


# The rows of the body as items, each of one amount of the column: with its name, on the amount's row or on those above
# it, its quantity, where quantity x price is the amount, and the heading it is under.
# 'below_total': discounts under the total are off the total too. 'main': the column is the widest one, that an amount
# belongs to if noise has moved it. 'by_product': a quantity row's amount is what the row multiplies to, whatever was
# read; only the signed total can tell if that is right.
def make_blocks(paper: Paper, column: Column, codes: TableCodes, below_total: bool, main: bool,
                by_product: bool) -> Blocks:
    entries = _entries(paper, column, codes, below_total, main, by_product)
    amount_rows = {x.row.index for x in entries}
    _name_entries(paper, entries, amount_rows, codes)
    entries = [x for x in entries if x.amount or x.name or x.name_rows]
    for entry in entries:
        entry.quantity_row = _quantity_row(paper, entry, amount_rows)
    used = {row.index for x in entries for row in x.rows}
    by_row = {x.row.index: x for x in entries}
    items, unread, department = [], [], ''
    for row in paper.rows:
        if row.index in by_row:
            items.append(_item(paper, by_row[row.index], department, codes))
        elif row.index in used or not paper.is_department_place(row.index):
            continue
        elif _is_heading(paper, row, codes):
            department = row.text.strip()
        elif paper.is_body(row.index) and paper.roles[row.index] == Role.ITEM and not row.amounts:
            code, text = _leading_code(row, codes), _name_of_row(row, codes)
            if code is not None and _WORD.search(text):
                unread.append(PaperItem(PaperItem.ITEM, text, Decimal('0.00'), source=PaperItem.UNREAD,
                                        tax_code=code[1], department=department, rows=(row.index,),
                                        confidence=row.line.confidence))
    return Blocks(items, frozenset(i for i, x in enumerate(entries) if x.receipt_wide), unread)


# The amounts of the column that are of an item or a discount
def _entries(paper: Paper, column: Column, codes: TableCodes, below_total: bool, main: bool, by_product: bool) -> list:
    entries, below_subtotal = [], False
    for row in paper.rows:
        role = paper.roles[row.index]
        if role == Role.SUBTOTAL:
            below_subtotal = True
        if role == Role.TOTAL and entries:
            if not below_total:
                break
            below_subtotal = True
        if role not in Role.BODY:
            continue
        product = _product(row, paper.separator)
        token = column.amounts.get(row.index) or _amount_off_column(
            row, role, product, paper.separator, below_subtotal, main and _leading_code(row, codes) is not None)
        if token is None:
            if role == Role.QUANTITY and product is not None and len(row.amounts) <= 1:      # '2 X 3,99' and no amount
                entries.append(_Entry(row, None, role, False, product, PaperItem.BY_QUANTITY))
                below_subtotal = False
            continue
        amount = abs(to_amount(token.text, paper.separator))
        # '2 X 1,08' and '202.16': noise is read into the amount, which ends with what the row multiplies to
        repaired = product is not None and amount != product and \
            (by_product and role == Role.QUANTITY or f"{amount:f}".endswith(f"{product:f}"))
        entries.append(_Entry(row, token, role, role == Role.DISCOUNT and below_subtotal,
                              product if repaired else amount, PaperItem.BY_QUANTITY if repaired else ''))
        if role != Role.DISCOUNT:
            below_subtotal = False
    # A quantity row without an amount beside an item of that amount is of that item, some shops print it above
    return [x for x in entries if x.token is not None or not any(
        y.token is not None and abs(y.row.index - x.row.index) == 1 and y.amount == x.amount for y in entries)]


# An item's amount that isn't in the column
def _amount_off_column(row: Row, role: str, product: Optional[Decimal], separator: str, below_subtotal: bool,
                       starts_item: bool) -> Optional[Token]:
    amounts = row.amounts
    if role == Role.DISCOUNT and below_subtotal:     # a discount off the receipt is printed among the totals
        return amounts[-1] if amounts else None
    if role == Role.QUANTITY and product is not None:
        # Moved by noise beside it, '2.16oi ms': the amount after the price that the row multiplies to
        fitting = [x for x in amounts[1:] if to_amount(x.text, separator) == product]
        return fitting[-1] if fitting else None
    # '2,99k', the print of the other side is read on: the only amount of a row that starts with a VAT code
    return amounts[0] if role == Role.ITEM and product is None and starts_item and len(amounts) == 1 else None


# Gives a name to every entry: of its own row or of the rows above it
def _name_entries(paper: Paper, entries: list, amount_rows: set, codes: TableCodes):
    for i, entry in reversed(list(enumerate(entries))):
        # Letters on a quantity row are show-through, its name is above: '0.264 Kg X 6,69psteioy'
        entry.name = None if entry.role == Role.QUANTITY else _name(entry.row, codes)
        if entry.role == Role.DISCOUNT:
            continue
        above = paper.rows[entry.row.index - 1] if entry.row.index > 0 else None
        # 'Bi 2 X 0,99 1,98' under 'I2 PASSATA': a scrap of letters beside a quantity isn't the name
        if sum(x.isalpha() for x in entry.name or '') < 4 and above is not None and above.index not in amount_rows \
                and not above.amounts and _leading_code(above, codes) is not None \
                and _product(entry.row, paper.separator) is not None:
            entry.name = None
        if entry.name is not None:
            continue
        if i > 0:
            entry.name_rows = _name_rows(paper, entry.row, entries[i - 1].row.index, None, codes)
        else:       # the first item may take as many rows as any other did, down from the header of the columns
            header = paper.sections.column_header
            limit = max([len(x.name_rows) for x in entries[1:]] + [1])
            floor = entry.row.index - 2 if header is None else header
            entry.name_rows = _name_rows(paper, entry.row, floor, limit, codes)


# The rows above the amount's one that name it, top first, down to the row 'floor'. A row that starts with a VAT code
# starts the item, and one in capitals above a name is a heading.
def _name_rows(paper: Paper, row: Row, floor: int, limit: Optional[int], codes: TableCodes) -> list:
    names = []
    for above in reversed(paper.rows[max(floor + 1, 0):row.index]):
        role = paper.roles[above.index]
        if limit is not None and len(names) >= limit or above.amounts or not any(x.isalpha() for x in above.text):
            break
        if names and (role not in (Role.ITEM, Role.HEADER) or above.text == above.text.upper()):
            break
        if role in (Role.TAX_TABLE_HEADER, Role.COLUMN_HEADER):
            break
        names.insert(0, above)
        if _leading_code(above, codes) is not None:
            break
    return names


# The row whose quantity x price is the amount: its own, the one above or the one below
def _quantity_row(paper: Paper, entry: _Entry, amount_rows: set) -> Optional[Row]:
    near = [i for i in (entry.row.index - 1, entry.row.index + 1)
            if 0 <= i < len(paper.rows) and i not in amount_rows and paper.roles[i] in Role.BODY]
    for row in [entry.row] + [paper.rows[i] for i in near]:
        product = _product(row, paper.separator)
        if product is not None and abs(product - entry.amount) <= CENT:
            return row
    return None


# Quantity x price of the row, None if there is no such expression with a whole amount for the price
def _product(row: Row, separator: str) -> Optional[Decimal]:
    match = QUANTITY_EXPRESSION.search(_spaced(row.tokens))
    price = match[3].replace(' ', '') if match else ''
    if not _PRICE.fullmatch(price):
        return None
    product = (to_quantity(match[1]) * to_amount(price, separator)).quantize(CENT, rounding=ROUND_HALF_UP)
    return product if product > 0 else None


def _item(paper: Paper, entry: _Entry, department: str, codes: TableCodes) -> PaperItem:
    row, named = entry.row, sorted([entry.row] + entry.name_rows, key=lambda x: x.index)
    leading = [x[1] for x in (_leading_code(y, codes) for y in named) if x is not None and x[1]]
    item = PaperItem(
        role=PaperItem.DISCOUNT if entry.role == Role.DISCOUNT else PaperItem.ITEM,
        text=entry.name or ' '.join(_name_of_row(x, codes) for x in entry.name_rows).strip(),
        amount=entry.amount, source=entry.source,
        negative=entry.token is not None and (entry.token.parenthesised or entry.token.text.startswith('-')),
        tax_code=_tax_code(row) or (leading[0] if leading else '') or _code_by_amount(row, codes)[1],
        department=department,
        rows=tuple(x.index for x in entry.rows),
        confidence=row.line.confidence)
    if entry.role == Role.DISCOUNT:
        item.scope = PaperItem.RECEIPT if entry.receipt_wide else PaperItem.UNDER_ITEM
    if entry.quantity_row is not None:
        match = QUANTITY_EXPRESSION.search(_spaced(entry.quantity_row.tokens))
        item.quantity, item.unit = to_quantity(match[1]), to_unit(match[1], match[2])
        item.unit_price = to_amount(match[3].replace(' ', ''), paper.separator)
    return item


# A row of the body with letters only that no item took: 'Frutas e Verduras'
def _is_heading(paper: Paper, row: Row, codes: TableCodes) -> bool:
    return paper.roles[row.index] in (Role.ITEM, Role.HEADER) and not row.amounts \
        and not any(x.isdigit() for x in row.text) and sum(x.isalpha() for x in row.text) >= 4 \
        and _leading_code(row, codes) is None and not is_discount(row.text)


def _spaced(tokens: list) -> str:
    return ' '.join(x.text for x in tokens)


# A row that only names an item: as printed but for the VAT code it starts with
def _name_of_row(row: Row, codes: TableCodes) -> str:
    code = _leading_code(row, codes)
    return _spaced([x for x in row.tokens if code is None or x is not code[0]]).strip()


# What names the item on the row of its amount: the row without amounts, rate, VAT code, quantity and currency marks.
# A single letter is a code at the ends of the row and beside a number, and a part of the name inside the words. None
# if nothing is left, then the name is printed above.
def _name(row: Row, codes: TableCodes) -> Optional[str]:
    codes_on_row = [x[0] for x in (_leading_code(row, codes), _code_by_amount(row, codes)) if x is not None]
    tokens = [x for x in row.tokens if not any(x is code for code in codes_on_row)]
    text = _spaced(tokens)
    if match := QUANTITY_EXPRESSION.search(text):
        text = text.replace(match[0], ' ')
    for i, token in enumerate(tokens):
        in_name = token.kind == Kind.LETTER and not any(x.isdigit() for x in token.text) and 0 < i < len(tokens) - 1 \
            and all(x.kind in (Kind.WORD, Kind.LETTER) for x in (tokens[i - 1], tokens[i + 1]))
        # A number with a misread digit, 'O,20238', a '€' and the letter it was read as are no part of a name
        mark = not strip_marks(token.text) or len(token.text) == 1 and token.text.islower() \
            and i > 0 and tokens[i - 1].kind == Kind.MONEY
        if token.kind != Kind.WORD and not in_name or digits(token.text) != token.text or mark:
            text = re.sub(r'(?<!\S)' + re.escape(token.text) + r'(?!\S)', ' ', text, count=1)
    text = ' '.join(text.split())
    return text if _WORD.search(text) else None


# The VAT code as printed, where shops print it: at the end of the row, B or 6%, at its start, C or (A), or a rate
# between the price and the amount. A digit anywhere but at the end is a quantity.
def _tax_code(row: Row) -> str:
    last, first = row.tokens[-1], row.tokens[0]
    if last.kind in (Kind.LETTER, Kind.RATE):
        marker = last
    elif first.kind == Kind.RATE or first.kind == Kind.LETTER and not first.text[0].isdigit():
        marker = first
    else:
        marker = next((x for x in row.tokens if x.kind == Kind.RATE), None)
    if marker is None:
        return ''
    return marker.rate if marker.kind == Kind.RATE else to_letter(marker.text)


# (token, code) of a VAT letter between the quantity and the amount: '2 C 6,58', '1C 3,39'; (None, '') without one
def _code_by_amount(row: Row, codes: TableCodes) -> tuple:
    at = next((i for i, x in enumerate(row.tokens) if x.kind == Kind.MONEY), 0)
    if at < 2 or len(row.amounts) != 1:
        return None, ''
    token, before = row.tokens[at - 1], row.tokens[at - 2]
    letter = codes.letter(token.text)
    return (token, letter) if letter and (len(token.text) > 1 or before.text[-1:].isdigit()) else (None, '')


# (token, code as the VAT table prints it) of a VAT code at the start of the row; the code is '' if it looks like the
# table's ones but is of no row that was read. None if there is no code.
def _leading_code(row: Row, codes: TableCodes) -> Optional[tuple]:
    if len(row.tokens) < 2:
        return None
    first = row.tokens[0]
    if first.kind == Kind.LETTER and not first.text[0].isdigit():
        return first, to_letter(first.text)
    if printed := codes.printed(first.text):
        return first, printed
    return (first, '') if codes.shaped(first.text) else None
