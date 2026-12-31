import re
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Optional
from jal.data_import.receipt import PRINTED_DAYS, parse_card

_AMOUNT = r'(\d{1,3}(?:[. ]\d{3})+|\d+)\s?,\s?(\d{2})(?!\d)'
_PURCHASE = re.compile(r'^\W*(?:C[O0]MPRA|(DEV[O0]LU[CÇ][AÃ][O0]))\W*' + _AMOUNT, re.I)
_WITHDRAWAL = re.compile(r'M[O0]NTANTE\W*' + _AMOUNT, re.I)
_CASH_MACHINE = re.compile(r'LEVANTAMENT[O0]', re.I)
# What a card terminal prints; a slip has at least two of them
_TERMINAL = re.compile(r'\b[Il]dent\s?\.?\s?TPA|TERMINAL\s?PAGAMENTO', re.I)
_CARD_MARKS = [_TERMINAL, re.compile(r'\b[Il]d\.?\s?Estab', re.I), re.compile(r'\bAUT\s?:'),
               re.compile(r'PROCESSADO\s?POR\s?SIBS', re.I), re.compile(r'\bPer\s?:?\s?\d+\s?Tr\s?:?\s?\d+', re.I)]
# What tells a receipt, which may have a slip under its items
_RECEIPT = re.compile(r'ATCUD|\bIVA\b|\bFATURA|\bRECIBO|\bNIF\b|\bCONTRIBUINTE', re.I)
_BANK = re.compile(r'^\W*(NOVO\s?BANCO|MILLENNIUM|SANTANDER|MONTEPIO|BPI|CAIXA|CR[EÉ]DITO AGR[IÍ]COLA|BANKINTER|'
                   r'ACTIVOBANK|REDUNIQ|GLOBAL PAYMENTS|MB\s?MULTIBANCO|MULTIBANCO)\b', re.I)
_DATE = re.compile(r'(?<!\d)((?:20)?\d{2})\s?[-/]\s?(\d{1,2})\s?[-/]\s?(\d{1,2})(?!\d)(.*)')
_HOUR = re.compile(r'HORA\W*(\d{1,2})\s?:\s?(\d{2})', re.I)


# What a card terminal or a cash machine has printed about one payment
@dataclass(frozen=True)
class Slip:
    amount: Decimal                       # what was paid, negative if it was given back
    is_cash: bool = False                 # money taken out of a cash machine
    shop: str = ''
    moment: Optional[datetime] = None     # None if it wasn't read
    card: str = ''                        # last digits of the card
    row: int = 0                          # the row that has the amount
    reading: int = 0                      # the recognition it was read by
    agreed: bool = False                  # True if every engine has read the amount alike


# Reads the slip on a scan of nothing else, None if the scan is of anything else. 'readings' are (engine, rows) of every
# recognition of its text, 'captured' is when it was scanned.
def find_slip(readings: list, captured: datetime) -> Optional[Slip]:
    slips = [(engine, _read(rows, captured.date(), i)) for i, (engine, rows) in enumerate(readings)]
    slips = [(engine, x) for engine, x in slips if x is not None]
    if not slips or any(_RECEIPT.search(row) for _, rows in readings for row in rows):
        return None
    amount = _most_common([x.amount for _, x in slips])
    best = next(x for _, x in slips if x.amount == amount)
    agreed = all(x.amount == amount for _, x in slips) and {x for x, _ in slips} == {x for x, _ in readings}
    return replace(best, shop=_most_common([x.shop for _, x in slips]) or '',
                   moment=_most_common([x.moment for _, x in slips]),
                   card=_most_common([x.card for _, x in slips]) or '', agreed=agreed)


# The value that most of the recognitions have, the earlier one if they are equal; None if none has any
def _most_common(values: list):
    counts = Counter(x for x in values if x)
    return counts.most_common(1)[0][0] if counts else None


def _read(rows: list, captured: date, reading: int) -> Optional[Slip]:
    is_cash = any(_CASH_MACHINE.search(x) for x in rows)
    if not is_cash and sum(any(mark.search(x) for x in rows) for mark in _CARD_MARKS) < 2:
        return None
    paid = [(i, match) for i, match in enumerate(map((_WITHDRAWAL if is_cash else _PURCHASE).search, rows)) if match]
    if len(paid) != 1:
        return None
    row, match = paid[0]
    *refund, whole, cents = match.groups()
    amount = Decimal(re.sub(r'\D', '', whole) + '.' + cents)
    return Slip(-amount if any(refund) else amount, is_cash, '' if is_cash else _shop(rows), _moment(rows, captured),
                parse_card(rows) or '', row, reading)


# The merchant is named above the terminal, below the bank if that is printed at all
def _shop(rows: list) -> str:
    end = next((i for i, x in enumerate(rows) if _TERMINAL.search(x)), 0)
    return next((x.strip() for x in rows[:end] if sum(c.isalpha() for c in x) >= 3 and not _BANK.match(x)), '')


# The date has the year first; the time follows it, with colons or without
def _moment(rows: list, captured: date) -> Optional[datetime]:
    for match in filter(None, map(_DATE.search, rows)):
        digits = re.sub(r'\D', '', match[4])[:6]
        hour = next((x[1].zfill(2) + x[2] + '00' for x in map(_HOUR.search, rows) if x), '')
        try:
            moment = datetime.strptime(f"20{match[1][-2:]}-{match[2]}-{match[3]} {hour or digits}", "%Y-%m-%d %H%M%S")
        except ValueError:
            continue
        if 0 <= (captured - moment.date()).days <= PRINTED_DAYS:
            return moment
    return None
