from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import QCheckBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget


# ----------------------------------------------------------------------------------------------------------------------
# Items with a checkbox each, collected into groups that have a checkbox too, under an "all" checkbox. A checkbox of a
# group and the "all" one select or clear the items that are shown: an item hidden by filter() keeps its state and is
# still reported by selected_ids(). A single group isn't displayed, its items make a plain list.
class CheckTree(QWidget):
    changed = Signal()   # the set of checked items was changed
    _ID_ROLE = Qt.UserRole
    _NAME_ROLE = Qt.UserRole + 1   # name of a group without its counter

    # 'groups' is a list of (group name, [(id, [text of every column])]), all the items are checked at start
    def __init__(self, all_text: str, headers: list, groups: list, parent=None):
        super().__init__(parent=parent)
        self._syncing = False   # guards the two-way sync between the checkboxes of different levels
        self._all_state_before_click = Qt.Unchecked
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.all = QCheckBox(all_text, self)
        self.all.setTristate(True)
        layout.addWidget(self.all)
        self.tree = QTreeWidget(self)
        self.tree.setHeaderLabels(headers)
        self.tree.setUniformRowHeights(True)
        self.tree.setSizeAdjustPolicy(QTreeWidget.AdjustToContents)   # asks for the width of all the columns
        layout.addWidget(self.tree)
        self._groups = []
        self._items = []
        self._fill(groups)

        self.tree.itemChanged.connect(self._on_item_changed)
        self.all.pressed.connect(self._on_all_pressed)
        self.all.clicked.connect(self._on_all_clicked)
        self._sync_checkboxes()

    def _fill(self, groups: list):
        flat = len(groups) == 1
        self.tree.setRootIsDecorated(not flat)
        for name, items in groups:
            parent = self.tree
            if not flat:
                parent = QTreeWidgetItem(self.tree, [name])
                parent.setData(0, self._NAME_ROLE, name)
                parent.setFirstColumnSpanned(True)
                self._groups.append(parent)
            for item_id, texts in items:
                item = QTreeWidgetItem(parent, texts)
                item.setData(0, self._ID_ROLE, item_id)
                item.setCheckState(0, Qt.Checked)
                self._items.append(item)
        self.tree.expandAll()   # the width is measured by the rows that are expanded
        for column in range(self.tree.columnCount()):
            self.tree.resizeColumnToContents(column)
        self.tree.collapseAll()

    @staticmethod
    def _children(group) -> list:
        return [group.child(i) for i in range(group.childCount())]

    @staticmethod
    def _checked(items: list) -> list:
        return [x for x in items if x.checkState(0) == Qt.Checked]

    def count(self) -> int:
        return len(self._items)

    # Ids of the items the user left checked
    def selected_ids(self) -> list:
        return [x.data(0, self._ID_ROLE) for x in self._checked(self._items)]

    # Shows only the items that have 'text' in any column or in the name of their group
    @Slot(str)
    def filter(self, text: str):
        text = text.strip().casefold()
        for item in self._items:
            texts = [item.text(i) for i in range(self.tree.columnCount())]
            if item.parent() is not None:
                texts.append(item.parent().data(0, self._NAME_ROLE))
            item.setHidden(not any(text in x.casefold() for x in texts))
        for group in self._groups:
            group.setHidden(all(x.isHidden() for x in self._children(group)))
            group.setExpanded(bool(text))
        self._sync_checkboxes()

    def _on_item_changed(self, item, _column):
        if self._syncing:
            return
        if item in self._groups:
            self._set_shown(self._children(item), item.checkState(0))
        self._sync_checkboxes()
        self.changed.emit()

    # The state is captured before the click because Qt has already cycled the tristate box by the time 'clicked'
    # fires - a partially-checked box would otherwise step to 'checked' on its own and confuse the decision below.
    def _on_all_pressed(self):
        self._all_state_before_click = self.all.checkState()

    def _on_all_clicked(self, _checked):
        # A click clears the items only when all were checked; from empty or partial it checks everything.
        self._set_shown(self._items, Qt.Unchecked if self._all_state_before_click == Qt.Checked else Qt.Checked)
        self._sync_checkboxes()
        self.changed.emit()

    def _set_shown(self, items: list, state):
        self._syncing = True
        try:
            for item in items:
                if not item.isHidden():
                    item.setCheckState(0, state)
        finally:
            self._syncing = False

    # Checked / unchecked / partially checked, by the shown items
    def _common_state(self, items: list):
        shown = [x for x in items if not x.isHidden()]
        checked = len(self._checked(shown))
        if checked == 0:
            return Qt.Unchecked
        return Qt.Checked if checked == len(shown) else Qt.PartiallyChecked

    # Reflects the states of the items onto their groups and the "all" checkbox
    def _sync_checkboxes(self):
        self._syncing = True
        try:
            for group in self._groups:
                items = self._children(group)
                group.setCheckState(0, self._common_state(items))
                group.setText(0, f"{group.data(0, self._NAME_ROLE)}  ({len(self._checked(items))} / {len(items)})")
        finally:
            self._syncing = False
        self.all.setEnabled(not all(x.isHidden() for x in self._items))
        self.all.setCheckState(self._common_state(self._items))
