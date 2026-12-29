from jal.db.db import JalDB
from jal.constants import PredefinedAgents


class JalPeer(JalDB):
    def __init__(self, id: int = 0, data: dict = None, search=False, create=False) -> None:
        super().__init__()
        self._id = id
        if self._valid_data(data):
            if search:
                self._id = self._find_peer(data)
            if create and not self._id:   # If we haven't found peer before and requested to create new record
                query = self._exec("INSERT INTO agents (pid, name) VALUES (:pid, :name)",
                                   [(":pid", data['parent']), (":name", data['name'])])
                self._id = query.lastInsertId()
        self._data = self._read("SELECT name FROM agents WHERE id=:peer_id",
                                [(":peer_id", self._id)], named=True)
        self._name = self._data['name'] if self._data is not None else None

    def dump(self):
        return self._data

    def id(self) -> int:
        return self._id

    def name(self) -> str:
        return self._name

    # Returns True if it is a predefined peer (that can't be removed)
    def is_predefined(self) -> bool:
        return self._id in PredefinedAgents()

    # Names the first predefined element found below this one, '' if there is none
    def predefined_inside(self) -> str:
        query = self._exec("WITH RECURSIVE tree(id) AS (SELECT id FROM agents WHERE pid=:id "
                           "UNION SELECT x.id FROM agents x JOIN tree ON x.pid=tree.id) SELECT id FROM tree",
                           [(":id", self._id)])
        while query.next():
            child = JalPeer(self._read_record(query, cast=[int]))
            if child.is_predefined():
                return child.name()
        return ''

    # Number of operations with the peer or any of its child peers
    def operations_count(self) -> int:
        return self._read("WITH RECURSIVE tree(id) AS (SELECT :id UNION SELECT a.id FROM agents a JOIN tree ON a.pid=tree.id) "
                          "SELECT COUNT(*) FROM actions WHERE peer_id IN (SELECT id FROM tree)", [(":id", self._id)])

    # Number of accounts that are held by the peer or any of its child peers
    def accounts_count(self) -> int:
        return self._read("WITH RECURSIVE tree(id) AS (SELECT :id UNION SELECT a.id FROM agents a JOIN tree ON a.pid=tree.id) "
                          "SELECT COUNT(*) FROM accounts WHERE organization_id IN (SELECT id FROM tree)", [(":id", self._id)])

    # Returns a list of JalPeers objects that represent child peers of the current peer
    def get_child_peers(self) -> list:
        children = []
        query = self._exec("SELECT id FROM agents WHERE pid=:peer_id", [(":peer_id", self._id)])
        while query.next():
            children.append(JalPeer(self._read_record(query)))
        return children

    # Returns a list of all available peers
    @classmethod
    def get_all_peers(cls):
        peers = []
        query = cls._exec("SELECT id FROM agents")
        while query.next():
            peers.append(JalPeer(cls._read_record(query, cast=[int])))
        return peers

    # Returns possible peer_id by a given name
    @classmethod
    def get_id_by_mapped_name(cls, name: str) -> int:
        return cls._read("SELECT mapped_to FROM map_peer WHERE value=:name", [(":name", name)])

    def add_or_update_mapped_name(self, name: str) -> None:
        _ = self._exec("INSERT OR REPLACE INTO map_peer (value, mapped_to) VALUES (:peer_name, :peer_id)",
                       [(":peer_name", name), (":peer_id", self._id)])

    def _valid_data(self, data: dict) -> bool:
        if data is None:
            return False
        if 'name' not in data:
            return False
        if 'parent' not in data:
            data['parent'] = 0
        return True

    def _find_peer(self, data: dict) -> int:
        peer_id = self._read("SELECT id FROM agents WHERE name=:name", [(":name", data['name'])])
        if peer_id is None:
            return 0
        else:
            return peer_id

    # Returns {peer_id: (number of operations, timestamp of the last one)} for the peers that have operations
    @classmethod
    def usage(cls) -> dict:
        rows = cls._read_to_list("SELECT peer_id, COUNT(*), MAX(timestamp) FROM "
                                 "(SELECT peer_id, MAX(timestamp) AS timestamp FROM ledger GROUP BY peer_id, otype, oid) "
                                 "WHERE peer_id>0 GROUP BY peer_id")
        return {peer_id: (int(count), int(last)) for peer_id, count, last in rows}

    # Returns {peer_id: timestamp of the last income or spending with it}
    @classmethod
    def last_used(cls) -> dict:
        rows = cls._read_to_list("SELECT peer_id, MAX(timestamp) FROM actions GROUP BY peer_id")
        return {peer_id: int(timestamp) for peer_id, timestamp in rows}

    # Returns ids of the peers that have at most the given number of operations and none of them since the timestamp.
    # Groups, banks of accounts and predefined peers aren't among them.
    @classmethod
    def rarely_used(cls, max_operations: int, since: int) -> list:
        rows = cls._read_to_list("SELECT a.id FROM agents a LEFT JOIN actions x ON x.peer_id=a.id "
                                 "WHERE a.id NOT IN (SELECT pid FROM agents) "
                                 "AND a.id NOT IN (SELECT organization_id FROM accounts) GROUP BY a.id "
                                 "HAVING COUNT(x.oid)<=:count AND COALESCE(MAX(x.timestamp), 0)<:since",
                                 [(":count", max_operations), (":since", since)])
        return [peer_id for peer_id in rows if peer_id not in PredefinedAgents()]

    # Returns id of the group the peer may be merged into or 0. A group itself and a bank of an account stay as they are.
    def group_to_merge_into(self) -> int:
        if self.is_predefined() or self.get_child_peers() or self.accounts_count():
            return 0
        return self._read("SELECT pid FROM agents WHERE id=:id", [(":id", self._id)]) or 0

    # Replaces every given peer with its group {peer_id: group_id}, the old names are kept in the notes of operations
    @classmethod
    def merge_into_groups(cls, groups: dict) -> None:
        db = JalDB()
        db.start_transaction()
        try:
            for peer_id, group_id in groups.items():
                peer = JalPeer(peer_id)
                peer.replace_with(group_id, old_name=peer.name())
        except Exception:
            db.rollback_transaction()
            raise
        db.commit_transaction()

    # if old_name isn't empty then it is put in the notes of operations, after the text that is there already
    def replace_with(self, new_id, old_name=''):
        if new_id == self._id or self.is_predefined():   # the replaced one is deleted
            return
        self._exec("UPDATE accounts SET organization_id=:new_id WHERE organization_id=:old_id",
                   [(":new_id", new_id), (":old_id", self._id)])
        if old_name:
            self._exec("UPDATE actions SET note=CASE WHEN COALESCE(note, '')='' THEN :old_name "
                       "ELSE note || ' (' || :old_name || ')' END WHERE peer_id=:old_id",
                       [(":old_name", old_name), (":old_id", self._id)])
        self._exec("UPDATE actions SET peer_id=:new_id WHERE peer_id=:old_id",
                   [(":new_id", new_id), (":old_id", self._id)])
        self._exec("UPDATE map_peer SET mapped_to=:new_id WHERE mapped_to=:old_id",
                   [(":new_id", new_id), (":old_id", self._id)])
        # an item both peers remember stays as the new peer has it
        self._exec("UPDATE OR IGNORE receipt_items SET peer_id=:new_id WHERE peer_id=:old_id",
                   [(":new_id", new_id), (":old_id", self._id)])
        self._exec("DELETE FROM receipt_items WHERE peer_id=:old_id", [(":old_id", self._id)])
        # Children move one level up, or they would be deleted together with their parent
        self._exec("UPDATE agents SET pid=(SELECT pid FROM agents WHERE id=:old_id) WHERE pid=:old_id",
                   [(":old_id", self._id)])
        self._exec("DELETE FROM agents WHERE id=:old_id", [(":old_id", self._id)], commit=True)
        self.invalidate_cache()   # JalAccount keeps its organization there
        self._id = 0
