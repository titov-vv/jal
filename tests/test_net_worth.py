from decimal import Decimal

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_actions, create_assets, create_quotes, create_trades, create_transfers, symbol_id_for
from tests.test_account_holdings import wallet, _stake, WALLET, LINK, ARB, DISTRIBUTOR, USD, EUR
from tests.test_chain_balances import hl_wallet, _staked_box, _measure, HYPE
from tests.test_chain_balances import _stake as _stake_hype
from jal.constants import AccountStatus, PredefinedAsset, PredefinedCategory
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.db import JalDB
from jal.db.ledger import Ledger
from jal.db.net_worth import NetWorthHistory, Reason
from jal.db.operations import AssetIncome, LedgerTransaction
from jal.db.receivable import JalReceivable
from jal.db.valuation import ValuationGaps

DAY = 86400
RUB = EUR     # asset 1 is the rouble


def _accounts() -> list:
    return JalAccount.get_all_accounts(min_status=AccountStatus.Closed, include_hidden=True)


def _days(first: int, last: int) -> list:
    return list(range(d2t(first) + DAY - 1, d2t(last) + DAY, DAY))


# The history in one pass against the balance asked for one account and one moment at a time
def _assert_agrees(points: list):
    accounts = _accounts()
    history = list(NetWorthHistory(accounts).balances(points))
    assert len(history) == len(points)
    for timestamp, balances in zip(points, history):
        for account in accounts:
            assert balances.get(account.id(), Decimal('0')) == account.balance(timestamp), (account.name(), timestamp)


# ----------------------------------------------------------------------------------------------------------------------
def test_money_assets_and_debt(wallet):
    # 100 LINK at 12 less the 1,000 owed; then 40 LINK sold at 15 repay 600 of it, and the price goes to 20
    create_trades(WALLET, [(d2t(210201), d2t(210201), LINK, Decimal('-40'), Decimal('15'), Decimal('0'))])
    create_quotes(LINK, USD, [(d2t(210210), Decimal('20'))])
    Ledger().rebuild(from_timestamp=0)
    points = [d2t(201231), d2t(210115), d2t(210205), d2t(210211)]
    history = list(NetWorthHistory(_accounts()).values(points))
    assert history == [{},
                       {(WALLET, USD): Decimal('-1000'), (WALLET, LINK): Decimal('1200')},
                       {(WALLET, USD): Decimal('-400'), (WALLET, LINK): Decimal('720')},
                       {(WALLET, USD): Decimal('-400'), (WALLET, LINK): Decimal('1200')}]
    _assert_agrees(_days(201230, 210215))


def test_a_debt_repaid_with_money_left_over(prepare_db):
    account = JalAccountCreator(currency_id=EUR, number='', name='Card', investing=0).commit()
    create_actions([(d2t(210101), account.id(), 1, [(PredefinedCategory.Fees, -50.0)]),
                    (d2t(210103), account.id(), 1, [(PredefinedCategory.Income, 80.0)])])
    Ledger().rebuild(from_timestamp=0)
    history = NetWorthHistory([account]).balances([d2t(210102), d2t(210103)])
    assert list(history) == [{account.id(): Decimal('-50')}, {account.id(): Decimal('30')}]
    _assert_agrees(_days(210101, 210104))


def test_accounts_that_were_not_asked_for_are_left_out(wallet):
    other = JalAccountCreator(currency_id=EUR, number='', name='Bank', investing=0).commit()
    create_actions([(d2t(210101), other.id(), 1, [(PredefinedCategory.Income, 10.0)])])
    Ledger().rebuild(from_timestamp=0)
    assert list(NetWorthHistory([other]).balances([d2t(210201)])) == [{other.id(): Decimal('10')}]
    assert list(NetWorthHistory([]).balances([d2t(210201)])) == [{}]


# Staked coins stay in the box from the day they were moved, and a claim counts from the day it was read
def test_staking_box_and_claim(wallet):
    box = _stake()
    JalReceivable().store(d2t(210210), WALLET, ARB, DISTRIBUTOR, Decimal('4'))
    JalReceivable().store(d2t(210220), WALLET, ARB, DISTRIBUTOR, Decimal('0'))
    before, claimable, claimed = NetWorthHistory(_accounts()).values([d2t(210209), d2t(210211), d2t(210221)])
    assert before[(box.id(), LINK)] == Decimal('720')
    assert before[(WALLET, LINK)] == Decimal('480')
    assert (WALLET, ARB) not in before and (WALLET, ARB) not in claimed
    assert claimable[(WALLET, ARB)] == Decimal('2')
    _assert_agrees(_days(210130, 210222))


