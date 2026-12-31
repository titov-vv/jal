import re
import logging
from datetime import datetime, time
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional
from PySide6.QtCore import QDateTime, QDate, QTime
from jal.data_import.receipt_api.receipt_api import ReceiptAPI
from jal.data_import.receipt_api.pt_at_qr import AtQr
from jal.data_import.receipts.blocks import PaperItem
from jal.data_import.receipts.reader import PaperRead
from jal.data_import.receipts.reconcile import Items, allowance
from jal.data_import.receipts.tax_table import TaxRow
from jal.data_import.receipt import ReceiptItem, LineTrust, Verdict, shop_profile, line_name, \
    discount_line, parse_vouchers, printed_moment, printed_number
from jal.data_import.receipt_slip import Slip
from jal.constants import PredefinedCategory
from jal.db.clock import local_zone

OCR_CONFIDENCE_THRESHOLD = 0.5     # provisional
CENT = Decimal('0.01')


#-----------------------------------------------------------------------------------------------------------------------
# A receipt that is already at hand (read from a file of the receipt inbox): nothing to log in to or to download
class ReceiptOffline(ReceiptAPI):
    def __init__(self, shop_name: str, date_time: QDateTime, lines: list, number: str = '',
                 total: Optional[Decimal] = None, verdict: str = '', currency: str = '',
                 paper: Optional[PaperRead] = None, card: str = ''):
        super().__init__()
        self._shop_name = shop_name
        self._date_time = date_time
        self._lines = [self._categorized(x, total is not None and total > 0) for x in lines]
        self._number = number
        self._total = total
        self._verdict = verdict
        self._currency = currency
        self._paper = paper
        self._card = card

    # A line against the receipt's own direction is money off
    @staticmethod
    def _categorized(line: dict, is_return: bool) -> dict:
        money_off = line['amount'] < 0 if is_return else line['amount'] > 0
        return {'category': PredefinedCategory.Discounts} | line if money_off else line

    # A receipt of the Portuguese fiscal QR, for the day it gives: the 'lines' given or one line of its total,
    # then the vouchers that the rows of 'paper' show as paid. Its time is the printed one, else that of a same-day
    # scan, else 00:00.
    @classmethod
    def from_at_qr(cls, at_qr: AtQr, captured_at: datetime, lines: Optional[list] = None,
                   paper: Optional[PaperRead] = None, verdict: str = Verdict.NOT_RECONCILED) -> 'ReceiptOffline':
        shop = f"NIF {at_qr.nif}"
        amount = at_qr.total if at_qr.is_return else -at_qr.total
        day = at_qr.date
        text = paper.texts if paper is not None else []
        printed = printed_moment(text, day)
        if printed is not None and printed[1] is not None:
            moment = printed[1]
        elif captured_at.date() == day:
            moment = captured_at.time()
        else:
            moment = time(0, 0)
        date_time = QDateTime(QDate(day.year, day.month, day.day),
                              QTime(moment.hour, moment.minute, moment.second), local_zone())
        vouchers = voucher_lines(text, at_qr.nif, at_qr.total, Decimal('1') if at_qr.is_return else Decimal('-1'))
        # A scan that shows the payments alone has the voucher read as an item too
        paid = [(x['name'], abs(x['amount'])) for x in vouchers]
        lines = [x for x in lines or [] if (x['name'], abs(x['amount'])) not in paid]
        lines = (lines or [{'name': shop, 'amount': amount}]) + vouchers
        return cls(shop, date_time, lines, at_qr.number, amount + sum(x['amount'] for x in vouchers), verdict,
                   paper=paper)

    # A scan without a fiscal code: only what is read off it, at the time printed on it or else of the scan. The lines
    # have a total to add up to if it proves them.
    @classmethod
    def unverified(cls, captured_at: datetime, lines: list, paper: PaperRead) -> 'ReceiptOffline':
        moment = captured_at
        printed = printed_moment(paper.texts, captured=moment.date())
        if printed is not None and (printed[1] is not None or printed[0] != moment.date()):
            moment = datetime.combine(printed[0], printed[1] or time(0, 0))
        date_time = QDateTime(QDate(moment.year, moment.month, moment.day),
                              QTime(moment.hour, moment.minute, moment.second), local_zone())
        return cls(paper.shop_name, date_time, lines, printed_number(paper.texts),
                   -paper.total if paper.proven else None, Verdict.PRINTED if paper.proven else Verdict.NO_CODE,
                   paper=paper)

    # A slip is one line of what was paid; that of a cash machine is no spending and has no lines
    @classmethod
    def from_slip(cls, slip: Slip, captured_at: datetime, paper: PaperRead) -> 'ReceiptOffline':
        moment = slip.moment or captured_at
        date_time = QDateTime(QDate(moment.year, moment.month, moment.day),
                              QTime(moment.hour, moment.minute, moment.second), local_zone())
        line = {'name': slip.shop, 'amount': -slip.amount, 'source': (slip.row,),
                'trust': LineTrust.READ if slip.agreed else LineTrust.UNRELIABLE}
        return cls(slip.shop, date_time, [] if slip.is_cash else [line], '', -slip.amount,
                   Verdict.CASH if slip.is_cash else Verdict.SLIP, paper=paper, card=slip.card)

    def activate_session(self) -> bool:
        return True

    def query_slip(self):
        self.slip_load_ok.emit()

    def slip_lines(self) -> list:
        return [dict(x) for x in self._lines]

    def shop_name(self) -> str:
        return self._shop_name

    def datetime(self) -> QDateTime:
        return QDateTime(self._date_time)

    def number(self) -> str:
        return self._number

    def total(self) -> Optional[Decimal]:
        return self._total

    def verdict(self) -> str:
        return self._verdict

    def currency(self) -> str:
        return self._currency

    def card(self) -> str:
        return self._card

    def paper(self) -> Optional[PaperRead]:
        return self._paper


