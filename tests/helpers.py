import os
import json
import time
import pytest
from collections import Counter
from copy import deepcopy
from contextlib import contextmanager
from decimal import Decimal
from datetime import datetime, timezone
from jal.db.db import JalDB
from jal.db.asset import JalAsset, JalAssetCreator
from jal.db.symbol import JalSymbol
from jal.db.account import JalAccount
from jal.db.operations import LedgerTransaction, AssetPayment, AssetIncome
from jal.constants import PredefinedAsset, AssetLocation, SymbolId, SwapTreatment
from jal.data_export.xlsx import XLSX
from jal.data_export.ru_ndfl3 import Ru_NDFL3, FOREIGN_SECTION


# ----------------------------------------------------------------------------------------------------------------------
# Pins the machine to a fixed zone for the duration of the block. A test needs this whenever what it checks is the
# difference between the clock a timestamp is stored on and the clock the machine runs on - a statement importer
# converts into the local wall clock, so its expected values are otherwise those of whoever runs the suite.
# time.tzset() mutates process-global state, so the previous setting is put back on the way out.
# Windows has no tzset(), so a test that needs another zone is skipped there.
@contextmanager
def pinned_tz(zone: str):
    if not hasattr(time, 'tzset'):
        pytest.skip("the time zone of a process can't be changed on Windows")
    saved = os.environ.get('TZ')
    os.environ['TZ'] = zone
    time.tzset()
    try:
        yield
    finally:
        if saved is None:
            os.environ.pop('TZ', None)
        else:
            os.environ['TZ'] = saved
        time.tzset()


# ----------------------------------------------------------------------------------------------------------------------
# Resolves an asset id (as used throughout test fixtures) into its symbol id. Test fixtures are single-symbol
# almost everywhere, so the first (oldest) symbol found for the asset is the unambiguous one - except a few
# multi-symbol fixtures that deliberately test one asset traded under different symbols per currency/account,
# where currency_id disambiguates which of the asset's symbols is meant.
def symbol_id_for(asset_id, currency_id=None):
    if asset_id is None:
        return None
    if currency_id is not None:
        symbol_id = JalDB._read("SELECT id FROM asset_symbol WHERE asset_id=:asset_id AND currency_id=:currency_id "
                                "ORDER BY id LIMIT 1", [(":asset_id", asset_id), (":currency_id", currency_id)])
        if symbol_id is not None:
            return symbol_id
    return JalDB._read("SELECT id FROM asset_symbol WHERE asset_id=:asset_id ORDER BY id LIMIT 1", [(":asset_id", asset_id)])


# ----------------------------------------------------------------------------------------------------------------------
# Helper that takes 2 minor digits of x numer and returns them and number without it.
# I.e. if x = 12345 then return value is (45, 123)
def pop2minor_digits(x: int) -> (int, int):
    minor = x % 100
    reminder = (x - minor) // 100
    return minor, reminder

# converts YYMMDD integer into unix timestamp that corresponds to DD/MM/20YY 00:00:00
def d2t(date_value: int) -> int:
    d, date_value = pop2minor_digits(date_value)
    m, y = pop2minor_digits(date_value)
    ts = int(datetime.strptime(f"{d:02d}/{m:02d}/{y:02d}", "%d/%m/%y").replace(tzinfo=timezone.utc).timestamp())
    return ts

# converts YYMMDD integer into python datetime(20YY, MM, DD, tzinfo=timezone.utc)
def d2dt(date_value: int) -> datetime:
    d, date_value = pop2minor_digits(date_value)
    m, y = pop2minor_digits(date_value)
    return datetime(2000+y, m, d, tzinfo=timezone.utc)

# converts YYMMDDHHMM integer into unix timestamp that corresponds to DD/MM/20YY HH:MM:00
def dt2t(datetime_value: int) -> int:
    mm, datetime_value = pop2minor_digits(datetime_value)
    hh, datetime_value = pop2minor_digits(datetime_value)
    d, datetime_value = pop2minor_digits(datetime_value)
    m, y = pop2minor_digits(datetime_value)
    dt = datetime.strptime(f"{d:02d}/{m:02d}/{y:02d} {hh:02d}:{mm:02d}", "%d/%m/%y %H:%M")
    ts = int(dt.replace(tzinfo=timezone.utc).timestamp())
    return ts

