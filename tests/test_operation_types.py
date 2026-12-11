from decimal import Decimal

import pytest

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from tests.helpers import d2t, create_stocks, create_trades
from jal.db.db import JalDB
from jal.db.operations import LedgerTransaction


def _operations(base=LedgerTransaction):
    for operation in base.__subclasses__():
        yield operation
        yield from _operations(operation)


def _descriptors():
    for operation in _operations():
        for fields in [operation._db_fields] + [x['child_fields'] for x in operation._db_fields.values()
                                                if x.get('children')]:
            yield operation.__name__, fields


# Every stored field declares its type; only a list of children doesn't
def test_every_field_has_a_type():
    seen = 0
    for operation, fields in _descriptors():
        for name, field in fields.items():
            if field.get('children'):
                assert 'type' not in field, f"{operation}.{name}"
            else:
                assert field.get('type') in (int, bool, str, Decimal), f"{operation}.{name}"
                seen += 1
    assert seen > 120


@pytest.mark.parametrize("kind, value, expected", [
    (Decimal, 100, Decimal('100')), (Decimal, '25.730', Decimal('25.730')), (Decimal, 0.1, Decimal('0.1')),
    (Decimal, Decimal('-3'), Decimal('-3')), (int, 7, 7), (int, True, 1), (bool, 1, True), (bool, False, False),
    (str, 'abc', 'abc'), (str, 318841630, '318841630')
])
def test_typed_value_converts(kind, value, expected):
    result = JalDB.typed_value(kind, value)
    assert result == expected and type(result) is type(expected)


@pytest.mark.parametrize("kind, value", [
    (Decimal, 'abc'), (Decimal, True), (Decimal, 'NaN'), (Decimal, 'Infinity'), (Decimal, ''), (Decimal, None),
    (int, '12'), (int, 1.0), (int, None), (bool, 2), (str, 1.5), (str, Decimal('1')), (str, True)
])
def test_typed_value_refuses(kind, value):
    with pytest.raises(ValueError):
        JalDB.typed_value(kind, value)


# No value is accepted where the field isn't mandatory, '' included for an amount (an income without a price)
def test_typed_value_allows_no_value_when_optional():
    assert JalDB.typed_value(Decimal, '', mandatory=False) == ''
    assert JalDB.typed_value(Decimal, None, mandatory=False) is None
    assert JalDB.typed_value(int, None, mandatory=False) is None


# An int and a float amount are stored canonically, so either one finds the trade the other stored
def test_amounts_are_stored_canonically(prepare_db_fifo):
    create_stocks([('A', 'A SHARE')], currency_id=2)  # id = 4
    create_trades(1, [(d2t(210501), d2t(210501), 4, 100, 10, 0)])
    assert JalDB._read_to_list("SELECT qty, price FROM trades") == [['1E+2', '1E+1']]
    create_trades(1, [(d2t(210501), d2t(210501), 4, 100.0, Decimal('10.00'), 0)])
    assert JalDB._read("SELECT COUNT(*) FROM trades") == 1


# A value that isn't an amount stops the operation instead of being stored as text
def test_operation_with_a_wrong_type_is_refused(prepare_db_fifo):
    create_stocks([('A', 'A SHARE')], currency_id=2)  # id = 4
    with pytest.raises(ValueError, match="'qty'"):
        create_trades(1, [(d2t(210501), d2t(210501), 4, 'ten', 10, 0)])
    with pytest.raises(ValueError, match="'account_id'"):
        LedgerTransaction.create_new(LedgerTransaction.Trade, {'timestamp': d2t(210501), 'account_id': '1',
                                                               'symbol_id': 4, 'qty': 1, 'price': 1})
