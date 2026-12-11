from decimal import Decimal
from jal.db.db import JalDB
from jal.db.helpers import format_decimal

# Every column that holds an amount as text, outside the ledger tables that a rebuild rewrites. Delta 69 converted
# the duplicate-detection columns only; amounts written before it (and copies of them) stayed in float spelling.
CANONICAL_COLUMNS = {
    'action_details': ['amount', 'amount_alt'],
    'asset_payments': ['amount', 'tax'],
    'asset_incomes': ['amount', 'tax', 'price'],
    'trades': ['qty', 'price'],
    'transfers': ['withdrawal', 'deposit'],
    'fees': ['amount'],
    'asset_actions': ['qty'],
    'asset_action_results': ['qty', 'value_share'],
    'swaps': ['out_qty', 'in_qty'],
    'conversions': ['out_qty', 'in_qty'],
    'bridges': ['out_qty', 'in_qty'],
    'quotes': ['quote'],
    'chain_balances': ['amount'],
    'receivables': ['amount', 'pending']
}


# Rewrites every non-canonical amount by rowid; the value is kept, so a second run writes nothing
def update() -> None:
    for table, columns in CANONICAL_COLUMNS.items():
        for column in columns:
            rows = JalDB._read_to_list(
                f"SELECT rowid, {column} FROM {table} WHERE {column} IS NOT NULL AND {column}<>''")
            for rowid, value in rows:
                canonical = format_decimal(Decimal(value))
                if canonical != value:
                    JalDB._exec(f"UPDATE {table} SET {column}=:canonical WHERE rowid=:rowid",
                                [(":canonical", canonical), (":rowid", rowid)])
    JalDB().commit()