# converts YYMMDDHHMM integer into python datetime(20YY, MM, DD, HH, MM, tzinfo=timezone.utc)
def dt2dt(datetime_value: int) -> datetime:
    mm, datetime_value = pop2minor_digits(datetime_value)
    hh, datetime_value = pop2minor_digits(datetime_value)
    d, datetime_value = pop2minor_digits(datetime_value)
    m, y = pop2minor_digits(datetime_value)
    return datetime(2000+y, m, d, hh, mm, tzinfo=timezone.utc)

# ----------------------------------------------------------------------------------------------------------------------
# Helper functions to convert Decimals inside nested dictionaries into floats in order to compare with stored json
def json_decimal2float(json_obj):
    if type(json_obj) == dict:
        for x in json_obj:
            if type(json_obj[x]) == list:
                for item in json_obj[x]:
                    json_decimal2float(item)
            if type(json_obj[x]) == dict:
                json_decimal2float(json_obj[x])
            if type(json_obj[x]) == Decimal:
                json_obj[x] = float(str(json_obj[x]))


# ----------------------------------------------------------------------------------------------------------------------
# The id of the n-th operation of a kind, counted in the order the operations were created (n is 1-based).
# Operation ids come from the 'operations' root and are global, so the first trade of a fixture is not id 1 - it
# carries whatever number was free when it was stored. A test that means "the corporate action I just created"
# has to ask for it by position rather than write a literal.
def operation_id(otype: int, index: int = 1) -> int:
    oid = JalDB._read("SELECT id FROM operations WHERE otype=:otype ORDER BY id LIMIT 1 OFFSET :offset",
                      [(":otype", otype), (":offset", index - 1)])
    assert oid, f"No operation of type {otype} at position {index}"
    return int(oid)


# The n-th operation of a kind itself - see operation_id() for what "n-th" counts
def nth_operation(otype: int, index: int = 1, opart: int = 0):
    return LedgerTransaction.get_operation(otype, operation_id(otype, index), opart)


# ----------------------------------------------------------------------------------------------------------------------
# Create assets in database with PredefinedAsset.Stock type : assets is a list of tuples (symbol, full_name)
def create_stocks(assets, currency_id):
    for item in assets:
        creator = JalAssetCreator(PredefinedAsset.Stock, item[1])
        creator.add_symbol(item[0], currency_id, location_id=AssetLocation.UNDEFINED)
        creator.commit()


# ----------------------------------------------------------------------------------------------------------------------
# Create assets in database with PredefinedAsset.Stock type : assets is a list of tuples
# (symbol, full_name, isin, currency_id, asset_type, country_id)
def create_assets(assets, data=[]):
    for item in assets:
        creator = JalAssetCreator(item[4], item[1], country=item[5])
        symbol_id = creator.add_symbol(item[0], item[3], location_id=AssetLocation.UNDEFINED)
        if item[2]:
            creator.add_identifier(symbol_id, SymbolId.ISIN, item[2])
        creator.commit()
    for item in data:
        JalSymbol(symbol_id_for(item[0])).update_data({item[1]: item[2]})


# ----------------------------------------------------------------------------------------------------------------------
# Insert quotes for asset_id, currency_id into database. Quotes is a list of (timestamp, quote) tuples
def create_quotes(asset_id: int, currency_id: int, quotes: list):
    JalAsset(asset_id).set_quotes([{'timestamp': x[0], 'quote': Decimal(str(x[1]))} for x in quotes], currency_id)


# ----------------------------------------------------------------------------------------------------------------------
# Create actions in database: actions is a list of tuples
# (timestamp, account, peer, [(category, amount, [note]), (category, amount, [note]), ...])
def create_actions(actions):
    for action in actions:
        details = []
        for detail in action[3]:
            note = detail[2] if len(detail) > 2 else ''
            details.append({"amount": detail[1], "category_id": detail[0], "note": note})
        data = {'timestamp': action[0], 'account_id': action[1], 'peer_id': action[2], 'lines': details}
        LedgerTransaction.create_new(LedgerTransaction.IncomeSpending, data)


