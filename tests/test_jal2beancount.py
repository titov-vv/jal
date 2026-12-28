# The script that turns the CSV files of JAL into a Beancount ledger. Beancount isn't needed: what it would check is
# checked here by a small reader of the result, and by 'bean-check' too if there is one on the PATH.
import importlib.util
import os
import re
import shutil
import subprocess
from collections import defaultdict
from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_taxes
from tests.helpers import create_actions, create_quotes, create_swaps, create_trades
from tests.test_lot_decisions import lots, USD_ACC, EUR_ACC, A, B, S, T, T0, T1, T2, T3, T4
from tests.test_csv_export import every_operation, tax_history, periods_of_history, DAY
from jal.constants import PredefinedCategory
from jal.data_export.csv_export import CsvExport
from jal.db.account import JalAccount
from jal.db.ledger import Ledger

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, 'tools', 'beancount', 'jal2beancount.py')
_spec = importlib.util.spec_from_file_location('jal2beancount', SCRIPT)
jal2beancount = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(jal2beancount)

POSTING = re.compile(r'^  ([\w:-]+)  (-?[\d.]+) ([A-Z][A-Z0-9\'._-]*)'
                     r'(?: \{(?:([\d.]+) ([A-Z]+), (\d{4}-\d\d-\d\d), )?"(lot-\d+)"\})?$')
BALANCE = re.compile(r'^(\S+) balance (\S+)  (-?[\d.]+) (\S+)$')


# Follows the rules of Beancount: a transaction sums to zero at cost, a lot is reduced by its label only if it was there
# before the transaction, an account is opened before its use, assertions hold. Returns the number of assertions.
def _check(text: str) -> int:
    held = defaultdict(Decimal)      # {(account, commodity): quantity}
    inventory = {}                   # {(account, commodity, label): [quantity, cost, currency]}
    opened, assertions, dates = set(), 0, []
    for block in text.split('\n\n'):
        lines = block.split('\n')
        opened |= {x.split()[2] for x in lines if re.match(r'^\S+ open ', x)}
        if re.match(r'^\S+ \* ', lines[0]):
            dates.append(lines[0][:10])
            weights, before = defaultdict(Decimal), {k: v[0] for k, v in inventory.items()}
            postings = [x for x in lines[1:] if re.match(r'^  [A-Z]', x)]
            assert postings
            for line in postings:
                account, quantity, commodity, cost, currency, _, label = POSTING.match(line).groups()
                quantity = Decimal(quantity)
                assert account in opened and quantity
                held[(account, commodity)] += quantity
                if label is None:
                    weights[commodity] += quantity
                    continue
                lot = (account, commodity, label)
                if cost is None:
                    assert abs(quantity) <= abs(before[lot]) and quantity * before[lot] < 0, line
                    inventory[lot][0] += quantity
                else:
                    assert lot not in inventory or not inventory[lot][0], line
                    inventory[lot] = [quantity, Decimal(cost), currency]
                weights[inventory[lot][2]] += quantity * inventory[lot][1]
            assert all(abs(x) < Decimal('0.005') for x in weights.values()), block
        for line in lines:
            if BALANCE.match(line):
                day, account, quantity, commodity = BALANCE.match(line).groups()
                assert held[(account, commodity)] == Decimal(quantity), line
                assert day > max(dates, default='')
                assertions += 1
    assert dates == sorted(dates)
    return assertions


def _convert(tmp_path, accounts, begin, end) -> str:
    folder = tmp_path / f"csv_{len(os.listdir(tmp_path))}"
    folder.mkdir()
    CsvExport(accounts, begin, end).save(str(folder))
    assert jal2beancount.main([str(folder)]) == 0
    result = folder / 'jal.beancount'
    if shutil.which('bean-check'):
        checked = subprocess.run(['bean-check', str(result)], capture_output=True, text=True)
        assert checked.returncode == 0, checked.stderr
    return result.read_text(encoding='utf-8')


# ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("accounts", [[USD_ACC, EUR_ACC], [USD_ACC], [EUR_ACC]])
@pytest.mark.parametrize("begin, end", [(T0, T4), (T1 + DAY, T2), (T2 + DAY, T3), (T3 + DAY, T4 + DAY),
                                        (T4 + DAY, T4 + 2 * DAY)])
def test_every_operation(every_operation, tmp_path, accounts, begin, end):
    assert _check(_convert(tmp_path, accounts, begin, end)) > 0


def test_nothing_to_convert(lots, tmp_path):
    Ledger().rebuild(from_timestamp=0)
    assert _check(_convert(tmp_path, [USD_ACC], T0 - 2 * DAY, T0 - DAY)) == 0


def test_tax_history(tax_history, tmp_path):
    accounts = [x.id() for x in JalAccount.get_all_accounts(min_status=0, include_hidden=True)]
    for begin, end in periods_of_history():
        assert _check(_convert(tmp_path, accounts, begin, end)) > 0


