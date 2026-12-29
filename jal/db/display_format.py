from datetime import datetime, timezone
from jal.db.cache import DbCache
from jal.db.clock import local_time
from jal.db.settings import JalSettings

# -----------------------------------------------------------------------------------------------------------------------
# The date layout is an explicit preference (Preferences -> Interface) and every date the application shows
# is built from the layout chosen here.
class DateFormat:
    EU = 0            # 31/12/2026
    EU_SHORT = 1      # 31/12/26
    US = 2            # 12/31/2026
    US_SHORT = 3      # 12/31
    ISO = 4           # 2026-12-31
    DEFAULT = EU
    SETTINGS_KEY = "DateFormat"
    # Format is a tuple of 2 formats (<for Qt display, e.g. QDateEdit>, <for python text rendering>)
    TIME = ("hh:mm:ss", "%H:%M:%S")    # the time part is the same in every layout
    LAYOUTS = {
        EU:       ("dd/MM/yyyy", "%d/%m/%Y"),
        EU_SHORT: ("dd/MM/yy",   "%d/%m/%y"),
        US:       ("MM/dd/yyyy", "%m/%d/%Y"),
        US_SHORT: ("MM/dd/yyyy", "%m/%d"),
        ISO:      ("yyyy-MM-dd", "%Y-%m-%d")
    }
    _current = None   # A date is formatted per table cell, so the setting is read once and cached here

    # Identifier of the layout the user has chosen, or of the default one when nothing valid is stored
    @classmethod
    def current(cls) -> int:
        if cls._current is None:
            try:
                stored = JalSettings().getInt(cls.SETTINGS_KEY, cls.DEFAULT)
            except RuntimeError:
                return cls.DEFAULT   # No database open yet - a date may be rendered before it is (an early log record)
            cls._current = stored if stored in cls.LAYOUTS else cls.DEFAULT
        return cls._current

    # Drops the cached value, so that the next date rendered picks the layout up from the database again
    @classmethod
    def invalidate(cls) -> None:
        cls._current = None

    # Date part of the current layout: 'qt' picks between a QDateEdit display format and a strftime() one
    @classmethod
    def date(cls, qt: bool = False) -> str:
        layout = cls.current()
        return cls.LAYOUTS[layout][0 if qt else 1]

    # Date and time of the current layout, with the arguments of date() above
    @classmethod
    def datetime(cls, qt: bool = False) -> str:
        return cls.date(qt=qt) + ' ' + cls.TIME[0 if qt else 1]

    # Takes a Qt display format that carries any of the known date layouts - the day-first one that the .ui files
    # declare at design time, or one this method has written before - and returns it with the date part replaced
    # by the layout in use now. The time part, and anything else in the format, is left untouched.
    @classmethod
    def localized(cls, display_format: str) -> str:
        for qt_format, _ in sorted(cls.LAYOUTS.values(), key=lambda layout: -len(layout[0])):
            if qt_format in display_format:
                return display_format.replace(qt_format, cls.date(qt=True))
        return display_format

DbCache.also_clear(DateFormat.invalidate)

# -----------------------------------------------------------------------------------------------------------------------
# How much air a grid row keeps around its text, as a multiple of the padding the style asks for. Every grid in the
# application takes its height from grid_row_height() in widgets/helpers.py, so this one preference sets the density of all of them.
class RowPadding:
    NONE = 0        # text only - the densest a row can be
    NORMAL = 1      # what the style keeps around a focus frame
    ROOMY = 2
    DEFAULT = NORMAL
    SETTINGS_KEY = "RowPadding"
    FACTORS = {NONE: 0, NORMAL: 1, ROOMY: 2}
    _current = None   # A height is asked for per row, so the setting is read once and cached here

    @classmethod
    def factor(cls) -> int:
        if cls._current is None:
            try:
                stored = JalSettings().getInt(cls.SETTINGS_KEY, cls.DEFAULT)
            except RuntimeError:
                return cls.FACTORS[cls.DEFAULT]   # No database open yet - a view may be built before it is
            cls._current = stored if stored in cls.FACTORS else cls.DEFAULT
        return cls.FACTORS[cls._current]

    # Drops the cached value, so that the next row measured reads the preference from the database again
    @classmethod
    def invalidate(cls) -> None:
        cls._current = None

DbCache.also_clear(RowPadding.invalidate)

# -----------------------------------------------------------------------------------------------------------------------
# converts given unix-timestamp into string that represents date and time, on the user's own clock (see jal/db/clock.py)
# 'day_only' is an operation saying its timestamp states a day: there is then no time of day to show, and printing the
# digits it happens to be stored with would show an hour that never happened.
def ts2dt(timestamp: int, day_only: bool = False) -> str:
    if day_only:
        return ts2d(timestamp, day_only=True)
    return local_time(timestamp).strftime(DateFormat.datetime())

# -----------------------------------------------------------------------------------------------------------------------
# converts given unix-timestamp into string that represents date
def ts2d(timestamp: int, day_only: bool = False) -> str:
    return local_time(timestamp, day_only).strftime(DateFormat.date())

# -----------------------------------------------------------------------------------------------------------------------
# The same as ts2d() for a value that is already a READING of some other clock - the year bounds a tax report counts
# in, say - and must not be read a second time on the user's.
def reading2d(reading: int) -> str:
    return datetime.fromtimestamp(reading, tz=timezone.utc).strftime(DateFormat.date())
