import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional
from jal.data_import.receipts.rows import Line, Word


# What a word of a receipt is by its shape
class Kind:
    MONEY = "money"          # 1,41  1.234,56  1,234.56
    RATE = "rate"            # a VAT rate: 23%  37,02%
    LETTER = "letter"        # a VAT code, bare or in parentheses: B  (A)  and a digit too: 0
    QUANTITY = "quantity"    # a weight or a count, never money: 0,955 or a decimal before its unit
    UNIT = "unit"            # Kg  UN  L
    WORD = "word"


@dataclass
class Token:
    text: str
    kind: str
    left: int = 0
    right: int = 0
    parenthesised: bool = False       # '(0,93)', the way some shops print a saving
    proven: Optional[str] = None      # the rate whose '%' was read as a digit: '23%' of '238'

    @property
    def rate(self) -> str:
        return self.proven or self.text


# A printed row with its place among the rows of the receipt
@dataclass
class Row:
    index: int
    line: Line
    tokens: list

    @property
    def text(self) -> str:
        return self.line.text

    @property
    def amounts(self) -> list:
        return [x for x in self.tokens if x.kind == Kind.MONEY]


# A character after an amount is '€' or what it was read as, letters after it are print that shows through the paper.
# A digit isn't allowed, or the weight '0,180' would be an amount.
_TAIL = r'[^\d]?[A-Za-z]*'
_MONEY = {',': re.compile(r'(-?\d{1,3}(?:\.\d{3})*,\d{2}|-?\d+,\d{2})' + _TAIL),
          '.': re.compile(r'(-?\d{1,3}(?:,\d{3})*\.\d{2}|-?\d+\.\d{2})' + _TAIL)}
_EITHER_MONEY = re.compile(r'(-?\d+[.,]\d{2})' + _TAIL)     # with the page's other separator: a misread one
_BARCODE_DIGITS = re.compile(r'-?(0\d|\d{8,}).*')
_GLUED = re.compile(r'(\(?[^\W\d_][^\W_]*\)?)(-?\d+[.,]\d{2}' + _TAIL + ')')      # AVEL1,70  A1,10  (I4)2,76
_THREE_DECIMALS = re.compile(r'\d+[.,]\d{3}')
_DECIMAL = re.compile(r'\d+[.,]\d{1,3}')
_UNITS = 'KG|KGS|GR|LT|LTS|ML|CL|UN|UNI|UND'
_UNIT = re.compile(_UNITS, re.I)
_SHORT_UNIT = re.compile(r'[LlGgMm]|[Kk].?')                # after a quantity of three decimals only
_GLUED_UNIT = re.compile(r'(\d+[.,]\d{1,3})(' + _UNITS + ')', re.I)
_RATE = re.compile(r'\d{1,2}(?:[.,]\d{1,2})?\s?%')
_LETTER = re.compile(r'\(?([A-Z0-9])\)?')
_CODE = re.compile(r'\(([A-Z0-9|]{2,3})\)')                 # a longer code is told from a word by its parentheses
_NUMBER_LIKE = re.compile(r'-?[\dOolIi.,]*[\d.,][\dOolIi.,]*')     # O,20  1,l6: letters read for 0 and 1
_NOISE = "€$£ _|'‚’"                              # around an amount

# '2 X 3,99', '0,204 Kg X 19.99': quantity, its unit however it was read, and price
QUANTITY_EXPRESSION = re.compile(r'(\d+(?:[.,]\d+)?)\s*([^\W\d_][^\W_]{0,2})?\s*[xX*]\s*(\d+[.,]\s?\d+)')


# The one of ',' and '.' that more amounts are printed with, a comma if there are as many
def decimal_separator(lines: list) -> str:
    words = [strip_marks(x.text) for line in lines for x in line.words]
    comma, point = (sum(bool(_MONEY[x].fullmatch(word)) for word in words) for x in ',.')
    return '.' if point > comma else ','


def to_rows(lines: list, separator: str) -> list:
    return [Row(i, line, _with_units(_joined(line.words, separator))) for i, line in enumerate(lines)]


# An amount split at its separator into two touching words, '0,' '70', becomes one token
def _joined(words: list, separator: str) -> list:
    tokens = [_tokens(x, separator) for x in words]
    joined, i = [], 0
    while i < len(words):
        pair = tokens[i] + tokens[i + 1] if i + 1 < len(words) else []
        if pair and not any(x.kind == Kind.MONEY for x in pair) and _is_split(words[i], words[i + 1], separator):
            joined.append(Token(f"{words[i].text} {words[i + 1].text}", Kind.MONEY, pair[0].left, pair[-1].right))
            i += 2
        else:
            joined += tokens[i]
            i += 1
    return joined


# The separator must be at the split, or '5' '0,29' would read as 50,29
def _is_split(first: Word, second: Word, separator: str) -> bool:
    a, b, point = digits(first.text.strip()), digits(strip_marks(second.text)), re.escape(separator)
    if not (re.fullmatch(r'-?\d+' + point, a) and re.fullmatch(r'\d{2}', b)
            or re.fullmatch(r'-?\d+', a) and re.fullmatch(point + r'\d{2}', b)):
        return False
    return not first.bbox or not second.bbox or second.left - first.right <= first.bbox[3]


# A decimal before its unit is a quantity whatever its shape: 0,50 KG  0,955 Kg  1,728 K9
def _with_units(tokens: list) -> list:
    result = list(tokens)
    for i in range(len(result) - 1):
        number, unit = result[i], result[i + 1]
        if (number.kind == Kind.QUANTITY or _DECIMAL.fullmatch(digits(strip_marks(number.text)))) and \
                (_UNIT.fullmatch(unit.text) or number.kind == Kind.QUANTITY and _SHORT_UNIT.fullmatch(unit.text)):
            result[i] = Token(number.text, Kind.QUANTITY, number.left, number.right)
            result[i + 1] = Token(unit.text, Kind.UNIT, unit.left, unit.right)
    return result


