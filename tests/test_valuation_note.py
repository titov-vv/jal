import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from decimal import Decimal

import pytest
from PySide6.QtCore import QDate
from PySide6.QtWidgets import QTreeView, QWidget

from tests.fixtures import project_root, data_path, prepare_db
from tests.helpers import d2t, create_assets, create_quotes, create_trades
from jal.constants import AssetData, PredefinedAsset, PredefinedAccountType, AccountStatus
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.asset import JalAsset
from jal.models.balances_model import BalancesModel
from jal.db.db import JalDB
from jal.models.holdings_model import HoldingsModel
from jal.db.ledger import Ledger
from jal.db.valuation import ValuationGaps
from jal.widgets.custom.treeview_with_footer import TreeViewWithFooter
from jal.widgets.custom.valuation_note import ValuationNote

RUB = 1
USD = 2
EUR = 3
FRESH, OLD, NONE = 4, 5, 6
DATE = QDate(2021, 3, 1)


# A USD account with three stocks: quoted on the report date, quoted two months before it and never quoted
@pytest.fixture
def account(prepare_db):
    JalAccountCreator(currency_id=USD, number='U1', name='Broker', investing=1, organization=1, precision=2,
                      account_type=PredefinedAccountType.Broker).commit()
    create_assets([(x, x, '', USD, PredefinedAsset.Stock, 0) for x in ('FRESH', 'OLD', 'NONE')])
    create_quotes(FRESH, USD, [(d2t(210301), Decimal('12'))])
    create_quotes(OLD, USD, [(d2t(210101), Decimal('5'))])
    create_trades(1, [(d2t(210101), d2t(210101), x, Decimal('10'), Decimal('10'), Decimal('0')) for x in (FRESH, OLD, NONE)])
    Ledger().rebuild(from_timestamp=0)
    yield


def _models(parent) -> list:
    holdings = HoldingsModel(QTreeView(parent))
    holdings.updateView(EUR, DATE, "account_id", AccountStatus.Active)
    balances = BalancesModel(TreeViewWithFooter(parent))
    balances.setDate(DATE)
    balances.setCurrency(EUR)
    return [holdings, balances]


def test_both_models_report_old_and_missing_prices(account):
    parent = QWidget()
    create_quotes(USD, EUR, [(d2t(210301), Decimal('0.8'))])
    for model in _models(parent):
        assert model.gaps().missing() == ['NONE']
        assert model.gaps().old() == [('OLD', d2t(210101))]


# The user knows that the price won't change, but an asset without any price still counts as zero
def test_old_price_of_an_asset_marked_as_not_loaded_is_no_gap(account):
    for asset_id in (OLD, NONE):
        JalDB._exec(
            "INSERT INTO asset_data (asset_id, datatype, value) VALUES (:id, :type, '1')",
            [(":id", asset_id), (":type", AssetData.NoQuotes)], commit=True)
    JalDB().invalidate_cache()
    parent = QWidget()
    create_quotes(USD, EUR, [(d2t(210301), Decimal('0.8'))])
    for model in _models(parent):
        assert model.gaps().missing() == ['NONE']
        assert model.gaps().old() == []


def test_a_missing_rate_is_reported(account):
    parent = QWidget()
    for model in _models(parent):
        assert model.gaps().missing() == ['NONE', 'USD']


def test_gaps_are_collected_anew_for_every_date(account):
    parent = QWidget()
    create_quotes(USD, EUR, [(d2t(210101), Decimal('0.8'))])
    holdings, balances = _models(parent)
    holdings.updateView(EUR, QDate(2021, 1, 10), "account_id", AccountStatus.Active)
    balances.setDate(QDate(2021, 1, 10))
    for model in (holdings, balances):
        assert model.gaps().old() == []
        assert model.gaps().missing() == ['FRESH', 'NONE']


# Collecting the gaps doesn't change the figure
def test_balance_is_the_same_with_gaps(account):
    balance = JalAccount(1).balance(d2t(210301))
    assert balance == Decimal('-130')    # 10 * 12 + 10 * 5 - 300
    assert JalAccount(1).balance(d2t(210301), ValuationGaps()) == balance


def test_age_limit(account):
    gaps = ValuationGaps()
    gaps.add(JalAsset(FRESH), USD, d2t(210101), d2t(210101) + ValuationGaps.MAX_AGE)
    assert gaps.old() == []
    gaps.add(JalAsset(FRESH), USD, d2t(210101), d2t(210101) + ValuationGaps.MAX_AGE + 1)
    assert gaps.old() == [('FRESH', d2t(210101))]


class _Gaps:
    MAX_AGE = ValuationGaps.MAX_AGE

    def __init__(self, missing=(), old=()):
        self.missing, self.old = lambda: list(missing), lambda: [(x, d2t(210101)) for x in old]


def test_note_text(prepare_db):
    parent = QWidget()
    note = ValuationNote(parent)
    note.showGaps(_Gaps())
    assert note.isHidden()
    note.showGaps(_Gaps(missing=['KZT'], old=list('ABCDEFG')))
    assert not note.isHidden()
    assert note.text() == "⚠ No price or rate, counted as zero: KZT. Price is over 14 days old: A, B, C, D, E and 2 more"
    assert note.toolTip().splitlines()[0] == "KZT: no price or rate"
    assert note.toolTip().splitlines()[-2] == "G: last price of 01/01/2021"
    assert "don't load quotes" in note.toolTip().splitlines()[-1]
    note.showGaps(_Gaps())
    assert note.isHidden() and note.toolTip() == ''