def test_trade(lots, tmp_path):
    create_trades(USD_ACC, [(T2, T2, A, -4, 150, 2, 'sell "A"')])
    Ledger().rebuild(from_timestamp=0)
    text = _convert(tmp_path, [USD_ACC], T2, T2)
    assert '''2025-01-09 * "Opening balance"
  Assets:Broker:Acc-USD  8990 USD
  Assets:Broker:Acc-USD  10 AAA {100 USD, 2025-01-02, "lot-1"}
  Equity:Opening-Balances  -9990 USD
''' in text
    trade = text[text.index('2025-01-10 * '):].split('\n\n')[0].split('\n')
    assert trade[2:4] == ['  operation: "trade"', '  number: "sell \\"A\\""']
    assert sorted(x for x in trade if x.startswith('  A') or x.startswith('  E') or x.startswith('  I')) == \
        ['  Assets:Broker:Acc-USD  -4 AAA {"lot-1"}', '  Assets:Broker:Acc-USD  598 USD',
         '  Expenses:Spending:Fees  2 USD', '  Income:Profits:Results-of-investments  -200 USD']
    assert text.endswith('2025-01-11 balance Assets:Broker:Acc-USD  9588 USD\n'
                         '2025-01-11 balance Assets:Broker:Acc-USD  6 AAA\n')


# A sale of more than there is closes the long lot and opens a short one
def test_sale_through_zero(lots, tmp_path):
    create_trades(USD_ACC, [(T2, T2, A, -14, 150, 0, "sell-A"), (T3, T3, A, 4, 140, 0, "cover-A")])
    Ledger().rebuild(from_timestamp=0)
    text = _convert(tmp_path, [USD_ACC], T2, T3)
    _check(text)
    assert 'Acc-USD  -10 AAA {"lot-1"}' in text and '-4 AAA {150 USD, 2025-01-10, ' in text


# Swaps of one second that pay fees from the coins of each other: JAL processes the swaps first and all the fees then
def test_interlocked_operations_make_one_transaction(lots, tmp_path):
    create_trades(USD_ACC, [(T1, T1, S, 10, 50, 0, "buy-S")])
    create_swaps(USD_ACC, [(T3, A, 1, B, 1, B, 1.5), (T3, S, 1, B, 2, B, 0.2)])
    create_actions([(T3 + DAY, USD_ACC, 1, [(PredefinedCategory.Fees, -5.0)])])
    create_quotes(A, 2, [(T3, 120)])
    create_quotes(S, 2, [(T3, 60)])
    Ledger().rebuild(from_timestamp=0)
    text = _convert(tmp_path, [USD_ACC], T0, T4)
    _check(text)
    assert len(re.findall(r'jal-id: "\d+, \d+"', text)) == 1


def test_accounts_that_are_converted_are_all_asserted(every_operation, tmp_path):
    text = _convert(tmp_path, [USD_ACC, EUR_ACC], T0, T4)
    asserted = {tuple(BALANCE.match(x).group(2, 4)) for x in text.split('\n') if BALANCE.match(x)}
    postings = [POSTING.match(x) for x in text.split('\n') if POSTING.match(x)]
    assert asserted == {(x[1], x[3]) for x in postings if x[1].startswith('Assets:')}


# ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, name", [("Счёт №1 (USD)", "Счёт-1-USD"), ("иис", "Иис"), ("  a/b:c ", "A-b-c"), ("12", "12"),
                                        ("中文", "X-中文"), ("***", "X"), ("ßeta", "X-ßeta")])
def test_account_component(text, name):
    assert jal2beancount.component(text) == name


@pytest.mark.parametrize("symbol, name", [("AAPL", "AAPL"), ("BRK.B", "BRK.B"), ("usol,sol", "USOL-SOL"), ("1INCH", "X1INCH"),
                                          ("СБЕР", ""), ("A-", "A"), ("X" * 30, "X" * 24)])
def test_commodity(symbol, name):
    assert jal2beancount.commodity(symbol) == name


def test_same_names_get_ids():
    assert jal2beancount.unique({'1': 'A', '2': 'B', '3': 'A'}) == {'1': 'A-1', '2': 'B', '3': 'A-3'}
    assert jal2beancount.unique({'1': 'A', '3': 'A', '7': 'A-1'}) == {'1': 'A-1-1', '3': 'A-3', '7': 'A-1'}
    assert jal2beancount.unique({'11': 'X' * 24, '12': 'X' * 24}, 24) == {'11': 'X' * 21 + '-11', '12': 'X' * 21 + '-12'}


def test_currency_keeps_its_code():
    assets = [{'asset_id': '2', 'type': 'money', 'symbol': 'USD'}, {'asset_id': '9', 'type': 'crypto', 'symbol': 'USD'},
              {'asset_id': '10', 'type': 'stock', 'symbol': 'TRUE'}, {'asset_id': '11', 'type': 'stock', 'symbol': 'СБЕР'}]
    converter = jal2beancount.Converter({'accounts.csv': [], 'assets.csv': assets})
    assert converter._commodities == {'2': 'USD', '9': 'USD-9', '10': 'ASSET-10', '11': 'ASSET-11'}


# ----------------------------------------------------------------------------------------------------------------------
def test_refusals(lots, tmp_path, capsys):
    assert jal2beancount.main([str(tmp_path)]) == 1
    assert 'accounts.csv' in capsys.readouterr().err
    Ledger().rebuild(from_timestamp=0)
    CsvExport([USD_ACC], T0, T4).save(str(tmp_path))
    mine = tmp_path / 'jal.beancount'
    mine.write_text("; my own ledger\n")
    assert jal2beancount.main([str(tmp_path)]) == 1
    assert mine.read_text() == "; my own ledger\n"
    other = tmp_path / 'other.beancount'
    for _ in range(2):    # its own result is replaced
        assert jal2beancount.main([str(tmp_path), '-o', str(other)]) == 0
    (tmp_path / 'lot_changes.csv').write_text("operation_id,time\n")
    assert jal2beancount.main([str(tmp_path), '-o', str(other)]) == 1
    assert 'lot_id' in capsys.readouterr().err