# ----------------------------------------------------------------------------------------------------------------------
# Discount lines of the payments by voucher that the shop profile of 'nif' finds in the receipt's text;
# a voucher that can't be trusted is left out, to be added by hand
def voucher_lines(text: list, nif: str, total: Optional[Decimal], sign: Decimal) -> list:
    profile = shop_profile(nif) if nif else None
    if profile is None:
        return []
    vouchers, problems = parse_vouchers(text, profile.VoucherLabel, total)
    if problems:
        logging.warning(ReceiptAPI.tr("Receipt voucher can't be read, add it by hand") + f" ({profile.name}): "
                        + "; ".join(problems))
    return [discount_line(label, amount, sign) for label, amount in vouchers]


# ----------------------------------------------------------------------------------------------------------------------
# Returns (lines, proven) of the items of a paper receipt; 'at_qr' is None without a fiscal code. Items that the code
# or the printed total proves are what was paid, any others are loaded as read, for the user to check.
def paper_lines(paper: PaperRead, at_qr: Optional[AtQr]) -> tuple:
    sign = Decimal('1') if at_qr is not None and at_qr.is_return else Decimal('-1')
    if paper.proven:
        lines, problems = proven_lines(paper, at_qr.total if at_qr is not None else paper.total, sign)
        if not problems:
            return lines, True
        logging.warning(ReceiptAPI.tr("Receipt items don't add up, check the lines")
                        + f" ({paper.shop_name}): " + "; ".join(problems))
    reliable = at_qr is not None
    items = read_items(paper.items.items, at_qr.nif if at_qr is not None else '')
    lines = lines_as_read(items, sign, reliable)
    if reliable:
        lines = vat_added(lines, items, paper.tax_table, at_qr, sign)
    return lines, False


