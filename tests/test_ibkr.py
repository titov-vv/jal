import json
from decimal import Decimal

import pytest

from PySide6.QtCore import QCoreApplication, QTranslator
from PySide6.QtWidgets import QMessageBox

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_taxes
import jal.data_import.broker_statements.ibkr as ibkr_module
from jal.data_import.broker_statements.ibkr import StatementIBKR
from jal.data_import.statement import JSF, Statement, Statement_ImportError, ImportQuestions
from tests.helpers import d2t
from jal import __version__
from jal.db.ledger import Ledger, LedgerAmounts
from jal.db.account import JalAccount
from jal.db.asset import JalAsset, AssetData
from jal.db.db import JalDB
from jal.db.operations import AssetPayment, AssetIncome, CorporateAction
from jal.constants import Setup, PredefinedAsset, PredefinedCategory, BookAccount, SymbolId, AssetLocation


# ----------------------------------------------------------------------------------------------------------------------
def test_statement_ibkr(tmp_path, project_root, data_path, prepare_db_taxes):
    #  Import first year
    ibkr_statement0 = StatementIBKR()
    ibkr_statement0.load(data_path + 'ibkr_year0.xml')
    ibkr_statement0.validate_format()
    ibkr_statement0.match_db_ids()
    ibkr_statement0.import_into_db()

    # validate assets
    test_assets = [
        {'id': 1, 'type_id': PredefinedAsset.Money, 'full_name': 'Российский Рубль', 'country_id': 0,
         'symbols': [{'id': 1, 'symbol': 'RUB', 'currency_id': 1, 'location_id': AssetLocation.BANK_ACCOUNT, 'active': 1}],
         'ID': {(1, SymbolId.ISO4217_CODE): '643'}},
        {'id': 2, 'type_id': PredefinedAsset.Money, 'full_name': 'Доллар США', 'country_id': 0,
         'symbols': [{'id': 2, 'symbol': 'USD', 'currency_id': 2, 'location_id': AssetLocation.BANK_ACCOUNT, 'active': 1}],
         'ID': {(2, SymbolId.ISO4217_CODE): '840'}},
        {'id': 3, 'type_id': PredefinedAsset.Money, 'full_name': 'Евро', 'country_id': 0,
         'symbols': [{'id': 3, 'symbol': 'EUR', 'currency_id': 3, 'location_id': AssetLocation.BANK_ACCOUNT, 'active': 1}],
         'ID': {(3, SymbolId.ISO4217_CODE): '978'}},
        {'id': 4, 'type_id': PredefinedAsset.Stock, 'full_name': 'PACIFIC ETHANOL INC', 'country_id': 0,
         'symbols': [{'id': 4, 'symbol': 'PEIX', 'currency_id': 2, 'location_id': AssetLocation.NASDAQ_EXCHANGE, 'active': 1}],
         'ID': {(4, SymbolId.ISIN): 'US69423U3059', (4, SymbolId.CUSIP): '69423U305', (4, SymbolId.CONID): '127629589'}},
        {'id': 5, 'type_id': PredefinedAsset.Derivative, 'full_name': 'FANG 21JAN22 40.0 C', 'country_id': 0,
         'symbols': [{'id': 5, 'symbol': 'FANG  220121C00040000', 'currency_id': 2, 'location_id': AssetLocation.UNDEFINED, 'active': 1}],
         'ID': {(5, SymbolId.CONID): '390669424'},
         'data': {AssetData.ExpiryDate: '1642723200'}},
        {'id': 6, 'type_id': PredefinedAsset.Stock, 'full_name': 'EXXON MOBIL CORP', 'country_id': 2,
         'symbols': [{'id': 6, 'symbol': 'XOM', 'currency_id': 2, 'location_id': AssetLocation.NYSE_EXCHANGE, 'active': 1}],
         'ID': {(6, SymbolId.ISIN): 'US30231G1022', (6, SymbolId.CUSIP): '30231G102', (6, SymbolId.CONID): '47486780'}},
        {'id': 7, 'type_id': PredefinedAsset.Derivative, 'full_name': 'XOM 21JAN22 42.5 C', 'country_id': 0,
         'symbols': [{'id': 7, 'symbol': 'XOM   220121C00042500', 'currency_id': 2, 'location_id': AssetLocation.UNDEFINED, 'active': 1}],
         'ID': {(7, SymbolId.CONID): '386346364'},
         'data': {AssetData.ExpiryDate: '1642723200'}},
        {'id': 8, 'type_id': PredefinedAsset.Stock, 'full_name': 'AURORA CANNABIS INC', 'country_id': 0,
         'symbols': [{'id': 8, 'symbol': 'ACB', 'currency_id': 2, 'location_id': AssetLocation.NYSE_EXCHANGE, 'active': 1}],
         'ID': {(8, SymbolId.CUSIP): '05156X108', (8, SymbolId.CONID): '202351244'}},
        {'id': 9, 'type_id': PredefinedAsset.Stock, 'full_name': 'TWO HARBORS INVESTMENT CORP', 'country_id': 2,
         'symbols': [{'id': 9, 'symbol': 'TWO', 'currency_id': 2, 'location_id': AssetLocation.NYSE_EXCHANGE, 'active': 1}],
         'ID': {(9, SymbolId.ISIN): 'US90187B4086', (9, SymbolId.CUSIP): '90187B408', (9, SymbolId.CONID): '290404682'}},
        {'id': 10, 'type_id': PredefinedAsset.Stock, 'full_name': 'NEW RESIDENTIAL INVESTMENT', 'country_id': 2,
         'symbols': [{'id': 10, 'symbol': 'NRZ', 'currency_id': 2, 'location_id': AssetLocation.NYSE_EXCHANGE, 'active': 1}],
         'ID': {(10, SymbolId.ISIN): 'US64828T2015', (10, SymbolId.CUSIP): '64828T201', (10, SymbolId.CONID): '169688387'}},
        {'id': 11, 'type_id': PredefinedAsset.Stock, 'full_name': 'INTERACTIVE BROKERS GRO-CL A', 'country_id': 0,
         'symbols': [{'id': 11, 'symbol': 'IBKR', 'currency_id': 2, 'location_id': AssetLocation.NASDAQ_EXCHANGE, 'active': 1}],
         'ID': {(11, SymbolId.ISIN): 'US45841N1072', (11, SymbolId.CUSIP): '45841N107', (11, SymbolId.CONID): '43645865'}},
        {'id': 12, 'type_id': PredefinedAsset.Stock, 'full_name': 'VERB TECHNOLOGY CO INC', 'country_id': 0,
         'symbols': [{'id': 12, 'symbol': 'VERB', 'currency_id': 2, 'location_id': AssetLocation.NASDAQ_EXCHANGE, 'active': 1}],
         'ID': {(12, SymbolId.ISIN): 'US92337U1043', (12, SymbolId.CUSIP): '92337U104', (12, SymbolId.CONID): '352310090'}}
    ]
    assets = JalAsset.get_assets()
    assert len(assets) == len(test_assets)
    assert [x.dump() for x in assets] == test_assets

    # validate trades
    test_trades = [
        [1, 3, 1573734263, 1574035200, '2608038423', 1, 8, '1.5E+2', '3.46', ''],
        [2, 3, 1604944434, 1604966400, '3210359211', 1, 5, '-3E+2', '5.5', ''],
        [3, 3, 1606489692, 1606780800, '3256333343', 1, 4, '7E+1', '6.898', ''],
        [4, 3, 1606839387, 1606953600, '3264444280', 1, 4, '7E+1', '6.08', ''],
        [5, 3, 1607113765, 1607299200, '3276656996', 1, 7, '-1E+2', '5.2', '']
    ]
    trades = JalAccount(1).dump_trades()
    assert len(trades) == len(test_trades)
    for i, trade in enumerate(test_trades):
        assert trades[i] == trade
    fees = {f[1]: f[5] for f in JalAccount(1).dump_fees() if f[1] in [t[0] for t in test_trades]}
    assert fees == {1: '1', 2: '0.953865', 3: '0.36425725', 4: '0.32925725', 5: '0.667292'}

    # validate dividend & tax
    # Operation ids are global (they come from the 'operations' root), so these continue after the five trades above
    test_dividends = [
        [6, 2, 1592770800, 1, 0, '', 1, 1, 6, '16.76', '1.68', 'XOM (US30231G1022) CASH DIVIDEND USD 0.8381 (Ordinary Dividend)'],
        [7, 2, 1596054000, 1, 0, '', 1, 1, 9, '51', '5.1', 'TWO(US90187B4086) PAYMENT IN LIEU OF DIVIDEND (Ordinary Dividend)'],
        [8, 2, 1588191600, 1, 0, '', 1, 1, 10, '25', '2.5', 'NRZ(US64828T2015) CASH DIVIDEND USD 0.25 PER SHARE (Ordinary Dividend)']
    ]
    payments = JalAccount(1).dump_asset_payments()
    assert len(payments) == len(test_dividends)
    for i, payment in enumerate(test_dividends):
        assert payments[i] == payment

    ledger = Ledger()
    ledger.rebuild(from_timestamp=0)

    # Import second year
    ibkr_statement1 = StatementIBKR()
    ibkr_statement1.load(data_path + 'ibkr_year1.xml')
    ibkr_statement1.validate_format()
    ibkr_statement1.match_db_ids()
    ibkr_statement1.import_into_db()

    ledger.rebuild(from_timestamp=0)

    # validate assets
    test_assets = [
        {'id': 1, 'type_id': PredefinedAsset.Money, 'full_name': 'Российский Рубль', 'country_id': 0,
         'symbols': [{'id': 1, 'symbol': 'RUB', 'currency_id': 1, 'location_id': AssetLocation.BANK_ACCOUNT, 'active': 1}],
         'ID': {(1, SymbolId.ISO4217_CODE): '643'}},
        {'id': 2, 'type_id': PredefinedAsset.Money, 'full_name': 'Доллар США', 'country_id': 0,
         'symbols': [{'id': 2, 'symbol': 'USD', 'currency_id': 2, 'location_id': AssetLocation.BANK_ACCOUNT, 'active': 1}],
         'ID': {(2, SymbolId.ISO4217_CODE): '840'}},
        {'id': 3, 'type_id': PredefinedAsset.Money, 'full_name': 'Евро', 'country_id': 0,
         'symbols': [{'id': 3, 'symbol': 'EUR', 'currency_id': 3, 'location_id': AssetLocation.BANK_ACCOUNT, 'active': 1}],
         'ID': {(3, SymbolId.ISO4217_CODE): '978'}},
        {'id': 4, 'type_id': PredefinedAsset.Stock, 'full_name': 'PACIFIC ETHANOL INC', 'country_id': 0,
         'symbols': [{'id': 4, 'symbol': 'PEIX', 'currency_id': 2, 'location_id': AssetLocation.NASDAQ_EXCHANGE, 'active': 0}],
         'ID': {(4, SymbolId.ISIN): 'US69423U3059', (4, SymbolId.CUSIP): '69423U305', (4, SymbolId.CONID): '127629589'}},
        {'id': 5, 'type_id': PredefinedAsset.Derivative, 'full_name': 'FANG 21JAN22 40.0 C', 'country_id': 0,
         'symbols': [{'id': 5, 'symbol': 'FANG  220121C00040000', 'currency_id': 2, 'location_id': AssetLocation.UNDEFINED, 'active': 1}],
         'ID': {(5, SymbolId.CONID): '390669424'},
         'data': {AssetData.ExpiryDate: '1642723200'}},
        {'id': 6, 'type_id': PredefinedAsset.Stock, 'full_name': 'EXXON MOBIL CORP', 'country_id': 2,
         'symbols': [{'id': 6, 'symbol': 'XOM', 'currency_id': 2, 'location_id': AssetLocation.NYSE_EXCHANGE, 'active': 1}],
         'ID': {(6, SymbolId.ISIN): 'US30231G1022', (6, SymbolId.CUSIP): '30231G102', (6, SymbolId.CONID): '47486780'}},
        {'id': 7, 'type_id': PredefinedAsset.Derivative, 'full_name': 'XOM 21JAN22 42.5 C', 'country_id': 0,
         'symbols': [{'id': 7, 'symbol': 'XOM   220121C00042500', 'currency_id': 2, 'location_id': AssetLocation.UNDEFINED, 'active': 1}],
         'ID': {(7, SymbolId.CONID): '386346364'},
         'data': {AssetData.ExpiryDate: '1642723200'}},
        {'id': 8, 'type_id': PredefinedAsset.Stock, 'full_name': 'AURORA CANNABIS INC', 'country_id': 0,
         'symbols': [{'id': 8, 'symbol': 'ACB', 'currency_id': 2, 'location_id': AssetLocation.NYSE_EXCHANGE, 'active': 0},
                     {'id': 14, 'symbol': 'ACB', 'currency_id': 2, 'location_id': AssetLocation.NYSE_EXCHANGE, 'active': 1}],
         'ID': {(8, SymbolId.ISIN): 'CA05156X1087', (8, SymbolId.CUSIP): '05156X108', (8, SymbolId.CONID): '202351244', (14, SymbolId.ISIN): 'CA05156X8843', (14, SymbolId.CUSIP): '05156X884', (14, SymbolId.CONID): '420446448'}},
        {'id': 9, 'type_id': PredefinedAsset.Stock, 'full_name': 'TWO HARBORS INVESTMENT CORP', 'country_id': 2,
         'symbols': [{'id': 9, 'symbol': 'TWO', 'currency_id': 2, 'location_id': AssetLocation.NYSE_EXCHANGE, 'active': 1}],
         'ID': {(9, SymbolId.ISIN): 'US90187B4086', (9, SymbolId.CUSIP): '90187B408', (9, SymbolId.CONID): '290404682'}},
        {'id': 10, 'type_id': PredefinedAsset.Stock, 'full_name': 'NEW RESIDENTIAL INVESTMENT', 'country_id': 2,
         'symbols': [{'id': 10, 'symbol': 'NRZ', 'currency_id': 2, 'location_id': AssetLocation.NYSE_EXCHANGE, 'active': 0},
                     {'id': 15, 'symbol': 'RITM', 'currency_id': 2, 'location_id': AssetLocation.NYSE_EXCHANGE, 'active': 1}],
         'ID': {(10, SymbolId.ISIN): 'US64828T2015', (10, SymbolId.CUSIP): '64828T201', (15, SymbolId.ISIN): 'US64828T2015', (15, SymbolId.CUSIP): '64828T201', (10, SymbolId.CONID): '169688387', (15, SymbolId.CONID): '169688387'}},
        {'id': 11, 'type_id': PredefinedAsset.Stock, 'full_name': 'INTERACTIVE BROKERS GRO-CL A', 'country_id': 0,
         'symbols': [{'id': 11, 'symbol': 'IBKR', 'currency_id': 2, 'location_id': AssetLocation.NASDAQ_EXCHANGE, 'active': 1}],
         'ID': {(11, SymbolId.ISIN): 'US45841N1072', (11, SymbolId.CUSIP): '45841N107', (11, SymbolId.CONID): '43645865'}},
        {'id': 12, 'type_id': PredefinedAsset.Stock, 'full_name': 'VERB TECHNOLOGY CO INC', 'country_id': 0,
         'symbols': [{'id': 12, 'symbol': 'VERB', 'currency_id': 2, 'location_id': AssetLocation.NASDAQ_EXCHANGE, 'active': 1}],
         'ID': {(12, SymbolId.ISIN): 'US92337U1043', (12, SymbolId.CUSIP): '92337U104', (12, SymbolId.CONID): '352310090'}},
        {'id': 13, 'type_id': PredefinedAsset.Stock, 'full_name': 'ALTO INGREDIENTS INC', 'country_id': 0,
         'symbols': [{'id': 13, 'symbol': 'ALTO', 'currency_id': 2, 'location_id': AssetLocation.NASDAQ_EXCHANGE, 'active': 1},
                     {'id': 21, 'symbol': 'PEIX', 'currency_id': 2, 'location_id': AssetLocation.NASDAQ_EXCHANGE, 'active': 0}],
         'ID': {(13, SymbolId.ISIN): 'US0215131063', (13, SymbolId.CUSIP): '021513106', (21, SymbolId.ISIN): 'US0215131063', (21, SymbolId.CUSIP): '021513106', (13, SymbolId.CONID): '465324096', (21, SymbolId.CONID): '465324096'}},
        {'id': 14, 'type_id': PredefinedAsset.Stock, 'full_name': 'VERB TECHNOLOGY CO INC', 'country_id': 0,
         'symbols': [{'id': 16, 'symbol': 'VERB', 'currency_id': 2, 'location_id': AssetLocation.NASDAQ_EXCHANGE, 'active': 1}],
         'ID': {(16, SymbolId.FIGI): 'BBG004DZSW71', (16, SymbolId.ISIN): 'US92337U2033', (16, SymbolId.CUSIP): '92337U203', (16, SymbolId.CONID): '626259997'}},
        {'id': 15, 'type_id': PredefinedAsset.Stock, 'full_name': 'VERB TECHNOLOGY CO INC', 'country_id': 0,
         'symbols': [{'id': 17, 'symbol': 'VERB', 'currency_id': 2, 'location_id': AssetLocation.NASDAQ_EXCHANGE, 'active': 1}],
         'ID': {(17, SymbolId.FIGI): 'BBG004DZSW71', (17, SymbolId.ISIN): 'US92337U3023', (17, SymbolId.CUSIP): '92337U302', (17, SymbolId.CONID): '733975609'}},
        {'id': 16, 'type_id': PredefinedAsset.Stock, 'full_name': 'VOLCON INC', 'country_id': 0,
         'symbols': [{'id': 18, 'symbol': 'VLCN', 'currency_id': 2, 'location_id': AssetLocation.NASDAQ_EXCHANGE, 'active': 1}],
         'ID': {(18, SymbolId.FIGI): 'BBG012GNY0K6', (18, SymbolId.ISIN): 'US92864V4005', (18, SymbolId.CUSIP): '92864V400', (18, SymbolId.CONID): '708058624'}},
        {'id': 17, 'type_id': PredefinedAsset.Stock, 'full_name': 'VOLCON INC', 'country_id': 0,
         'symbols': [{'id': 19, 'symbol': 'VLCN', 'currency_id': 2, 'location_id': AssetLocation.NASDAQ_EXCHANGE, 'active': 1}],
         'ID': {(19, SymbolId.FIGI): 'BBG012GNY0K6', (19, SymbolId.ISIN): 'US92864V2025', (19, SymbolId.CUSIP): '92864V202', (19, SymbolId.CONID): '659764507'}},
        {'id': 18, 'type_id': PredefinedAsset.Stock, 'full_name': 'VOLCON INC', 'country_id': 0,
         'symbols': [{'id': 20, 'symbol': 'VLCN', 'currency_id': 2, 'location_id': AssetLocation.NASDAQ_EXCHANGE, 'active': 1}],
         'ID': {(20, SymbolId.FIGI): 'BBG012GNY0K6', (20, SymbolId.ISIN): 'US92864V3015', (20, SymbolId.CUSIP): '92864V301', (20, SymbolId.CONID): '681889698'}}
    ]
    assets = JalAsset.get_assets()
    assert len(assets) == len(test_assets)
    assert [x.dump() for x in assets] == test_assets

    # validate trades
    test_trades = [
        [1, 3, 1573734263, 1574035200, '2608038423', 1, 8, '1.5E+2', '3.46', ''],
        [2, 3, 1604944434, 1604966400, '3210359211', 1, 5, '-3E+2', '5.5', ''],
        [3, 3, 1606489692, 1606780800, '3256333343', 1, 4, '7E+1', '6.898', ''],
        [4, 3, 1606839387, 1606953600, '3264444280', 1, 4, '7E+1', '6.08', ''],
        [5, 3, 1607113765, 1607299200, '3276656996', 1, 7, '-1E+2', '5.2', ''],
        [9, 3, 1610643615, 1611014400, '3381623127', 1, 21, '-7E+1', '7.42', ''],
        [10, 3, 1612889230, 1613001600, '3480222427', 1, 13, '-7E+1', '7.71', ''],
        [11, 3, 1620764400, 1620864000, '3764387743', 1, 6, '-1E+2', '42.5', 'Option assignment/exercise'],
        [12, 3, 1620764400, 1620777600, '3764387737', 1, 7, '1E+2', '0', 'Option assignment'],
        [13, 3, 1623261400, 1623283200, '3836250920', 1, 5, '3E+2', '50.8', '']
    ]
    trades = JalAccount(1).dump_trades()
    assert len(trades) == len(test_trades)
    for i, trade in enumerate(test_trades):
        assert trades[i] == trade
    fees = {f[1]: f[5] for f in JalAccount(1).dump_fees() if f[1] in [t[0] for t in test_trades]}
    assert fees == {1: '1', 2: '0.953865', 3: '0.36425725', 4: '0.32925725', 5: '0.667292', 9: '0.23706599', 10: '0.23751462', 11: '0.033575', 13: '-0.1266'}

    # validate dividend & tax
    test_dividends = [
        [6, 2, 1592770800, 1, 0, '', 1, 1, 6, '16.76', '0.21', 'XOM (US30231G1022) CASH DIVIDEND USD 0.8381 (Ordinary Dividend)'],
        [7, 2, 1596054000, 1, 0, '', 1, 1, 9, '51', '0.01', 'TWO(US90187B4086) PAYMENT IN LIEU OF DIVIDEND (Ordinary Dividend)'],
        [8, 2, 1588191600, 1, 0, '', 1, 1, 10, '25', '1.04', 'NRZ(US64828T2015) CASH DIVIDEND USD 0.25 PER SHARE (Ordinary Dividend)'],
    ]
    payments = JalAccount(1).dump_asset_payments()
    assert len(payments) == len(test_dividends)
    for i, payment in enumerate(test_dividends):
        assert payments[i] == payment

    # ... and the vesting, which is the asset itself arriving and is stored as such
    assert JalAccount(1).dump_asset_incomes() == [
        [14, 9, 1659484800, 0, 0, '', AssetIncome.StockVesting, 1, 11, '0.3052', '0', '59.21', 'Stock Award Vesting']]

    # validate corp actions
    test_asset_actions = [
        [15, 5, 1588969500, 1, '12693114547', 1, 4, 8, '1.5E+2', 'ACB(CA05156X1087) SPLIT 1 FOR 12 (ACB, AURORA CANNABIS INC, CA05156X8843)',
         [1, 15, 14, '12.5', '1', 1]],
        [16, 5, 1610569500, 1, '14909999818', 1, 3, 4, '1.4E+2', 'PEIX(US69423U3059) CUSIP/ISIN CHANGE TO (US0215131063) (PEIX, ALTO INGREDIENTS INC, US0215131063)',
         [2, 16, 21, '1.4E+2', '1', 1]]
    ]
    actions = JalAccount(1).dump_corporate_actions()
    assert len(actions) == len(test_asset_actions)
    for i, action in enumerate(test_asset_actions):
        assert actions[i] == action

    # Check that there are no remainders
    total_amount = LedgerAmounts("amount_acc")
    total_value = LedgerAmounts("value_acc")
    assert total_amount[(BookAccount.Assets, 1, 4)] == Decimal('0')
    assert total_value[(BookAccount.Assets, 1, 4)] == Decimal('0')
    assert total_amount[(BookAccount.Assets, 1, 7)] == Decimal('0')
    assert total_value[(BookAccount.Assets, 1, 7)] == Decimal('0')


