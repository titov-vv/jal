import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, ROUND_UP
from typing import Optional
from jal.data_import.receipts.roles import Role
from jal.data_import.receipts.tokens import Kind, Row, folded_code, to_amount, to_code

CENT = Decimal('0.01')
ROUNDING = Decimal('0.02')       # what base + tax may miss the total by
_BASE_WORDS = ("BASE", "S/IVA", "LIQUID", "LÍQUID", "TOTAL LIQ", "INCID", "TRIBUT")
_TAX_WORDS = ("VAL.IVA", "VALOR IVA", "IVA", "IMPOSTO")
_TOTAL_WORDS = ("VAL.TOTAL", "C/IVA", "TOTAL", "LIQUID", "LÍQUID")
_MISREAD_RATE = re.compile(r'(\d{1,2})8')
_RATE_NUMBER = re.compile(r'\d{1,2}([.,]\d{1,2})?')


# What the fiscal code signed: the total, its part before VAT and (base, tax) of every VAT bucket. All of it is
# positive, for a credit note too.
@dataclass
class Signed:
    total: Decimal
    base: Optional[Decimal] = None
    buckets: tuple = ()

    # A code whose parts don't give its own total can't tell what the VAT table holds
    @property
    def consistent(self) -> bool:
        return sum((base + tax for base, tax in self.buckets), Decimal('0')) == self.total


# A row of the VAT table: the code as printed, or the rate where the shop prints none
@dataclass
class TaxRow:
    code: str
    rate: Optional[Decimal]
    base: Optional[Decimal]
    tax: Decimal
    total: Optional[Decimal] = None
    row: int = 0


# The rows that print the signed total: a row is a total by that, whatever it is called
def total_rows(rows: list, separator: str, signed: Signed) -> frozenset:
    if signed.total <= 0:
        return frozenset()
    return frozenset(x.index for x in rows if signed.total in _amounts(x, separator))


# The VAT table as printed, None if there is none. The words of its header can't tell the columns, 'Líquido' is the
# base in one shop and the total in another. The arithmetic does: base + tax = total in every row, and the tax is the
# base's share by the printed rate. The words decide only between readings that both add up.
def read_table(rows: list, roles: list, separator: str) -> Optional[list]:
    header = _last(roles, Role.TAX_TABLE_HEADER)
    table = _table_block(rows, roles, header)
    width = min((len(x.amounts) for x in table), default=0)
    if width < 2:
        return None
    amounts = [[to_amount(t.text, separator) for t in x.amounts[:width]] for x in table]
    rates = [_rate(x, separator) for x in table]
    columns = _columns(width, amounts, rates, None if header is None else rows[header])
    if columns is None:
        return None
    base, tax, total = columns
    return [TaxRow(code=_code(x) or _printed_rate(x) or '?', rate=rate, base=values[base], tax=values[tax],
                   total=values[base] + values[tax] if total is None else values[total], row=x.index)
            for x, values, rate in zip(table, amounts, rates)]


# True if the table has a row for every signed bucket and nothing else
def is_complete(table: list, signed: Signed) -> bool:
    return len(table) == len(signed.buckets) and all(any((x.base, x.tax) == bucket for x in table)
                                                     for bucket in signed.buckets)


# The table as the rows, outside the items, that print the base and the tax of each signed bucket, whatever the header
# says; None unless there is a row for each. The code's figures only find the rows. A tax that wasn't read is the
# printed base at the printed rate.
def find_table(rows: list, roles: list, separator: str, signed: Signed) -> Optional[list]:
    if not signed.buckets or not signed.consistent:
        return None
    outside = [x for x in rows if roles[x.index] not in Role.BODY]
    table = []
    for base, tax in signed.buckets:
        # A bucket without tax is its base on a row that names a rate or a code
        printed = [x for x in outside if base in _amounts(x, separator)
                   and (tax in _amounts(x, separator) or not tax and _marker(x) is not None)]
        # A sum row repeats the figures of a single bucket: the row that names its rate or code is the table's
        row = next((x for x in printed if _marker(x) is not None), printed[0] if printed else None)
        if row is None:
            for x in outside:
                rate = _implied_rate(rows, x, base, tax) if base in _amounts(x, separator) else None
                if rate is not None and abs(_tax_at(base, rate) - tax) <= CENT:
                    row, tax = x, _tax_at(base, rate)
                    break
            else:
                return None
        else:
            rate = _implied_rate(rows, row, base, tax)
        code = _marker(row) or (f"{rate.normalize():f}%" if rate is not None else '?')
        table.append(TaxRow(code, rate, base, tax, base + tax, row.index))
    return table


# '%' read as '8': rows under the header that start with '238' where 23% of one amount is another one.
# Returns {text as read: rate as printed}
def misread_rates(rows: list, roles: list, separator: str) -> dict:
    header = _last(roles, Role.TAX_TABLE_HEADER)
    if header is None:
        return {}
    found = {}
    for row in rows[header + 1:]:
        if roles[row.index] == Role.TAX_TABLE_ROW:
            continue
        if len(row.amounts) < 2 or any(x.kind != Kind.MONEY for x in row.tokens[1:]):
            break
        match = _MISREAD_RATE.fullmatch(row.tokens[0].text)
        amounts = [to_amount(x.text, separator) for x in row.amounts]
        expected = [_tax_at(x, Decimal(match[1])) for x in amounts] if match else []
        if any(x > 0 and abs(tax - x) <= ROUNDING
               for i, x in enumerate(expected) for j, tax in enumerate(amounts) if i != j):
            found[row.tokens[0].text] = f"{match[1]}%"
    return found


