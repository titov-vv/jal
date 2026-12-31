import re
from dataclasses import dataclass, field
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Optional
from jal.data_import.receipts.blocks import Paper
from jal.data_import.receipts.reconcile import Items, reconcile
from jal.data_import.receipts.roles import Role, find_sections, is_payment
from jal.data_import.receipts.rows import merge
from jal.data_import.receipts.stitch import join
from jal.data_import.receipts.tax_table import Signed, find_table, is_complete, misread_rates, read_table, total_rows
from jal.data_import.receipts.tokens import decimal_separator, to_amount, to_rows, with_rates

_NOT_A_NAME = re.compile(r'\d{9}|NIF|CONTRIBUINTE|TEL|FATURA|RECIBO|ORIGINAL|DUPLICADO|TRIPLICADO|2A VIA|2ª VIA')


# What was read of a receipt by one recognition of its text
@dataclass
class PaperRead:
    lines: list                                       # the printed rows, of all the pages
    items: Items
    shop_name: str = ''
    tax_table: list = field(default_factory=list)
    joins: list = field(default_factory=list)         # how the pages were joined
    engine: str = ''                                  # what recognized the text
    body: tuple = ()                                  # indices of the rows between the first and the last item
    confirmed: bool = False                           # True if another engine read the very same amounts
    printed: Optional[Decimal] = None                 # the total that a receipt without a code prints twice

    # True if the items give the signed figure and nothing that was read contradicts them
    @property
    def proven(self) -> bool:
        return self.items.proven

    @property
    def texts(self) -> list:
        return [x.text for x in self.lines]

    # Indices of the rows among the items that are of none of them
    @property
    def unread_rows(self) -> list:
        used = {i for x in self.items.items for i in x.rows}
        return [i for i in self.body if i not in used]

    # What the items add up to
    @property
    def total(self) -> Decimal:
        return sum((self.items.effect(i) for i in range(len(self.items.items))), Decimal('0'))

    # How far the items are from the signed figure
    def gap(self, signed: Signed) -> Decimal:
        return abs(self.total - (signed.base if self.items.net_of_vat else signed.total))


# Reads a receipt off the fragments of its recognized text. 'signed' is what its fiscal code tells; without one it is
# the total that the receipt prints twice, if there is any.
def read_paper(fragments: list, signed: Optional[Signed] = None, engine: str = '') -> PaperRead:
    stitched = join(merge(fragments))
    separator = decimal_separator(stitched.lines)
    rows = to_rows(stitched.lines, separator)
    # '%' read as '8': the rows are read again once the VAT table has shown which numbers are rates
    misread = misread_rates(rows, find_sections(rows).roles, separator)
    if misread:
        rows = with_rates(rows, misread)
    sections = find_sections(rows, total_rows(rows, separator, signed) if signed is not None else frozenset())
    table = read_table(rows, sections.roles, separator)
    # By its header and shape first; if that misses a signed bucket then by the figures themselves
    if signed is not None and (table is None or not is_complete(table, signed)):
        table = find_table(rows, sections.roles, separator, signed) or table
    table, printed = table or [], None
    if signed is None and (printed := printed_total(rows, sections.roles, table, separator)) is not None:
        signed = Signed(printed)
        sections = find_sections(rows, total_rows(rows, separator, signed))
    paper = Paper(rows, sections, separator, stitched.frames)
    return PaperRead(stitched.lines, reconcile(paper, table, signed), _shop_name(rows, sections.roles), table,
                     stitched.joins, engine, tuple(i for i in range(len(rows)) if paper.is_body(i)), printed=printed)


# The figure of a total row that the payment or the VAT table gives too; None if there is none or more than one
def printed_total(rows: list, roles: list, table: list, separator: str) -> Optional[Decimal]:
    def amounts(chosen) -> set:
        return {to_amount(t.text, separator) for x in chosen for t in x.amounts}

    totals = amounts(x for x in rows if roles[x.index] == Role.TOTAL)
    others = amounts(x for x in rows if is_payment(x, roles[x.index]))
    agreed = {x for x in totals & (others | {sum((x.total for x in table), Decimal('0'))}) if x > 0}
    return agreed.pop() if len(agreed) == 1 else None


# The best of several recognitions of the same receipt: the first one that is proven, or else the one that is closest
# to the signed figure, the earlier one if they are equal. Without a figure it is the first one that has items.
def best_reading(reads: list, signed: Optional[Signed]) -> PaperRead:
    best = next((x for x in reads if x.proven), None)
    if best is None:
        best = min(reads, key=lambda x: (not x.items.items, x.gap(signed) if signed is not None else 0))
        _compare(best, reads)
    return best


# Marks the items of 'best' that another reading has too, with the same amount at the same place among the others.
# Two readings by one engine make the same mistakes: one by another engine is asked if there is any.
def _compare(best: PaperRead, reads: list):
    others = [x for x in reads if x is not best and x.items.items]
    foreign = [x for x in others if x.engine != best.engine]
    amounts, agreed = _amounts(best), set()
    for other in foreign or others:
        matcher = SequenceMatcher(None, amounts, _amounts(other), autojunk=False)
        same = {i + n for i, _, size in matcher.get_matching_blocks() for n in range(size)}
        best.confirmed = best.confirmed or bool(foreign) and amounts == _amounts(other)
        agreed = max(agreed, same, key=len)
    if others:
        for i, item in enumerate(best.items.items):
            item.agreed = i in agreed


def _amounts(read: PaperRead) -> list:
    return [-x.amount if x.is_deduction else x.amount for x in read.items.items]


# The first row of the header that reads like a name: a shop prints it before anything else
def _shop_name(rows: list, roles: list) -> str:
    for row in rows:
        text = row.text.strip()
        if roles[row.index] == Role.HEADER and len(text) >= 3 and any(x.isalpha() for x in text) \
                and not _NOT_A_NAME.search(text.upper()):
            return text
    return ''
