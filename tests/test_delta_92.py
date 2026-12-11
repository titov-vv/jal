from decimal import Decimal

from tests.fixtures import project_root, data_path, prepare_db, prepare_db_fifo
from tests.helpers import d2t, create_stocks, create_quotes
from jal.db.db import JalDB
from jal.updates import jal_delta_92


def _details() -> list:
    return JalDB._read_to_list("SELECT amount, amount_alt FROM action_details ORDER BY id")


# Float spellings become canonical with their value kept; a second run changes nothing
def test_delta_92_canonicalizes_amounts(prepare_db_fifo):
    create_stocks([('A', 'A SHARE')], currency_id=2)  # id = 4
    create_quotes(4, 2, [(d2t(210101), 10)])
    JalDB._exec("UPDATE action_details SET amount='-100.0', amount_alt='0.0'", commit=True)
    JalDB._exec("UPDATE quotes SET quote='12.50' WHERE asset_id=4", commit=True)
    JalDB._exec("INSERT INTO receivables(timestamp, account_id, asset_id, source, amount, pending) "
                "VALUES(1, 1, 4, 'pool', '0.0100146010', '0')", commit=True)
    before = [[Decimal(x) for x in row] for row in _details()]

    jal_delta_92.update()

    assert _details() == [['-1E+2', '0']]
    assert [[Decimal(x) for x in row] for row in _details()] == before
    assert JalDB._read("SELECT quote FROM quotes WHERE asset_id=4") == '12.5'
    assert JalDB._read("SELECT amount FROM receivables") == '0.010014601'

    jal_delta_92.update()
    assert _details() == [['-1E+2', '0']]


# An empty value (as an income without a price has) is left as it is
def test_delta_92_leaves_empty_values(prepare_db_fifo):
    JalDB._exec("UPDATE action_details SET amount_alt=''", commit=True)
    jal_delta_92.update()
    assert _details() == [['1E+4', '']]
