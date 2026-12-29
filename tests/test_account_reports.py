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
from jal.reports.assets_payments import AssetsPaymentsReportWindow
from jal.reports.deals import DealsReportWindow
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
