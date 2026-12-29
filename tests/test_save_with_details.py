import pytest
from PySide6.QtWidgets import QWidget

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from tests.helpers import create_stocks, symbol_id_for
from jal.constants import PredefinedCategory
from jal.db.db import JalDB
from jal.db.operations import CorporateAction
from jal.widgets.corporate_action_widget import CorporateActionWidget
from jal.widgets.income_spending_widget import IncomeSpendingWidget


def _set(model, row, **values):
    for name, value in values.items():
        assert model.setData(model.index(row, model.fieldIndex(name)), value)


def _income(parent):
    widget = IncomeSpendingWidget(parent)
    widget.createNew(account_id=1)
    _set(widget.model, 0, peer_id=1)
    widget.add_child()
    for row in (0, 1):
        _set(widget.details_model, row, category_id=PredefinedCategory.Fees, amount='-5')
    return widget, "actions", "action_details", "pid"


def _corporate_action(parent):
    create_stocks([('A', 'A SHARE'), ('B', 'B SHARE')], currency_id=2)   # id = 4, 5
    widget = CorporateActionWidget(parent)
    widget.createNew(account_id=1)
    _set(widget.model, 0, type=CorporateAction.SpinOff, symbol_id=symbol_id_for(4), qty='10')
    for row, asset, share in ((0, 4, '0.9'), (1, 5, '0.1')):
        widget.addResult()
        _set(widget.results_model, row, symbol_id=symbol_id_for(asset), qty='10', value_share=share)
    return widget, "asset_actions", "asset_action_results", "action_id"


EDITORS = pytest.mark.parametrize("editor", [_income, _corporate_action], ids=["income", "corporate action"])


def _rows(*tables) -> list:
    return [JalDB._read(f"SELECT COUNT(*) FROM {x}") for x in tables]


@EDITORS
def test_details_get_the_id_of_their_operation(prepare_db_fifo, editor):
    parent = QWidget()
    widget, table, details, field = editor(parent)
    before = _rows("operations", table, details)
    assert widget._save() is True
    assert _rows("operations", table, details) == [before[0] + 1, before[1] + 1, before[2] + 2]
    oid = JalDB._read(f"SELECT MAX(oid) FROM {table}")
    assert JalDB._read(f"SELECT COUNT(*) FROM {details} WHERE {field}=:oid", [(":oid", oid)]) == 2
    assert not widget.modified and not JalDB.in_transaction()


# A refused detail takes the operation and its root row back, and the editor keeps what was typed
@EDITORS
def test_a_refused_detail_saves_nothing(prepare_db_fifo, caplog, editor):
    parent = QWidget()
    widget, table, details, _field = editor(parent)
    before = _rows("operations", table, details)
    JalDB._exec(f"CREATE TEMP TRIGGER refuse BEFORE INSERT ON {details} BEGIN SELECT RAISE(ABORT, 'refused'); END")
    assert widget._save() is False
    assert _rows("operations", table, details) == before
    assert widget.modified and widget.ui.commit_button.isEnabled() and not JalDB.in_transaction()
    assert "Operation details submit failed: " in caplog.text
