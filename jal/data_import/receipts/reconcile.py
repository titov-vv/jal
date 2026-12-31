from dataclasses import dataclass, field
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from typing import Optional
from jal.data_import.receipts.blocks import Paper, PaperItem, make_blocks
from jal.data_import.receipts.columns import find_columns
from jal.data_import.receipts.tax_table import CENT, Signed, TableCodes, TaxRow


_MANY = 12       # items of unread VAT codes that can make up any sum


# How the discounts of a receipt count. None of it is a judgement: a shop may print what is already in its prices.
class Reading:
    NO_DISCOUNTS = "no discounts"
    NETTED = "netted"                    # all of them are subtracted
    INFORMATIONAL = "informational"      # none is
    RECEIPT_NETTED = "receipt netted"    # only those off the whole receipt are


# The items against the VAT table
@dataclass
class Buckets:
    matched: bool
    problems: str = ''
    unread: bool = False       # True if what is wrong may be no more than VAT codes or rows that weren't read


@dataclass
class Items:
    items: list
    reading: str = ''                    # '' if no reading gives the signed figure
    net_of_vat: bool = False             # the items are printed without VAT and give the signed base
    receipt_wide: frozenset = frozenset()
    buckets: Optional[Buckets] = None    # None if no VAT table was read
    candidates: list = field(default_factory=list)     # (number of items, their sum) of everything that was tried
    proven: bool = False                 # True if no wrong items are likely to give the signed figure too

    @property
    def reconciled(self) -> bool:
        return bool(self.reading)

    # True if the item is a part of the total under the reading
    def counts(self, index: int) -> bool:
        if self.items[index].role != PaperItem.DISCOUNT or self.reading in ('', Reading.NETTED):
            return True
        return self.reading == Reading.RECEIPT_NETTED and index in self.receipt_wide

    # What the item adds to the total under the reading
    def effect(self, index: int) -> Decimal:
        item = self.items[index]
        if not self.counts(index):
            return Decimal('0')
        # Without the discounts every item adds up, however it was printed
        return -item.amount if item.is_deduction and self.reading != Reading.INFORMATIONAL else item.amount


# What items may miss the signed figure by: prices with VAT add up to the cent, and an item without it may have half a
# cent of its VAT's rounding. A missed line is worth cents at least, so it can't pass.
def allowance(net_of_vat: bool, items: int) -> Decimal:
    return (Decimal('0.005') * items).quantize(CENT, rounding=ROUND_CEILING) if net_of_vat else Decimal('0')


# The items by the column and the reading of the discounts that the signed total proves. A layout can't tell the column
# that was paid, so all are tried, and one of misread digits doesn't add up. A shop that adds the VAT at the end has
# items that give the signed base, which is as exact.
def reconcile(paper: Paper, table: list, signed: Optional[Signed]) -> Items:
    columns = [x for x in find_columns(paper.rows, paper.frames) if any(paper.is_body(i) for i in x.amounts)]
    codes = TableCodes(table)
    # A discount below the total may be off the total, a voucher, or a way to pay it: tried with those rows and without
    tried, recaps, savings = [], [], 0
    for column in columns:
        variants = []
        for by_product in (False, True):
            whole, above = [make_blocks(paper, column, codes, x, column is columns[0], by_product)
                            for x in (True, False)]
            savings = max(savings, sum(x.role == PaperItem.DISCOUNT for x in above.items))
            if len(whole.items) == len(above.items):
                variants.append(whole)
            elif _is_recap(whole, above):
                variants += [above, whole]
                recaps.append(whole)
            else:
                variants += [whole, above]
        seen = []
        for x in variants:
            key = [(item.amount, item.rows) for item in x.items]
            if key not in seen:
                seen.append(key)
                tried.append(x)
    candidates = [(len(x.items), _netted(x)) for x in tried]
    # The total with VAT first, as that is how prices are printed mostly
    for net, target in ((False, signed.total), (True, signed.base)) if signed is not None else ():
        balanced = [(gap, _items(x, reading, net, table)) for x in tried if target is not None
                    for reading, gap in _balances(x, target, net)]
        for _, x in balanced:
            x.proven = _is_proven(x, table, signed, savings)
        if balanced:
            _, best = min(balanced, key=lambda x: (
                not x[1].proven, x[1].buckets is not None and not x[1].buckets.matched, x[0]))
            best.candidates = candidates
            return best
    if not tried:
        return Items([])
    longest = max((x for x in tried if not any(x is y for y in recaps)), key=lambda x: len(x.items))
    result = _items(longest, '', False, table)
    # Nothing adds up: the items that have a name and no amount are told of too
    result.items = sorted(result.items + longest.unread, key=lambda x: x.rows[-1])
    result.receipt_wide = frozenset()       # it was of the items without those
    result.candidates = candidates
    return result