# ----------------------------------------------------------------------------------------------------------------------
# Create dividends in database: dividends is a list of dividends as tuples
# (timestamp, account, asset_id, amount, tax, note)
def create_dividends(dividends):
    for dividend in dividends:
        data = {'timestamp': dividend[0], 'type': AssetPayment.Dividend, 'account_id': dividend[1],
                'symbol_id': symbol_id_for(dividend[2]), 'amount': dividend[3], 'tax': dividend[4], 'note': dividend[5]}
        LedgerTransaction.create_new(LedgerTransaction.AssetPayment, data)


# ----------------------------------------------------------------------------------------------------------------------
# Create dividends with type "interest" in database: coupons is a list of interests as tuples
# (timestamp, account, asset_id, amount, tax, note, number)
def create_coupons(coupons):
    for coupon in coupons:
        data = {'timestamp': coupon[0], 'type': AssetPayment.BondInterest, 'account_id': coupon[1],
                'symbol_id': symbol_id_for(coupon[2]), 'amount': coupon[3], 'tax': coupon[4], 'note': coupon[5],
                'number': coupon[6]}
        LedgerTransaction.create_new(LedgerTransaction.AssetPayment, data)


# ----------------------------------------------------------------------------------------------------------------------
# Create granted shares in database: dividends is a list of grants as tuples
# (type, timestamp, account, asset_id, qty, currency_id, price, tax, note)
# Type = AssetIncome.StockDividend or AssetIncome.StockVesting
# The price is written onto the operation, which is what values it (see AssetIncome.price), and a quote of the same
# price is left in the series beside it - the way a real import leaves the day it was downloaded for.
def create_stock_dividends(dividends):
    for dividend in dividends:
        create_quotes(dividend[3], dividend[5], [(dividend[1], dividend[6])])
        data = {'timestamp': dividend[1], 'type': dividend[0], 'account_id': dividend[2],
                'symbol_id': symbol_id_for(dividend[3]), 'amount': dividend[4], 'tax': dividend[7],
                'price': Decimal(str(dividend[6])), 'note': dividend[8]}
        LedgerTransaction.create_new(LedgerTransaction.AssetIncome, data)


# ----------------------------------------------------------------------------------------------------------------------
# Create trades for given account_id in database: trades is a list of trades as tuples
# (timestamp, settlement, asset_id, qty, price, fee, [number])
def create_trades(account_id, trades):
    currency_id = JalAccount(account_id).currency()
    for trade in trades:
        number = trade[6] if len(trade) > 6 else ''
        data = {'timestamp': trade[0], 'settlement': trade[1], 'account_id': account_id,
                'symbol_id': symbol_id_for(trade[2], currency_id), 'qty': trade[3], 'price': trade[4], 'fee': trade[5],
                'number': number}
        LedgerTransaction.create_new(LedgerTransaction.Trade, data)


# ----------------------------------------------------------------------------------------------------------------------
# Create swaps for given account_id: swaps is a list of tuples
# (timestamp, out_asset_id, out_qty, in_asset_id, in_qty, [fee_asset_id, fee_qty]); a sale unless 'treatment' says
def create_swaps(account_id, swaps, treatment=SwapTreatment.Sale):
    currency_id = JalAccount(account_id).currency()
    for swap in swaps:
        data = {'timestamp': swap[0], 'account_id': account_id, 'tx_hash': '',
                'out_symbol_id': symbol_id_for(swap[1], currency_id), 'out_qty': Decimal(str(swap[2])),
                'in_symbol_id': symbol_id_for(swap[3], currency_id), 'in_qty': Decimal(str(swap[4])),
                'treatment': treatment}
        if len(swap) > 6:
            data['fee_symbol_id'] = symbol_id_for(swap[5], currency_id)
            data['fee_qty'] = Decimal(str(swap[6]))
        LedgerTransaction.create_new(LedgerTransaction.Swap, data)