# ----------------------------------------------------------------------------------------------------------------------
def test_ibkr_warrants(tmp_path, project_root, data_path, prepare_db_taxes):
    with open(data_path + 'ibkr_warrants.json', 'r', encoding='utf-8') as json_file:
        statement = json.load(json_file, parse_float=Decimal)

    IBKR = StatementIBKR()
    IBKR.load(data_path + 'ibkr_warrants.xml')
    assert IBKR._data == statement


# ----------------------------------------------------------------------------------------------------------------------
def test_ibkr_cfd(tmp_path, project_root, data_path, prepare_db_taxes):
    with open(data_path + 'ibkr_cfd.json', 'r', encoding='utf-8') as json_file:
        statement = json.load(json_file, parse_float=Decimal)

    IBKR = StatementIBKR()
    IBKR.load(data_path + 'ibkr_cfd.xml')
    assert IBKR._data == statement



# A CFD charge that names an asset is a fee of that asset - a borrow fee is position financing - and one that names none
# is a spending when it is a known kind of interest
def test_ibkr_cfd_charge_on_an_asset_is_an_asset_fee(caplog):
    ibkr = StatementIBKR()
    ibkr._data = {JSF.ASSET_PAYMENTS: [{'id': 4}], JSF.INCOME_SPENDING: []}
    charges = [
        {'account': 1, 'symbol': 3, 'timestamp': 1657065600, 'amount': Decimal('-0.02'), 'number': '11',
         'description': 'CFD BORROW FEE FOR MU for 06-JUL-2022'},
        {'account': 1, 'symbol': 3, 'timestamp': 1657065600, 'amount': Decimal('-0.50'), 'number': '12',
         'description': 'SOMETHING NEW FOR MU'},
        {'account': 1, 'symbol': StatementIBKR.NoAsset, 'timestamp': 1657065600, 'amount': Decimal('-0.06'),
         'number': '13', 'description': 'SHORT CFD INTEREST FOR 06-JUL-2022'},
    ]
    ibkr.load_cfd_charges(charges)

    fees = [(x['type'], x['id'], x['symbol'], x['amount'], x['number']) for x in ibkr._data[JSF.ASSET_PAYMENTS] if 'type' in x]
    assert fees == [(JSF.PAYMENT_POSITION_FINANCING, 5, 3, Decimal('-0.02'), '11'),   # a borrow fee
                    (JSF.PAYMENT_FEE, 6, 3, Decimal('-0.50'), '12')]                  # a charge of unknown kind
    assert [(x['id'], x['lines'][0]['amount']) for x in ibkr._data[JSF.INCOME_SPENDING]] == [(1, Decimal('-0.06'))]
    unknown = [x.message for x in caplog.records if 'Unknown CFD charge description' in x.message]
    assert [x.split(': ')[1] for x in unknown] == ['SOMETHING NEW FOR MU']