# True if the discounts under the total repeat the ones above it: 'Ganhou nesta compra' sums up what is subtracted
def _is_recap(whole, above) -> bool:
    printed, extra = [sum((x.amount for x in items if x.role == PaperItem.DISCOUNT), Decimal('0'))
                      for items in (above.items, whole.items[len(above.items):])]
    return printed > 0 and printed == extra


# Items that give the signed figure may still be wrong ones. The VAT table tells, as far as it was read; without it the
# sum alone is enough unless there is another way to come to it. 'savings': how many discounts are above the total.
def _is_proven(result: Items, table: list, signed: Signed, savings: int) -> bool:
    counted = [x for i, x in enumerate(result.items) if result.counts(i)]
    # The total itself may be taken for a single item
    if len(counted) == 1 and counted[0].unit_price is None \
            and not any(in_bucket(counted[0].tax_code, x) for x in table):
        return False
    matched = result.buckets is not None and result.buckets.matched
    vat = signed.total - signed.base if signed.base is not None else Decimal('0')
    if result.net_of_vat:
        return matched and not _is_misread_digit(vat, allowance(True, len(counted)))
    if matched:
        return True
    # Discounts that are left out may make up for a missed item, and the row of the VAT may be read as an item
    return (result.buckets is None or result.buckets.unread) \
        and sum(x.role == PaperItem.DISCOUNT for x in counted) >= savings \
        and not (vat and any(x.amount == vat for x in counted))


# True if one digit of an amount read wrong makes the difference: 0.39 is 3.47 read as 3.07
def _is_misread_digit(difference: Decimal, slack: Decimal) -> bool:
    return any(abs(difference - digit * place) <= slack
               for digit in range(1, 10) for place in (CENT, 10 * CENT, 100 * CENT, 1000 * CENT))


def _items(blocks, reading: str, net: bool, table: list) -> Items:
    result = Items(blocks.items, reading, net, blocks.receipt_wide)
    result.buckets = _buckets(result, table)
    return result


# [(reading, gap)] of the readings that give the total
def _balances(blocks, total: Decimal, net: bool) -> list:
    if not blocks.items:
        return []
    discounts = sum(x.role == PaperItem.DISCOUNT for x in blocks.items)
    all_items = sum((x.amount for x in blocks.items if x.role == PaperItem.ITEM), Decimal('0'))
    readings = [(Reading.NETTED if discounts else Reading.NO_DISCOUNTS, _netted(blocks)),
                (Reading.INFORMATIONAL, all_items)]
    if 0 < len(blocks.receipt_wide) < discounts:
        in_price = sum((x.amount for i, x in enumerate(blocks.items)
                        if x.role == PaperItem.DISCOUNT and i not in blocks.receipt_wide), Decimal('0'))
        readings.append((Reading.RECEIPT_NETTED, _netted(blocks) + in_price))
    gaps = [(reading, abs(x - total)) for reading, x in readings]
    return [x for x in gaps if x[1] <= allowance(net, len(blocks.items))]


def _netted(blocks) -> Decimal:
    return _sum(blocks.items)


def _sum(items) -> Decimal:
    return sum((-x.amount if x.is_deduction else x.amount for x in items), Decimal('0'))


