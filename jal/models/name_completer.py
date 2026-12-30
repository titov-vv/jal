from PySide6.QtCore import Qt, QSortFilterProxyModel
from PySide6.QtWidgets import QCompleter
from jal.db.db import JalDB


# ----------------------------------------------------------------------------------------------------------------------
# Puts the names that start with the typed text first, then the other ones. Both groups are in alphabetical order or,
# if 'last_used' is given, begin with the names used most recently. It is a function that returns {id: timestamp}.
class _TypedTextFirstModel(QSortFilterProxyModel):
    def __init__(self, source_model, column: int, last_used=None, parent=None):
        super().__init__(parent)
        self._typed = ''
        self._last_used = last_used
        self._used = None      # read at the first use
        self._changes = JalDB.total_changes()   # state of the database the names were read at
        self._name_column = column
        self.setSourceModel(source_model)

    def set_typed(self, text: str):
        updated = self._read_again()
        while self.sourceModel().canFetchMore():   # an SQL model loads its rows in portions
            self.sourceModel().fetchMore()
        changed = text.casefold() != self._typed
        self._typed = text.casefold()
        if self.sortColumn() != self._name_column:   # sorted at the first use, as many fields are never typed into
            self.sort(self._name_column)
        elif changed or updated:
            self.invalidate()

    # Fields live as long as the window, and names are added, renamed, merged and used meanwhile
    def _read_again(self) -> bool:
        changes = JalDB.total_changes()
        changed = changes != self._changes
        if changed:
            self.sourceModel().select()
            self._changes = changes
        if changed or self._used is None:
            self._used = self._last_used() if self._last_used is not None else {}
        return changed

    def lessThan(self, left, right) -> bool:
        return self._sort_key(left) < self._sort_key(right)

    def _sort_key(self, index) -> tuple:
        name = str(index.data() or '').casefold()
        used = self._used.get(index.siblingAtColumn(0).data(), 0) if self._used else 0   # column 0 is 'id'
        return not name.startswith(self._typed), -used, name


# ----------------------------------------------------------------------------------------------------------------------
# Completer that finds names from 'column' of 'model' by any part of them, whatever the case of letters is
class NameCompleter(QCompleter):
    def __init__(self, model, column: int, last_used=None, parent=None):
        super().__init__(parent)
        self._ordered = _TypedTextFirstModel(model, column, last_used, self)
        self.setModel(self._ordered)
        self.setCompletionColumn(column)
        self.setCaseSensitivity(Qt.CaseInsensitive)
        self.setFilterMode(Qt.MatchContains)

    # Qt calls it for every new text right before the search, so the order is ready when the list is shown
    def splitPath(self, path: str) -> list:
        self._ordered.set_typed(path)
        return [path]