# Lines of the items as they count in the total, and what doesn't add up in them. Items that are priced net of VAT get
# it added.
def proven_lines(paper: PaperRead, expected: Decimal, sign: Decimal) -> tuple:
    problems = []
    paid, discounts = counted_items(paper.items)
    if paper.items.net_of_vat:
        paid = with_vat(paid, paper.tax_table, problems)
    total = sum((x for _, x in paid), Decimal('0')) - sum((x for _, x, _ in discounts), Decimal('0'))
    if total != expected:
        problems.append(f"total: items {total}, receipt {expected}")
    lines = [_sourced({'name': line_name(x), 'amount': sign * amount}, x.source_lines) for x, amount in paid]
    lines += [_sourced(discount_line(label, amount, sign), source) for label, amount, source in discounts]
    return [dict(x, trust=LineTrust.PROVEN) for x in lines], problems


# True if 'total' of that many lines is the QR's base and not its total: the receipt is priced net of VAT
def is_net_of_vat(total: Decimal, lines: int, at_qr: AtQr) -> bool:
    base = at_qr.total - at_qr.tax_total
    return bool(at_qr.tax_total) and total != at_qr.total and abs(total - base) <= allowance(True, lines)


# The line with the rows of the scan it was read from, where they are known
def _sourced(line: dict, source_lines: tuple) -> dict:
    return dict(line, source=tuple(source_lines)) if source_lines else line


# Paper items that make a line when loaded as read: a shop profile leaves out the discounts under an item where they
# are already in its price
def read_items(paper_items: list, nif: str) -> list:
    profile = shop_profile(nif) if nif else None
    in_price = profile is not None and not profile.discounts_netted
    return [x for x in paper_items if x.role == PaperItem.ITEM
            or (x.role == PaperItem.DISCOUNT and not (in_price and x.scope == PaperItem.UNDER_ITEM))]


# Lines as they were read, nothing folded: an item is spent (money back if printed negative), a discount is a
# line of its own, an item whose amount wasn't read is marked so. A line is trusted if another reading has it too; if
# there is no other then by how well it was read, and 'reliable' is False for a scan without a usable fiscal code.
def lines_as_read(items: list, sign: Decimal, reliable: bool) -> list:
    lines = []
    for x in items:
        if x.role == PaperItem.ITEM:
            amount = -x.amount if x.negative else x.amount
            line = {'name': line_name(_receipt_item(x)), 'amount': sign * amount}
        else:
            line = discount_line(x.text, x.amount, sign)
        if x.source == PaperItem.UNREAD:
            trust = LineTrust.MISSING
        elif x.agreed or x.agreed is None and reliable and x.confidence is not None \
                and x.confidence >= OCR_CONFIDENCE_THRESHOLD:
            trust = LineTrust.READ
        else:
            trust = LineTrust.UNRELIABLE
        lines.append(dict(_sourced(line, x.rows), trust=trust))
    return lines


# 'lines' read off a receipt priced net of VAT (they give the QR's base, not its total) with the VAT added, so they
# add up to what was paid; the lines as given if they aren't net or their VAT can't be told. A document of one VAT
# bucket takes the QR's own tax to its base, any other needs the VAT table and every line's row in it.
def vat_added(lines: list, items: list, tax_table: list, at_qr: AtQr, sign: Decimal) -> list:
    paid = [(_receipt_item(x), sign * line['amount']) for x, line in zip(items, lines)]
    if not is_net_of_vat(sum((amount for _, amount in paid), Decimal('0')), len(paid), at_qr):
        return lines
    buckets = at_qr.tax_lines
    if len(buckets) == 1 and buckets[0] == (at_qr.total - at_qr.tax_total, at_qr.tax_total):
        base, tax = buckets[0]
        tax_table = [TaxRow('', tax / base * 100, base, tax)]
    problems = []
    paid = with_vat(paid, tax_table, problems)
    if problems or sum((amount for _, amount in paid), Decimal('0')) != at_qr.total:
        logging.debug(f"Receipt lines look net of VAT, but it can't be added: {'; '.join(problems)}")
        return lines
    logging.info(ReceiptAPI.tr("The receipt is priced net of VAT: the VAT was added to its lines"))
    return [dict(line, amount=sign * amount) for line, (_, amount) in zip(lines, paid)]