# ... and of an unknown kind it stops the import
def test_ibkr_unknown_cfd_charge_without_an_asset_halts_the_import():
    ibkr = StatementIBKR()
    ibkr._data = {JSF.ASSET_PAYMENTS: [], JSF.INCOME_SPENDING: []}
    charge = {'account': 1, 'symbol': StatementIBKR.NoAsset, 'timestamp': 1657065600, 'amount': Decimal('-0.07'),
              'number': '14', 'description': 'SOMETHING NEW'}
    with pytest.raises(Statement_ImportError, match="2022.*-0.07: SOMETHING NEW"):
        ibkr.load_cfd_charges([charge])
    assert ibkr._data[JSF.INCOME_SPENDING] == []


# A withholding tax whose description names no country is applied to its dividend like any other
def test_ibkr_tax_without_a_country_is_applied_to_its_dividend():
    ibkr = StatementIBKR()
    ibkr._data = {
        JSF.ASSET_PAYMENTS: [{'id': 1, 'type': JSF.PAYMENT_DIVIDEND, 'account': 1, 'symbol': 95, 'number': '777',
                              'timestamp': d2t(250214), 'amount': Decimal('13.73'), 'description': 'O CASH DIVIDEND'}],
        JSF.ASSETS: [{'id': 1, JSF.SYMBOLS: [{'id': 95, 'symbol': 'O', 'isin': 'US7561091049'}]}]
    }
    ibkr._map_db_account = lambda _: 0
    ibkr._map_db_asset_by_symbol = lambda _: 0
    tax = {'account': 1, 'symbol': 95, 'timestamp': d2t(250214), 'reported': d2t(250214), 'amount': Decimal('-2.06'),
           'action_id': '777', 'description': 'O(US7561091049) CASH DIVIDEND USD 0.264 PER SHARE'}
    assert ibkr.apply_taxes_withheld([tax]) == 1
    assert ibkr._data[JSF.ASSET_PAYMENTS][0]['tax'] == Decimal('2.06')
    assert 'country' not in ibkr._data[JSF.ASSETS][0]

# A statement with a tax charged and given back under one report date, the charge listed first
def ibkr_with_corrected_payment(stored_tax: str):
    ibkr = StatementIBKR()
    ibkr._data = {
        JSF.ASSET_PAYMENTS: [{'id': 1, 'type': JSF.PAYMENT_DIVIDEND, 'account': 1, 'symbol': 95, 'number': '777',
                              'timestamp': d2t(240705), 'amount': Decimal('50'), 'tax': Decimal(stored_tax),
                              'description': 'O CASH DIVIDEND'}],
        JSF.ASSETS: [{'id': 1, JSF.SYMBOLS: [{'id': 95, 'symbol': 'O', 'isin': 'US7561091049'}]}]
    }
    ibkr._map_db_account = lambda _: 0
    ibkr._map_db_asset_by_symbol = lambda _: 0
    tax = lambda amount: {'account': 1, 'symbol': 95, 'timestamp': d2t(240705), 'reported': d2t(250214),
                          'amount': Decimal(amount), 'action_id': '777', 'description': 'O CASH DIVIDEND - US TAX'}
    return ibkr, [tax('-0.25'), tax('5')]


# A tax is given back whole before the new one is charged, whatever order the statement lists them in
def test_ibkr_tax_give_back_is_applied_before_the_new_charge():
    ibkr, taxes = ibkr_with_corrected_payment('5')
    assert ibkr.apply_taxes_withheld(taxes) == 2
    assert ibkr._data[JSF.ASSET_PAYMENTS][0]['tax'] == Decimal('0.25')


# A payment that already holds the corrected tax is left as it is; one that holds any other tax stops the import
def test_ibkr_tax_give_back_must_match_the_tax_of_the_payment(monkeypatch):
    ibkr, taxes = ibkr_with_corrected_payment('0.25')
    assert ibkr.apply_taxes_withheld(taxes) == 0
    assert ibkr._data[JSF.ASSET_PAYMENTS][0]['tax'] == Decimal('0.25')
    assert ibkr.skipped() == {'tax corrections that were applied already': 1}

    monkeypatch.setattr(Statement, 'save_debug_info', lambda self, **kwargs: None)
    ibkr, taxes = ibkr_with_corrected_payment('4')
    with pytest.raises(Statement_ImportError):
        ibkr.apply_taxes_withheld(taxes)


# ----------------------------------------------------------------------------------------------------------------------
def test_ibkr_corp_actions(tmp_path, project_root, data_path, prepare_db_taxes):
    with open(data_path + 'ibkr_corp_actions.json', 'r', encoding='utf-8') as json_file:
        statement = json.load(json_file, parse_float=Decimal)

    IBKR = StatementIBKR()
    IBKR.load(data_path + 'ibkr_corp_actions.xml')
    assert IBKR._data == statement


# ----------------------------------------------------------------------------------------------------------------------
def test_ibkr_q1_tax_correction_does_not_match_future_dividend(prepare_db):
    # A correction that names no corporate action can only fall back on the day it was paid, and a later dividend
    # carrying the very same tax figure must not be taken for it however well the amounts line up.
    ibkr = StatementIBKR()
    ibkr._data = {
        JSF.ASSET_PAYMENTS: [
            {'id': 1, 'type': JSF.PAYMENT_DIVIDEND, 'account': 1, 'symbol': 95, 'timestamp': d2t(250214),
             'amount': Decimal('13.73'), 'tax': Decimal('0.79'), 'description': 'O(US7561091049) CASH DIVIDEND USD 0.264 PER SHARE (Ordinary Dividend)'},
            {'id': 2, 'type': JSF.PAYMENT_DIVIDEND, 'account': 1, 'symbol': 95, 'timestamp': d2t(250314),
             'amount': Decimal('13.94'), 'tax': Decimal('4.12'), 'description': 'O(US7561091049) CASH DIVIDEND USD 0.268 PER SHARE (Ordinary Dividend)'},
        ],
        JSF.ASSETS: [{'id': 1, JSF.SYMBOLS: [{'id': 95, 'symbol': 'O', 'isin': 'US7561091049'}]}]
    }
    ibkr._map_db_account = lambda _: 0
    ibkr._map_db_asset_by_symbol = lambda _: 0

    tax = {'account': 1, 'symbol': 95, 'timestamp': d2t(250301), 'reported': d2t(250301), 'amount': Decimal('4.12'),
           'action_id': '', 'description': 'O(US7561091049) CASH DIVIDEND USD 0.264 PER SHARE - US TAX'}
    assert ibkr.find_dividend4tax(tax)[0] is None
    with pytest.raises(Statement_ImportError):
        ibkr.apply_taxes_withheld([tax])


# ----------------------------------------------------------------------------------------------------------------------
# Legs of a corporate action are paired by their actionID, whatever a symbol in the description looks like
def test_ibkr_merger_legs_are_paired_by_action_id():
    ibkr = StatementIBKR()
    ibkr._data = {JSF.CORP_ACTIONS: []}
    actions = [{
        'type': 'merger', 'account': 1, 'symbol': 29, 'asset_type': 'stock', 'timestamp': 1646857500,
        'number': '19750736274', 'action_id': '123456789', 'currency': 'USD',
        'description': '20220309164306BGTK(US34520J2078) MERGED(Acquisition) WITH US0896931054 1 FOR 1 (BGTK, BIG TOKEN INC, US0896931054)',
        'quantity': Decimal('10000'), 'multiplier': Decimal('1'), 'figi': '', 'value': Decimal('24'),
        'proceeds': Decimal('0'), 'code': ''
    }, {
        'type': 'merger', 'account': 1, 'symbol': 28, 'asset_type': 'stock', 'timestamp': 1646857500,
        'number': '19750736269', 'action_id': '123456789', 'currency': 'USD',
        'description': '20220309164306BGTK(US34520J2078) MERGED(Acquisition) WITH US0896931054 1 FOR 1 (BGTK.OLD, FORCE PROTECTION VIDEO EQUIP, US34520J2078)',
        'quantity': Decimal('-10000'), 'multiplier': Decimal('1'), 'figi': '', 'value': Decimal('-20'),
        'proceeds': Decimal('0'), 'code': ''
    }]

    ibkr.load_corporate_actions(actions)

    assert len(ibkr._data[JSF.CORP_ACTIONS]) == 1
    merger = ibkr._data[JSF.CORP_ACTIONS][0]
    assert merger['symbol'] == 28
    assert merger['quantity'] == Decimal('10000')
    assert merger['outcome'] == [{'symbol': 29, 'quantity': Decimal('10000'), 'share': Decimal('0')}]
    assert 'action_id' not in merger and 'currency' not in merger and 'figi' not in merger and 'multiplier' not in merger


# ----------------------------------------------------------------------------------------------------------------------
# Two real reverse splits with a change of ISIN: each one is a pair of records that share an actionID
def test_ibkr_split_legs_are_paired_by_action_id(tmp_path, project_root, data_path, prepare_db_taxes):
    ibkr = StatementIBKR()
    ibkr.load(data_path + 'ibkr_split_action_id.xml')

    isin = lambda symbol_id: ibkr._symbol(symbol_id)['isin']
    splits = [(isin(x['symbol']), x['quantity'], isin(x['outcome'][0]['symbol']), x['outcome'][0]['quantity'],
               x['outcome'][0]['share'], x['type']) for x in ibkr._data[JSF.CORP_ACTIONS]]
    assert sorted(splits) == [
        ('US74347G1922', Decimal('3'), 'US74350P6759', Decimal('0.6'), Decimal('1'), JSF.ACTION_SPLIT),
        ('US90187E3036', Decimal('15000'), 'US90187E4026', Decimal('15'), Decimal('1'), JSF.ACTION_SPLIT)
    ]


# ----------------------------------------------------------------------------------------------------------------------
# A tax given back on the '.OLD' symbol with neither ISIN nor CUSIP gets the asset of the dividend it has the actionID
# of, though the ticker alone is ambiguous here: SQQQ is both the asset before a split and the one after it
def test_ibkr_tax_without_identifiers_finds_its_asset_by_action_id(tmp_path, project_root, data_path, prepare_db_taxes):
    ibkr = StatementIBKR()
    ibkr.load(data_path + 'ibkr_old_symbol_tax.xml')

    assert len(ibkr._data[JSF.ASSET_PAYMENTS]) == 1
    dividend = ibkr._data[JSF.ASSET_PAYMENTS][0]
    assert ibkr._symbol(dividend['symbol'])['isin'] == 'US74347G1922'
    assert dividend['amount'] == Decimal('0.96')
    assert dividend.get('tax', Decimal('0')) == Decimal('0')   # -0.29 +0.29 -0.29 +0.29


# ----------------------------------------------------------------------------------------------------------------------
# Loads a statement of test data after a change made in its text
def load_changed(tmp_path, data_path, file_name, old, new, count=1) -> StatementIBKR:
    with open(data_path + file_name, 'r', encoding='utf-8') as xml_file:
        text = xml_file.read()
    assert text.count(old) == count
    with open(tmp_path / file_name, 'w', encoding='utf-8') as xml_file:
        xml_file.write(text.replace(old, new))
    ibkr = StatementIBKR()
    ibkr.load(str(tmp_path / file_name))
    return ibkr


# A corporate action without 'actionID' attribute isn't imported: Flex Query has to be set up to give it
def test_ibkr_corporate_action_without_action_id_halts_the_import(tmp_path, project_root, data_path, prepare_db_taxes,
                                                                  monkeypatch):
    dumps = []
    monkeypatch.setattr(Statement, 'save_debug_info', lambda self, **kwargs: dumps.append(kwargs['debug_info']))
    with pytest.raises(Statement_ImportError) as refusal:
        load_changed(tmp_path, data_path, 'ibkr_corp_actions.xml', ' actionID="SYNT-EXAMPLE-1"', '', count=2)
    assert "'actionID' attribute" in str(refusal.value) and 'Flex Query' in str(refusal.value)
    assert 'TWOHD.OLD' in str(refusal.value)   # the records are shown
    assert dumps == []                          # nothing to report - it is the query that has to be fixed


# An empty 'actionID' is not expected at all: the user is asked to report it and gets a dump to attach
def test_ibkr_corporate_action_with_empty_action_id_halts_the_import(tmp_path, project_root, data_path,
                                                                     prepare_db_taxes, monkeypatch):
    dumps = []
    monkeypatch.setattr(Statement, 'save_debug_info', lambda self, **kwargs: dumps.append(kwargs['debug_info']))
    with pytest.raises(Statement_ImportError) as refusal:
        load_changed(tmp_path, data_path, 'ibkr_corp_actions.xml', 'actionID="SYNT-EXAMPLE-1"', 'actionID=""', count=2)
    assert '/issues' in str(refusal.value) and StatementIBKR.FormerCorpActionsTag in str(refusal.value)
    assert len(dumps) == 1
    assert 'TWOHD' in dumps[0] and 'U7654321' in dumps[0]


