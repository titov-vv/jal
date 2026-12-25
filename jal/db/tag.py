from jal.db.db import JalDB
from jal.constants import AccountData
from jal.db.cache import DbCache

class JalTag(JalDB):
    db_cache = DbCache()

    def __init__(self, tag_id: int = 0) -> None:
        super().__init__()
        self._id = tag_id
        self._data = self.db_cache.get_data(self._load_tag_data, (self._id,))  # Load tag data from cache or DB
        self._name = self._data['tag'] if self._data is not None else ''

    # Loads a single tag row (as a dict) from the DB by its id, or None if there is no such tag.
    # Used as the loader function behind the shared DbCache (keyed by tag id).
    @classmethod
    def _load_tag_data(cls, tag_id: int) -> dict:
        return cls._read("SELECT * FROM tags WHERE id=:id", [(":id", tag_id)], named=True)

    def id(self) -> int:
        return self._id

    # Returns country name in given language or in current interface language if no argument is given
    def name(self) -> str:
        return self._name

    # Counts what loses its tag if this one is deleted together with its child tags:
    # (lines of operations, accounts, portfolio assignments, remembered receipt items)
    def usage(self) -> tuple:
        tree = "WITH RECURSIVE tree(id) AS (SELECT :id UNION SELECT t.id FROM tags t JOIN tree ON t.pid=tree.id) "
        return tuple(self._read(tree + f"SELECT COUNT(*) FROM {source} IN (SELECT id FROM tree)", [(":id", self._id)])
                     for source in ("action_details WHERE tag_id",
                                    f"account_data WHERE datatype={AccountData.Tag} AND CAST(value AS INTEGER)",
                                    "operation_portfolios WHERE tag_id",
                                    "receipt_items WHERE tag_id"))

    def replace_with(self, new_id):
        if new_id == self._id:
            return
        self._exec("UPDATE action_details SET tag_id=:new_id WHERE tag_id=:old_id",
                   [(":new_id", new_id), (":old_id", self._id)])
        self._exec("UPDATE account_data SET value=:new_id WHERE datatype=:tag AND value=:old_id",
                   [(":tag", AccountData.Tag), (":new_id", str(new_id)), (":old_id", self._id)])
        self._exec("UPDATE receipt_items SET tag_id=:new_id WHERE tag_id=:old_id",
                   [(":new_id", new_id), (":old_id", self._id)])
        self._exec("UPDATE operation_portfolios SET tag_id=:new_id WHERE tag_id=:old_id",
                   [(":new_id", new_id), (":old_id", self._id)])
        # Children move one level up, or they would be deleted together with their parent
        self._exec("UPDATE tags SET pid=(SELECT pid FROM tags WHERE id=:old_id) WHERE pid=:old_id",
                   [(":old_id", self._id)])
        self._exec("DELETE FROM tags WHERE id=:old_id", [(":old_id", self._id)], commit=True)
        JalDB().invalidate_cache()  # Full DB as it impacts JalAccount cache also
        self._id = 0
