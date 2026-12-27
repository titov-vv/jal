import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from decimal import Decimal

from PySide6.QtCore import Qt
from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_actions, create_dividends, create_quotes, create_trades, create_transfers, symbol_id_for
from tests.test_account_holdings import wallet, WALLET, LINK, ARB, DISTRIBUTOR, USD
from jal.constants import PredefinedAccountType, AssetLocation
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.chain_balance import JalChainBalance
from jal.db.ledger import Ledger
from jal.db.operations import LedgerTransaction, AssetIncome
from jal.db.receivable import JalReceivable
from jal.reports.account_balance import AccountBalanceHistoryReportWindow
from jal.reports.assets_payments import AssetsPaymentsReportWindow
from jal.reports.deals import DealsReportWindow
from jal.reports.profit_loss import ProfitLossReportWindow
from jal.reports.reports import Reports

BEGIN = d2t(210101)
END = d2t(210301)


def test_deals_follow_the_chosen_account(wallet):
    # 40 of the 100 LINK bought at 10 are sold at 15: 40 x 5 = 200
    create_trades(WALLET, [(d2t(210201), d2t(210201), LINK, Decimal('-40'), Decimal('15'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)
    window = DealsReportWindow(Reports(None, None))
    window.ui.ReportRange.setRange(BEGIN, END)
    assert window.trades_model._trades == []
    window.ui.ReportAccountEdit.selection_done(WALLET)
    assert window.ui.ReportAccountEdit.name.text() == 'ETH wallet'
    assert [x.profit() for x in window.trades_model._trades] == [Decimal('200')]
    window.ui.ReportAccountEdit.on_clean_button_clicked()
    assert window.trades_model._trades == []


def test_payments_follow_the_chosen_account(wallet):
    create_dividends([(d2t(210210), WALLET, LINK, Decimal('7'), Decimal('1'), 'reward')])
    window = AssetsPaymentsReportWindow(Reports(None, None))
    window.ui.ReportRange.setRange(BEGIN, END)
    assert window.payments_model.rowCount() == 0
    window.ui.ReportAccountEdit.selection_done(WALLET)
    assert window.payments_model.rowCount() == 1
    assert window.payments_model._total == Decimal('7')
    assert window.payments_model._total_tax == Decimal('1')


def test_payments_total_leaves_out_assets_received(wallet):
    create_dividends([(d2t(210210), WALLET, LINK, Decimal('7'), Decimal('1'), 'dividend')])
    LedgerTransaction.create_new(LedgerTransaction.AssetIncome, {
        'timestamp': d2t(210211), 'type': AssetIncome.StakingReward, 'account_id': WALLET,
        'symbol_id': symbol_id_for(LINK), 'amount': '3', 'tax': '0', 'number': '', 'note': 'reward'})
    window = AssetsPaymentsReportWindow(Reports(None, None))
    window.ui.ReportRange.setRange(BEGIN, END)
    window.ui.ReportAccountEdit.selection_done(WALLET)
    model = window.payments_model
    assert model.rowCount() == 2
    assert model._total == Decimal('7')         # 3 LINK are not 3 dollars
    assert model._total_tax == Decimal('1')
    assert model.footerData(3) == "Total of payments in USD:"


def test_balance_history_opens_on_the_account_it_was_asked_for(wallet):
    window = AccountBalanceHistoryReportWindow(Reports(None, None),
                                               {'begin_ts': BEGIN, 'end_ts': END, 'account_id': WALLET})
    assert window.ui.ReportAccountEdit.selected_id == WALLET
    assert window.ui.ReportAccountEdit.name.text() == 'ETH wallet'
    assert window.chart.balances_series.count() > 0
    # 100 LINK at 12 less the 1,000 paid for them
    assert window.chart.balances_series.at(window.chart.balances_series.count() - 1).y() == 200


def test_balance_history_chart_is_emptied_with_the_account(wallet):
    window = AccountBalanceHistoryReportWindow(Reports(None, None),
                                               {'begin_ts': BEGIN, 'end_ts': END, 'account_id': WALLET})
    chart = window.chart.chartView.chart()
    assert len(chart.series()) == 1
    window.ui.ReportAccountEdit.on_clean_button_clicked()
    assert chart.series() == []
    assert chart.axes() == []
    window.ui.ReportRange.setRange(BEGIN, END + 86400)    # still nothing to draw
    assert chart.series() == []
    window.ui.ReportAccountEdit.selection_done(WALLET)    # and it draws again
    assert len(chart.series()) == 1
    assert len(chart.axes()) == 2


def test_pl_in_out_counts_money_not_coins_moved(wallet):
    other = JalAccountCreator(currency_id=USD, number='', name='Other wallet', investing=1, organization=1, precision=18,
                              account_type=PredefinedAccountType.Wallet, address='0x' + '3' * 40,
                              chain=AssetLocation.ETH_BLOCKCHAIN).commit()
    create_transfers([(d2t(210201), WALLET, Decimal('500'), other.id(), Decimal('500'), None),
                      (d2t(210202), WALLET, Decimal('40'), other.id(), Decimal('0'), LINK)])
    Ledger().rebuild(from_timestamp=0)
    window = ProfitLossReportWindow(Reports(None, None))
    model = window.pl_model
    in_out = model.data4period(d2t(210201), d2t(210228), JalAccount(WALLET))['transfers']
    assert in_out == Decimal('-500')            # the 40 LINK sent are not 40 dollars


# The account holds 100 LINK at 12 and owes 1,000. On 1 March the chain shows 0.5 LINK more and 4 ARB at 0.5 may be claimed
def test_pl_total_is_the_balance_of_the_account(wallet):
    JalChainBalance().store(END, WALLET, LINK, Decimal('100.5'))
    JalReceivable().store(END, WALLET, ARB, DISTRIBUTOR, Decimal('4'))
    window = ProfitLossReportWindow(Reports(None, None))
    model = window.pl_model
    model.setAccount(WALLET)
    model.setDatesRange(d2t(210201), END)
    names = [model.headerData(x, Qt.Horizontal) for x in range(model.columnCount())]
    column = lambda name: [x[names.index(name)] for x in model._data]     # period start, February, March, period end
    assert column("Assets") == [Decimal('1200')] * 4
    assert column("Accrued") == [Decimal(x) for x in ('0', '0', '8', '8')]
    assert column("Total") == [Decimal(x) for x in ('200', '200', '208', '208')]
    assert column("Change") == [Decimal(x) for x in ('0', '0', '8', '8')]
    assert column("Change, %") == [Decimal(x) for x in ('0', '0', '0.04', '0.04')]
    assert column("Total")[-1] == JalAccount(WALLET).balance(END + 86399)


# An operation of the first midnight belongs to the period and not to its start, and so does the price of that day
def test_pl_period_starts_before_its_first_second(wallet):
    create_actions([(d2t(210201), WALLET, 1, [(5, Decimal('50'))])])
    create_quotes(LINK, USD, [(d2t(210201), Decimal('13'))])
    Ledger().rebuild(from_timestamp=0)
    window = ProfitLossReportWindow(Reports(None, None))
    window.pl_model.setAccount(WALLET)
    window.pl_model.setDatesRange(d2t(210201), d2t(210228))
    start, month, end = window.pl_model._data
    assert (start[1], start[7], start[10]) == (Decimal('-1000'), Decimal('1200'), Decimal('200'))
    assert (month[1], month[7], month[10]) == (Decimal('-950'), Decimal('1300'), Decimal('350'))
    assert month[11] == end[11] == Decimal('150')


# The 100 LINK held (bought at 10) are sold at 15 with 100 more, opening a short that is bought back at 12 the same
# day: a long and a short of the same size meet in one group. Weighted by size, their cost is 1000 + 1500.
def test_deals_group_a_long_and_a_short_of_the_same_size(wallet):
    day = d2t(210201)
    create_trades(WALLET, [(day, day, LINK, Decimal('-200'), Decimal('15'), Decimal('0')),
                           (day + 3600, day + 3600, LINK, Decimal('100'), Decimal('12'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)
    window = DealsReportWindow(Reports(None, None))
    window.ui.ReportRange.setRange(BEGIN, END)
    window.ui.ReportAccountEdit.selection_done(WALLET)
    window.ui.GroupCombo.setCurrentIndex(window.ui.GroupCombo.findData("close_date"))
    model = window.trades_model
    assert sorted(x.qty() for x in model._trades) == [Decimal('-100'), Decimal('100')]
    group = model._root.getChild(0).details()
    assert group['qty'] == Decimal('0')
    assert group['p/l'] == Decimal('800')
    assert group['open_price'] == Decimal('12.5')
    assert group['close_price'] == Decimal('13.5')
    assert group['p/l%'] == Decimal('32')
    assert sorted(x.profit(percent=True) for x in model._trades) == [Decimal('20'), Decimal('50')]   # a short's too


# The same deals in both reports: 100 LINK are held already, 10 more are bought at 10 and all are sold at 15,
# with a fee of 3 on each trade
def test_deals_and_pl_name_the_fees_they_differ_by(wallet):
    create_trades(WALLET, [(d2t(230102), d2t(230102), LINK, 10.0, 10.0, 3.0),
                           (d2t(230110), d2t(230110), LINK, -110.0, 15.0, 3.0)])
    Ledger().rebuild(from_timestamp=0)
    deals_window = DealsReportWindow(Reports(None, None))   # a window nobody holds is deleted together with its model
    deals = deals_window.trades_model
    deals.updateView(WALLET, (d2t(230101), d2t(230131)), '')
    pl_window = ProfitLossReportWindow(Reports(None, None))
    pl = pl_window.pl_model
    pl.setAccount(WALLET)
    pl.setDatesRange(d2t(230101), d2t(230131))
    names = [pl.headerData(i, Qt.Horizontal) for i in range(pl.columnCount())]
    before = pl.data(pl.index(pl.rowCount() - 1, names.index("P&L before fees")))
    after = deals._root.details()['p/l']
    assert deals.headerData(deals.fieldIndex('p/l'), Qt.Horizontal) == "P/L after fees"
    assert (before, after) == (Decimal('550'), Decimal('544'))
    assert deals._root.details()['fee'] == before - after