# Records of an action that are not what its type has to have stop the import and say what differs
@pytest.mark.parametrize("file_name, old, new, count, expected", [
    # a leg of a split with ISIN change is on its own
    ('ibkr_corp_actions.xml', 'quantity="-35" fifoPnlRealized="0" mtmPnl="0" code="" type="RS" actionID="SYNT-EXAMPLE-1"',
     'quantity="-35" fifoPnlRealized="0" mtmPnl="0" code="" type="RS" actionID="SYNT-EXAMPLE-9"', 1, 'a split that changes ISIN'),
    # both legs of a split take the asset away
    ('ibkr_corp_actions.xml', 'quantity="0.035"', 'quantity="-0.035"', 1, 'withdrawn (-) / received (+) records is 1/0 or 0/1 or 1/1'),
    # legs of one action are of different types
    ('ibkr_corp_actions.xml', 'code="" type="RS" actionID="SYNT-EXAMPLE-1" transactionID="25164201877"',
     'code="" type="IC" actionID="SYNT-EXAMPLE-1" transactionID="25164201877"', 1, 'the same type, account and date'),
    # a spin-off shares its id with another record
    ('ibkr_merger_spinoff.xml', 'actionID="SYNT-EXAMPLE-2"', 'actionID="SYNT-EXAMPLE-1"', 1, 'the same type, account and date'),
    # a merger pays money that its description says nothing about
    ('ibkr_merger_complex.xml', 'CASH and STOCK MERGER', 'STOCK MERGER', 6, "has 'CASH' in its description"),
    # a cancellation that cancels nothing
    ('ibkr_spinoff.xml', 'mtmPnl="0" code="" type="SO"', 'mtmPnl="0" code="Ca" type="SO"', 1, 'a cancellation repeats the record'),
])
def test_ibkr_unexpected_corporate_action_halts_the_import(tmp_path, project_root, data_path, prepare_db_taxes,
                                                           monkeypatch, file_name, old, new, count, expected):
    monkeypatch.setattr(Statement, 'save_debug_info', lambda self, **kwargs: None)
    with pytest.raises(Statement_ImportError) as refusal:
        load_changed(tmp_path, data_path, file_name, old, new, count)
    assert expected in str(refusal.value)
    assert '/issues' in str(refusal.value)


# ----------------------------------------------------------------------------------------------------------------------
def test_ibkr_find_db_stock_dividend_for_tax_correction(prepare_db, monkeypatch):
    # The payment a correction belongs to is usually not in the statement that carries the correction - it was
    # stored a year earlier - so a stored payment has to be a candidate like any other, and is pulled into the
    # statement under an id of its own when it wins.
    class StoredPayment:
        def oid(self): return 332
        def timestamp(self): return 1672258800
        def number(self): return '22598209889'          # the corporate action it was stored under
        def amount(self): return Decimal('0.2776')
        def tax(self): return Decimal('0.48')
        def note(self): return 'BCV (US0596951063) STOCK DIVIDEND US0596951063 18507808 FOR 1000000000'

    monkeypatch.setattr('jal.data_import.broker_statements.ibkr.AssetIncome.get_list',
                        lambda account, asset, subtype: [StoredPayment()] if subtype == AssetIncome.StockDividend else [])

    ibkr = StatementIBKR()
    ibkr._data = {JSF.ASSET_PAYMENTS: [],
                  JSF.ASSETS: [{'id': 1, JSF.SYMBOLS: [{'id': 294, 'symbol': 'BCV', 'isin': 'US0596951063'}]}]}
    ibkr._map_db_account = lambda _: 1
    ibkr._map_db_asset_by_symbol = lambda _: 294

    tax = {'account': 1, 'symbol': 294, 'timestamp': 1672258800, 'reported': 1672258800, 'amount': Decimal('0.48'),
           'action_id': '22598209889',
           'description': 'BCV (US0596951063) STOCK DIVIDEND US0596951063 18507808 FOR 1000000000 - CH TAX'}
    dividend = ibkr.find_dividend4tax(tax)[0]

    assert dividend is not None
    assert dividend['id'] == 1   # first free statement payment id, reserved for the db record
    assert ibkr._id_map[JSF.ASSET_PAYMENTS] == {1: 332}
    assert ibkr.apply_taxes_withheld([tax]) == 1    # the corrected record stays a stock dividend, not a dividend
    assert [(x['type'], x['tax']) for x in ibkr._data[JSF.ASSET_PAYMENTS]] == [(JSF.PAYMENT_STOCK_DIVIDEND, Decimal('0'))]


def _statement_with_stock_dividend(payment_description) -> StatementIBKR:
    ibkr = StatementIBKR()
    ibkr._data = {JSF.ASSET_PAYMENTS: [{'id': 1, 'type': JSF.PAYMENT_DIVIDEND, 'account': 1, 'symbol': 294,
                                        'timestamp': 1672258800, 'number': '22598209881', 'amount': Decimal('8.11'),
                                        'description': payment_description}],
                  JSF.ASSETS: [{'id': 1, JSF.SYMBOLS: [{'id': 294, 'symbol': 'BCV', 'isin': 'US0596951063'}]}]}
    ibkr._map_db_account = lambda _: 0
    ibkr._map_db_asset_by_symbol = lambda _: 0
    ibkr.load_stock_dividend([], [{'type': JSF.PAYMENT_STOCK_DIVIDEND, 'account': 1, 'symbol': 294, 'timestamp': 1672258800, 'number': '22598209889',
                              'description': 'BCV (US0596951063) STOCK DIVIDEND US0596951063 18507808 FOR 1000000000 (BCV, BANCROFT FUND LTD, US0596951063)',
                              'quantity': Decimal('0.2776'), 'value': Decimal('5.5'), 'proceeds': Decimal('0'),
                              'code': '', 'asset_type': JSF.ASSET_STOCK}])
    return ibkr


_STOCK_DIVIDEND_TAX = {'account': 1, 'symbol': 294, 'timestamp': 1672258800, 'reported': 1672258800,
                       'amount': Decimal('-0.48'), 'action_id': '11111111111',
                       'description': 'BCV (US0596951063) STOCK DIVIDEND US0596951063 18507808 FOR 1000000000 - CH TAX'}


# A refused tax lists a stock dividend of the statement among the payments it considered
def test_ibkr_unmatched_tax_refusal_lists_stock_dividend(prepare_db, monkeypatch):
    monkeypatch.setattr(Statement, 'save_debug_info', lambda self, **kwargs: None)
    ibkr = _statement_with_stock_dividend('BCV (US0596951063) CASH DIVIDEND USD 0.10 PER SHARE (Ordinary Dividend)')
    with pytest.raises(Statement_ImportError):
        ibkr.apply_taxes_withheld([_STOCK_DIVIDEND_TAX])


# A tax that is not in lieu of a dividend passes over a payment in lieu of the same day
def test_ibkr_tax_of_another_kind_skips_a_payment_in_lieu_of_the_same_day(prepare_db):
    ibkr = _statement_with_stock_dividend('BCV (US0596951063) PAYMENT IN LIEU OF DIVIDEND (Ordinary Dividend)')
    assert ibkr.find_dividend4tax(_STOCK_DIVIDEND_TAX)[0]["type"] == JSF.PAYMENT_STOCK_DIVIDEND


# The only payment that carries the actionID is not taken by a tax of the other kind
@pytest.mark.parametrize("payment, tax", [('CASH DIVIDEND USD 0.08 PER SHARE (Ordinary Dividend)',
                                           'PAYMENT IN LIEU OF DIVIDEND (Ordinary Dividend) - US TAX'),
                                          ('PAYMENT IN LIEU OF DIVIDEND (Ordinary Dividend)',
                                           'CASH DIVIDEND USD 0.08 PER SHARE - US TAX')])
def test_ibkr_tax_of_another_kind_skips_the_only_payment_of_its_action(prepare_db, payment, tax):
    ibkr = StatementIBKR()
    ibkr._data = {JSF.ASSET_PAYMENTS: [{'id': 1, 'type': JSF.PAYMENT_DIVIDEND, 'account': 1, 'symbol': 95,
                                        'timestamp': d2t(250109), 'number': '145877100', 'amount': Decimal('72'),
                                        'tax': Decimal('21.6'), 'description': 'MPT(US58463J3041) ' + payment}],
                  JSF.ASSETS: [{'id': 1, JSF.SYMBOLS: [{'id': 95, 'symbol': 'MPT', 'isin': 'US58463J3041'}]}]}
    ibkr._map_db_account = lambda _: 0
    ibkr._map_db_asset_by_symbol = lambda _: 0
    record = {'account': 1, 'symbol': 95, 'timestamp': d2t(260202), 'reported': d2t(260202), 'amount': Decimal('21.6'),
              'action_id': '145877100', 'description': 'MPT(US58463J3041) ' + tax}
    assert ibkr.find_dividend4tax(record)[0] is None


# Every tax that finds no payment is named in one refusal, with one dump of all their assets
def test_ibkr_all_unmatched_taxes_are_refused_together(prepare_db, monkeypatch):
    dumps = []
    monkeypatch.setattr(StatementIBKR, 'save_debug_info', lambda self, assets, refusal: dumps.append((assets, refusal)))
    ibkr = StatementIBKR()
    ibkr._data = {JSF.ASSET_PAYMENTS: [],
                  JSF.ASSETS: [{'id': 1, JSF.SYMBOLS: [{'id': 95, 'symbol': 'O', 'isin': 'US7561091049'}]},
                               {'id': 2, JSF.SYMBOLS: [{'id': 96, 'symbol': 'T', 'isin': 'US00206R1023'}]}]}
    ibkr._map_db_account = lambda _: 0
    ibkr._map_db_asset_by_symbol = lambda _: 0
    tax = lambda symbol, day: {'account': 1, 'symbol': symbol, 'timestamp': d2t(day), 'reported': d2t(day),
                               'amount': Decimal('-1'), 'action_id': '777', 'description': 'CASH DIVIDEND - US TAX'}
    with pytest.raises(Statement_ImportError) as refusal:
        ibkr.apply_taxes_withheld([tax(95, 250214), tax(95, 250314), tax(96, 250214)])
    assert str(refusal.value).count("\n") == 3
    assert 'O (US7561091049) 14/02/2025' in str(refusal.value) and 'T (US00206R1023)' in str(refusal.value)
    assert dumps[0][0] == [(1, 95), (1, 96)] and len(dumps) == 1
    assert dumps[0][1].count('Payments considered: 0') == 3   # the dump carries every refused tax in full

    monkeypatch.setattr(StatementIBKR, 'UnmatchedTaxesShown', 2)   # the rest are counted, not listed
    with pytest.raises(Statement_ImportError) as refusal:
        ibkr.apply_taxes_withheld([tax(95, 250214), tax(95, 250314), tax(96, 250214)])
    assert 'T (US00206R1023)' not in str(refusal.value) and str(refusal.value).endswith('log: 1')


# ----------------------------------------------------------------------------------------------------------------------
def test_ibkr_mlp_extra_tax_reported_separately_is_saved_as_fee():
    ibkr = StatementIBKR()
    ibkr._data = {
        JSF.ASSET_PAYMENTS: [
            {'id': 1, 'type': JSF.PAYMENT_DIVIDEND, 'account': 1, 'symbol': 161, 'timestamp': 1699042800,
             'amount': Decimal('5.25'), 'tax': Decimal('1.94'), 'description': 'USAC(US90290N1090) CASH DIVIDEND USD 0.525 PER SHARE (Ordinary Dividend)'},
        ],
        JSF.ASSETS: [{'id': 61, 'type': JSF.ASSET_MLP, JSF.SYMBOLS: [{'id': 161, 'symbol': 'USAC'}]}],
    }
    ibkr._map_db_account = lambda _: 0
    ibkr._map_db_asset_by_symbol = lambda _: 0

    taxes = [
        {'id': 10, 'type': 'Withholding Tax', 'source': 'CASH', 'account': 1, 'symbol': 161, 'currency': 1, 'timestamp': 1699042800,
         'reported': 1709078400, 'amount': Decimal('1.94'), 'description': 'USAC(US90290N1090) CASH DIVIDEND USD 0.525 PER SHARE - US TAX'},
        {'id': 11, 'type': 'Withholding Tax', 'source': 'CASH', 'account': 1, 'symbol': 161, 'currency': 1, 'timestamp': 1699042800,
         'reported': 1709078400, 'amount': Decimal('-1.94'), 'description': 'USAC(US90290N1090) CASH DIVIDEND USD 0.525 PER SHARE - US TAX'},
        {'id': 12, 'type': 'Withholding Tax', 'source': 'CASH', 'account': 1, 'symbol': 161, 'currency': 1, 'timestamp': 1699042800,
         'reported': 1724803200, 'amount': Decimal('-0.53'), 'description': 'USAC(US90290N1090) CASH DIVIDEND USD 0.525 PER SHARE - US TAX'},
    ]

    aggregated = ibkr.aggregate_taxes(taxes)

    assert [tax['amount'] for tax in aggregated] == [Decimal('-1.94'), Decimal('1.94')]
    extra_fees = [x for x in ibkr._data[JSF.ASSET_PAYMENTS] if x['type'] == JSF.PAYMENT_FEE]
    assert len(extra_fees) == 1
    assert extra_fees[0]['amount'] == Decimal('-0.53')
    assert extra_fees[0]['description'].endswith(' - Extra 10% tax due to IRS section 1446')


