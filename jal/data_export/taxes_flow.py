from datetime import datetime, timezone
from decimal import Decimal

from jal.constants import AccountStatus
from jal.db.account import JalAccount
from jal.db.asset import JalAsset
from jal.db.clock import stored_reading
from jal.data_export.taxes import TaxReport
from jal.data_export.tax_parameters import TaxParameters


# The yearly report of money and assets moved through the accounts abroad, a part of the RU tax report: every account
# but those of the jurisdiction's own country and those of no known country
class TaxesFlowRus:
    jurisdiction = 'ru'

    def __init__(self):
        self.parameters = None
        # The zone whose wall clock the year is counted on, the tax report's. Here it is the WINDOW that is re-read and
        # not each row: the flows are summed by the database and the balances are taken from the ledger, both on stored
        # timestamps - see prepare_flow_report().
        self.report_timezone = TaxReport.report_class(self.jurisdiction).report_timezone
        self.year_begin = 0
        self.year_end = 0
        self.flows = {}

    def get_account_values(self, account, date):
        values = []
        assets = account.assets_list(date)
        assets_value = Decimal('0')
        for asset_data in assets:
            assets_value += asset_data['amount'] * asset_data['asset'].quote(date, account.currency(), official=True)[1]
        if assets_value != Decimal('0'):
            values.append({'account': account.id(), 'currency': JalAsset(account.currency()).symbol(),
                           'is_currency': False, 'value': assets_value})
        money = account.get_asset_amount(date, account.currency())
        if money != Decimal('0'):
            values.append({'account': account.id(),'currency': JalAsset(account.currency()).symbol(),
                           'is_currency': True, 'value': money})
        return values

    def prepare_flow_report(self, year):
        self.flows = {}
        self.parameters = TaxParameters(self.jurisdiction, year)
        # The year is a half-open window [year_begin, year_end): 'year_end' is the FIRST second of the next year,
        # so an operation stamped at midnight on 1 January belongs to that next year and to no other.
        self.year_begin = int(datetime.strptime(f"{year}", "%Y").replace(tzinfo=timezone.utc).timestamp())
        self.year_end = int(datetime.strptime(f"{year + 1}", "%Y").replace(tzinfo=timezone.utc).timestamp())
        # Those two are the year as the jurisdiction counts it - the dates the report declares. The database holds
        # readings of the user's own clock, so each bound is turned into the reading stored for the same instant
        # before anything is asked of it. Each bound is a moment as much as a boundary here: the balances below are
        # the balances AT it, and the same conversion answers both.
        begin = stored_reading(self.year_begin, self.report_timezone)
        end = stored_reading(self.year_end, self.report_timezone)

        accounts = JalAccount.get_all_accounts(min_status=AccountStatus.Closed)
        # collect data for start and end of the period
        values_begin = []
        values_end = []
        accounts = [x for x in accounts if x.country().id() and not TaxReport.home_account(x, self.jurisdiction)]
        for account in accounts:
            values_begin += self.get_account_values(account, begin)
            values_end += self.get_account_values(account, end)
        values_begin = sorted(values_begin, key=lambda x: (JalAccount(account_id=x['account']).number(), x['is_currency'], x['currency']))
        values_end = sorted(values_end, key=lambda x: (JalAccount(account_id=x['account']).number(), x['is_currency'], x['currency']))
        for item in values_begin:
            self.append_flow_values(item, "begin")
        for item in values_end:
            self.append_flow_values(item, "end")

        # collect money and assets ins/outs
        flows = [
            {'type': JalAccount.MONEY_FLOW, 'direction': 'in'},
            {'type': JalAccount.MONEY_FLOW, 'direction': 'out'},
            {'type': JalAccount.ASSETS_FLOW, 'direction': 'in'},
            {'type': JalAccount.ASSETS_FLOW, 'direction': 'out'}
        ]
        for account in accounts:
            for flow in flows:
                value = account.get_flow(begin, end, flow['type'], flow['direction'])
                if value != Decimal('0'):
                    values = {'account': account.id(), 'currency': JalAsset(account.currency()).symbol(),
                              'is_currency': (flow['type'] == JalAccount.MONEY_FLOW), 'value': value}
                    self.append_flow_values(values, flow['direction'])

        report = []
        for account_id in self.flows:
            for currency in self.flows[account_id]:
                account = JalAccount(account_id=account_id)
                record = self.flows[account_id][currency]
                row = {'report_template': "account_lines",
                       'account': account.number(),
                       'account_name': account.name(),
                       'currency': f"{currency} ({record['code']})",
                       'money': "Денежные средства",
                       'assets': "Финансовые активы"}
                for dtype in ['money', 'assets']:
                    for key in ['begin', 'in', 'out', 'end']:
                        param = f"{dtype}_{key}"
                        try:
                            row[param] = record[dtype][key] / Decimal('1000')
                        except KeyError:
                            row[param] = Decimal('0')
                report.append(row)
        return report

    # values are dictionary with keys {'account', 'currency', 'is_currency', 'value'}
    # this method puts it into self.flows array that has another structure:
    # { account: {currency: {0: {'value+suffix': X.XX}}, 1: {'value+suffix': SUM(X.XX)} } } }
    def append_flow_values(self, values, name):
        account = values['account']
        try:
            f_account = self.flows[account]
        except KeyError:
            f_account = self.flows[account] = {}
        currency = values['currency']
        try:
            f_currency = f_account[currency]
        except KeyError:
            listed = self.parameters.currency(currency)
            f_currency = f_account[currency] = {'money': {}, 'assets': {}, 'code': listed['code'] if listed else 'XXX'}
        if values['is_currency'] == 0:
            try:
                f_currency['assets'][name] += values['value']
            except KeyError:
                f_currency['assets'][name] = values['value']
        else:                 # addition isn't required below as there should be only one value for money
            f_currency['money'][name] = values['value']