def test_yield_measured_on_chain(hl_wallet):
    box = _staked_box()
    _measure(box.id(), HYPE, '11.99462482', timestamp=d2t(260701))
    _measure(box.id(), HYPE, '12.5', timestamp=d2t(260710))
    _stake_hype(WALLET, box.id(), Decimal('3'), timestamp=d2t(260720))
    create_quotes(HYPE, USD, [(d2t(260101), Decimal('30')), (d2t(260705), Decimal('40'))])
    _assert_agrees(_days(260628, 260725))
    history = NetWorthHistory([JalAccount(box.id())]).balances([d2t(260630), d2t(260702)])
    assert list(history) == [{box.id(): Decimal('11.92275902') * 30}, {box.id(): Decimal('11.99462482') * 30}]


# A price in another currency is converted, an asset without any price counts as zero
def test_prices_of_another_currency_and_missing_ones(wallet):
    create_assets([('SAP', 'SAP', '', EUR, PredefinedAsset.Stock, 0), ('NOPE', 'No price', '', USD, PredefinedAsset.Stock, 0)])
    sap, nope = LINK + 2, LINK + 3
    create_quotes(sap, EUR, [(d2t(210101), Decimal('100'))])
    create_trades(WALLET, [(d2t(210105), d2t(210105), sap, Decimal('2'), Decimal('190'), Decimal('0')),
                           (d2t(210106), d2t(210106), nope, Decimal('5'), Decimal('1'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)
    values = next(NetWorthHistory(_accounts()).values([d2t(210110)]))
    assert values[(WALLET, sap)] == Decimal('400')    # 2 x 100 EUR at 2 dollars for a euro
    assert values[(WALLET, nope)] == Decimal('0')
    _assert_agrees(_days(210101, 210112))


def test_transfer_between_currencies(wallet):
    bank = JalAccountCreator(currency_id=EUR, number='', name='Bank', investing=0).commit()
    create_actions([(d2t(210102), bank.id(), 1, [(PredefinedCategory.Income, 1000.0)])])
    create_transfers([(d2t(210110), bank.id(), Decimal('300'), WALLET, Decimal('590'), None)])
    Ledger().rebuild(from_timestamp=0)
    assert next(NetWorthHistory(_accounts()).balances([d2t(210111)])) == {WALLET: Decimal('790'), bank.id(): Decimal('700')}
    _assert_agrees(_days(210101, 210112))


def test_values_in_one_currency_with_gaps(wallet):
    create_assets([('NOPE', 'No price', '', USD, PredefinedAsset.Stock, 0)])
    create_trades(WALLET, [(d2t(210105), d2t(210105), LINK + 2, Decimal('5'), Decimal('1'), Decimal('0'))])
    Ledger().rebuild(from_timestamp=0)
    gaps = ValuationGaps()
    points = [d2t(210104), d2t(210110), d2t(210201)]
    values = list(NetWorthHistory(_accounts()).values(points, EUR, gaps))
    assert values[0] == {(WALLET, USD): Decimal('-500'), (WALLET, LINK): Decimal('600')}
    assert gaps.missing() == ['NOPE']
    assert [x[0] for x in gaps.old()] == ['LINK', 'USD']       # their only quotes are of 1 January
    assert NetWorthHistory(_accounts()).work(points) == [3, 4, 4]


def test_no_accounts_have_no_start(wallet):
    assert NetWorthHistory([]).start() == 0
    assert NetWorthHistory(_accounts()).start() == d2t(210101)


# ----------------------------------------------------------------------------------------------------------------------
# {reason: change} of every step, after a check that the reasons explain the whole of it
def _reasons(accounts: list, points: list, currency_id: int = RUB) -> list:
    history = list(NetWorthHistory(accounts).changes(points, currency_id))
    values = list(NetWorthHistory(accounts).values(points, currency_id))
    assert [x[0] for x in history] == [sum(x.values(), Decimal('0')) for x in values]
    assert history[0][1] == {}
    result = []
    for before, (value, changes) in zip(history, history[1:]):
        assert abs(value - before[0] - sum(changes.values(), Decimal('0'))) < Decimal('1e-20')
        sums = {}
        for (reason, _, _), amount in changes.items():
            sums[reason] = sums.get(reason, Decimal('0')) + amount
        result.append({x: round(y, 12) for x, y in sums.items() if round(y, 12)})
    return result


# February by hand. Before it: 100 LINK x 12 less 1,000 = 200 dollars x 0.5 = 100 roubles.
# After it: 62 LINK x 15 less 435 of debt = 495 dollars x 0.6 = 297 roubles.
def test_reasons_calculated_by_hand(wallet):
    create_quotes(LINK, USD, [(d2t(210210), Decimal('15'))])
    create_quotes(USD, RUB, [(d2t(210220), Decimal('0.6'))])
    LedgerTransaction.create_new(LedgerTransaction.AssetIncome, {
        'timestamp': d2t(210205), 'type': AssetIncome.StakingReward, 'account_id': WALLET,
        'symbol_id': symbol_id_for(LINK, USD), 'amount': '2', 'note': ''})
    create_trades(WALLET, [(d2t(210215), d2t(210215), LINK, Decimal('-40'), Decimal('15'), Decimal('10'))])
    create_transfers([(d2t(210225), WALLET, Decimal('25'), None, Decimal('0'), None)])      # still on its way
    Ledger().rebuild(from_timestamp=0)
    points = [_days(210131, 210131)[0], _days(210228, 210228)[0]]
    assert _reasons(_accounts(), points) == [{
        Reason.Gains: Decimal('100'),       # 40 x (15 - 10) = 200 dollars at 0.5
        Reason.Costs: Decimal('-5'),        # 10 dollars at 0.5
        Reason.Transfers: Decimal('-15'),   # 25 dollars at 0.6
        Reason.Prices: Decimal('78'),       # profit held was 200, now 62 x 15 - 60 x 10 = 330: 130 dollars at 0.6
        Reason.Rates: Decimal('39')}]       # 0.1 on the 200 dollars held before, on 200 of gain and on -10 of the fee
    # In dollars there is no rate to change
    assert _reasons(_accounts(), points, USD) == [{Reason.Gains: Decimal('200'), Reason.Costs: Decimal('-10'),
                                                   Reason.Transfers: Decimal('-25'), Reason.Prices: Decimal('130')}]
    # The parts of a period give the same change in total
    days = _reasons(_accounts(), _days(210131, 210228))
    assert sum(sum(x.values()) for x in days) == Decimal('197')


def test_income_and_spending_go_by_the_category_tree(wallet):
    account = JalAccountCreator(currency_id=RUB, number='', name='Bank', investing=0).commit()
    own_fee = JalDB()._exec("INSERT INTO categories (pid, name) VALUES (:pid, 'Card fee')",
                            [(':pid', PredefinedCategory.Fees)], commit=True).lastInsertId()
    create_actions([(d2t(210202), account.id(), 1, [(PredefinedCategory.Income, 1000.0)]),
                    (d2t(210203), account.id(), 1, [(PredefinedCategory.Spending, -300.0)]),
                    (d2t(210204), account.id(), 1, [(own_fee, -20.0)]),
                    (d2t(210205), account.id(), 1, [(PredefinedCategory.Taxes, -30.0)]),
                    (d2t(210206), account.id(), 1, [(PredefinedCategory.Interest, 7.0)]),
                    (d2t(210207), account.id(), 1, [(PredefinedCategory.Losses, -1.0)])])
    Ledger().rebuild(from_timestamp=0)
    assert _reasons([account], [_days(210131, 210131)[0], _days(210228, 210228)[0]]) == [
        {Reason.Income: Decimal('1000'), Reason.Spending: Decimal('-300'), Reason.Costs: Decimal('-50'),
         Reason.Payments: Decimal('7'), Reason.Other: Decimal('-1')}]


# An asset moves at its price: what it earned before the transfer is no rise of prices in the account that gets it
def test_an_asset_moved_between_accounts(wallet):
    other = JalAccountCreator(currency_id=USD, number='', name='Second', investing=1).commit()
    create_transfers([(d2t(210205), WALLET, Decimal('50'), other.id(), Decimal('500'), LINK)])
    Ledger().rebuild(from_timestamp=0)
    points = [_days(210131, 210131)[0], _days(210228, 210228)[0]]
    assert _reasons([other], points, USD) == [{Reason.Transfers: Decimal('600')}]
    assert _reasons([JalAccount(WALLET)], points, USD) == [{Reason.Transfers: Decimal('-600')}]
    assert _reasons(_accounts(), points, USD) == [{}]


def test_yield_not_booked_yet_is_in_prices(wallet):
    JalReceivable().store(d2t(210210), WALLET, ARB, DISTRIBUTOR, Decimal('4'))
    assert _reasons(_accounts(), [d2t(210201), d2t(210211)], USD) == [{Reason.Prices: Decimal('2')}]


# A rate of a day in the middle of the last step isn't reported as an old one
def test_gaps_of_changes(wallet):
    create_quotes(USD, RUB, [(d2t(210101 + i), Decimal('0.5')) for i in range(1, 31)])
    create_quotes(LINK, USD, [(d2t(210130), Decimal('12'))])
    create_actions([(d2t(210103), WALLET, 1, [(PredefinedCategory.Income, 5.0)])])
    Ledger().rebuild(from_timestamp=0)
    gaps = ValuationGaps()
    list(NetWorthHistory(_accounts()).changes([d2t(210101), _days(210131, 210131)[0]], RUB, gaps))
    assert gaps.missing() == [] and gaps.old() == []


def test_work_counts_ledger_rows(wallet):
    points = [d2t(201231), d2t(210102), d2t(210103)]
    history = NetWorthHistory(_accounts())
    rows = JalDB()._read("SELECT COUNT(*) FROM ledger WHERE book_account IN (1, 2, 6, 8)") or 0
    assert history.work(points) == [1, 3, 3]
    assert history.work(points, with_changes=True) == [1, 3 + rows, 3]
