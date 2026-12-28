# The CSV files with the ledger of chosen accounts: they have to agree with each other and with what JAL shows
import csv
import os
from collections import defaultdict
from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_taxes
from tests.helpers import d2t, dt2t, operation_id, create_actions, create_bridges, create_conversions, \
    create_corporate_actions, create_quotes, create_stock_dividends, create_swaps, create_trades, create_transfers, \
    symbol_id_for
import tests.test_taxes_rus as taxes_rus
from tests.test_lot_decisions import lots, USD_ACC, EUR_ACC, A, B, GAS, S, T, T0, T1, T2, T3, T4
from jal.constants import PredefinedCategory
from jal.data_export.csv_export import CsvExport
from jal.db.account import JalAccount
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.db.lots import LotEngine
from jal.db.operations import LedgerTransaction, LedgerError, AssetIncome, CorporateAction
from jal.db.residence import JalResidence

DAY = 24 * 60 * 60
USD = 2


# Writes the files into a new folder and reads them back as {file: [{column: text}]}
def _export(tmp_path, accounts, begin, end) -> dict:
    folder = tmp_path / f"csv_{len(os.listdir(tmp_path))}"
    folder.mkdir()
    CsvExport(accounts, begin, end).save(str(folder))
    assert sorted(os.listdir(folder)) == sorted(CsvExport.COLUMNS)
    files = {}
    for name, columns in CsvExport.COLUMNS.items():
        with open(folder / name, encoding='utf-8-sig', newline='') as csv_file:
            reader = csv.DictReader(csv_file)
            files[name] = list(reader)
            assert reader.fieldnames == columns
    return files


def _by_position(rows, field='quantity', **conditions) -> dict:
    totals = defaultdict(Decimal)
    for row in rows:
        if all(row[k] == v for k, v in conditions.items()):
            totals[(int(row['account_id']), int(row['asset_id']))] += Decimal(row[field])
    return {k: v for k, v in totals.items() if v}


def _sum(*parts) -> dict:
    totals = defaultdict(Decimal)
    for part in parts:
        for key, value in part.items():
            totals[key] += value
    return {k: v for k, v in totals.items() if v}


# What a reader of the files relies on
def _assert_consistent(files, accounts, begin, end):
    movements, balances = files[CsvExport.MOVEMENTS], files[CsvExport.BALANCES]
    held = [x for x in movements if x['book'] in ('money', 'asset')]
    for field in ('quantity', 'value'):
        assert _sum(_by_position(balances, field, moment='start'), _by_position(held, field)) \
            == _by_position(balances, field, moment='end')
    operations = defaultdict(Decimal)
    for row in movements:
        operations[(row['operation_id'], row['account_id'])] += Decimal(row['value'])
    assert not {k: v for k, v in operations.items() if v}

    opened, changes = files[CsvExport.OPEN_LOTS], files[CsvExport.LOT_CHANGES]
    per_lot = {}
    for moment in ('start', 'end'):
        per_lot[moment] = {(x['lot_id'], x['acquired'], x['unit_cost']): Decimal(x['quantity'])
                           for x in opened if x['moment'] == moment}
    replayed = defaultdict(Decimal, per_lot['start'])
    for row in changes:
        replayed[(row['lot_id'], row['acquired'], row['unit_cost'])] += Decimal(row['quantity'])
    assert {k: v for k, v in replayed.items() if v} == per_lot['end']

    for moment, timestamp in (('start', begin - 1), ('end', end)):
        in_lots = _by_position(opened, moment=moment)
        for account_id in accounts:
            account = JalAccount(account_id)
            shown = {(account_id, x['asset'].id()): x['amount'] for x in account.assets_list(timestamp)}
            for key in set(shown) | {x for x in in_lots if x[0] == account_id}:
                amount = shown.get(key, Decimal('0'))
                assert abs(in_lots.get(key, Decimal('0')) - amount) <= LotEngine.tolerance(amount)
                assert _by_position(balances, moment=moment).get(key, Decimal('0')) == amount
            money = _by_position(balances, moment=moment).get((account_id, account.currency()), Decimal('0'))
            assert money == account.get_asset_amount(timestamp, account.currency())

    known_accounts = {x['account_id'] for x in files[CsvExport.ACCOUNTS]}
    known_assets = {x['asset_id'] for x in files[CsvExport.ASSETS]}
    assert known_accounts == {str(x) for x in accounts}
    for name in (CsvExport.MOVEMENTS, CsvExport.LOT_CHANGES, CsvExport.OPEN_LOTS, CsvExport.BALANCES):
        assert {x['account_id'] for x in files[name]} <= known_accounts
        assert {x['asset_id'] for x in files[name]} <= known_assets