# ----------------------------------------------------------------------------------------------------------------------
# Create conversions for given account_id: conversions is a list of tuples
# (timestamp, out_asset_id, out_qty, in_asset_id, in_qty, [fee_asset_id, fee_qty])
def create_conversions(account_id, conversions):
    currency_id = JalAccount(account_id).currency()
    for conversion in conversions:
        data = {'timestamp': conversion[0], 'account_id': account_id, 'tx_hash': '',
                'out_symbol_id': symbol_id_for(conversion[1], currency_id), 'out_qty': Decimal(str(conversion[2])),
                'in_symbol_id': symbol_id_for(conversion[3], currency_id), 'in_qty': Decimal(str(conversion[4]))}
        if len(conversion) > 6:
            data['fee_symbol_id'] = symbol_id_for(conversion[5], currency_id)
            data['fee_qty'] = Decimal(str(conversion[6]))
        LedgerTransaction.create_new(LedgerTransaction.Conversion, data)


# ----------------------------------------------------------------------------------------------------------------------
# Create cross-chain swaps (the acquired asset arrives on another account, later): swaps is a list of dicts
# {'ts', 'acc', 'out_asset', 'out_qty', 'in_ts', 'in_acc', 'in_asset', 'in_qty', ['fee_asset', 'fee_qty'], ['note'],
# ['treatment']} - a sale unless 'treatment' says. Returns the list of created operation ids.
def create_cross_chain_swaps(swaps) -> list:
    oids = []
    for s in swaps:
        out_currency = JalAccount(s['acc']).currency()
        data = {'timestamp': s['ts'], 'account_id': s['acc'], 'tx_hash': s.get('hash', ''),
                'out_symbol_id': symbol_id_for(s['out_asset'], out_currency), 'out_qty': Decimal(str(s['out_qty'])),
                'in_timestamp': s['in_ts'], 'in_account_id': s['in_acc'],
                'in_symbol_id': symbol_id_for(s['in_asset'], JalAccount(s['in_acc']).currency()),
                'in_qty': Decimal(str(s['in_qty'])), 'in_tx_hash': s.get('in_hash', ''),
                'treatment': s.get('treatment', SwapTreatment.Sale)}
        if 'fee_asset' in s:
            data['fee_symbol_id'] = symbol_id_for(s['fee_asset'], out_currency)
            data['fee_qty'] = Decimal(str(s['fee_qty']))
        if 'note' in s:
            data['note'] = s['note']
        oids.append(LedgerTransaction.create_new(LedgerTransaction.Swap, data).oid())
    return oids


# ----------------------------------------------------------------------------------------------------------------------
# Create corporate actions for given account_id in database: actions is a list of tuples
# (timestamp, type, asset_old, qty_old, note, [(asset_new1, qty_new1, share1, [keep_date1]), ...])
def create_corporate_actions(account_id, actions):
    for action in actions:
        outcomes = []
        for result in action[5]:
            outcomes.append({"symbol_id": symbol_id_for(result[0]), "qty": result[1], "value_share": result[2]})
            if len(result) > 3:
                outcomes[-1]['keep_date'] = int(result[3])
        data = {'timestamp': action[0], 'account_id': account_id, 'type': action[1],
                'symbol_id': symbol_id_for(action[2]), 'qty': action[3], 'note': action[4], 'outcome': outcomes}
        LedgerTransaction.create_new(LedgerTransaction.CorporateAction, data)


# ----------------------------------------------------------------------------------------------------------------------
# Create transfers in database: transfers is a list of transfers as tuples
# (timestamp, withdrawal_account, withdrawal, deposit_account, deposit, asset_id)
def create_transfers(transfers) -> list:
    oids = []
    for transfer in transfers:
        currency_id = JalAccount(transfer[1]).currency() if transfer[5] is not None else None
        data = {'withdrawal_timestamp': transfer[0], 'withdrawal_account': transfer[1], 'withdrawal': transfer[2],
                'deposit_timestamp': transfer[0], 'deposit_account': transfer[3], 'deposit': transfer[4],
                'symbol_id': symbol_id_for(transfer[5], currency_id)}
        if len(transfer) > 6:      # optional transaction hash, for the pairings that are judged by it
            data['number'] = transfer[6]
        oids.append(LedgerTransaction.create_new(LedgerTransaction.Transfer, data).oid())
    return oids


