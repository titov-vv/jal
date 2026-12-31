import re
from collections import Counter
from difflib import SequenceMatcher
from typing import Optional
from jal.constants import Setup
from jal.db.db import JalDB

_QUANTITY_TAIL = re.compile(r'\s*\(\S+ x \S+\)$')     # ' (2 x 1.50)' that a receipt line's name ends with


# What a printed item is remembered by: its text without the quantity tail, letters and digits only, in one case
def item_key(printed: str) -> str:
    return ''.join(x for x in _QUANTITY_TAIL.sub('', printed).casefold() if x.isalnum())


#-----------------------------------------------------------------------------------------------------------------------
# What the user made of the items a shop prints on its receipts: the name, category and tag last stored for each
class JalReceiptMemory(JalDB):
    EXACT = "exact"
    GUESS = "guess"
    SIMILARITY = 0.85     # of the nearest remembered text for it to be offered as a guess

    def __init__(self, peer_id: int):
        super().__init__()
        self._peer_id = peer_id
        self._items = {}      # key -> {'printed', 'name', 'category_id', 'tag_id'}
        query = self._exec("SELECT printed, name, category_id, tag_id FROM receipt_items WHERE peer_id=:peer_id",
                           [(":peer_id", peer_id)])
        while query.next():
            item = self._read_record(query, named=True)
            self._items[item_key(item['printed'])] = item

    # Returns (remembered item, EXACT or GUESS) for a printed text, (None, '') if nothing like it is remembered
    def find(self, printed: str) -> tuple:
        key = item_key(printed)
        if not key:
            return None, ''
        if key in self._items:
            return self._items[key], self.EXACT
        nearest, similarity = None, self.SIMILARITY
        for known in self._items:
            ratio = SequenceMatcher(None, known, key).ratio()
            if ratio >= similarity:
                nearest, similarity = known, ratio
        return (self._items[nearest], self.GUESS) if nearest is not None else (None, '')

    # Stores what the item became; 'name' is empty for an item that kept its printed name
    def remember(self, printed: str, name: str, category_id: int, tag_id: Optional[int]):
        key = item_key(printed)
        if not key or not self._peer_id or not category_id:
            return
        known = self._items.get(key)
        if known is not None:
            self._exec("DELETE FROM receipt_items WHERE peer_id=:peer_id AND printed=:printed",
                       [(":peer_id", self._peer_id), (":printed", known['printed'])])
        printed = _QUANTITY_TAIL.sub('', printed)
        self._exec("INSERT INTO receipt_items (peer_id, printed, name, category_id, tag_id) "
                   "VALUES (:peer_id, :printed, :name, :category_id, :tag_id)",
                   [(":peer_id", self._peer_id), (":printed", printed), (":name", name),
                    (":category_id", category_id), (":tag_id", tag_id or None)], commit=True)
        self._items[key] = {'printed': printed, 'name': name, 'category_id': category_id, 'tag_id': tag_id or None}


#-----------------------------------------------------------------------------------------------------------------------
# What category the lines of the whole ledger have by their notes, for an item that no earlier receipt of its shop had.
# The same note tells it alone. Otherwise the most similar notes and the words of the item vote, and nothing is told
# unless they agree well enough: a note a third alike is enough, or a word used five times in one category
class JalLedgerHistory(JalDB):
    SAME_NOTE = "same_note"
    GUESS = "ledger"
    NEAREST = 5           # similar notes that vote, each by the share of three-letter pieces it has in common
    SIMILARITY = 0.25     # ... if it is at least this
    WORD_VOTE = 0.3       # vote of a word that is well known, shared by the categories it was used in
    WORD_KNOWN = 5        # uses that make a word well known, one used less has less of a vote
    ENOUGH = 0.3          # votes that a category needs
    AGREED = 0.8          # ... and their share in all the votes
    COMMON = 3000         # a piece found in more notes than this tells nothing

    # Reads the notes of all operations, or only of those before the given timestamp
    def __init__(self, before: int = Setup.MAX_TIMESTAMP):
        super().__init__()
        self._categories = {}     # item_key() of a note -> category its last line has
        self._pieces = {}         # item_key() of a note -> its pieces
        self._notes = {}          # piece -> keys of the notes that have it
        self._words = {}          # word -> Counter of the categories it was used in
        query = self._exec("SELECT d.note, d.category_id FROM action_details d JOIN actions a ON a.oid=d.pid "
                           "WHERE d.note IS NOT NULL AND d.amount LIKE '-%' "
                           "AND a.timestamp<:before ORDER BY a.timestamp, a.oid, d.id",
                           [(":before", before)])
        while query.next():
            note, category_id = self._read_record(query)
            if key := item_key(note):
                self._categories[key] = category_id
            for word in self._split_words(note):
                self._words.setdefault(word, Counter())[category_id] += 1
        for key in self._categories:
            self._pieces[key] = self._split(key)
            for piece in self._pieces[key]:
                self._notes.setdefault(piece, []).append(key)

    @staticmethod
    def _split(key: str) -> set:
        framed = f"^{key}$"
        return {framed[i:i + 3] for i in range(len(framed) - 2)}

    @staticmethod
    def _split_words(text: str) -> set:
        return set(re.findall(r'[^\W\d_]{3,}', _QUANTITY_TAIL.sub('', text).casefold()))

    # Category of the last line that has the text for its note, 0 if there is none
    def known(self, printed: str) -> int:
        return self._categories.get(item_key(printed), 0)

    # Category of a printed text, 0 if the ledger doesn't tell it
    def category(self, printed: str) -> int:
        key = item_key(printed)
        if not key:
            return 0
        if key in self._categories:
            return self._categories[key]
        votes = Counter()
        for similarity, note in self._similar(key):
            votes[self._categories[note]] += similarity
        for uses in (self._words[x] for x in self._split_words(printed) if x in self._words):
            count = sum(uses.values())
            for category_id, n in uses.items():
                votes[category_id] += self.WORD_VOTE * min(1, count / self.WORD_KNOWN) * n / count
        if not votes:
            return 0
        category_id, vote = votes.most_common(1)[0]
        return category_id if vote >= self.ENOUGH and vote >= self.AGREED * sum(votes.values()) else 0

    # [(similarity, key)] of the notes most alike
    def _similar(self, key: str) -> list:
        pieces, common = self._split(key), Counter()
        for piece in pieces:
            notes = self._notes.get(piece, [])
            if len(notes) < self.COMMON:
                common.update(notes)
        alike = [(count / len(pieces | self._pieces[note]), note) for note, count in common.items()]
        return sorted((x for x in alike if x[0] >= self.SIMILARITY), reverse=True)[:self.NEAREST]


# ----------------------------------------------------------------------------------------------------------------------
# What a printed item should become: {'name', 'category_id', 'tag_id'} by the shop's earlier receipts ('memory', None
# without a shop) or else by the notes of the whole ledger, and how it is known; (None, '') if nothing tells it
def recall_item(printed: str, memory: Optional[JalReceiptMemory], history: JalLedgerHistory) -> tuple:
    if memory is not None:
        item, how = memory.find(printed)
        if item is not None:
            return item, how
    for category, how in ((history.known(printed), history.SAME_NOTE), (history.category(printed), history.GUESS)):
        if category:
            return {'name': '', 'category_id': category, 'tag_id': None}, how
    return None, ''