# The items grouped by their VAT codes against the rows of the VAT table, None if there is no table
def _buckets(result: Items, table: list) -> Optional[Buckets]:
    if not table:
        return None
    items, net = result.items, result.net_of_vat
    counted = [i for i in range(len(items)) if result.counts(i)]
    total, printed = _sum(items[i] for i in counted), sum((x.base if net else x.total for x in table), Decimal('0'))
    is_whole = abs(total - printed) <= allowance(net, len(counted))
    # All items are in the only row, whatever their codes were read as
    if len(table) == 1 and result.reconciled:
        return Buckets(is_whole, '' if is_whole else f"{table[0].code}: items {total}, table {printed}", not is_whole)
    # A discount without a code is of the item it is under; one off the whole receipt, and an amount printed negative,
    # are shared by the rows in proportion
    owners, item = {}, None
    for i, x in enumerate(items):
        if x.role == PaperItem.ITEM:
            item = i
        elif not x.tax_code and x.scope == PaperItem.UNDER_ITEM and item is not None:
            owners[i] = item
    shared = [i for i in counted if not items[i].tax_code and i not in owners and items[i].is_deduction]
    unmarked = [i for i in counted if items[i].role == PaperItem.ITEM and not items[i].tax_code and i not in shared]
    shared_sum = sum((items[i].amount for i in shared), Decimal('0'))

    # Rows that don't match, with the items of an unread code put into the row 'home'
    def mismatches(home: Optional[TaxRow]) -> list:
        def is_in(i: int, row: TaxRow) -> bool:
            owner = owners.get(i, i)
            return in_bucket(items[owner].tax_code, row) or row is home and owner in unmarked

        groups = [_sum(items[i] for i in counted if i not in shared and is_in(i, row)) for row in table]
        gross, wrong = sum(groups, Decimal('0')), []
        for row, group in zip(table, groups):
            share = (shared_sum * group / gross).quantize(CENT, ROUND_HALF_UP) if shared_sum and gross else Decimal('0')
            printed = row.base if net else row.total
            members = sum(is_in(i, row) for i in range(len(items)))
            if abs(group - share - printed) > allowance(net, members) + (CENT if share else 0):
                wrong.append(f"{row.code}: items {group - share}, table {printed}")
        return wrong

    problems = mismatches(None)
    if problems and unmarked and sum(not mismatches(x) for x in table) == 1:
        problems = []
    strangers = {x.tax_code for x in items if x.tax_code and not any(in_bucket(x.tax_code, row) for row in table)}
    problems += [f"{x} isn't in the table" for x in sorted(strangers)]
    unread = bool(problems) and (not is_whole or _can_fill(result, table, owners, shared))
    return Buckets(not problems, '; '.join(problems), unread)


# True if the items whose VAT codes weren't read can be what the rows of the table are short of
def _can_fill(result: Items, table: list, owners: dict, shared: list) -> bool:
    known, loose = [Decimal('0')] * len(table), []
    for i in range(len(result.items)):
        if i in shared or not result.counts(i):
            continue
        rows = [n for n, row in enumerate(table) if in_bucket(result.items[owners.get(i, i)].tax_code, row)]
        if rows:
            known[rows[0]] += result.effect(i)
        else:
            loose.append(result.effect(i))
    if not loose or len(loose) > _MANY:
        return bool(loose)
    # A discount off the whole receipt is shared in proportion, an amount printed negative may be of any one row
    printed = [x.base if result.net_of_vat else x.total for x in table]
    off_all = sum((result.items[i].amount for i in shared if i in result.receipt_wide), Decimal('0'))
    off_one = sum((result.items[i].amount for i in shared if i not in result.receipt_wide), Decimal('0'))
    grossed = 1 + off_all / sum(printed) if sum(printed) else Decimal('1')
    slack = allowance(result.net_of_vat, len(result.items)) + (2 * CENT if off_all else 0)
    sums = {Decimal('0')}
    for amount in loose:
        sums |= {x + amount for x in sums}
    short = [x * grossed - y for x, y in zip(printed, known)]
    return all(any(x - slack <= y <= x + off_one + slack for y in sums) for x in short)


# True if an item of the VAT code is of the row: the code is the same, or the rate however it is printed
def in_bucket(code: str, row: TaxRow) -> bool:
    if not code:
        return False
    if code == row.code:
        return True
    try:
        return code.endswith('%') and row.rate is not None and Decimal(code[:-1].strip().replace(',', '.')) == row.rate
    except ArithmeticError:
        return False