# ----------------------------------------------------------------------------------------------------------------------
# The codes of the VAT table as an item may have them, whatever their 1s were read as: 'II', 'I|' and '11' for 'I1'
class TableCodes:
    def __init__(self, table: list):
        codes = [x.code for x in table]
        self._long = {folded_code(x): x for x in codes if len(x) > 1 and not x.endswith('%')}
        self._letters = {x for x in codes if len(x) == 1 and x.isalpha()}
        # '(I1)' read as '(I)' in the table: a code of one character beside longer ones is the start of one
        self._cut = {folded_code(x): x for x in codes if len(x) == 1} if self._long else {}

    # The code as the table prints it for the text at the start of a row, None if it isn't any of them
    def printed(self, text: str) -> Optional[str]:
        code = self._folded(text)
        return self._long.get(code) or (self._cut.get(code[:1]) if len(code) == 2 else None)

    # The letter of the table that the text ends with, after a quantity or alone: '1C', 'C'; '' if it is something else
    def letter(self, text: str) -> str:
        return text[-1] if text[-1:] in self._letters and (text[:-1] == '' or text[:-1].isdigit()) else ''

    # True if the text has the shape of the table's codes, though it is of no row that was read
    def shaped(self, text: str) -> bool:
        code = self._folded(text)
        return any(len(x) == len(code) and x[0] == code[0] for x in self._long)

    @staticmethod
    def _folded(text: str) -> str:
        return folded_code(text.rstrip('.,:;'))      # a speck read as a dot


# ----------------------------------------------------------------------------------------------------------------------
def _last(roles: list, role: str) -> Optional[int]:
    return max((i for i, x in enumerate(roles) if x == role), default=None)


# The rows under the header and not all that look so: a pharmacy prints rows of the same shape among its items. Without
# a header it is the longest run of such rows.
def _table_block(rows: list, roles: list, header: Optional[int]) -> list:
    if header is not None:
        start = header + 1
        if start < len(rows) and not rows[start].amounts:       # a sub-heading: 'IVA Liquidado'
            start += 1
        end = start
        while end < len(rows) and roles[end] == Role.TAX_TABLE_ROW:
            end += 1
        return rows[start:end]
    best, run = [], []
    for row in rows:
        run = run + [row] if roles[row.index] == Role.TAX_TABLE_ROW else []
        if len(run) > len(best):
            best = run
    return best


# (column of the base, of the tax, of the total or None if it isn't printed), None if no reading adds up
def _columns(width: int, amounts: list, rates: list, header: Optional[Row]) -> Optional[tuple]:
    best, best_score = None, None
    for base in range(width):
        for tax in range(width):
            for total in [x for x in range(width) if x not in (base, tax)] + [None]:
                if base == tax \
                        or total is not None and any(abs(x[base] + x[tax] - x[total]) > ROUNDING for x in amounts) \
                        or any(rate is not None and abs(_tax_at(x[base], rate) - x[tax]) > ROUNDING
                               for x, rate in zip(amounts, rates)):
                    continue
                score = (total is not None, _words_that_fit(header, base, tax, total, width))
                if best is None or score > best_score:
                    best, best_score = (base, tax, total), score
    return best


def _words_that_fit(header: Optional[Row], base: int, tax: int, total: Optional[int], width: int) -> int:
    names = [x.text.upper() for x in header.tokens if x.kind == Kind.WORD][-width:] if header is not None else []
    if len(names) < width:
        return 0
    return any(x in names[base] for x in _BASE_WORDS) + any(x in names[tax] for x in _TAX_WORDS) \
        + (total is not None and any(x in names[total] for x in _TOTAL_WORDS))


def _tax_at(base: Decimal, rate: Decimal) -> Decimal:
    return (base * rate / 100).quantize(CENT, rounding=ROUND_HALF_UP)


def _amounts(row: Row, separator: str) -> list:
    return [abs(to_amount(x.text, separator)) for x in row.amounts]


def _rate(row: Row, separator: str) -> Optional[Decimal]:
    rate = _printed_rate(row)
    return None if rate is None else to_amount(rate.replace('%', '').strip(), separator).quantize(CENT, ROUND_HALF_UP)


def _printed_rate(row: Row) -> Optional[str]:
    return next((x.rate for x in row.tokens if x.kind == Kind.RATE), None)


def _code(row: Row) -> Optional[str]:
    return next((x for x in map(to_code, row.tokens) if x is not None), None)


def _marker(row: Row) -> Optional[str]:
    return _code(row) or _printed_rate(row)


# The rate that the row prints, with or without '%', or alone on the row under it: the number that is the bucket's tax
# as a share of its base
def _implied_rate(rows: list, row: Row, base: Decimal, tax: Decimal) -> Optional[Decimal]:
    if not base:
        return None
    implied = (tax * 100 / base).quantize(CENT, ROUND_HALF_UP)
    slack = max(Decimal('0.5'), (100 / base).quantize(CENT, ROUND_UP))     # a cent of the tax moves the rate by this
    below = rows[row.index + 1].tokens if row.index + 1 < len(rows) else []
    numbers = []
    for token in row.tokens + (below if len(below) == 1 else []):
        text = (token.rate if token.kind == Kind.RATE else token.text).replace('%', '').strip()
        # As read, and without the last character: '%' comes back as a digit, '6,008'
        numbers += [Decimal(x.replace(',', '.')) for x in (text, text[:-1]) if _RATE_NUMBER.fullmatch(x)]
    fitting = [x for x in numbers if abs(x - implied) <= slack]
    return min(fitting, key=lambda x: abs(x - implied)).quantize(CENT, ROUND_HALF_UP) if fitting else None