# ----------------------------------------------------------------------------------------------------------------------
# Trades and a covered short, transfers across currencies, a pending arrival, a conversion with gas, a bridge with an
# in-kind fee, a swap, a spin-off and incomes
@pytest.fixture
def every_operation(lots):
    create_quotes(A, USD, [(T2, 120), (T3, 125)])
    create_quotes(B, USD, [(T3, 60)])
    create_trades(USD_ACC, [(T1, T1, GAS, 5, 10, 0, "buy-GAS"), (T1, T1, S, 10, 50, 0, "buy-S"),
                            (T2, T2, A, -2, 130, 1.5, "sell-A"), (T2, T2, T, -4, 20, 0, "short-T"),
                            (T4, T4, T, 4, 18, 0, "cover-T")])
    create_transfers([(T2, USD_ACC, 3, EUR_ACC, 290, A), (T2, USD_ACC, 100, EUR_ACC, 90, None)])
    LedgerTransaction.create_new(LedgerTransaction.Transfer, {
        'withdrawal_timestamp': T2, 'withdrawal_account': None, 'withdrawal': '7', 'deposit_timestamp': T2,
        'deposit_account': EUR_ACC, 'deposit': '0', 'number': '', 'symbol_id': symbol_id_for(B)})
    create_conversions(USD_ACC, [(T3, A, 2, B, 4, GAS, 0.5)])
    create_bridges([{'asset': B, 'out_ts': T3, 'out_acc': USD_ACC, 'out_qty': 4, 'in_ts': T4, 'in_acc': EUR_ACC,
                     'in_qty': 3.5, 'out_hash': '0xOUT', 'in_hash': '0xIN'}])
    create_swaps(USD_ACC, [(T3, A, 1, B, 2)])
    create_corporate_actions(USD_ACC, [(T4, CorporateAction.SpinOff, S, 12, 'spin-off', [(S, 12, 0.8), (B, 6, 0.2)])])
    create_stock_dividends([(AssetIncome.StockDividend, T2, USD_ACC, S, 2, USD, 55, 0, "dividend")])
    Ledger().rebuild(from_timestamp=0)


@pytest.mark.parametrize("accounts", [[USD_ACC, EUR_ACC], [USD_ACC], [EUR_ACC]])
@pytest.mark.parametrize("begin, end", [(T0, T4), (T1 + DAY, T2), (T2 + DAY, T3), (T3 + DAY, T4 + DAY),
                                        (T0 - 2 * DAY, T0 - DAY), (T4 + DAY, T4 + 2 * DAY)])
def test_files_are_consistent(every_operation, tmp_path, accounts, begin, end):
    _assert_consistent(_export(tmp_path, accounts, begin, end), accounts, begin, end)


# Histories of the tax reports: mergers and spin-offs, bonds, stock dividends, short CFDs, options adjusted by a split
TAX_HISTORIES = ['test_taxes_rus', 'test_taxes_merger_complex', 'test_taxes_spinoff', 'test_taxes_merger_spinoff',
                 'test_taxes_cfd_short_dividends', 'test_taxes_short_option_adjusted_by_split']


@pytest.fixture(params=TAX_HISTORIES)
def tax_history(request, tmp_path, data_path, prepare_db_taxes):
    getattr(taxes_rus, request.param)(tmp_path, data_path, None)
    Ledger().rebuild(from_timestamp=0)


# The whole history and each half of it
def periods_of_history() -> list:
    first, last = JalDB._read("SELECT MIN(timestamp), MAX(timestamp) FROM ledger")
    middle = (first + last) // 2
    return [(first, last), (first, middle), (middle + 1, last)]


def test_tax_history_is_consistent(tax_history, tmp_path):
    accounts = [x.id() for x in JalAccount.get_all_accounts(min_status=0, include_hidden=True)]
    for begin, end in periods_of_history():
        files = _export(tmp_path, accounts, begin, end)
        assert files[CsvExport.MOVEMENTS] and files[CsvExport.LOT_CHANGES]
        _assert_consistent(files, accounts, begin, end)


