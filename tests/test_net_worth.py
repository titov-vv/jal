from decimal import Decimal

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_actions, create_assets, create_quotes, create_trades, create_transfers
from tests.test_account_holdings import wallet, _stake, WALLET, LINK, ARB, DISTRIBUTOR, USD, EUR
from tests.test_chain_balances import hl_wallet, _staked_box, _measure, HYPE
from tests.test_chain_balances import _stake as _stake_hype
from jal.constants import AccountStatus, PredefinedAsset, PredefinedCategory
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.ledger import Ledger
from jal.db.net_worth import NetWorthHistory
from jal.db.receivable import JalReceivable
from jal.db.valuation import ValuationGaps

DAY = 86400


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
