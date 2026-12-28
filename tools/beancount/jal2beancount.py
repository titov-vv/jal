#!/usr/bin/env python3
# Converts the CSV files that JAL writes (Export -> CSV files) into one Beancount ledger. See README.md beside it.
import argparse
import csv
import os
import re
import sys
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext

MARK = ";; Made by jal2beancount.py"
# The columns of each file that are read here
FILES = {
    'accounts.csv': ['account_id', 'name', 'number', 'type', 'currency'],
    'assets.csv': ['asset_id', 'type', 'symbol', 'name', 'isin'],
    'movements.csv': ['operation_id', 'time', 'operation', 'subtype', 'account_id', 'book', 'asset_id', 'quantity',
                      'value', 'currency', 'peer', 'category', 'tag', 'number', 'note'],
    'lot_changes.csv': ['operation_id', 'time', 'operation', 'account_id', 'asset_id', 'lot_id', 'acquired',
                        'quantity', 'unit_cost', 'currency'],
    'open_lots.csv': ['moment', 'time', 'account_id', 'asset_id', 'lot_id', 'acquired', 'quantity', 'unit_cost',
                      'currency'],
    'balances.csv': ['moment', 'time', 'account_id', 'asset_id', 'quantity', 'currency']
}
TRANSIT, OPENING, ROUNDING = 'Equity:Transit', 'Equity:Opening-Balances', 'Equity:Rounding'
RESERVED = ('TRUE', 'FALSE', 'NULL')      # words of the Beancount syntax
MAX_COMMODITY = 24                        # the limit of Beancount 2
# Beancount calculates with 28 digits, longer numbers would leave crumbs
QUANTITY_DECIMALS = 15
MONEY_DECIMALS = 18
DEFAULT_DECIMALS = 7                      # goes with the default tolerance that is written into the ledger
SUSPICIOUS = Decimal('1')                 # rounding of one operation that is worth a look, in units of its currency


class ConversionError(Exception):
    pass


def load(folder: str) -> dict:
    data = {}
    for name, columns in FILES.items():
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            raise ConversionError(f"There is no {name} in {folder}")
        with open(path, encoding='utf-8-sig', newline='') as csv_file:
            reader = csv.DictReader(csv_file)
            missing = [x for x in columns if x not in (reader.fieldnames or [])]
            if missing:
                raise ConversionError(f"{name} has no column: {', '.join(missing)}")
            data[name] = list(reader)
    return data


# ----------------------------------------------------------------------------------------------------------------------
# Texts of Beancount
def quoted(text: str) -> str:
    text = ' '.join(text.split()).replace('\\', '\\\\').replace('"', '\\"')
    return f'"{text}"'


def number(value: Decimal) -> str:
    return format(value.normalize(), 'f') if value else '0'


def rounded(value: Decimal, decimals: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-decimals))


# One component of an account name: letters, digits and dashes that start with a capital letter or a digit
def component(text: str) -> str:
    text = unicodedata.normalize('NFC', text)
    text = ''.join(x if unicodedata.category(x) in ('Lu', 'Ll', 'Lt', 'Lm', 'Lo', 'Nd') else '-' for x in text)
    text = re.sub('-+', '-', text).strip('-')
    if not text:
        return 'X'
    first = text[0].upper()
    if len(first) == 1 and unicodedata.category(first) in ('Lu', 'Nd'):
        return first + text[1:]
    return 'X-' + text


def commodity(symbol: str) -> str:
    name = re.sub(r"[^A-Z0-9'._-]+", '-', symbol.upper()).strip("'._-")
    if name and not name[0].isalpha():
        name = 'X' + name
    return name[:MAX_COMMODITY].rstrip("'._-")


# {id: name} with the id added to every name that several ids would share
def unique(names: dict, limit: int = None) -> dict:
    owners = defaultdict(list)
    for item, name in names.items():
        owners[name].append(item)
    result, taken = {}, {x for x, items in owners.items() if len(items) == 1}
    for name, items in owners.items():
        for item in items:
            candidate = name
            if len(items) > 1:
                candidate = f"{name[:limit - len(item) - 1] if limit else name}-{item}"
                while candidate in taken:
                    candidate += '-' + item
                taken.add(candidate)
            result[item] = candidate
    return result