# The extra tax carries the actionID of its dividend, as a real statement gives it, and is stored as a fee
def test_ibkr_mlp_extra_tax_is_imported_as_fee(tmp_path, project_root, data_path, prepare_db_taxes):
    statement = StatementIBKR()
    statement.load(data_path + 'ibkr_mlp_extra_tax.xml')
    statement.match_db_ids()
    statement.import_into_db()

    imported = [x for x in JalAccount.get_all_accounts() if x.number() == 'U7654321F'][0]
    dividends = AssetPayment.get_list(imported.id(), subtype=AssetPayment.Dividend)
    assert len(dividends) == 1
    assert dividends[0].amount() == Decimal('5.25')
    assert dividends[0].tax() == Decimal('1.94')
    fees = AssetPayment.get_list(imported.id(), subtype=AssetPayment.AssetFee)
    assert len(fees) == 1
    assert fees[0].amount() == Decimal('-0.53')
    assert fees[0].note().endswith(' - Extra 10% tax due to IRS section 1446')

    # The ledger keeps the extra tax apart from the withholding one and arrives at the ending cash of the statement
    Ledger().rebuild(from_timestamp=0)
    booked = JalDB._read_to_list("SELECT book_account, category_id, SUM(CAST(amount AS REAL)) FROM ledger "
                                 "WHERE category_id IS NOT NULL GROUP BY book_account, category_id "
                                 "ORDER BY book_account, category_id")
    assert [(book, category, round(amount, 2)) for book, category, amount in booked] == [
        (BookAccount.Costs, PredefinedCategory.Fees, 0.53),
        (BookAccount.Costs, PredefinedCategory.Taxes, 1.94),
        (BookAccount.Incomes, PredefinedCategory.Dividends, -5.25)
    ]
    assert imported.get_asset_amount(d2t(240101), imported.currency()) == Decimal('2.78')


# An exercise record of a kind JAL doesn't know stops the import
def test_ibkr_unknown_option_exercise_type_halts_the_import():
    ibkr = StatementIBKR()
    ibkr._data = {JSF.TRADES: []}
    with pytest.raises(Statement_ImportError, match="Option E&A&E action isn't implemented: Cash Settlement"):
        ibkr.load_options([{'operation': 'Cash Settlement', 'symbol': 161, 'account': 1, 'number': '1'}])


# A cash transaction of a type that isn't imported stops the import and is named in the message
def test_ibkr_unsupported_cash_transaction_halts_the_import():
    ibkr = StatementIBKR()
    ibkr._data = {JSF.ASSET_PAYMENTS: [], JSF.TRANSFERS: [], JSF.INCOME_SPENDING: [], JSF.ASSETS: []}
    cash = lambda cash_type, amount: {
        'type': cash_type, 'account': 1, 'symbol': 0, 'currency': 1, 'timestamp': 1720210800,
        'timestamp_day_only': True, 'reported': 1720137600, 'amount': Decimal(amount), 'number': '', 'tid': '1',
        'action_id': '', 'description': 'SOMETHING'}
    with pytest.raises(Statement_ImportError) as refusal:
        ibkr.load_cash_transactions([cash('Broker Fees', '-1.5'), cash('Other Fees', '-3')])
    assert "'Broker Fees' -1.5: SOMETHING" in str(refusal.value)
    assert "Other Fees" not in str(refusal.value)
    assert ibkr._data[JSF.INCOME_SPENDING] == []      # nothing is taken from a statement that is refused


# A withholding that finds no vesting to be taken from stops the import
def test_ibkr_stock_award_withholding_without_vesting_halts_the_import():
    ibkr = StatementIBKR()
    ibkr._data = {JSF.ASSET_PAYMENTS: []}
    with pytest.raises(Statement_ImportError):
        ibkr.load_granted_stocks([{'account': 1, 'symbol': 161, 'award_date': 1700000000, 'vesting_date': 1720137600,
                                   'description': 'Stock Award Withholding', 'amount': Decimal('-0.1307'), 'price': '10'}])
    assert ibkr._data[JSF.ASSET_PAYMENTS] == []


# A new payment never takes an id that is reserved for a payment stored in the database (statement_payment_id)
def test_ibkr_new_payment_id_avoids_ids_reserved_for_stored_payments():
    ibkr = StatementIBKR()
    ibkr._data = {JSF.ASSET_PAYMENTS: [], JSF.TRANSFERS: [], JSF.INCOME_SPENDING: [], JSF.ASSETS: []}
    reserved = [ibkr.statement_payment_id(501), ibkr.statement_payment_id(502)]   # candidates that matched no tax
    ibkr.load_cash_transactions([{
        'type': 'Other Fees', 'account': 1, 'symbol': 161, 'currency': 1, 'timestamp': 1720210800,
        'timestamp_day_only': True, 'reported': 1720137600, 'amount': Decimal('-0.5'), 'number': '', 'tid': '1',
        'action_id': '777', 'description': 'AAA(US0000000001) ADR FEE'}])
    fee = ibkr._data[JSF.ASSET_PAYMENTS][0]
    assert fee['id'] not in reserved
    assert ibkr.mapped_id(JSF.ASSET_PAYMENTS, fee['id']) == 0


# A tax charged on a trade adds to the commission of that trade, a standalone one is a transaction tax of its asset
def test_ibkr_transaction_tax_adds_to_the_trade_fee(tmp_path, project_root, data_path, prepare_db_taxes):
    statement = StatementIBKR()
    statement.load(data_path + 'ibkr_transaction_tax.xml')

    trades = statement._data[JSF.TRADES]
    assert len(trades) == 1
    assert trades[0]['fee'] == Decimal('5.007792848')   # commission 1.987792848 + tax 3.02
    taxes = [x for x in statement._data[JSF.ASSET_PAYMENTS] if x['type'] == JSF.PAYMENT_TRANSACTION_TAX]
    assert [(x['amount'], x['number'], x['description']) for x in taxes] == \
           [(Decimal('-0.249018'), '10200887550', 'French Transaction Tax')]


# A holding bought out for cash is stored as a sale at the offer price
def test_ibkr_cash_merger_is_imported_as_sell_trade(tmp_path, project_root, data_path, prepare_db_taxes):
    statement = StatementIBKR()
    statement.load(data_path + 'ibkr_cash_merger.xml')
    statement.match_db_ids()
    statement.import_into_db()

    assert JalAccount(1).dump_trades() == [
        [1, 3, 1640031900, 1640031900, '18882610202', 1, 4, '-99', '20.75',
         'ACQD(US3333333333) MERGED(Voluntary Offer Allocation) FOR USD 20.75 PER SHARE (ACQD, ACQUIRED THERAPEUTICS INC, US3333333333)']
    ]


# ----------------------------------------------------------------------------------------------------------------------
def test_ibkr_spinoff_allows_fractional_entitlement_rounding():
    ibkr = StatementIBKR()
    ibkr._data = {
        JSF.ASSETS: [
            {'id': 1, JSF.SYMBOLS: [{'id': 11, 'symbol': 'SVAC', 'isin': 'US85521J1097'}]},
            {'id': 2, JSF.SYMBOLS: [{'id': 12, 'symbol': 'CYXTW', 'isin': 'US23284C1100'}]},
        ],
        JSF.CORP_ACTIONS: [],
    }

    action = {
        'type': 'spin-off',
        'account': 1,
        'symbol': 12,
        'asset_type': 'warrant',
        'timestamp': 1627331100,
        'number': '17255221054',
        'description': 'SVAC(US85521J1097) SPINOFF  1000000 FOR 2917329 (CYXTW, CYXTW 10SEP27 11.5 C, US23284C1100)',
        'quantity': Decimal('17'),
        'value': Decimal('30.77'),
        'proceeds': Decimal('0'),
        'code': ''
    }

    assert ibkr.load_spinoff([], [action]) == 1
    assert ibkr._data[JSF.CORP_ACTIONS][0]['symbol'] == 11
    assert ibkr._data[JSF.CORP_ACTIONS][0]['quantity'] == 50   # rounded to a whole number, so an int


# ----------------------------------------------------------------------------------------------------------------------
# A withholding tax belongs to the payment it was taken out of, and IBKR says which one by giving the payment, the
# tax and every later correction of that tax one and the same corporate action id. The correction arrives in the
# statement of the following February, by which time the payment is in the ledger and nothing but that id connects
# them - the correction names its own report date, and the payment's own date is a year behind.
def test_ibkr_tax_correction_of_a_later_year_finds_its_payment_by_action_id(tmp_path, project_root, data_path,
                                                                            prepare_db_taxes):
    first = StatementIBKR()
    first.load(data_path + 'ibkr_dividends_year1.xml')
    first.match_db_ids()
    first.import_into_db()

    imported = [x for x in JalAccount.get_all_accounts() if x.number() == 'U7654321F'][0]
    payment = AssetPayment.get_list(imported.id())[0]
    assert payment.number() == '136178726'          # stored under the corporate action it came from
    assert payment.amount() == Decimal('50')
    assert payment.tax() == Decimal('5')

    second = StatementIBKR()
    second.load(data_path + 'ibkr_dividends_year2.xml')
    second.match_db_ids()
    second.import_into_db()

    # 5.00 given back and 0.25 taken again, applied to the payment that was already stored rather than to a new one
    payments = AssetPayment.get_list(imported.id())
    assert len(payments) == 1
    assert payments[0].tax() == Decimal('0.25')
    assert payments[0].amount() == Decimal('50')


# Importing the statement with the correction again leaves the corrected tax as it is
def test_ibkr_tax_correction_imported_twice_is_applied_once(tmp_path, project_root, data_path, prepare_db_taxes,
                                                            monkeypatch):
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: QMessageBox.Yes)
    for statement_file in ['ibkr_dividends_year1.xml', 'ibkr_dividends_year2.xml', 'ibkr_dividends_year2.xml']:
        statement = StatementIBKR()
        statement.load(data_path + statement_file)
        statement.match_db_ids()
        statement.import_into_db()
    assert statement.skipped() == {'tax corrections that were applied already': 1}
    imported = [x for x in JalAccount.get_all_accounts() if x.number() == 'U7654321F'][0]
    payments = AssetPayment.get_list(imported.id())
    assert len(payments) == 1
    assert payments[0].tax() == Decimal('0.25')


# A tax that names an action nothing carries stops the import outright. Booking the payment without its correction
# would leave a tax figure quietly a year out of date, and nothing afterwards would point at it - so the statement is
# refused whole and nothing of it is kept.
def test_ibkr_tax_without_a_matching_action_halts_the_import(tmp_path, project_root, data_path, prepare_db_taxes,
                                                             monkeypatch):
    monkeypatch.setattr(Statement, 'save_debug_info', lambda self, **kwargs: None)
    statement = StatementIBKR()
    with pytest.raises(Statement_ImportError):
        statement.load(data_path + 'ibkr_dividends_year2.xml')   # the payment it corrects was never imported
    assert statement._data[JSF.ASSET_PAYMENTS] == []


# The dump left behind by a refusal has to be readable by someone who has never seen the account: the records of the
# one asset involved, as the statement gives them and as the ledger holds them, and the account number masked out so
# that the file can be sent on as it is.
def test_ibkr_refusal_dump_carries_the_asset_and_not_the_account(tmp_path, project_root, data_path, prepare_db_taxes,
                                                                 monkeypatch):
    first = StatementIBKR()
    first.load(data_path + 'ibkr_dividends_year1.xml')
    first.match_db_ids()
    first.import_into_db()
    # The stored payment loses the action id and moves a day, so neither the id nor the day can reach it any more
    JalDB._exec("UPDATE asset_payments SET number='x', timestamp=timestamp+86400", commit=True)

    dumps = []
    monkeypatch.setattr(Statement, 'save_debug_info', lambda self, **kwargs: dumps.append(kwargs['debug_info']))
    with pytest.raises(Statement_ImportError):
        StatementIBKR().load(data_path + 'ibkr_dividends_year2.xml')

    assert len(dumps) == 1
    assert 'TRSY' in dumps[0] and 'US1111111111' in dumps[0]   # the asset that could not be reconciled
    assert '136178726' in dumps[0]                             # the action the tax named
    assert 'U7654321F' not in dumps[0]                         # ... and never the account it belongs to
    assert 'U7654321' in dumps[0]                              # which is replaced by the placeholder
    assert 'balance="' not in dumps[0] or 'balance=""' in dumps[0]   # nor what the rest of the portfolio is worth


# A dump is written beside the database and named in the refusal. It opens with the versions and the statement
# period and the refusal it was written for, then the DETAIL cash records and the stored listings and dividends
def test_ibkr_refusal_dump_file_opens_with_versions_and_the_refusal(tmp_path, project_root, data_path,
                                                                     prepare_db_taxes, monkeypatch):
    first = StatementIBKR()
    first.load(data_path + 'ibkr_dividends_year1.xml')
    first.match_db_ids()
    first.import_into_db()
    JalDB._exec("UPDATE asset_payments SET number='x', timestamp=timestamp+86400", commit=True)

    with open(data_path + 'ibkr_dividends_year2.xml', 'r', encoding='utf-8') as xml_file:   # + a SUMMARY copy
        text = xml_file.read()
    tax = [x for x in text.splitlines() if 'amount="-0.25"' in x][0]
    with open(tmp_path / 'year2.xml', 'w', encoding='utf-8') as xml_file:
        xml_file.write(text.replace(tax, tax + "\n" + tax.replace('levelOfDetail="DETAIL"', 'levelOfDetail="SUMMARY"')))
    with pytest.raises(Statement_ImportError) as refusal:
        StatementIBKR().load(str(tmp_path / 'year2.xml'))
    dumps = list(tmp_path.glob('statement_error_log_*.txt'))
    assert len(dumps) == 1
    assert str(refusal.value).endswith(str(dumps[0]))
    lines = dumps[0].read_text(encoding='utf-8').splitlines()
    assert lines[1] == f"JAL {__version__}, schema {Setup.DB_REQUIRED_VERSION}, statement period 2025-01-01 - 2025-12-31"
    assert lines[3] == 'Refusal:'
    assert lines[5].startswith('Withholding tax matches no payment: ') and 'action 136178726' in lines[6]
    data = lines[lines.index('Statement data:') + 2:]
    assert sum(1 for x in data if x.startswith('<CashTransaction')) == 2 and 'SUMMARY' not in "\n".join(data)
    assert data[data.index('Database symbols (id, symbol, currency, active):') + 2].endswith(' TRSY USD active')
    dividends = data.index('Database dividends (oid, date, kind, number, amount, tax, note):')
    assert data[dividends + 2] == '    1 06/07/2024 dividend x 50 5 TRSY(US1111111111) CASH DIVIDEND USD 0.500000 ' \
                                  'PER SHARE (Ordinary Dividend)'