def _receipt_item(x: PaperItem) -> ReceiptItem:
    return ReceiptItem(name=x.text, amount=x.amount, vat=x.tax_code, qty=x.quantity, price=x.unit_price,
                       department=x.department, source_lines=x.rows)


_ROW_AMOUNT = re.compile(r'^(?P<name>.*?\S)\s+(?P<minus>-\s?)?(?P<amount>\d+[.,]\d\d)\s*(?:€|EUR|[A-Z])?\s*$')


# A line of one printed row that was read as no item, made on the user's word: the amount the row ends with,
# or a line marked as having none. 'sign' is the receipt's items' one.
def line_of_row(text: str, sign: Decimal) -> dict:
    match = _ROW_AMOUNT.match(text)
    if match is None:
        return {'name': text.strip(), 'amount': Decimal('0'), 'trust': LineTrust.MISSING}
    amount = Decimal(match['amount'].replace(',', '.'))
    return {'name': match['name'].strip(), 'amount': sign * (-amount if match['minus'] else amount),
            'trust': LineTrust.UNRELIABLE}


# (item, amount paid) pairs and receipt-wide discounts as (label, amount, source rows), by what every item adds to the
# total: a discount printed under an item is folded into it, one off the whole receipt is a discount of its own, one
# that is in the prices already is left out
def counted_items(items: Items) -> tuple:
    paid, discounts = [], []
    for i, x in enumerate(items.items):
        if x.role == PaperItem.ITEM:
            paid.append([_receipt_item(x), items.effect(i)])
        elif items.counts(i):
            if x.scope == PaperItem.RECEIPT or not paid:
                discounts.append((x.text, x.amount, x.rows))
            else:
                paid[-1][0].discounts.append((x.text, x.amount))
                paid[-1][0].source_lines += x.rows
                paid[-1][1] -= x.amount
    return [tuple(x) for x in paid], discounts


# (item, amount) pairs of 'paid' with each item's VAT added at the rate of its VAT table row; a row's rounding cents
# go to its largest item, so every row adds up to its base + tax. A row's items may miss its base by the allowance().
# A table of one row holds every item, whatever its VAT code was read as.
def with_vat(paid: list, table: list, problems: list) -> list:
    members = [[] for _ in table]
    for i, (x, _) in enumerate(paid):
        row = 0 if len(table) == 1 else vat_row(x.vat, table)
        if row is None:
            problems.append(f"net of VAT: no VAT table row for '{x.name}' of VAT '{x.vat}'")
            return paid
        members[row].append(i)
    result = list(paid)
    for row, items in zip(table, members):
        if row.rate is None or row.base is None or row.tax is None:
            problems.append(f"net of VAT: VAT {row.code} has no rate, base or tax")
            continue
        base = sum((paid[i][1] for i in items), Decimal('0'))
        if abs(base - row.base) > allowance(True, len(items)):
            problems.append(f"net of VAT: VAT {row.code} items {base}, table base {row.base}")
            continue
        vat = {i: (paid[i][1] * row.rate / 100).quantize(CENT, rounding=ROUND_HALF_UP) for i in items}
        rest = row.tax - sum(vat.values(), Decimal('0'))
        if abs(rest) > CENT * len(items) / 2:
            problems.append(f"net of VAT: VAT {row.code} items' tax {row.tax - rest}, table {row.tax}")
            continue
        if items:
            vat[max(items, key=lambda i: paid[i][1])] += rest + row.base - base
        for i in items:
            result[i] = (paid[i][0], paid[i][1] + vat[i])
    return result


# Index of the VAT table row of an item's VAT code: the same code, or else the same rate ('6%' is row '6,00%');
# None if there is no such row or more than one
def vat_row(code: str, table: list) -> Optional[int]:
    rows = [i for i, x in enumerate(table) if x.code == code]
    if not rows and (match := re.fullmatch(r'\s*(\d+(?:[.,]\d+)?)\s*%\s*', code)):
        rate = Decimal(match[1].replace(',', '.'))
        rows = [i for i, x in enumerate(table) if x.rate == rate]
    return rows[0] if len(rows) == 1 else None