# ----------------------------------------------------------------------------------------------------------------------
# Create bridges (cross-chain moves of one asset). Each bridge is a dict holding its sending leg, which is always
# known, and optionally its arriving leg - omit the latter to make a pending half:
#   sending leg:  'out_ts', 'out_acc', 'out_qty' (+ optional 'out_hash')
#   arriving leg: 'in_ts',  'in_acc',  'in_qty'  (+ optional 'in_hash')
#   'asset' (asset_id, shared by both legs); optional 'fee_asset'/'fee_qty' (on the send account); optional 'note'
# Returns the oid of each created bridge, so a test can later fill the missing leg to simulate a match.
def create_bridges(bridges) -> list:
    oids = []
    for b in bridges:
        data = {'out_timestamp': b['out_ts'], 'out_account_id': b['out_acc'],
                'out_symbol_id': symbol_id_for(b['asset'], JalAccount(b['out_acc']).currency()),
                'out_qty': Decimal(str(b['out_qty'])), 'out_tx_hash': b.get('out_hash', '')}
        if 'in_acc' in b:
            data['in_timestamp'] = b['in_ts']
            data['in_account_id'] = b['in_acc']
            data['in_symbol_id'] = symbol_id_for(b['asset'], JalAccount(b['in_acc']).currency())
            data['in_qty'] = Decimal(str(b['in_qty']))
            data['in_tx_hash'] = b.get('in_hash', '')
        if 'fee_asset' in b:
            data['fee_symbol_id'] = symbol_id_for(b['fee_asset'], JalAccount(b['out_acc']).currency())
            data['fee_qty'] = Decimal(str(b['fee_qty']))
        if 'note' in b:
            data['note'] = b['note']
        oids.append(LedgerTransaction.create_new(LedgerTransaction.Bridge, data).oid())
    return oids


# ----------------------------------------------------------------------------------------------------------------------
def save_test_xls_report(path, tax_report):
    reports_xls = XLSX(str(path) + os.sep + "taxes.xls")
    templates = {
        "Акции":     "tax_rus_trades.json",
        "Облигации": "tax_rus_bonds.json",
        "Дивиденды": "tax_rus_dividends.json",
        "ПФИ":       "tax_rus_derivatives.json",
        "Комиссии":  "tax_rus_fees.json",
        "Проценты":  "tax_rus_interests.json"
    }
    parameters = {
        "period": "01.01.2022 - 31.12.2022",
        "account": "TEST U7654321 (USD)",
        "currency": "USD",
        "broker_name": "IBKR",
        "broker_iso_country": "840"
    }
    for section in tax_report:
        if section not in templates:
            continue
        reports_xls.output_data(tax_report[section], templates[section], parameters)
    reports_xls.save()


# ----------------------------------------------------------------------------------------------------------------------
# The foreign-income records Ru_NDFL3 makes of a RU tax report, compared with those recorded under 'name' in
# ndfl3_export.json; the report is copied as the exporter modifies short-deal rows
def check_ndfl3_export(tax_report: dict, data_path: str, name: str, broker_as_income: bool = False,
                       only_dividends: bool = False):
    form = Ru_NDFL3(2025, broker_as_income=broker_as_income, only_dividends=only_dividends)
    form.update_taxes(deepcopy(tax_report), {'currency': 'USD', 'broker_name': 'IBKR', 'broker_iso_country': '840',
                                             'account_name': 'TEST'})
    records = json.loads(json.dumps(form._tax_form[FOREIGN_SECTION], ensure_ascii=False))
    with open(data_path + 'ndfl3_export.json', 'r', encoding='utf-8') as json_file:
        assert records == json.load(json_file)[name]


# ----------------------------------------------------------------------------------------------------------------------
# Every figure of a tax report's rows, grouped by row and wherever it stands: the same fingerprint means the same
# numbers in any arrangement of sheets, columns and field names. Totals, Summary and "Not covered" are left out.
def figure_fingerprint(tax_report: dict, summary: str, uncovered: str) -> Counter:
    rows = [x for name, section in tax_report.items() if name not in (summary, uncovered) for x in section
            if x['report_template'] != "totals"]
    return Counter(tuple(sorted(str(Decimal(str(v)).normalize()) for v in x.values()
                                if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool))) for x in rows)