# A payment stored before the corporate action id was ever recorded carries none. Importing the same statement again
# once the id IS recorded must recognise that payment, not store a second copy of it beside the first.
def test_ibkr_a_payment_stored_without_an_action_id_is_not_imported_twice(tmp_path, project_root, data_path,
                                                                          prepare_db_taxes, monkeypatch):
    # Re-importing a period that is already covered is what the test is about, and that asks the user to confirm
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: QMessageBox.Yes)
    first = StatementIBKR()
    first.load(data_path + 'ibkr_dividends_year1.xml')
    first.match_db_ids()
    first.import_into_db()
    imported = [x for x in JalAccount.get_all_accounts() if x.number() == 'U7654321F'][0]
    payment = AssetPayment.get_list(imported.id())[0]
    JalDB._exec("UPDATE asset_payments SET number='' WHERE oid=:oid",   # as stored before this was recorded
                [(":oid", payment.oid())], commit=True)

    again = StatementIBKR()
    again.load(data_path + 'ibkr_dividends_year1.xml')
    again.match_db_ids()
    again.import_into_db()
    assert len(AssetPayment.get_list(imported.id())) == 1


# Loads and imports the given statement file, returns the payments of the test account
def _import_dividends(statement_file) -> list:
    statement = StatementIBKR()
    statement.load(str(statement_file))
    statement.match_db_ids()
    statement.import_into_db()
    account = [x for x in JalAccount.get_all_accounts() if x.number() == 'U7654321F'][0]
    return AssetPayment.get_list(account.id())


# The year-1 statement that also has the correction of year 2: the tax of 5 is given back and 0.25 is charged
def _year1_with_correction(tmp_path, data_path):
    records = [x for x in open(data_path + 'ibkr_dividends_year2.xml', encoding='utf-8') if '<CashTransaction ' in x]
    text = open(data_path + 'ibkr_dividends_year1.xml', encoding='utf-8').read()
    path = tmp_path / 'year1_corrected.xml'
    path.write_text(text.replace('</CashTransactions>', ''.join(records) + '</CashTransactions>'), encoding='utf-8')
    return path


# A dividend that is stored with its tax and actionID is recognised when its statement is imported again
@pytest.mark.parametrize("stored_number", ['136178726', ''])
def test_ibkr_dividend_with_tax_imported_twice_is_stored_once(tmp_path, project_root, data_path, prepare_db_taxes,
                                                              monkeypatch, stored_number):
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: QMessageBox.Yes)
    _import_dividends(data_path + 'ibkr_dividends_year1.xml')
    JalDB._exec("UPDATE asset_payments SET number=:number", [(":number", stored_number)], commit=True)
    payments = _import_dividends(data_path + 'ibkr_dividends_year1.xml')
    assert [(x.amount(), x.tax(), x.number()) for x in payments] == [(Decimal('50'), Decimal('5'), '136178726')]


# A statement with a dividend and a later correction of its tax updates the dividend stored before the correction
def test_ibkr_dividend_imported_again_with_its_correction_is_updated(tmp_path, project_root, data_path,
                                                                     prepare_db_taxes, monkeypatch):
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: QMessageBox.Yes)
    _import_dividends(data_path + 'ibkr_dividends_year1.xml')
    for _ in range(2):   # the second time the tax is corrected already
        payments = _import_dividends(_year1_with_correction(tmp_path, data_path))
        assert [(x.amount(), x.tax()) for x in payments] == [(Decimal('50'), Decimal('0.25'))]


# A stored tax that the statement never had stops the import with a dump, and the stored tax is kept
@pytest.mark.parametrize("stored_tax", ['0', '0.25', '7'])
def test_ibkr_dividend_stored_with_another_tax_halts_the_import(tmp_path, project_root, data_path, prepare_db_taxes,
                                                                monkeypatch, stored_tax):
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: QMessageBox.Yes)
    _import_dividends(data_path + 'ibkr_dividends_year1.xml')
    JalDB._exec("UPDATE asset_payments SET tax=:tax", [(":tax", stored_tax)], commit=True)
    with pytest.raises(Statement_ImportError, match='action 136178726'):
        _import_dividends(data_path + 'ibkr_dividends_year1.xml')
    dumps = list(tmp_path.glob('statement_error_log_*.txt'))
    assert len(dumps) == 1
    text = dumps[0].read_text(encoding='utf-8')
    assert 'the stored payment has another tax than the statement gives' in text
    assert 'amount 50 tax 5 action' in text and f'amount 50 tax {stored_tax} action' in text
    assert JalDB._read("SELECT tax FROM asset_payments") == stored_tax


# A dividend without tax records says nothing about its tax, the stored one stays
def test_ibkr_dividend_imported_again_without_tax_records_keeps_its_tax(tmp_path, project_root, data_path,
                                                                        prepare_db_taxes, monkeypatch):
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args, **kwargs: QMessageBox.Yes)
    _import_dividends(data_path + 'ibkr_dividends_year1.xml')
    lines = [x for x in open(data_path + 'ibkr_dividends_year1.xml', encoding='utf-8') if 'Withholding Tax' not in x]
    (tmp_path / 'no_tax.xml').write_text(''.join(lines), encoding='utf-8')
    payments = _import_dividends(tmp_path / 'no_tax.xml')
    assert [(x.amount(), x.tax()) for x in payments] == [(Decimal('50'), Decimal('5'))]


# IBKR gives a dividend and the payment in lieu of it one actionID; each tax and give-back belongs to its own kind
def _import_in_lieu_year(data_path, year):
    statement = StatementIBKR()
    statement.load(data_path + f'ibkr_dividend_in_lieu_year{year}.xml')
    statement.match_db_ids()
    statement.import_into_db()
    account = [x for x in JalAccount.get_all_accounts() if x.number() == 'U7654321F'][0]
    return sorted(AssetPayment.get_list(account.id()), key=lambda x: x.amount())


def test_ibkr_dividend_and_payment_in_lieu_share_one_action_id(tmp_path, project_root, data_path, prepare_db_taxes):
    in_lieu, dividend = _import_in_lieu_year(data_path, 1)
    assert (dividend.amount(), dividend.tax(), dividend.number()) == (Decimal('70'), Decimal('21'), '149000001')
    assert (in_lieu.amount(), in_lieu.tax(), in_lieu.number()) == (Decimal('0.7'), Decimal('0.21'), '149000001')
    in_lieu, dividend = _import_in_lieu_year(data_path, 2)
    assert (dividend.tax(), in_lieu.tax()) == (Decimal('0'), Decimal('0'))


# The same give-backs for payments that were stored without an actionID fall back on the day and the kind of payment
def test_ibkr_give_backs_find_dividend_and_payment_in_lieu_stored_without_action_id(tmp_path, project_root, data_path,
                                                                                    prepare_db_taxes):
    _import_in_lieu_year(data_path, 1)
    JalDB._exec("UPDATE asset_payments SET number=''", commit=True)
    in_lieu, dividend = _import_in_lieu_year(data_path, 2)
    assert (dividend.tax(), in_lieu.tax()) == (Decimal('0'), Decimal('0'))
    assert (dividend.number(), in_lieu.number()) == ('149000001', '149000001')   # matched by day, numbered again


# Stored dividends with one tax and no actionID: two give-backs dated on their payment day find theirs, the one
# dated on its report day is offered the only payment left - not one taken by another give-back, not a later one
def test_ibkr_give_back_on_its_report_day_is_offered_the_only_free_payment(prepare_db):
    payment = lambda i, day, tax: {'id': i, 'type': JSF.PAYMENT_DIVIDEND, 'account': 1, 'symbol': 95, 'number': '',
                                   'timestamp': d2t(day), 'amount': Decimal('40'), 'tax': Decimal(tax),
                                   'description': 'O CASH DIVIDEND'}
    ibkr = StatementIBKR()
    ibkr._data = {JSF.ASSET_PAYMENTS: [payment(1, 241010, '12'), payment(2, 250109, '12'), payment(3, 250717, '12'),
                                       payment(4, 251009, '12'), payment(5, 260409, '0')],
                  JSF.ASSETS: [{'id': 1, JSF.SYMBOLS: [{'id': 95, 'symbol': 'O', 'isin': 'US7561091049'}]}]}
    ibkr._map_db_account = lambda _: 0
    ibkr._map_db_asset_by_symbol = lambda _: 0
    give_back = lambda day, action: {'account': 1, 'symbol': 95, 'timestamp': d2t(day), 'reported': d2t(260202),
                                     'amount': Decimal('12'), 'action_id': action,
                                     'description': 'O CASH DIVIDEND - US TAX'}
    ibkr.questions = PickOnlyOffer()
    assert ibkr.apply_taxes_withheld([give_back(260202, '101'), give_back(250717, '103'),
                                      give_back(251009, '104')]) == 3
    assert ibkr.questions.passes[0] == [[Decimal('40')]]
    assert [(x['id'], x['tax'], x['number']) for x in ibkr._data[JSF.ASSET_PAYMENTS]] == \
           [(1, Decimal('12'), ''), (2, Decimal('0'), '101'), (3, Decimal('0'), '103'), (4, Decimal('0'), '104'),
            (5, Decimal('0'), '')]


# Dividend and tax records reported since 2026 must carry an actionID: a missing attribute asks for the Flex Query
# field, an empty one is refused as it is; a statement reported before 2026 loads without one
@pytest.mark.parametrize("year, action_id, refusal", [
    (2, None, "have no 'actionID' attribute:\n    10/04/2025 'Withholding Tax' 21: RLTY"),
    (2, '', "have an empty 'actionID':\n    10/04/2025 'Withholding Tax' 21: RLTY"),
    (1, None, None)])
def test_ibkr_dividend_records_since_2026_need_an_action_id(tmp_path, project_root, data_path, prepare_db_taxes,
                                                           year, action_id, refusal):
    text = open(data_path + f'ibkr_dividend_in_lieu_year{year}.xml', encoding='utf-8').read()
    replacement = '' if action_id is None else f'actionID="{action_id}" '
    (tmp_path / 'statement.xml').write_text(text.replace('actionID="149000001" ', replacement), encoding='utf-8')
    statement = StatementIBKR()
    if refusal is None:
        statement.load(str(tmp_path / 'statement.xml'))
        assert [x['number'] for x in statement._data[JSF.ASSET_PAYMENTS]] == ['', '']
        return
    with pytest.raises(Statement_ImportError) as error:
        statement.load(str(tmp_path / 'statement.xml'))
    assert refusal in str(error.value)
    assert ("Enable the field 'Action ID'" in str(error.value)) == (action_id is None)


# Places rows one by one, as a user would, on the only payment offered, while any row has one. Keeps the rows asked
# and the amounts of the payments each pass offered.
class PickOnlyOffer(ImportQuestions):
    def __init__(self):
        super().__init__()
        self.asked = []
        self.passes = []

    def ask_tax_payments(self, rows: list, offers):
        self.asked += rows
        picks = {}
        while True:
            offered = [offers(i, picks) if i not in picks else [] for i in range(len(rows))]
            self.passes.append([[x['amount'] for x in row] for row in offered])
            row = next((i for i, x in enumerate(offered) if len(x) == 1), None)
            if row is None:
                return [picks.get(i) for i in range(len(rows))]
            picks[row] = offered[row][0]['id']


# The year-2 give-backs of payments stored without an actionID, the dividend's one dated on the given day
def _import_in_lieu_give_backs_on(tmp_path, data_path, day: str, questions: ImportQuestions):
    _import_in_lieu_year(data_path, 1)
    JalDB._exec("UPDATE asset_payments SET number=''", commit=True)
    text = open(data_path + 'ibkr_dividend_in_lieu_year2.xml', encoding='utf-8').read()
    text = text.replace('dateTime="20250410;202000" settleDate="20250410" amount="21"',
                        f'dateTime="{day};202000" settleDate="{day}" amount="21"')
    (tmp_path / 'year2.xml').write_text(text, encoding='utf-8')
    statement = StatementIBKR()
    statement.questions = questions
    statement.load(str(tmp_path / 'year2.xml'))
    statement.match_db_ids()
    statement.import_into_db()


