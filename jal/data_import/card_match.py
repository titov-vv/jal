from decimal import Decimal
from jal.db.db import JalDB


# ----------------------------------------------------------------------------------------------------------------------
# Pairs the card operations a statement reports with the ones that are in the database already, for accounts whose
# purchases are typed in by hand as they happen (Trading 212, Revolut).
# Nothing identifies a purchase on both sides: a card statement carries no fiscal id of the receipt, and the clocks
# disagree, sometimes by an hour. What never disagrees is the amount: the very cent the card was charged, which the
# lines of a split receipt sum to.
# So the amount is the key and the time only ranks the candidates. It is a resemblance and not proof, so the result is a
# proposal the user confirms in CardImportDialog.
class CardMatcher(JalDB):
    # How far apart the two clocks may be for a candidate to be considered at all. Four hours covers the observed
    # one-hour shift with room to spare and still stays well inside a day; a wider window starts pairing purchases
    # that merely happen to cost the same.
    WINDOW = 4 * 60 * 60

    # Every spending operation stored on the account around the given period, as {'oid', 'timestamp', 'peer_id', 'peer',
    # 'amount'} with 'amount' negative. A receipt split into several category lines is one operation of their sum. The
    # period is widened by WINDOW on both sides, so a purchase near a month boundary is still a candidate.
    # The lines are summed here and not by SQL: SQLite's SUM() reads a TEXT amount as a float, and the matching needs
    # amounts equal to the cent.
    # 'incomes' keeps the money that came IN as a candidate too: a card refund (and a Revolut reward) is stored as an
    # income. Only equal amounts pair, so an income is never a candidate for a debit.
    @classmethod
    def stored_operations(cls, account_id: int, begin: int, end: int, incomes: bool = False) -> list:
        operations = {}
        query = cls._exec("SELECT a.oid, a.timestamp, a.peer_id, p.name AS peer, d.amount "
                          "FROM actions AS a "
                          "LEFT JOIN action_details AS d ON d.pid=a.oid "
                          "LEFT JOIN agents AS p ON p.id=a.peer_id "
                          "WHERE a.account_id=:account_id AND a.timestamp>=:begin AND a.timestamp<=:end",
                          [(":account_id", account_id), (":begin", begin - cls.WINDOW), (":end", end + cls.WINDOW)])
        while query.next():
            line = cls._read_record(query, named=True)
            oid = int(line['oid'])
            if oid not in operations:
                operations[oid] = {'oid': oid, 'timestamp': int(line['timestamp']), 'peer_id': int(line['peer_id']),
                                   'peer': line['peer'], 'amount': Decimal('0')}
            operations[oid]['amount'] += Decimal(line['amount'])
        # A zero-sum operation is nothing a statement row may pair with, whichever side is asked for
        return [x for x in operations.values() if x['amount'] < 0 or (incomes and x['amount'] > 0)]

    # Proposes a pairing between the statement rows and what is stored, and returns a list with one element per row -
    # the stored operation it was paired with, or None.
    #
    # 'rows' and 'stored' are both [{'timestamp': int, 'amount': Decimal, ...}]. Only equal amounts may pair, and of
    # the pairs that are possible the closest in time is made first, each stored operation being used once. Doing it
    # in that order (rather than row by row) is what keeps two purchases of the same amount on one day with their own
    # counterparts instead of letting the first row take whichever it happened to see first.
    @classmethod
    def propose(cls, rows: list, stored: list) -> list:
        candidates = []
        for index, row in enumerate(rows):
            for operation in stored:
                if operation['amount'] != row['amount']:
                    continue
                distance = abs(operation['timestamp'] - row['timestamp'])
                if distance <= cls.WINDOW:
                    candidates.append((distance, index, operation))
        candidates.sort(key=lambda x: (x[0], x[1], x[2]['oid']))
        matches = [None] * len(rows)
        paired = set()
        for _distance, index, operation in candidates:
            if matches[index] is not None or operation['oid'] in paired:
                continue
            matches[index] = operation
            paired.add(operation['oid'])
        return matches
