import logging
from PySide6.QtCore import QByteArray
from PySide6.QtWidgets import QApplication
from jal.constants import IconOwner, IconSource, PredefinedAsset
from jal.db.cache import DbCache
from jal.db.db import JalDB, JalQueryError
from jal.db.settings import JalSettings


# ----------------------------------------------------------------------------------------------------------------------
# The store behind the 'icons' table: the picture of one particular element - this account, this listing, this tag - as
# opposed to a glyph, which marks a kind of thing and is a file in the package (see jal.widgets.icons). The image is
# painted by jal.widgets.element_icons.
# An element is described by its kind (IconOwner) and its id inside that kind's table. A new kind needs only a value of
# IconOwner and an AFTER DELETE trigger that removes its icons.
#
# What a row means - an answer given by the user is safe from the next download:
#   no row              nothing has ever looked for an icon of this element
#   b'' + Downloaded    the source was asked and had none - so it is not asked again
#   b'' + User          the user decided this element shows no icon
#   bytes + <source>    here it is
#
# Everything here is a classmethod, as a grid that is being painted must not create an object per row.
class JalIcons(JalDB):
    _present = None     # {(entity, item_id)} of the elements that have an image, read in one query
    _blank = None       # {(entity, item_id)} of the elements the user decided show no picture at all
    _currencies = None  # {listing id: ticker} of every listing of a currency, read in one query
    _indent = None      # cached value of the preference below - it is asked once per row painted
    _listeners = []     # what to call when an image changes, see when_changed()

    # Whether a row whose element has no icon still keeps the space one would take. With it the names of a list
    # start at one and the same place whether or not the thing they name carries a logo; without it a column of
    # elements that mostly have none isn't made narrower for the few that do. It is the user's call, so it is a
    # preference (see the settings registry) rather than a decision taken here.
    INDENT_KEY = "AlignRowsByIcons"
    INDENT_DEFAULT = True

    # The kind of element a row of a table stands for - all a table needs to join the icon-carrying columns of the
    # interface, together with an AFTER DELETE trigger of its own. A table that is absent from here has no icons.
    _ENTITY_OF_TABLE = {
        "accounts": IconOwner.Account,
        "asset_symbol": IconOwner.Symbol,
        "tags": IconOwner.Tag
    }

    # The kind of element the rows of the given table are, or None if that table has no icons
    @classmethod
    def entity_of_table(cls, table: str):
        return cls._ENTITY_OF_TABLE.get(table)

    # Drops everything read from the database; called through JalDB.invalidate_cache()
    @classmethod
    def _forget(cls) -> None:
        cls._present = None
        cls._blank = None
        cls._currencies = None
        cls._indent = None   # another database has preferences of its own

    # Registers a function to call with (entity, item_id) when the image of that element is stored or removed
    @classmethod
    def when_changed(cls, listener) -> None:
        cls._listeners.append(listener)

    # Drops the cached preference, so that the next row painted reads it from the database again
    @classmethod
    def invalidate_indent(cls) -> None:
        cls._indent = None

    # True if a row with no icon keeps the space of one (see INDENT_KEY above)
    @classmethod
    def rows_are_indented(cls) -> bool:
        if cls._indent is None:
            try:
                cls._indent = JalSettings().getBool(cls.INDENT_KEY, cls.INDENT_DEFAULT)
            except RuntimeError:
                return cls.INDENT_DEFAULT   # No database open yet - a view may be built before it is
        return cls._indent

    # The set of elements that have an image to paint. One query for the whole application, so the answer that
    # nearly every row gets - "this one has none" - never reaches the database. The elements the user asked to
    # show nothing at all are separated out by the same pass: they are the same rows, told apart by 'source'.
    @classmethod
    def _known(cls) -> set:
        if cls._present is None:
            cls._present, cls._blank = set(), set()
            query = cls._exec("SELECT entity, item_id, length(image), source FROM icons")
            while query.next():
                entity, item_id, length, source = cls._read_record(query)
                if length:
                    cls._present.add((entity, item_id))
                elif source == IconSource.User:
                    cls._blank.add((entity, item_id))
        return cls._present

    # The set of elements the user decided show no picture at all - the b'' + User of the four states above.
    # It is not "has no icon": that is nearly every element, and it is the one answer a fallback may fill in.
    @classmethod
    def declined(cls) -> set:
        cls._known()    # both sets are read by one query
        return cls._blank

    # The ticker of a listing of a currency, or an empty string for any other listing
    @classmethod
    def currency_ticker(cls, listing_id: int) -> str:
        if cls._currencies is None:
            cls._currencies = {}
            query = cls._exec("SELECT s.id, s.symbol FROM asset_symbol AS s "
                              "LEFT JOIN assets AS a ON a.id=s.asset_id WHERE a.type_id=:money",
                              [(":money", PredefinedAsset.Money)])
            while query.next():
                currency_listing, ticker = cls._read_record(query)
                cls._currencies[currency_listing] = ticker
        return cls._currencies.get(listing_id, '')

    # True if this element has an image stored. Answered from the cache above, so it is free to ask per row.
    @classmethod
    def has_image(cls, entity: int, item_id: int) -> bool:
        return (entity, item_id) in cls._known()

    # The stored image as bytes, b'' if the element is known to have none, or None if it was never asked about.
    # The three answers are different things and callers are expected to keep them apart.
    @classmethod
    def image(cls, entity: int, item_id: int):
        image = cls._read("SELECT image FROM icons WHERE entity=:entity AND item_id=:id",
                          [(":entity", entity), (":id", item_id)])
        if image is None:
            return None
        # A zero-length BLOB is reported as an empty string by the QSQLITE driver, so it arrives here as '' and
        # not as b'' - which is the answer meant by it, and not the 'never asked' that None stands for.
        return bytes(image) if image else b''

    # Who wrote the row of this element (see IconSource), or None if there is no row.
    @classmethod
    def source(cls, entity: int, item_id: int):
        return cls._read("SELECT source FROM icons WHERE entity=:entity AND item_id=:id",
                         [(":entity", entity), (":id", item_id)])

    # True if this element was already asked about, no matter what the answer was. A download uses it to ask
    # about a listing exactly once ever, whether the source had an icon or not.
    @classmethod
    def stored(cls, entity: int, item_id: int) -> bool:
        return cls.source(entity, item_id) is not None

    # Stores the image of one element, replacing whatever it had. Empty data means "this element has no icon"
    # and is a stored answer like any other, not an erasure - see forget() for that.
    # A download never writes over what the user stored, neither an image nor a deliberate absence: the user
    # picked that, and a source publishing something new later is not a reason to undo it.
    # Returns True if the row was written.
    @classmethod
    def store(cls, entity: int, item_id: int, image: bytes, source: int) -> bool:
        if not item_id:
            # JalDB.tr() is an instance method and there is no instance here - the context is spelled out instead
            logging.error(QApplication.translate("JalDB", "Can't store an icon of an unknown element"))
            return False
        if source == IconSource.Downloaded and cls.source(entity, item_id) == IconSource.User:
            return False
        try:
            cls._exec("INSERT OR REPLACE INTO icons (entity, item_id, image, source) "
                      "VALUES (:entity, :id, :image, :source)",
                      [(":entity", entity), (":id", item_id),
                       (":image", QByteArray(bytes(image))), (":source", source)], commit=True)
        except JalQueryError:
            return False
        cls._remember(entity, item_id, image, source)
        return True

    # Drops everything stored about this element, so that it is 'never asked about' again. For a listing that
    # hands it back to the downloader - a deliberate second chance, useful when a source has published a better
    # logo since; for an element nothing downloads it simply clears the picture.
    @classmethod
    def forget(cls, entity: int, item_id: int) -> None:
        cls._exec("DELETE FROM icons WHERE entity=:entity AND item_id=:id",
                  [(":entity", entity), (":id", item_id)], commit=True)
        cls._remember(entity, item_id, b'')

    # Puts what was just written into the cached sets instead of re-reading them for one row, and tells the
    # listeners that the image of this element is another one now. 'source' is None where the row was deleted
    # rather than written. Sets that aren't loaded are left alone - they read the truth when they are first asked.
    @classmethod
    def _remember(cls, entity: int, item_id: int, image: bytes, source=None) -> None:
        if cls._present is not None:
            cls._present.discard((entity, item_id))
            cls._blank.discard((entity, item_id))
            if image:
                cls._present.add((entity, item_id))
            elif source == IconSource.User:
                cls._blank.add((entity, item_id))
        for listener in cls._listeners:
            listener(entity, item_id)

    # One entry per distinct image stored for elements of the given kind, as (item_id, image) of the first element
    # that carries it - what the picker offers when an icon already in the database is to be given to one more
    # element. Distinct by the image itself, so five accounts sharing one logo are offered once.
    @classmethod
    def distinct_images(cls, entity: int) -> list:
        rows = cls._read_to_list("SELECT MIN(item_id) AS item_id, image FROM icons "
                                 "WHERE entity=:entity AND length(image)>0 GROUP BY image ORDER BY item_id",
                                 [(":entity", entity)])
        return [(int(item_id), bytes(image)) for item_id, image in rows]


DbCache.also_clear(JalIcons._forget)
