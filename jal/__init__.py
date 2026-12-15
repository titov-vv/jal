__version__ = "2026.12.4"

import decimal

# Decimal digits for all arithmetic
decimal.DefaultContext.prec = decimal.getcontext().prec = 32