# The rows with the words of 'proven' (text as read -> rate as printed) taken for rates
def with_rates(rows: list, proven: dict) -> list:
    return [Row(row.index, row.line, [Token(x.text, Kind.RATE, x.left, x.right, proven=proven[x.text])
                                      if x.kind == Kind.WORD and x.text in proven else x for x in row.tokens])
            if row.amounts else row for row in rows]


# A word is one token, or two where a name or a VAT code is printed against its amount
def _tokens(word: Word, separator: str) -> list:
    whole = to_token(word, separator)
    glued = _GLUED.fullmatch(strip_marks(word.text)) if whole.kind == Kind.WORD else None
    if glued is None or not _is_money(glued[2], separator):
        return [whole]
    split = whole.left + (whole.right - whole.left) * len(glued[1]) // (len(glued[1]) + len(glued[2]))
    return [Token(glued[1], to_token(Word(glued[1]), separator).kind, whole.left, split),
            Token(glued[2], Kind.MONEY, split, whole.right)]


def to_token(word: Word, separator: str) -> Token:
    text = word.text
    stripped = _numeric(strip_marks(text), separator)
    bare = _bare(stripped)
    parenthesised = bare != stripped and _is_money(bare, separator)
    if _RATE.fullmatch(text):          # before money: '6,00%' would pass as an amount with a mark after it
        kind = Kind.RATE
    elif _GLUED_UNIT.fullmatch(stripped):
        kind = Kind.QUANTITY
    elif _is_money(stripped, separator) or parenthesised:
        kind = Kind.MONEY
    elif _THREE_DECIMALS.fullmatch(stripped):
        kind = Kind.QUANTITY
    elif _LETTER.fullmatch(text):
        kind = Kind.LETTER
    else:
        kind = Kind.WORD
    right = _amount_right(text, word.left, word.right) if kind == Kind.MONEY else word.right
    return Token(text, kind, word.left, right, parenthesised)


# Where the amount itself ends if more than a currency mark is printed against it: '30,00-€' is in one column with
# '69,99 €' by its last digit, and so is '2,99k'. One mark is left alone, 'e', 'E' and 't' are how '€' is read.
def _amount_right(text: str, left: int, right: int) -> int:
    after = len(text) - 1 - max((i for i, x in enumerate(text) if x.isdigit()), default=-1)
    letter = after == 1 and text[-1].isalpha() and text[-1] not in 'eEt'
    if after < 2 and not letter or after >= len(text):
        return right
    return right - (right - left) * after // len(text)


def to_amount(text: str, separator: str) -> Decimal:
    compact = _numeric(_bare(strip_marks(text).replace(' ', '')), separator)
    if match := _EITHER_MONEY.fullmatch(compact):
        return Decimal(match[1].replace(',', '.'))
    match = _MONEY[separator].fullmatch(compact)
    thousands = '.' if separator == ',' else ','
    return Decimal((match[1] if match else compact).replace(thousands, '').replace(separator, '.'))


# The separator of a quantity is a decimal one whichever it is: '2,288' is not 2288
def to_quantity(text: str) -> Decimal:
    return Decimal(digits(text.strip()).replace(',', '.'))


# The unit of a QUANTITY_EXPRESSION, 'kg' where the 'g' after a weight is misread
def to_unit(quantity: str, unit: Optional[str]) -> str:
    if not unit:
        return ''
    if _THREE_DECIMALS.fullmatch(quantity) and len(unit) == 2 and unit[0] in 'Kk':
        return 'kg'
    return unit.lower()


# Without a currency mark or a speck around it
def strip_marks(text: str) -> str:
    return text.strip().strip(_NOISE)


def _bare(text: str) -> str:
    return text[1:-1] if len(text) > 1 and text[0] == '(' and text[-1] == ')' else text


# The text with 'O' and 'l' as the digits they stand for, if the word is a number but for them
def digits(text: str) -> str:
    return re.sub('[lIi]', '1', re.sub('[Oo]', '0', text)) if _NUMBER_LIKE.fullmatch(text) else text


# ... unless the letters are noise after an amount that is whole without them: '0.27io' is 0,27
def _numeric(text: str, separator: str) -> str:
    repaired = digits(text)
    return text if repaired != text and not _is_money(repaired, separator) and _is_money(text, separator) else repaired


# The VAT letter without its parentheses
def to_letter(text: str) -> Optional[str]:
    match = _LETTER.fullmatch(text)
    return match[1] if match else None


# The VAT code that a token of a VAT table prints: a letter, or a longer code in parentheses
def to_code(token: Token) -> Optional[str]:
    if token.kind == Kind.LETTER:
        return to_letter(token.text)
    match = _CODE.fullmatch(token.text)
    return match[1] if match else None


# A code with what 1 and 0 are read as in it told as those digits: 'I1', 'II', 'I|' and '11' are one code
def folded_code(text: str) -> str:
    return ''.join('1' if x in 'Ili|!' else '0' if x in 'Oo' else x.upper() for x in text)


# A text to look for keywords in: a matrix printer's U and V, and 0 and O are read for each other
def folded(text: str) -> str:
    return text.upper().replace('U', 'V').replace('0', 'O')


def _is_money(text: str, separator: str) -> bool:
    return not _BARCODE_DIGITS.fullmatch(text) \
        and bool(_MONEY[separator].fullmatch(text) or _EITHER_MONEY.fullmatch(text))