# ----------------------------------------------------------------------------------------------------------------------
def test_trade(lots, tmp_path):
    create_trades(USD_ACC, [(T2, T2, A, -4, 150, 2, "sell-A")])
    Ledger().rebuild(from_timestamp=0)
    files = _export(tmp_path, [USD_ACC], T2, T2)
    rows = [(x['book'], x['asset'], x['quantity'], x['value'], x['category']) for x in files[CsvExport.MOVEMENTS]]
    assert sorted(rows) == sorted([('money', 'USD', '598', '598', ''), ('asset', 'AAA', '-4', '-400', ''),
                                   ('income', 'USD', '-200', '-200', 'Profits/Results of investments'),
                                   ('spending', 'USD', '2', '2', 'Spending/Fees')])
    sale = files[CsvExport.MOVEMENTS][0]
    assert (sale['time'], sale['operation'], sale['subtype'], sale['number'], sale['currency']) == \
        ('2025-01-10', 'trade', '', 'sell-A', 'USD')
    buy_id, sell_id = (str(operation_id(LedgerTransaction.Trade, x)) for x in (1, 2))
    change, = files[CsvExport.LOT_CHANGES]
    assert [change[x] for x in ('operation_id', 'opened_by', 'acquired', 'quantity', 'unit_cost')] == \
        [sell_id, buy_id, '2025-01-02', '-4', '100']
    assert [(x['moment'], x['quantity']) for x in files[CsvExport.OPEN_LOTS]] == [('start', '10'), ('end', '6')]


# A split and a spin-off take the lot out at its old cost and put it back at the new one
def test_split_and_spin_off(lots, tmp_path):
    create_trades(USD_ACC, [(T1, T1, S, 10, 60, 0, "buy-S")])
    create_corporate_actions(USD_ACC, [
        (T2, CorporateAction.Split, S, 10, 'split', [(S, 30, 1.0)]),
        (T3, CorporateAction.SpinOff, S, 30, 'spin-off', [(S, 30, 0.75), (T, 6, 0.25, True)])])
    Ledger().rebuild(from_timestamp=0)
    files = _export(tmp_path, [USD_ACC], T2, T3)
    _assert_consistent(files, [USD_ACC], T2, T3)
    value = defaultdict(Decimal)
    for row in files[CsvExport.LOT_CHANGES]:
        value[row['asset']] += Decimal(row['quantity']) * Decimal(row['unit_cost'])
        assert row['acquired'] == '2025-01-02' and row['operation'] == 'corporate_action'
    assert value == {'SSS': Decimal('-150'), 'TTT': Decimal('150')}
    held = {x['asset']: (x['quantity'], x['unit_cost']) for x in files[CsvExport.OPEN_LOTS] if x['moment'] == 'end'}
    assert held['SSS'] == ('30', '15') and held['TTT'] == ('6', '25')
    assert {x['subtype'] for x in files[CsvExport.MOVEMENTS]} == {'split', 'spin_off'}


def test_short_position_is_negative(lots, tmp_path):
    create_trades(USD_ACC, [(T2, T2, T, -4, 20, 0, "short-T"), (T3, T3, T, 1, 18, 0, "cover-T")])
    Ledger().rebuild(from_timestamp=0)
    files = _export(tmp_path, [USD_ACC], T2, T3)
    assert [x['quantity'] for x in files[CsvExport.LOT_CHANGES] if x['asset'] == 'TTT'] == ['-4', '1']
    assert [x['quantity'] for x in files[CsvExport.OPEN_LOTS] if x['asset'] == 'TTT'] == ['-3']
    assert [x['quantity'] for x in files[CsvExport.BALANCES] if x['asset'] == 'TTT'] == ['-3']


# Money beyond the balance is a debt in the ledger, but one balance in the files
def test_debt_is_negative_money(lots, tmp_path):
    create_actions([(T2, USD_ACC, 1, [(PredefinedCategory.Fees, -9500.0, 'a big fee')])])
    Ledger().rebuild(from_timestamp=0)
    files = _export(tmp_path, [USD_ACC], T2, T2)
    assert _by_position(files[CsvExport.BALANCES], moment='end')[(USD_ACC, USD)] == Decimal('-510')
    assert {x['book'] for x in files[CsvExport.MOVEMENTS]} == {'money', 'spending'}


def test_account_that_is_not_exported_is_not_named(every_operation, tmp_path):
    files = _export(tmp_path, [USD_ACC], T0, T4)
    assert not [x for rows in files.values() for x in rows if 'Acc EUR' in x.values()]
    transfer = str(operation_id(LedgerTransaction.Transfer, 2))
    assert [(x['book'], x['quantity']) for x in files[CsvExport.MOVEMENTS] if x['operation_id'] == transfer] == \
        [('money', '-100'), ('transit', '100')]