# ----------------------------------------------------------------------------------------------------------------------
# What the postings of a transaction add up to in every currency
class Totals:
    def __init__(self):
        self._total = defaultdict(Decimal)
        self._decimals = {}

    def add_lot(self, currency: str, cost: Decimal):
        self._total[currency] += cost

    # Beancount accepts a difference of a half of the last digit of the shortest amount, if amounts have a fraction
    def add_money(self, currency: str, amount: Decimal):
        self._total[currency] += amount
        decimals = -amount.normalize().as_tuple().exponent
        if amount and decimals > 0:
            self._decimals[currency] = min(decimals, self._decimals.get(currency, decimals))

    def all(self) -> list:
        return [(x, rounded(total, MONEY_DECIMALS)) for x, total in self._total.items()]

    # What Beancount would not accept as a difference
    def out_of_balance(self) -> list:
        totals = [(x, rounded(total, self._decimals.get(x, DEFAULT_DECIMALS))) for x, total in self._total.items()]
        return [x for x in totals if x[1]]


# ----------------------------------------------------------------------------------------------------------------------
class Converter:
    def __init__(self, data: dict):
        self._data = data
        self._accounts = {x['account_id']: x for x in data['accounts.csv']}
        self._account_names = unique({x: f"Assets:{component(a['type'])}:{component(a['name'])}"
                                      for x, a in self._accounts.items()})
        self._assets = {x['asset_id']: x for x in data['assets.csv']}
        self._commodities = self._name_commodities()
        self._currency_ids = {x['symbol']: x['asset_id'] for x in data['assets.csv'] if x['type'] == 'money'}
        self._opened = {}                      # {account: date of its first use}
        self._used = set()                     # (account id, asset id) of everything that was held
        self._held = defaultdict(Decimal)      # exact quantity of every lot and amount of money
        self._lines = []
        self._last_date = date.min
        self.transactions = 0
        self.rounding = defaultdict(Decimal)   # {commodity: total}
        self.warnings = []

    # A currency keeps its code, an asset with the same symbol gets its id
    def _name_commodities(self) -> dict:
        names = {}
        for asset_id, asset in self._assets.items():
            name = commodity(asset['symbol'])
            names[asset_id] = f"ASSET-{asset_id}" if not name or name in RESERVED else name
        money = {k: v for k, v in names.items() if self._assets[k]['type'] == 'money'}
        others = {k: v for k, v in names.items() if k not in money}
        for asset_id, name in others.items():
            if name in money.values():
                others[asset_id] = f"{name[:MAX_COMMODITY - len(asset_id) - 1]}-{asset_id}"
        return unique({**money, **others}, MAX_COMMODITY)

    def _currency(self, symbol: str) -> str:
        return self._commodities[self._currency_ids[symbol]]

    def convert(self) -> str:
        self._opening()
        for operation_ids, time, movements, lots in self._operations():
            self._transaction(operation_ids, time, movements, lots)
        self._check_end()
        return '\n'.join(self._header() + self._lines) + '\n'

    # ------------------------------------------------------------------------------------------------------------------
    # Legs of an operation that happened at different moments are different transactions. Lots that moved without
    # a posting of the ledger, as it was rounded to zero, go before the next operation that has one.
    def _operations(self) -> list:
        movements, lots = defaultdict(list), defaultdict(list)
        for row in self._data['movements.csv']:
            movements[(row['operation_id'], row['time'])].append(row)
        waiting, before = [], {}
        for row in self._data['lot_changes.csv']:
            key = (row['operation_id'], row['time'])
            if key not in lots and key not in movements:
                waiting.append(key)
            elif key in movements and waiting:
                before.setdefault(key, []).extend(waiting)
                waiting = []
            lots[key].append(row)
        order = []
        for key in movements:
            order += before.get(key, []) + [key]
        order += waiting
        return [([y[0] for y in x], x[0][1], [m for y in x for m in movements.get(y, [])],
                 [z for y in x for z in lots.get(y, [])]) for x in self._merge_interlocked(order, lots)]

    @staticmethod
    def _lot_key(row: dict) -> tuple:
        return row['account_id'], row['asset_id'], row['lot_id'], row['acquired'], row['unit_cost']

    # Operations of one second may take lots of each other: JAL processes all of them first and their fees after that.
    # Whole operations can't be put in any order then and make one transaction. Returns lists of keys.
    def _merge_interlocked(self, order: list, lots: dict) -> list:
        position = {x: i for i, x in enumerate(order)}
        opened = {self._lot_key(x): -1 for x in self._data['open_lots.csv'] if x['moment'] == 'start'}
        for row in self._data['lot_changes.csv']:
            opened.setdefault(self._lot_key(row), position[(row['operation_id'], row['time'])])
        merged, end = [], -1
        for i, key in enumerate(order):
            if i <= end:
                merged[-1].append(key)
            else:
                merged.append([key])
            end = max([end, i] + [opened[self._lot_key(x)] for x in lots.get(key, [])])
        return merged

    # JAL processes operations in the order of its own; a time of day and a day without it may put dates out of it
    def _date(self, time: str) -> date:
        self._last_date = max(self._last_date, date.fromisoformat(time[:10]))
        return self._last_date

    def _use(self, account: str, day: date) -> str:
        self._opened.setdefault(account, day)
        return account

    def _asset_account(self, account_id: str, asset_id: str, day: date) -> str:
        self._used.add((account_id, asset_id))
        return self._use(self._account_names[account_id], day)

    def _lot(self, row: dict, opens: bool) -> str:
        if not opens:
            return f'{{"lot-{row["lot_id"]}"}}'
        cost = f"{row['unit_cost']} {self._currency(row['currency'])}"
        return f'{{{cost}, {row["acquired"][:10]}, "lot-{row["lot_id"]}"}}'

    # The change to write for something held: cut to 'decimals' in such a way that the cuts don't add up
    def _change(self, key: tuple, change: Decimal, decimals: int) -> Decimal:
        before = self._held[key]
        self._held[key] = before + change
        return rounded(before + change, decimals) - rounded(before, decimals)

    # A posting of every lot that was changed and what they add to the balance of the transaction. Changes of one lot at
    # one cost are put together: Beancount can't reduce a lot by the transaction that opens it.
    def _lot_postings(self, rows: list, day: date, totals: Totals) -> list:
        lots = {}
        for row in rows:
            key = self._lot_key(row)
            lots.setdefault(key, [row, Decimal('0')])
            lots[key][1] += Decimal(row['quantity'])
        postings = []
        for key, (row, change) in lots.items():
            before = rounded(self._held[key], QUANTITY_DECIMALS)
            quantity = self._change(key, change, QUANTITY_DECIMALS)
            if not quantity:
                continue
            opens = not before or (before > 0) == (quantity > 0)
            account = self._asset_account(row['account_id'], row['asset_id'], day)
            units = f"{number(quantity)} {self._commodities[row['asset_id']]}"
            postings.append(f"  {account}  {units} {self._lot(row, opens)}")
            totals.add_lot(self._currency(row['currency']), quantity * Decimal(row['unit_cost']))
        return postings

    # ------------------------------------------------------------------------------------------------------------------
    # What was held before the period
    def _opening(self):
        accounts = defaultdict(lambda: ([], []))
        starts = {x['time'][:10] for name in ('balances.csv', 'open_lots.csv')
                  for x in self._data[name] if x['moment'] == 'start'}
        for row in self._data['balances.csv']:
            if row['moment'] == 'start' and self._is_money(row):
                accounts[row['account_id']][0].append(row)
        for row in self._data['open_lots.csv']:
            if row['moment'] == 'start':
                accounts[row['account_id']][1].append(row)
        for account_id, (money, lots) in accounts.items():
            day = self._date((date.fromisoformat(min(starts)) - timedelta(days=1)).isoformat())
            totals = Totals()
            postings = []
            for row in money:
                currency = self._commodities[row['asset_id']]
                amount = self._change((account_id, row['asset_id']), Decimal(row['quantity']), MONEY_DECIMALS)
                account = self._asset_account(account_id, row['asset_id'], day)
                postings.append(f"  {account}  {number(amount)} {currency}")
                totals.add_money(currency, amount)
            postings += self._lot_postings(lots, day, totals)
            for currency, total in totals.all():
                if total:
                    postings.append(f"  {self._use(OPENING, day)}  {number(-total)} {currency}")
            self._write(day, '', "Opening balance", [], postings)

    def _is_money(self, row: dict) -> bool:
        return row['asset_id'] == self._currency_ids[row['currency']]

    # ------------------------------------------------------------------------------------------------------------------
    def _transaction(self, operation_ids: list, time: str, movements: list, lots: list):
        day = self._date(time)
        first = (movements or lots)[0]
        totals = Totals()
        notes = [x['note'] for x in movements if x['book'] not in ('income', 'spending') and x['note']]
        name = (first.get('subtype') or first['operation']).replace('_', ' ')
        narration = notes[0] if notes else name
        postings = []
        for row in movements:
            if row['book'] != 'asset':
                postings += self._posting(row, day, narration, totals)
        postings += self._lot_postings(lots, day, totals)
        for currency, total in totals.out_of_balance():
            postings.append(f"  {self._use(ROUNDING, day)}  {number(-total)} {currency}")
            self.rounding[currency] -= total
            if abs(total) > SUSPICIOUS:
                self.warnings.append(f"Operation {', '.join(operation_ids)} of {time} is out of balance: "
                                     f"{number(total)} {currency}")
        if not postings:
            return
        metadata = [('jal-id', ', '.join(operation_ids)), ('operation', first['operation']),
                    ('subtype', first.get('subtype')), ('time', time if time != day.isoformat() else ''),
                    ('number', first.get('number'))]
        payee = next((x['peer'] for x in movements if x['peer']), '')
        self._write(day, payee, narration, metadata, postings)

    # A movement of anything but an asset. An asset that is on its way between accounts is shown at its cost.
    def _posting(self, row: dict, day: date, narration: str, totals: Totals) -> list:
        currency = self._currency(row['currency'])
        if not Decimal(row['value']):    # an asset that arrived at no cost
            return []
        amount = rounded(Decimal(row['value']), MONEY_DECIMALS)
        if row['book'] == 'money':
            amount = self._change((row['account_id'], row['asset_id']), Decimal(row['value']), MONEY_DECIMALS)
            account = self._asset_account(row['account_id'], row['asset_id'], day)
        elif row['book'] in ('income', 'spending'):
            root = 'Income' if row['book'] == 'income' else 'Expenses'
            path = ':'.join(component(x) for x in row['category'].split('/')) if row['category'] else 'Other'
            account = self._use(f"{root}:{path}", day)
        elif row['book'] in ('transit', 'opening'):
            account = self._use(TRANSIT if row['book'] == 'transit' else OPENING, day)
        else:
            raise ConversionError(f"Unknown book '{row['book']}' in movements.csv")
        totals.add_money(currency, amount)
        lines = [f"  {account}  {number(amount)} {currency}"]
        if row['tag']:
            lines.append(f"    tag: {quoted(row['tag'])}")
        if row['note'] and row['note'] != narration:
            lines.append(f"    note: {quoted(row['note'])}")
        return lines

    def _write(self, day: date, payee: str, narration: str, metadata: list, postings: list):
        self._lines.append(f"{day} * " + (f"{quoted(payee)} " if payee else '') + quoted(narration))
        self._lines += [f"  {k}: {quoted(v)}" for k, v in metadata if v]
        self._lines += postings + ['']
        self.transactions += 1

    # ------------------------------------------------------------------------------------------------------------------
    # Beancount has to come to what JAL held at the end of the period, or 'bean-check' reports an error. Quantities of
    # assets are taken from the lots: balances.csv has them rounded to the precision of the account.
    def _check_end(self):
        held = {x: Decimal('0') for x in self._used}
        ends = [x['time'][:10] for name in ('balances.csv', 'open_lots.csv')
                for x in self._data[name] if x['moment'] == 'end']
        for row in self._data['balances.csv']:
            if row['moment'] == 'end' and self._is_money(row):
                held[(row['account_id'], row['asset_id'])] = rounded(Decimal(row['quantity']), MONEY_DECIMALS)
        for row in self._data['open_lots.csv']:
            if row['moment'] == 'end':
                key = (row['account_id'], row['asset_id'])
                held[key] = held.get(key, Decimal('0')) + rounded(Decimal(row['quantity']), QUANTITY_DECIMALS)
        if not held:
            return
        last = self._date(max(ends) if ends else self._last_date.isoformat())
        for (account_id, asset_id), quantity in sorted(held.items(), key=lambda x: (int(x[0][0]), int(x[0][1]))):
            account = self._use(self._account_names[account_id], last)
            # An assertion holds for the beginning of its day
            self._lines.append(f"{last + timedelta(days=1)} balance {account}  {number(quantity)} "
                               f"{self._commodities[asset_id]}")

    def _header(self) -> list:
        first = min(self._opened.values(), default=date(1970, 1, 1))
        used = {x[1] for x in self._used} | {self._currency_ids[x['currency']] for x in self._accounts.values()
                                             if x['currency'] in self._currency_ids}
        lines = [MARK, 'option "title" "JAL"', 'option "inferred_tolerance_default" "*:0.0000001"']
        lines += [f'option "operating_currency" "{self._currency(x)}"' for x in
                  sorted({x['currency'] for x in self._accounts.values()} & set(self._currency_ids))] + ['']
        for asset_id in sorted(used, key=int):
            asset = self._assets[asset_id]
            lines.append(f"{first} commodity {self._commodities[asset_id]}")
            lines += [f"  {k}: {quoted(asset[v])}" for k, v in
                      (('name', 'name'), ('symbol', 'symbol'), ('type', 'type'), ('isin', 'isin')) if asset[v]]
        lines.append('')
        details = {self._account_names[x]: a for x, a in self._accounts.items()}
        for account, day in sorted(self._opened.items()):
            lines.append(f"{day} open {account}")
            if account in details:
                lines += [f"  {k}: {quoted(details[account][k])}" for k in ('name', 'number') if details[account][k]]
        return lines + ['']


# ----------------------------------------------------------------------------------------------------------------------
def main(arguments=None) -> int:
    parser = argparse.ArgumentParser(description="Converts CSV files exported by JAL into a Beancount ledger")
    parser.add_argument('folder', help="the folder JAL exported the CSV files to")
    parser.add_argument('-o', '--output', help="the file to write, jal.beancount in the same folder by default")
    options = parser.parse_args(arguments)
    output = options.output or os.path.join(options.folder, 'jal.beancount')
    try:
        if os.path.exists(output):
            with open(output, encoding='utf-8', errors='replace') as old:
                if not old.readline().startswith(MARK):
                    raise ConversionError(f"{output} was not made by this script, it is left as it is")
        with localcontext() as context:
            context.prec = 60   # nothing is cut but what is cut on purpose
            converter = Converter(load(options.folder))
            text = converter.convert()
        with open(output, 'w', encoding='utf-8') as ledger:
            ledger.write(text)
    except (ConversionError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    for warning in converter.warnings:
        print("Warning:", warning, file=sys.stderr)
    print(f"{output}: {converter.transactions} transactions")
    for currency, total in sorted(converter.rounding.items()):
        print(f"  rounding: {total:.4f} {currency}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
