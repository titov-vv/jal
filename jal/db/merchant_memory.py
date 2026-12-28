from jal.db.db import JalDB


# What a merchant is recognised by: letters and digits only, in one case
def merchant_key(merchant: str) -> str:
    return ''.join(x for x in merchant.casefold() if x.isalnum())


#-----------------------------------------------------------------------------------------------------------------------
# The peer and category that a merchant of a card statement had before. An import keeps the merchant as the note of the
# operation, so the ledger itself is the memory: nothing else is stored.
class JalMerchantMemory(JalDB):
    LEDGER = "ledger"          # known from the note of an earlier operation
    STATEMENT = "statement"    # known from an operation the same statement was paired with

    # 'pairs' are (merchant, id of the stored operation its purchase was paired with), the latest one last
    def __init__(self, pairs: list = ()):
        super().__init__()
        self._history = {}     # merchant key -> [{'oid', 'peer_id', 'category_id', 'source'}], the latest one last
        for operation in self._operations("COALESCE(a.note, '')<>''", []):
            self._learn(operation['note'], operation, self.LEDGER)
        for merchant, oid in pairs:
            for operation in self._operations("a.oid=:oid", [(":oid", oid)]):
                self._learn(merchant, operation, self.STATEMENT)

    # Incomes and spendings with their category, 0 if the lines have several
    def _operations(self, condition: str, params: list) -> list:
        query = self._exec("SELECT a.oid, a.note, a.peer_id, CASE WHEN MIN(d.category_id)=MAX(d.category_id) "
                           "THEN d.category_id ELSE 0 END AS category_id "
                           "FROM actions AS a JOIN action_details AS d ON d.pid=a.oid "
                           f"WHERE {condition} GROUP BY a.oid ORDER BY a.timestamp, a.oid", params)
        operations = []
        while query.next():
            operations.append(self._read_record(query, named=True))
        return operations

    def _learn(self, merchant: str, operation: dict, source: str):
        key = merchant_key(merchant)
        if key and operation['peer_id']:
            self._history.setdefault(key, []).append({'oid': operation['oid'], 'peer_id': operation['peer_id'],
                                                      'category_id': operation['category_id'], 'source': source})

    # Returns (peer id, category id, source) by the latest operation of the merchant, (0, 0, '') for an unknown one.
    # If that operation has several categories, the one the same peer had before is taken, 0 if there is none.
    # 'except_oid' is an operation not to judge by.
    def find(self, merchant: str, except_oid: int = 0) -> tuple:
        peer_id, category_id, source = 0, 0, ''
        for known in self._history.get(merchant_key(merchant), []):
            if known['oid'] == except_oid:
                continue
            category_id = known['category_id'] or (category_id if known['peer_id'] == peer_id else 0)
            peer_id, source = known['peer_id'], known['source']
        return peer_id, category_id, source
