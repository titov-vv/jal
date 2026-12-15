from decimal import Decimal

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from jal.db.closed_trade import JalClosedTrade
from jal.db.operations import LedgerTransaction


class _Store:
    def __init__(self, deal):
        self._deal = deal

    def deal(self, _id):
        return self._deal


class _Operation:   # an opening or closing operation that carries no fee
    def type(self):
        return LedgerTransaction.Transfer


def _deal(c_price: str, close_price: str) -> JalClosedTrade:
    data = {'account_id': 1, 'asset_id': 2, 'open_otype': 3, 'open_oid': 1, 'close_otype': 4, 'close_oid': 2,
            'open_timestamp': 0, 'open_price': '2335', 'open_qty': '5', 'close_price': close_price, 'close_qty': '5',
            'c_price': c_price, 'c_qty': '1', 'c_fx': '1'}
    return JalClosedTrade(1, store=_Store(data), loader=lambda *args: _Operation())


# A lot that leaves with no share of the cost (a transfer that delivers nothing) has no profit percent to divide out
def test_profit_percent_of_a_deal_without_cost(prepare_db_fifo):
    deal = _deal(c_price='0', close_price='0')
    assert deal.profit() == Decimal('0')
    assert deal.profit(percent=True) == Decimal('0')


def test_profit_percent(prepare_db_fifo):
    deal = _deal(c_price='1', close_price='2802')
    assert deal.profit() == Decimal('2335')
    assert deal.profit(percent=True) == Decimal('20')


class _Trade:
    def __init__(self, qty: str, fee: str):
        self._qty, self._fee = Decimal(qty), Decimal(fee)

    def type(self):
        return LedgerTransaction.Trade

    def qty(self):
        return self._qty

    def fee(self):
        return self._fee

    def timestamp(self):
        return 0


# A deal's share of a trade's fee is exact when it can be: 57 of 494 shares carry 3.285 of a 28.47 fee, a half cent
# that the rounding of a report must see as it is, not as 3.2849...9 or 3.2850...1
def test_fee_share_is_exact(prepare_db_fifo):
    data = {'account_id': 1, 'asset_id': 2, 'open_otype': 3, 'open_oid': 1, 'close_otype': 3, 'close_oid': 2,
            'open_timestamp': 0, 'open_price': '115.37', 'open_qty': '57', 'close_price': '112.2', 'close_qty': '-57',
            'c_price': '1', 'c_qty': '1', 'c_fx': '1'}
    operations = {1: _Trade('494', '28.47'), 2: _Trade('-494', '28.47')}
    deal = JalClosedTrade(1, store=_Store(data), loader=lambda otype, oid, part: operations[oid])
    assert deal.open_fee() == Decimal('3.285')
    assert deal.open_fee(full=True) == Decimal('3.285')
    assert deal.native_open_fee() == Decimal('3.285')
    assert deal.close_fee() == Decimal('3.285')