def test_details_of_an_operation(every_operation, tmp_path):
    create_actions([(dt2t(2501151230), USD_ACC, 1, [(PredefinedCategory.Fees, -5.0, 'custody, "January"\nЯнварь'),
                                                    (PredefinedCategory.Interest, 7.0)])])
    Ledger().rebuild(from_timestamp=0)
    files = _export(tmp_path, [USD_ACC, EUR_ACC], T0, T4)
    rows = {x['category']: x for x in files[CsvExport.MOVEMENTS] if x['time'].startswith('2025-01-15')}
    assert rows['Spending/Fees']['note'] == 'custody, "January"\nЯнварь'
    assert rows['Spending/Fees']['time'] == '2025-01-15T12:30:00+00:00'
    assert rows['Profits/Interest']['value'] == '-7' and rows['Profits/Interest']['note'] == ''
    assert {x['number'] for x in files[CsvExport.MOVEMENTS] if x['operation'] == 'bridge'} == {'0xOUT;0xIN'}


# A moment is written on the user's own clock, a day is the same day on every clock
def test_time_is_on_the_clock_of_the_user(lots, tmp_path):
    JalDB._exec("UPDATE residence SET timezone='Asia/Tokyo'")
    JalResidence.invalidate_cache()
    create_actions([(dt2t(2501152330), USD_ACC, 1, [(PredefinedCategory.Fees, -5.0)])])
    Ledger().rebuild(from_timestamp=0)
    files = _export(tmp_path, [USD_ACC], T0, T4)
    assert {x['time'] for x in files[CsvExport.MOVEMENTS]} == \
        {'2025-01-01', '2025-01-02', '2025-01-16T08:30:00+09:00'}


# Every kind of operation the ledger may post has a name in the files
def test_every_operation_type_has_a_name():
    types = {x._otype for x in LedgerTransaction.operation_classes()}
    assert set(CsvExport.OPERATIONS) == set(CsvExport._DETAILS) == types


# ----------------------------------------------------------------------------------------------------------------------
def test_incomplete_ledger_is_refused(lots, tmp_path):
    export = CsvExport([USD_ACC], T0, T4)
    Ledger().refresh_sequence()
    assert export.refusal()
    with pytest.raises(ValueError):
        export.save(str(tmp_path))
    assert not CsvExport.existing_files(str(tmp_path))
    Ledger().rebuild(from_timestamp=0)
    assert not export.refusal()
    create_trades(USD_ACC, [(T3, T3, A, 1, 100, 0, "after the rebuild")])
    Ledger().refresh_sequence()
    assert export.refusal()
    assert not CsvExport([USD_ACC], T0, T2).refusal()   # the ledger covers this period


# The rebuild stopped between two operations of the same second, or between two legs of a transfer
def test_ledger_stopped_within_a_second_is_refused(lots):
    create_trades(USD_ACC, [(T3, T3, A, 1, 100, 0, "good")])
    create_transfers([(T3, USD_ACC, 5, EUR_ACC, 450, A)])
    Ledger().rebuild(from_timestamp=0)
    export = CsvExport([USD_ACC], T0, T4)
    assert not export.refusal()
    JalDB._exec("DELETE FROM ledger WHERE otype=:transfer AND account_id=:account",
                [(":transfer", LedgerTransaction.Transfer), (":account", EUR_ACC)])
    assert export.refusal()
    create_trades(USD_ACC, [(T3, T3, A, -100, 100, 0, "more than there is")])
    with pytest.raises(LedgerError):
        Ledger().rebuild(from_timestamp=0)
    assert '20/01/2025' in export.refusal()
    assert not CsvExport([USD_ACC], T0, T3 - 1).refusal()


def test_wrong_request_is_refused(lots):
    Ledger().rebuild(from_timestamp=0)
    assert CsvExport([], T0, T4).refusal()
    assert CsvExport([USD_ACC], T4, T0).refusal()


# A failure leaves the files of the previous export as they were
def test_failure_keeps_existing_files(lots, tmp_path, monkeypatch):
    Ledger().rebuild(from_timestamp=0)
    folder = tmp_path / 'csv'
    folder.mkdir()
    CsvExport([USD_ACC], T0, T4).save(str(folder))
    assert CsvExport.existing_files(str(folder)) == list(CsvExport.COLUMNS)
    before = {x: (folder / x).read_bytes() for x in os.listdir(folder)}

    def broken(self):
        return {CsvExport.MOVEMENTS: [['1']], CsvExport.BALANCES: [None]}
    monkeypatch.setattr(CsvExport, 'tables', broken)
    with pytest.raises(csv.Error):
        CsvExport([USD_ACC], T0, T4).save(str(folder))
    assert {x: (folder / x).read_bytes() for x in os.listdir(folder)} == before