# A give-back dated on its report day finds no payment by itself; the user places it and the payment takes its actionID
def test_ibkr_user_places_a_give_back_dated_on_its_report_day(tmp_path, project_root, data_path, prepare_db_taxes):
    questions = PickOnlyOffer()
    _import_in_lieu_give_backs_on(tmp_path, data_path, '20260202', questions)
    assert [(x['asset'], [y['amount'] for y in x['records']]) for x in questions.asked] == \
           [('RLTY (US2222222222)', [Decimal('21')])]
    assert questions.passes[0] == [[Decimal('70')]]   # the payment in lieu is of another kind
    account = [x for x in JalAccount.get_all_accounts() if x.number() == 'U7654321F'][0]
    in_lieu, dividend = sorted(AssetPayment.get_list(account.id()), key=lambda x: x.amount())
    assert (dividend.tax(), dividend.number()) == (Decimal('0'), '149000001')
    assert (in_lieu.tax(), in_lieu.number()) == (Decimal('0'), '149000001')    # matched by its day


# Without an answer the give-back stops the import as before
def test_ibkr_give_back_left_unplaced_halts_the_import(tmp_path, project_root, data_path, prepare_db_taxes,
                                                       monkeypatch):
    monkeypatch.setattr(StatementIBKR, 'save_debug_info', lambda self, assets: None)
    with pytest.raises(Statement_ImportError, match="withholding taxes that match no payment: 1"):
        _import_in_lieu_give_backs_on(tmp_path, data_path, '20260202', ImportQuestions())


# A give-back after March can't correct a payment of the previous year, so nothing is offered and nothing asked
def test_ibkr_give_back_outside_its_window_is_not_offered(tmp_path, project_root, data_path, prepare_db_taxes,
                                                          monkeypatch):
    monkeypatch.setattr(StatementIBKR, 'save_debug_info', lambda self, assets: None)
    questions = PickOnlyOffer()
    with pytest.raises(Statement_ImportError):
        _import_in_lieu_give_backs_on(tmp_path, data_path, '20260401', questions)
    assert questions.asked == []


@pytest.mark.parametrize("day, since", [(260101, 250101), (260331, 250101), (260401, 260101), (261231, 260101)])
def test_ibkr_tax_window_reaches_the_previous_year_until_march(day, since):
    assert StatementIBKR._tax_window_start(d2t(day) + 3600) == d2t(since)


# A correction that doesn't fit the payment it matched fits nothing else either: nothing to offer, nothing asked
def test_ibkr_correction_that_does_not_fit_its_payment_is_refused(monkeypatch):
    monkeypatch.setattr(Statement, 'save_debug_info', lambda self, **kwargs: None)
    ibkr, taxes = ibkr_with_corrected_payment('4')
    ibkr.questions = PickOnlyOffer()
    with pytest.raises(Statement_ImportError, match="match no payment: 2"):
        ibkr.apply_taxes_withheld(taxes)
    assert ibkr.questions.asked == []


# Two corrections of one payment, each a give-back and a new charge: the second fits only once the first is placed
def test_ibkr_second_correction_is_offered_once_the_first_is_placed():
    ibkr = StatementIBKR()
    ibkr._data = {
        JSF.ASSET_PAYMENTS: [{'id': 1, 'type': JSF.PAYMENT_DIVIDEND, 'account': 1, 'symbol': 95, 'number': '',
                              'timestamp': d2t(250110), 'amount': Decimal('50'), 'tax': Decimal('10'),
                              'description': 'O CASH DIVIDEND'}],
        JSF.ASSETS: [{'id': 1, JSF.SYMBOLS: [{'id': 95, 'symbol': 'O', 'isin': 'US7561091049'}]}]
    }
    ibkr._map_db_account = lambda _: 0
    ibkr._map_db_asset_by_symbol = lambda _: 0
    tax = lambda day, amount: {'account': 1, 'symbol': 95, 'timestamp': d2t(day), 'reported': d2t(day),
                               'amount': Decimal(amount), 'action_id': '777', 'description': 'O CASH DIVIDEND - US TAX'}
    ibkr.questions = PickOnlyOffer()
    assert ibkr.apply_taxes_withheld([tax(260210, '5'), tax(260210, '-3'), tax(260202, '10'), tax(260202, '-5')]) == 4
    assert [[y['amount'] for y in x['records']] for x in ibkr.questions.asked] == \
           [[Decimal('5'), Decimal('-3')], [Decimal('10'), Decimal('-5')]]
    assert ibkr.questions.passes == [[[], [Decimal('50')]], [[Decimal('50')], []], [[], []]]
    assert (ibkr._data[JSF.ASSET_PAYMENTS][0]['tax'], ibkr._data[JSF.ASSET_PAYMENTS][0]['number']) == \
           (Decimal('3'), '777')


# An ADR fee names the asset it was charged on and is stored as a fee of that asset; a fee that names none stays
# an ordinary spending
def test_ibkr_adr_fee_is_imported_as_depositary_fee(tmp_path, project_root, data_path, prepare_db_taxes):
    statement = StatementIBKR()
    statement.load(data_path + 'ibkr_adr_fee.xml')
    statement.match_db_ids()
    statement.import_into_db()

    imported = [x for x in JalAccount.get_all_accounts() if x.number() == 'U7654321'][0]
    fees = AssetPayment.get_list(imported.id(), subtype=AssetPayment.DepositaryFee)
    assert len(fees) == 1
    assert fees[0].amount() == Decimal('-4')
    assert fees[0].timestamp() == d2t(251111) + 20 * 3600 + 20 * 60
    assert fees[0].number() == '160219822'
    assert fees[0].note() == 'ERIC(294821608) ADR Fee USD 0.02 PER SHARE - FEE'
    assert fees[0].asset().name() == 'ERICSSON (LM) TEL-SP ADR'
    spendings = JalDB._read_to_list("SELECT amount, category_id, note FROM action_details")
    assert spendings == [['-0.01', PredefinedCategory.Fees, 'U******1:US CONSOLIDATED SNAPSHOT FOR OCT 2025']]

    # Both are costs of the same category and together they arrive at the ending cash of the statement
    Ledger().rebuild(from_timestamp=0)
    booked = JalDB._read_to_list("SELECT book_account, category_id, SUM(CAST(amount AS REAL)) FROM ledger "
                                 "WHERE category_id IS NOT NULL GROUP BY book_account, category_id")
    assert [(book, category, round(amount, 2)) for book, category, amount in booked] == [
        (BookAccount.Costs, PredefinedCategory.Fees, 4.01)]
    assert imported.get_asset_amount(d2t(260101), imported.currency()) == Decimal('-4.01')


# A split reported as one change of quantity gives back the whole numbers it started from
@pytest.mark.parametrize("ratio, delta, held, result", [
    ("7 FOR 3", '12', '9', '21'),       # 7/3 has no finite decimal form
    ("1 FOR 3", '-20', '30', '10'),
    ("1 FOR 7", '-60', '70', '10'),
    ("3 FOR 2", '0.75', '1.5', '2.25')
])
def test_ibkr_split_quantity_is_exact(ratio, delta, held, result):
    ibkr = StatementIBKR()
    ibkr._data = {JSF.CORP_ACTIONS: []}
    record = {'type': JSF.ACTION_SPLIT, 'account': 1, 'symbol': 161, 'timestamp': 1720137600, 'number': '1',
              'quantity': Decimal(delta), 'description': f"AAA(US0000000001) SPLIT {ratio} (AAA, AAA INC, US0000000001)"}
    withdrawn, received = ([record], []) if Decimal(delta) < 0 else ([], [record])
    assert ibkr.load_split(withdrawn, received) == 1
    action = ibkr._data[JSF.CORP_ACTIONS][0]
    assert str(action['quantity']) == held
    assert [str(x['quantity']) for x in action['outcome']] == [result]


# ----------------------------------------------------------------------------------------------------------------------
# A reversed dividend is dropped together with its reversal. The match is exact first, then ignoring the description,
# then ignoring the report date; a reversal that matches nothing stops the import
def test_ibkr_dividend_reversal_is_matched_in_three_ways(prepare_db):
    ibkr = StatementIBKR()
    paid = lambda symbol, description, reported: {
        'type': 'Dividends', 'account': 1, 'symbol': symbol, 'currency': 1, 'timestamp': 1720210800,
        'reported': reported, 'amount': Decimal('50'), 'action_id': str(symbol), 'description': description}
    reversed_ = lambda symbol, description, reported: {**paid(symbol, description, reported), 'amount': Decimal('-50')}
    kept = paid(14, 'KEPT CASH DIVIDEND', 1720137600)
    dividends = [
        paid(11, 'AAA CASH DIVIDEND', 1720137600), reversed_(11, 'AAA CASH DIVIDEND - REVERSAL', 1720137600),
        paid(12, 'BBB CASH DIVIDEND (Ordinary Dividend)', 1720137600), reversed_(12, 'CANCEL BBB CASH DIVIDEND', 1720137600),
        paid(13, 'CCC CASH DIVIDEND', 1720137600), reversed_(13, 'CCC CASH DIVIDEND - REVERSAL', 1725148800),
        kept]
    assert ibkr.aggregate_dividends(dividends) == [kept]

    with pytest.raises(Statement_ImportError):
        ibkr.aggregate_dividends([kept, reversed_(15, 'DDD CASH DIVIDEND - REVERSAL', 1720137600)])


# A tax withheld in two equal parts and reversed once leaves one part: the reversal takes a record, not every equal one
def test_ibkr_tax_reversal_takes_one_of_identical_parts():
    ibkr = StatementIBKR()
    ibkr._data = {JSF.ASSET_PAYMENTS: [],
                  JSF.ASSETS: [{'id': 61, 'type': JSF.ASSET_STOCK, JSF.SYMBOLS: [{'id': 161, 'symbol': 'AAA'}]}]}
    tax = lambda amount: {
        'type': 'Withholding Tax', 'account': 1, 'symbol': 161, 'currency': 1, 'timestamp': 1720210800,
        'reported': 1720137600, 'amount': Decimal(amount), 'action_id': '777',
        'description': 'AAA(US0000000001) CASH DIVIDEND - US TAX'}
    assert ibkr.aggregate_taxes([tax('-5'), tax('-5'), tax('5')]) == [tax('-5')]


# A dividend and its tax, both reversed two months later under another report date, leave nothing behind
def test_ibkr_reversed_dividend_takes_its_reversed_tax_with_it(tmp_path, project_root, data_path, prepare_db_taxes):
    statement = StatementIBKR()
    statement.load(data_path + 'ibkr_dividend_reversal.xml')
    assert statement._data[JSF.ASSET_PAYMENTS] == []


# ... and a tax that was not reversed with its dividend has no payment left to belong to, so the import is refused
def test_ibkr_tax_left_by_a_reversed_dividend_halts_the_import(tmp_path, project_root, data_path, prepare_db_taxes,
                                                               monkeypatch):
    monkeypatch.setattr(Statement, 'save_debug_info', lambda self, **kwargs: None)
    with open(data_path + 'ibkr_dividend_reversal.xml', 'r', encoding='utf-8') as xml_file:
        lines = xml_file.read().splitlines()
    tax_reversals = [x for x in lines if 'type="Withholding Tax"' in x and 'reportDate="20240901"' in x]
    assert len(tax_reversals) == 1
    without_tax_reversal = tmp_path / 'tax_not_reversed.xml'
    without_tax_reversal.write_text('\n'.join(x for x in lines if x not in tax_reversals), encoding='utf-8')

    statement = StatementIBKR()
    with pytest.raises(Statement_ImportError, match="withholding taxes that match no payment"):
        statement.load(str(without_tax_reversal))


# Messages that come from the base classes are translated for an IBKR statement as well as its own ones
def test_ibkr_messages_of_base_classes_are_translated(project_root):
    translator = QTranslator()
    assert translator.load(project_root + '/jal/languages/ru.qm')
    QCoreApplication.installTranslator(translator)
    try:
        ibkr = StatementIBKR()
        for message in ["Securities loaded: ",          # StatementIBKR
                        "Failed to load attribute: ",   # StatementXML
                        "Symbol id not found: "]:       # Statement
            assert ibkr.tr(message) != message
    finally:
        QCoreApplication.removeTranslator(translator)


