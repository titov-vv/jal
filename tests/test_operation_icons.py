from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from tests.helpers import create_stocks, d2t, symbol_id_for
from jal.db.db import JalDB
from jal.db.operations import LedgerTransaction, AssetPayment, AssetIncome, CorporateAction, ChainAction
from jal.widgets.operation_icons import SUBTYPE_ICONS, _ICON_OF


# An operation without an icon fails when its row is painted, so a new type or subtype has to get one here
def test_every_operation_has_an_icon(prepare_db):
    assert set(_ICON_OF) == {LedgerTransaction.NA} | {x._otype for x in LedgerTransaction.operation_classes()}


@pytest.mark.parametrize("operation_class", [AssetPayment, AssetIncome, CorporateAction, ChainAction])
def test_every_subtype_has_an_icon(prepare_db, operation_class):
    assert set(SUBTYPE_ICONS[operation_class]) | {operation_class.NA} == set(operation_class.subtype_names())


# A damaged record stops at loading and never reaches the ledger
@pytest.mark.parametrize("operation_class, data", [
    (AssetPayment, {'type': AssetPayment.Dividend, 'amount': Decimal('10')}),
    (AssetIncome, {'type': AssetIncome.StakingReward, 'amount': Decimal('10')}),
    (ChainAction, {'type': ChainAction.Authorization})
])
def test_undefined_subtype_is_not_loaded(prepare_db_fifo, operation_class, data):
    create_stocks([('A', 'A SHARE')], currency_id=2)   # id = 4
    oid = LedgerTransaction.create_new(operation_class._otype, {
        'timestamp': d2t(210201), 'account_id': 1, 'symbol_id': symbol_id_for(4), 'note': '', **data}).id()
    JalDB._exec(f"UPDATE {operation_class._db_table} SET type=0 WHERE oid=:oid", [(":oid", oid)], commit=True)
    with pytest.raises(AssertionError, match="Unknown subtype"):
        LedgerTransaction.get_operation(operation_class._otype, oid)
