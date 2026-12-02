from decimal import Decimal

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_taxes
from tests.helpers import d2t, create_assets, create_quotes, create_trades, symbol_id_for
from jal.constants import PredefinedAsset
from jal.db.account import JalAccountCreator
from jal.db.ledger import Ledger
from jal.db.operations import LedgerTransaction, AssetIncome
from jal.data_export.tax_reports.russia import TaxesRussia
from jal.data_export.ru_ndfl3 import Ru_NDFL3, FOREIGN_SECTION, DOMESTIC_SECTION


# One crypto deal on a US exchange account, one deal and a staking reward on a wallet without a country (2025)
def _crypto_report():
    wallet = JalAccountCreator(currency_id=2, number='', name='Wallet', investing=1).commit()   # ID 2, no country
    create_assets([("AAA", "Coin A", "", 2, PredefinedAsset.Crypto, 0)])                       # ID 4
    create_quotes(2, 1, [(d2t(250301), 90.0), (d2t(250310), 80.0), (d2t(250402), 90.0), (d2t(250410), 80.0),
                         (d2t(250415), 85.0)])
    create_quotes(4, 2, [(d2t(250415), 20.0)])
    create_trades(1, [(d2t(250301), d2t(250301), 4, 10, 10, 1, "buy-1"),
                      (d2t(250310), d2t(250310), 4, -10, 15, 0.5, "sell-1")])
    create_trades(wallet.id(), [(d2t(250402), d2t(250402), 4, 5, 10, 0, "buy-2"),
                                (d2t(250410), d2t(250410), 4, -5, 12, 0, "sell-2")])
    LedgerTransaction.create_new(LedgerTransaction.AssetIncome, {
        'timestamp': d2t(250415), 'type': AssetIncome.StakingReward, 'account_id': wallet.id(),
        'symbol_id': symbol_id_for(4), 'amount': '2', 'tax': '0', 'number': '', 'note': 'reward'})
    Ledger().rebuild(from_timestamp=0)
    taxes = TaxesRussia()
    return taxes, taxes.prepare_tax_report(2025, [1, wallet.id()])


# The exchange's deal is a foreign line under the account's country; the wallet's deal and reward are domestic lines
# of one source named after the wallet, in RUB, by month
def test_crypto_lines_by_account_country(prepare_db_taxes):
    taxes, report = _crypto_report()
    form = Ru_NDFL3(2025)
    form.update_taxes(report, taxes.sheet_parameters())

    foreign, = form._tax_form[FOREIGN_SECTION]
    assert {k: foreign[k] for k in ('SourseName', 'CountryCode1', 'IncomeGetDate', 'CurrencyCode', 'CurrencyExchange',
                                    'IncomeSum', 'IncomeRoubleSum', 'IncomeCod', 'SubtractCod', 'SubtractSum')} == \
           {'SourseName': "Доход от сделки с AAA", 'CountryCode1': "840", 'IncomeGetDate': "2025-03-10T00:00:00",
            'CurrencyCode': "840", 'CurrencyExchange': 8000.0, 'IncomeSum': 150.0, 'IncomeRoubleSum': 12000.0,
            'IncomeCod': "6035", 'SubtractCod': "435", 'SubtractSum': 9130.0}   # 10 x 10 x 90 + 1 x 90 + 0.5 x 80

    source, = form._tax_form[DOMESTIC_SECTION]
    assert (source['SourseName'], source['INN'], source['IncomeSum13']) == ("Wallet", "", 8200.0)
    assert [(x['Month'], x['IncomeCod'], x['IncomeSum'], x['SubtractCod'], x['SubtractSum'])
            for x in source['Income13List']] == [(4, "6035", 4800.0, "435", 4500.0),   # 5 x 12 x 80, 5 x 10 x 90
                                                 (4, "4800", 3400.0, "0", 0.0)]        # 2 x 20 x 85
    assert all(x['AgrDate'] == "2025-01-01T00:00:00" for x in source['Income13List'])


# The wallet's crypto sheets say how it is filed; a saved file counts its sources and marks the domestic content
def test_crypto_domestic_header_and_saved_file(prepare_db_taxes, tmp_path):
    taxes, report = _crypto_report()
    text = TaxesRussia.texts['crypto_domestic']
    assert text in taxes.section_headers("Криптовалюты") and text in taxes.section_headers("Криптодоход")
    form = Ru_NDFL3(2025)
    form.update_taxes(report, taxes.sheet_parameters())
    form.save(str(tmp_path / "crypto.de5"))
    assert (form._tax_form['SourseInfoQuantity'], form._tax_form['CurrencyQuantity'],
            form._tax_form['ContentSet']) == (1, 1, 11)


# Only exchange accounts: no domestic source, the template's content kept
def test_crypto_of_an_exchange_only_is_foreign(prepare_db_taxes, tmp_path):
    create_assets([("AAA", "Coin A", "", 2, PredefinedAsset.Crypto, 0)])
    create_quotes(2, 1, [(d2t(250301), 90.0)])
    create_trades(1, [(d2t(250301), d2t(250301), 4, 1, 10, 0, "buy"), (d2t(250302), d2t(250302), 4, -1, 11, 0, "sell")])
    Ledger().rebuild(from_timestamp=0)
    taxes = TaxesRussia()
    report = taxes.prepare_tax_report(2025, 1)
    assert TaxesRussia.texts['crypto_domestic'] not in taxes.section_headers("Криптовалюты")
    form = Ru_NDFL3(2025, broker_as_income=True)
    form.update_taxes(report, taxes.sheet_parameters())
    form.save(str(tmp_path / "crypto.de5"))
    assert [x['IncomeSum'] for x in form._tax_form[FOREIGN_SECTION]] == [11.0]
    assert (form._tax_form[DOMESTIC_SECTION], form._tax_form['ContentSet']) == ([], 1)