# ----------------------------------------------------------------------------------------------------------------------
# A real 2 for 1 split of XLE that adjusts a short call written on it. The record of the option has the actionID of
# the record of the stock, counts contracts and names the option by the symbol it got with the halved strike.
# The profit is the 'fifoPnlRealized' that IBKR reports for the expiration of the option.
def test_ibkr_split_adjusts_a_short_option(tmp_path, project_root, data_path, prepare_db_taxes):
    statement = StatementIBKR()
    statement.load(data_path + 'ibkr_option_split.xml')

    ticker = lambda symbol_id: statement._symbol(symbol_id)['symbol']
    splits = [(ticker(x['symbol']), x['quantity'], ticker(x['outcome'][0]['symbol']), x['outcome'][0]['quantity'],
               x['outcome'][0]['share'], x['type']) for x in statement._data[JSF.CORP_ACTIONS]]
    assert sorted(splits) == [
        ('XLE', Decimal('100'), 'XLE', Decimal('200'), Decimal('1'), JSF.ACTION_SPLIT),
        ('XLE 251226C00046750', Decimal('-100'), 'XLE 251226C00046750', Decimal('-200'), Decimal('1'), JSF.ACTION_SPLIT)
    ]
    options = [x for x in statement._data[JSF.ASSETS] if x['type'] == JSF.ASSET_OPTION]
    assert [sorted(s['symbol'] for s in x[JSF.SYMBOLS]) for x in options] == [
        ['XLE 251226C00046750', 'XLE 251226C00093500']]   # one option under the symbols of both strikes

    statement.validate_format()
    statement.match_db_ids()
    statement.import_into_db()
    Ledger().rebuild(from_timestamp=0)

    assert JalAsset(4).symbol_id(SymbolId.FIGI) == 'BBG000BJ20S2'
    assert JalAsset(5).symbol_id(SymbolId.FIGI) == 'BBG01YDDY9Y7'
    deals = JalAccount(1).closed_trades_list()
    assert [(x.asset().id(), x.qty(), x.open_qty(), x.open_price(adjusted=True), x.close_price(), x.profit())
            for x in deals] == [(5, Decimal('-200'), Decimal('-100'), Decimal('0.925'), Decimal('0'), Decimal('184.37131'))]
    amounts = LedgerAmounts("amount_acc")
    assert amounts[(BookAccount.Assets, 1, 4)] == Decimal('200')
    assert amounts[(BookAccount.Assets, 1, 5)] == Decimal('0')


# The option was sold in one statement and adjusted in the next one: it is found in the database by its FIGI
def test_ibkr_adjusted_option_joins_the_option_stored_before(tmp_path, project_root, data_path, prepare_db_taxes):
    with open(data_path + 'ibkr_option_split.xml', 'r', encoding='utf-8') as xml_file:
        lines = xml_file.read().splitlines()
    is_later = lambda x: x.startswith('<CorporateAction ') or 'tradeDate="20251226"' in x or \
                         (x.startswith('<SecurityInfo ') and 'assetCategory="OPT"' in x)
    assert len([x for x in lines if is_later(x)]) == 4
    parts = {'november.xml': [x for x in lines if not is_later(x)],
             'december.xml': [x.replace('fromDate="20251101"', 'fromDate="20251201"') for x in lines
                              if not x.startswith('<Trade ') or is_later(x)]}
    for name, part in parts.items():
        (tmp_path / name).write_text('\n'.join(part), encoding='utf-8')
        statement = StatementIBKR()
        statement.load(str(tmp_path / name))
        statement.match_db_ids()
        statement.import_into_db()
    Ledger().rebuild(from_timestamp=0)

    option = JalAsset(5)
    assert option.symbol() == 'XLE 251226C00046750'   # the symbol of the adjusted option replaced the former one
    assert [x.profit() for x in JalAccount(1).closed_trades_list(asset=option)] == [Decimal('184.37131')]
    assert LedgerAmounts("amount_acc")[(BookAccount.Assets, 1, 5)] == Decimal('0')


# Without FIGI an adjusted option is another asset than the one that was sold, so the import asks for the field
def test_ibkr_option_action_without_figi_halts_the_import(tmp_path, project_root, data_path, prepare_db_taxes,
                                                          monkeypatch):
    dumps = []
    monkeypatch.setattr(Statement, 'save_debug_info', lambda self, **kwargs: dumps.append(kwargs['debug_info']))
    with pytest.raises(Statement_ImportError) as refusal:
        load_changed(tmp_path, data_path, 'ibkr_option_split.xml', ' figi="BBG01YDDY9Y7"', '', count=4)
    assert "'figi' attribute" in str(refusal.value) and 'Flex Query' in str(refusal.value)
    assert 'XLE 251226C00046750' in str(refusal.value)
    assert dumps == []                          # nothing to report - it is the query that has to be fixed



# ----------------------------------------------------------------------------------------------------------------------
# One listing traded under two tickers with no corporate action between them. SecurityInfo names the
# ticker at the end of the period, so that listing stays live whatever order the records come in.
def _import_ibkr(path):
    statement = StatementIBKR()
    statement.load(path)
    statement.validate_format()
    statement.match_db_ids()
    statement.import_into_db()
    Ledger().rebuild(from_timestamp=0)


def _listings_by_isin(isin) -> tuple:
    asset_id = JalDB._read("SELECT s.asset_id FROM asset_symbol s JOIN symbol_ids i ON i.symbol_id=s.id "
                           "WHERE i.id_type=:isin AND i.id_value=:value", [(":isin", SymbolId.ISIN), (":value", isin)])
    listings = JalDB._read_to_list("SELECT symbol, active FROM asset_symbol WHERE asset_id=:id ORDER BY id",
                                   [(":id", asset_id)])
    return asset_id, [tuple(x) for x in listings]


def test_ibkr_ticker_drift_keeps_the_base_ticker_live(data_path, prepare_db_taxes):
    _import_ibkr(data_path + 'ibkr_ticker_drift_brtx.xml')     # bought as BRTX, sold as BRTXQ (Q - bankruptcy)
    asset_id, listings = _listings_by_isin('US0906554086')
    assert sorted(listings) == [('BRTX', 1), ('BRTXQ', 0)]
    assert JalAsset(asset_id).symbol(2) == 'BRTX'
    assert JalAccount(1).get_asset_amount(d2t(201231), asset_id) == Decimal('0')


def test_ibkr_temporary_ticker_after_a_reverse_split(data_path, prepare_db_taxes):
    _import_ibkr(data_path + 'ibkr_temp_ticker_ewll.xml')      # EWLL.OLD 1:50 -> EWLLD, then traded as EWLL
    old_id, listings = _listings_by_isin('US30051D1063')
    new_id, _ = _listings_by_isin('US30051D2053')
    assert old_id == new_id                                    # the split keeps one asset, with a listing per period
    assert sorted(listings) == [('EWLL', 0), ('EWLL', 1), ('EWLLD', 0)]
    assert JalAsset(new_id).symbol(2) == 'EWLL'
    assert _action_links() == [(CorporateAction.Split, new_id, new_id, '1', 1)]
    assert JalAccount(1).get_asset_amount(d2t(201231), new_id) == Decimal('170000')


# ----------------------------------------------------------------------------------------------------------------------
# Corporate actions that change an ISIN. A split and a confirmed rename keep one asset with a listing per period; a
# change that can't be confirmed keeps two assets linked by the action. Cut from real 2020 statements; the actions
# carry SYNT-EXAMPLE ids.
def _action_links() -> list:
    return [tuple(x) for x in JalDB._read_to_list(
        "SELECT a.type, w.asset_id, r_s.asset_id, r.value_share, r.keep_date FROM asset_actions a "
        "JOIN asset_symbol w ON w.id=a.symbol_id JOIN asset_action_results r ON r.action_id=a.oid "
        "JOIN asset_symbol r_s ON r_s.id=r.symbol_id ORDER BY a.timestamp")]


def test_ibkr_reverse_split_keeping_the_ticker(data_path, prepare_db_taxes):
    _import_ibkr(data_path + 'ibkr_rs_same_ticker.xml')     # USO 1:8, SOXS 1:12, HEXO 1:4 - each with a new ISIN
    assets = []
    for old_isin, new_isin, ticker in (('US91232N1081', 'US91232N2071', 'USO'), ('US25460E1828', 'US25460G6908', 'SOXS'),
                                       ('CA4283041099', 'CA4283043079', 'HEXO')):
        old_id, listings = _listings_by_isin(old_isin)
        assert _listings_by_isin(new_isin)[0] == old_id and sorted(listings) == [(ticker, 0), (ticker, 1)]
        assets.append(old_id)
    assert _action_links() == [(CorporateAction.Split, x, x, '1', 1) for x in assets]
    holdings = [JalAccount(1).get_asset_amount(d2t(201231), x) for x in assets]
    assert holdings == [Decimal('0'), Decimal('0'), Decimal('25')]
    assert JalDB._read("SELECT count(*) FROM trades_closed") == 11


def test_ibkr_isin_change_that_is_a_reverse_merger(data_path, prepare_db_taxes):
    _import_ibkr(data_path + 'ibkr_ic_reverse_merger.xml')  # MNLO -> VYNE, reported as a plain ISIN change
    old_id, old_listings = _listings_by_isin('US5868581027')
    new_id, new_listings = _listings_by_isin('US92941V1008')
    assert old_listings == [('MNLO', 0)] and new_listings == [('VYNE', 1)]
    assert _action_links() == [(CorporateAction.SymbolChange, old_id, new_id, '1', 1)]
    assert JalAccount(1).get_asset_amount(d2t(201231), new_id) == Decimal('75')


# GHHC -> VITX in four legs, two of them correcting the others: they net to 10000 shares. An ISIN change without FIGIs
# is a rename only if the user says so - otherwise two assets linked by the action.
@pytest.mark.parametrize("same_security", [False, True])
def test_ibkr_isin_change_with_corrective_legs(data_path, prepare_db_taxes, same_security):
    statement = StatementIBKR()
    statement.load(data_path + 'ibkr_ic_four_legs.xml')
    statement.validate_format()
    statement.questions.same_security = same_security
    statement.match_db_ids()
    statement.import_into_db()
    Ledger().rebuild(from_timestamp=0)
    old_id, _ = _listings_by_isin('US36252P1030')
    new_id, listings = _listings_by_isin('US92850X1054')
    assert (old_id == new_id) == same_security
    assert _action_links() == [(CorporateAction.SymbolChange, old_id, new_id, '1', 1)]
    assert JalDB._read("SELECT qty FROM asset_actions") == '1E+4'
    assert JalAccount(1).get_asset_amount(d2t(201231), new_id) == Decimal('10000')


# A reverse split that also renames: ValueSetters (VSTR) 1:2000 becomes Netcapital, traded as VSTRD, then NCPL.
# A split keeps one asset whatever the name, with the end-of-period ticker live.
def test_ibkr_reverse_split_with_a_rename(data_path, prepare_db_taxes):
    _import_ibkr(data_path + 'ibkr_rs_rename_vstr.xml')
    old_id, listings = _listings_by_isin('US92046U1060')
    new_id, _ = _listings_by_isin('US64113L1035')
    assert old_id == new_id
    assert sorted(listings) == [('NCPL', 1), ('VSTR', 0), ('VSTRD', 0)]
    assert JalAsset(new_id).symbol(2) == 'NCPL'
    assert JalAsset(new_id).name() == 'NETCAPITAL INC'
    assert _action_links() == [(CorporateAction.Split, new_id, new_id, '1', 1)]
    assert JalAccount(1).get_asset_amount(d2t(201231), new_id) == Decimal('3')     # 3.5 less 0.5 paid in cash


# UPZS 1:250 (traded as UPZSD, a status suffix, then UPZS again), then an ISIN change into GMPR: three ISINs and four
# tickers. Confirmed as one security it is one asset with GMPR live; otherwise two assets linked by the change.
@pytest.mark.parametrize("same_security", [False, True])
def test_ibkr_reverse_split_then_isin_change(data_path, prepare_db_taxes, same_security):
    statement = StatementIBKR()
    statement.load(data_path + 'ibkr_chain_upzs_gmpr.xml')
    statement.validate_format()
    statement.questions.same_security = same_security
    statement.match_db_ids()
    statement.import_into_db()
    Ledger().rebuild(from_timestamp=0)
    first_id, listings = _listings_by_isin('US90916J4094')
    split_id, _ = _listings_by_isin('US90916J5083')
    last_id, last_listings = _listings_by_isin('US38356C1036')
    assert first_id == split_id and (split_id == last_id) == same_security
    if same_security:
        assert sorted(listings) == [('GMPR', 1), ('UPZS', 0), ('UPZS', 0), ('UPZSD', 0)]
    else:
        assert sorted(listings) == [('UPZS', 0), ('UPZS', 0), ('UPZSD', 0)] and last_listings == [('GMPR', 1)]
    assert JalAsset(last_id).symbol(2) == 'GMPR'
    assert _action_links() == [(CorporateAction.Split, first_id, first_id, '1', 1),
                               (CorporateAction.SymbolChange, split_id, last_id, '1', 1)]
    assert JalAccount(1).get_asset_amount(d2t(201231), split_id) == (Decimal('9228') if same_security else Decimal('0'))
    assert JalAccount(1).get_asset_amount(d2t(201231), last_id) == Decimal('9228')   # 4228 converted + 5000 bought


# Several statements are put in order of their dates. Windows opens a text file in an encoding of its own, which has no
# character for some bytes of a UTF-8 name
@pytest.mark.parametrize("encoding, name", [('cp1252', 'Álvaro'), ('cp1251', 'Иван'), ('utf-8', 'Мария')])
def test_statements_are_ordered_whatever_the_system_encoding(tmp_path, monkeypatch, encoding, name):
    files = []
    for year in (2022, 2021):
        files.append(str(tmp_path / f"{year}.xml"))
        with open(files[-1], 'w', encoding='utf-8') as file:
            file.write(f'<FlexStatement accountId="U1" fromDate="{year}0101" toDate="{year}1231" period="">'
                       f'<AccountInformation name="{name}" />')
    monkeypatch.setattr(ibkr_module, 'open', lambda path, **kwargs: open(path, **{'encoding': encoding, **kwargs}), raising=False)
    assert StatementIBKR.order_statements(files) == files[::-1]
