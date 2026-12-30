import logging
from decimal import Decimal, InvalidOperation
from PySide6.QtCore import Qt, QAbstractItemModel, QModelIndex, QMimeData, QByteArray, QDataStream, QIODevice
from PySide6.QtSql import QSqlTableModel, QSqlRelationalTableModel
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QMessageBox
from jal.db.db import JalDB, JalQueryError, JalSqlError
from jal.db.icon import JalIcons
from jal.widgets.element_icons import ElementIcons
from jal.models.name_completer import NameCompleter
from jal.db.tag import JalTag
from jal.db.display_format import ts2d
from jal.constants import Setup, CmColumn, YesNo


# ----------------------------------------------------------------------------------------------------------------------
class BaseReferenceModelMixin:
    _last_used = None   # function that returns {id: timestamp}, for a completer that begins with names used recently

    # BaseReferenceModelMixin must never define __init__ (otherwise it breaks multiple inheritance)
    def _init_base(self, table, columns, parent=None):
        self._table = table
        self._columns = columns
        sorted_by = [x.name for x in columns if x.sort]
        assert len(sorted_by) <= 1, f"Attempt to sort by multiple columns {sorted_by} in model for '{table}' table"
        self._sort_by = sorted_by[0] if sorted_by else None
        grouped_by = [x.name for x in columns if x.group]
        assert len(grouped_by) <= 1, f"Attempt to group by multiple columns {grouped_by} in model for '{table}' table"
        self._group_by = grouped_by[0] if grouped_by else None
        defaults = [x.name for x in columns if x.default]
        assert len(defaults) <= 1, f"More than 1 default column {defaults} for model for '{table}' table"
        self._default_name = defaults[0] if defaults else "name"
        details = [x.name for x in columns if x.details]
        assert len(details) <= 1, f"More than 1 details column {details} in model for '{table}' table"
        self._details_field = details[0] if details else None
        icons = [x.name for x in columns if x.icon]
        assert len(icons) <= 1, f"More than 1 icon column {icons} in model for '{table}' table"
        self._icon_field = icons[0] if icons else None
        self._icon_entity = JalIcons.entity_of_table(table)
        assert self._icon_field is None or self._icon_entity is not None, \
            f"Column '{self._icon_field}' asks for an icon, but '{table}' table has none (see JalIcons)"
        self._default_values = {}
        # This is auxiliary 'plain' model of the same table - to be given as QCompleter source of data
        self._completion_model = QSqlTableModel(parent=parent, db=self.connection())
        self._completion_model.setTable(self._table)
        self._completion_model.select()
        # Completer is used in widgets after call to bind_completer()
        self._completer = NameCompleter(self._completion_model, self._completion_model.fieldIndex(self._default_name),
                                        last_used=self._last_used)

    # Returns columns metadata
    def column_meta(self) -> list[CmColumn]:
        return self._columns

    def table(self) -> str:
        return self._table

    @property
    def completion_model(self):
        return self._completion_model

    # Binds completer to the given widget. Trigger completion_handler event handler when selection to be done.
    def bind_completer(self, widget, completion_handler):
        widget.setCompleter(self._completer)
        self._completer.activated[QModelIndex].connect(completion_handler)

    # set default field values for new element creation
    def set_default_values(self, defaults: dict):
        self._default_values = defaults

    def fieldIndex(self, field):
        column_data = [i for i, column in enumerate(self._columns) if column.name == field]
        if len(column_data) > 0:
            return column_data[0]
        else:
            return -1

    def getName(self, index):
        return self.getFieldValue(self.getId(index), self._default_name)

    def getValue(self, item_id):
        return self.getFieldValue(item_id, self._default_name)

    def getValueDetails(self, item_id) -> str:
        if self._details_field:
            return self.getFieldValue(item_id, self._details_field)
        else:
            return ''

    def headerData(self, section, orientation=Qt.Horizontal, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
                return self._columns[section].header
        return None

    # The kind of element the rows of this model are (see IconOwner), or None if they carry no icons
    def icon_entity(self):
        return self._icon_entity if self._icon_field else None

    # The icon of the element this row stands for, to be drawn before the text of the column that carries it
    # (see CmColumn.icon). Any other column, and any model of a table that has no icons, is answered with None.
    # An element with no icon of its own gets a blank of the same size, so the text of every row starts at the
    # same place.
    def icon_decoration(self, index):
        if self._icon_field is None or index.column() != self.fieldIndex(self._icon_field):
            return None
        return ElementIcons.decoration(self._icon_entity, self.getId(index), ElementIcons.grid_size())

# ----------------------------------------------------------------------------------------------------------------------
class AbstractReferenceListModel(BaseReferenceModelMixin, QSqlRelationalTableModel, JalDB):
    def __init__(self, table, columns, parent=None):
        self._init_base(table, columns)
        super().__init__(parent=parent, db=self.connection())
        self._deleted_rows = []
        self._filter_by = ''
        self._filter_text = ''
        self._filter_value = None
        self.setJoinMode(QSqlRelationalTableModel.LeftJoin)
        self.setTable(self._table)
        self.setEditStrategy(QSqlTableModel.OnManualSubmit)
        self.select()
        if self._sort_by:
            self.setSort(self.fieldIndex(self._sort_by), Qt.AscendingOrder)

    @property
    def group_by(self):
        return self._group_by

    def row_is_deleted(self, row):
        if row in self._deleted_rows:
            return True
        else:
            return False

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.FontRole and (index.row() in self._deleted_rows):  # Strike-out deleted items
            font = QFont()
            font.setStrikeOut(True)
            return font
        if role == Qt.DecorationRole:
            decoration = self.icon_decoration(index)
            if decoration is not None:
                return decoration
        return super().data(index, role)

    def getId(self, index):
        return self.record(index.row()).value('id')

    def getFieldValue(self, item_id, field_name):
        field_relation = self.relation(self.fieldIndex(field_name))  # Provide lookup from foreign table if relation is set
        if field_relation.isValid():
            table = field_relation.tableName()
            column = field_relation.displayColumn()
            return self._read(f"SELECT d.{column} FROM {self._table} s LEFT JOIN {table} d ON d.id = s.{field_name} WHERE s.id=:id", [(":id", item_id)])
        else:
            return self._read(f"SELECT {field_name} FROM {self._table} WHERE id=:id", [(":id", item_id)])

    def addElement(self, index, in_group=0):
        row = index.row() if index.isValid() else 0
        if not self.insertRows(row, 1):
            raise RuntimeError(f"Failed to insert a row into '{self._table}': {self.lastError().text()}")
        new_record = self.record()
        if in_group != 0:
            new_record.setValue(self.fieldIndex(self._group_by), in_group)   # by index as it is lookup field
        for field in self._default_values:
            new_record.setValue(self.fieldIndex(field), self._default_values[field])
        if self._filter_by:
            new_record.setValue(self.fieldIndex(self._filter_by), self._filter_value)
        self.setRecord(row, new_record)

    # Returns True if deletion was executed successfully, otherwise - False
    def removeElement(self, index) -> bool:
        if index.isValid():
            row = index.row()
        else:
            return False
        if not self.removeRow(row):
            return False
        self._deleted_rows.append(row)
        return True

    def submitAll(self):
        result = super().submitAll()
        if result:
            self._deleted_rows = []
        else:
            error_code = self.lastError().nativeErrorCode()
            null_pfx = "NOT NULL constraint failed: " + self.tableName() + "."
            if error_code == '1299' and self.lastError().databaseText().startswith(null_pfx):
                    field_name = self.lastError().databaseText()[len(null_pfx):]
                    header_title = self.tableName() + ":" + self.headerData(self.fieldIndex(field_name))
                    QMessageBox().warning(None, self.tr("Data are incomplete"),
                                          self.tr("Column has no valid value: ") + header_title, QMessageBox.Ok)
            else:
                error = JalSqlError(self.lastError().databaseText())
                if error.custom():
                    error.show()
                else:
                    logging.error(self.tr("Submit failed: ") + error.message())
        return result

    def revertAll(self):
        self._deleted_rows = []
        super().revertAll()

    def locateItem(self, item_id):
        filter_text = f"WHERE {self._filter_text}" if self._filter_text else ''
        row = self._read(f"SELECT row_number FROM ("
                         f"SELECT ROW_NUMBER() OVER (ORDER BY {self._default_name}) AS row_number, id "
                         f"FROM {self._table} {filter_text}) WHERE id=:id", [(":id", item_id)])
        if row is None:
            return QModelIndex()
        return self.index(row - 1, 0)

    def updateItemType(self, index, new_type):
        id = self.getId(index)
        self._exec(f"UPDATE {self._table} SET {self._group_by}=:new_type WHERE id=:id",
                   [(":new_type", new_type), (":id", id)])

    def filterBy(self, field_name, value):
        self._filter_by = field_name
        self._filter_value = value
        self.setFilter(f"{self._table}.{field_name} = {value}")

    def setFilter(self, filter_text):
        self._filter_text = filter_text
        super().setFilter(filter_text)


# ----------------------------------------------------------------------------------------------------------------------
# Base for models of the tables that keep a flexible set of typed attributes of a single owner - an account or an
# asset ('account_data', 'asset_data'). A subclass binds the model to one owner with filterBy() and provides the list
# of possible attribute types in self._types.
# (owner_id, datatype) is unique in such a table, so a new row can't simply take the default attribute type - it is
# given the first type that the owner doesn't have yet instead, and adding is refused when all of them are in use.
class AttributeListModel(AbstractReferenceListModel):
    # Value a row starts with when it gets the given attribute type: "No" for a yes/no attribute, empty otherwise
    def initial_value(self, datatype) -> str:
        return '0' if self._types.get_type(datatype) == "bool" else ''

    # Attribute types present in the model, the row given as 'skip_row' excluded
    def _used_types(self, skip_row=-1) -> list:
        column = self.fieldIndex("datatype")
        return [self.data(self.index(row, column), Qt.EditRole) for row in range(self.rowCount()) if row != skip_row]

    def addElement(self, index, in_group=0):
        used = self._used_types()
        free = [x for x in self._types.get_all_names() if not self._types.is_internal(x) and x not in used]
        if not free:
            QMessageBox().warning(None, self.tr("Row not added"),
                                  self.tr("All possible attributes are present already"), QMessageBox.Ok)
            return
        self._default_values['datatype'] = free[0]
        self._default_values['value'] = self.initial_value(free[0])
        super().addElement(index, in_group)

    # True if some row other than 'skip_row' already keeps an attribute of the given type. The same uniqueness has
    # to be kept when the type of an existing row is re-assigned, and an editor asks this before it does so - the
    # check can't live in setData(), which the model itself calls while it fills a newly inserted row in.
    def is_type_used(self, datatype, skip_row=-1) -> bool:
        return datatype in self._used_types(skip_row)

    # Displays translated attribute name and value formatted according to its type
    def data(self, index, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and index.isValid():
            if index.column() == self.fieldIndex("datatype"):
                return self._types.get_name(super().data(index, role))
            if index.column() == self.fieldIndex("value"):
                datatype = super().data(index.sibling(index.row(), self.fieldIndex("datatype")), role)
                return self._format_value(datatype, super().data(index, role))
        return super().data(index, role)

    # Text of a value of a type of the subclass' own, None for the types handled here
    def _format_own(self, datatype_of, value):
        return None

    def _format_value(self, datatype, value):
        datatype_of = self._types.get_type(datatype)
        try:
            text = self._format_own(datatype_of, value)
            if text is not None:
                return text
            if datatype_of == "float":
                return f"{Decimal(value):.2f}"
            if datatype_of == "bool":
                return YesNo().get_name(int(value))
            if datatype_of == "date":
                return ts2d(int(value))
            if datatype_of == "tag":
                return JalTag(int(value)).name()
        except (ValueError, InvalidOperation, TypeError):
            return ''
        return value

    # Names of the attributes that have no value yet, the ones the application maintains itself excluded
    def empty_attributes(self) -> list:
        type_column, value_column = self.fieldIndex("datatype"), self.fieldIndex("value")
        names = []
        for row in range(self.rowCount()):
            datatype = self.data(self.index(row, type_column), Qt.EditRole)
            value = self.data(self.index(row, value_column), Qt.EditRole)
            if (value is None or value == '') and not self._types.is_internal(datatype):
                names.append(self._types.get_name(datatype))
        return names


# ----------------------------------------------------------------------------------------------------------------------
class SqlTreeModel(BaseReferenceModelMixin, QAbstractItemModel, JalDB):
    ROOT_PID = 0
    DRAG_DROP_MIME_TYPE = "application/vnd.tree_item"

    def __init__(self, table, columns, parent=None):
        super().__init__(parent=parent)
        self._init_base(table, columns, parent)
        self._drag_and_drop = False  # This is required to prevent deletion of initial element after drag&drop movement
        self._filter_text = ''
        self._editing = False        # True while this model's own transaction level is open
        self._flat_key = None        # what _flat_list was read for
        self._flat_list = []

    # Opens one transaction level for the whole editing session; submitAll()/revertAll() decide it
    def _start_editing(self):
        if not self._editing:
            self.start_transaction()
            self._editing = True

    def _order_by(self) -> str:
        return f"ORDER BY {self._sort_by}" if self._sort_by is not None else ''

    # Ids of the elements a filter shows. They are kept until something is written, as views ask for every cell of the list
    def _filtered_ids(self) -> list:
        key = (self._filter_text, self._order_by(), self.total_changes())
        if key != self._flat_key:
            self._flat_list = self._read_to_list(f"SELECT id FROM {self._table} WHERE {self._filter_text} {self._order_by()}")
            self._flat_key = key
        return self._flat_list

    def index(self, row, column, parent=None):
        if parent is None:
            return QModelIndex()
        if not parent.isValid():
            parent_id = self.ROOT_PID
        else:
            parent_id = parent.internalId()
        order_by = self._order_by()
        if not self._filter_text:
            child_id = self._read(f"SELECT id FROM {self._table} WHERE pid=:pid {order_by} LIMIT 1 OFFSET :row_n",
                                  [(":pid", parent_id), (":row_n", row)])
        else:  # display a plain list in a filter mode
            ids = self._filtered_ids()
            child_id = ids[row] if 0 <= row < len(ids) else None
        if child_id:
            return self.createIndex(row, column, id=child_id)
        return QModelIndex()

    def parent(self, index):
        if not index.isValid() or self._filter_text:   # a filtered tree is a flat list
            return QModelIndex()
        child_id = index.internalId()
        parent_id = self._read(f"SELECT pid FROM {self._table} WHERE id=:id", [(":id", child_id)])
        if parent_id == self.ROOT_PID:
            return QModelIndex()
        order_by = self._order_by()
        row = self._read(f"SELECT row_number FROM ("
                         f"SELECT ROW_NUMBER() OVER ({order_by}) AS row_number, id, pid "
                         f"FROM {self._table} WHERE pid IN (SELECT pid FROM {self._table} WHERE id=:id)) "
                         f"WHERE id=:id", [(":id", parent_id)])
        return self.createIndex(row-1, 0, id=parent_id)

    def rowCount(self, parent=None):
        if not parent.isValid():
            parent_id = self.ROOT_PID
        else:
            parent_id = parent.internalId()
        if not self._filter_text:
            count = self._read(f"SELECT COUNT(id) FROM {self._table} WHERE pid=:pid", [(":pid", parent_id)])
        else:
            if parent_id:  # no children if we are in filter mode and display a plain list
                return 0
            count = len(self._filtered_ids())
        if count:
            return int(count)
        else:
            return 0

    def columnCount(self, parent=None):
        return len(self._columns)

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.ItemIsDropEnabled
        return Qt.ItemFlag.ItemIsEditable | Qt.ItemFlag.ItemIsDropEnabled | Qt.ItemFlag.ItemIsDragEnabled | super().flags(index)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        item_id = index.internalId()
        if role == Qt.DisplayRole or role == Qt.EditRole:
            col = index.column()
            if (col >= 0) and (col < len(self._columns)):
                return self._read(f"SELECT {self._columns[col].name} FROM {self._table} WHERE id=:id",
                                  [(":id", item_id)])
            else:
                return None
        if role == Qt.DecorationRole:
            return self.icon_decoration(index)
        return None

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.EditRole:
            return False
        if not index.isValid():
            return False
        item_id = index.internalId()
        column = self._columns[index.column()].name
        if column == self._default_name and not self._name_is_free(value, item_id):
            return False
        self._start_editing()
        try:
            self._exec(f"UPDATE {self._table} SET {column}=:value WHERE id=:id", [(":id", item_id), (":value", value)])
        except JalQueryError:
            return False
        self.dataChanged.emit(index, index, Qt.DisplayRole | Qt.EditRole)
        self.layoutChanged.emit()   # Emit unconditionally as item order may be changed after editing
        return True

    # Names are unique across the whole tree, not within a branch, so a name may be taken by an item that is
    # out of sight in another branch - the message tells where it is instead of leaving a db constraint failure
    # in the log.
    def _name_is_free(self, name, item_id: int) -> bool:
        twin_id = self._read(f"SELECT id FROM {self._table} WHERE {self._default_name}=:name AND id<>:id",
                             [(":name", name), (":id", item_id)])
        if twin_id is None:
            return True
        if twin_id == self.ROOT_PID:   # the hidden root of the tree holds an empty name, an empty input lands here
            title, message = self.tr("Name is empty"), self.tr("An item can't be left without a name.")
        else:
            title = self.tr("Name is not unique")
            message = self.tr("This name is already given to: ") + self._item_path(twin_id)
        QMessageBox().warning(None, title, message, QMessageBox.Ok)
        return False

    # Full path of the item down from the root of the tree, e.g. "Spending / Housing / Rent"
    def _item_path(self, item_id: int) -> str:
        path = []
        while item_id != self.ROOT_PID and item_id not in path:
            path.append(item_id)
            item_id = self._read(f"SELECT pid FROM {self._table} WHERE id=:id", [(":id", item_id)])
        names = [self.getFieldValue(x, self._default_name) for x in reversed(path)]
        return " / ".join(names)

    def supportedDragActions(self) -> Qt.DropAction:
        return Qt.DropAction.MoveAction

    def supportedDropActions(self) -> Qt.DropAction:
        return Qt.DropAction.MoveAction

    def mimeTypes(self) -> list:
        return [self.DRAG_DROP_MIME_TYPE]

    # This method encodes tree element 'id' field and returns it as QMimeData for Drag&Drop operation
    def mimeData(self, indexes: list) -> QMimeData:
        item_data = QMimeData()
        encoded_data = QByteArray()
        stream = QDataStream(encoded_data, QIODevice.WriteOnly)
        for index in indexes:
            stream.writeUInt64(index.internalId())
        item_data.setData(self.DRAG_DROP_MIME_TYPE, encoded_data)
        return item_data

    def canDropMimeData(self, data: QMimeData, action: Qt.DropAction, row: int, column: int, parent: QModelIndex) -> bool:
        if action != Qt.DropAction.MoveAction or not data.hasFormat(self.DRAG_DROP_MIME_TYPE):
            return False
        return True

    def dropMimeData(self, data: QMimeData, action: Qt.DropAction, row: int, column: int, parent: QModelIndex) -> bool:
        if not self.canDropMimeData(data, action, row, column, parent):
            return False
        encoded_data = data.data(self.DRAG_DROP_MIME_TYPE)
        stream = QDataStream(encoded_data, QIODevice.ReadOnly)
        item_id = stream.readUInt64()
        self._start_editing()
        if parent.isValid():
            self._exec(f"UPDATE {self._table} SET pid=:pid WHERE id=:id",
                       [(":id", item_id), (":pid", parent.internalId())])
        else:
            self._exec(f"UPDATE {self._table} SET pid=0 WHERE id=:id", [(":id", item_id)])
        self._drag_and_drop = True
        return True

    # def configureView(self):
        # self._view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        # self._view.setDragEnabled(True)
        # self._view.setAcceptDrops(True)
        # self._view.setDropIndicatorShown(True)
        # self._view.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        # self._view.setDefaultDropAction(Qt.DropAction.MoveAction)

    def getId(self, index):
        if not index.isValid():
            return None
        return index.internalId()

    def getFieldValue(self, item_id, field_name):
        return self._read(f"SELECT {field_name} FROM {self._table} WHERE id=:id", [(":id", item_id)])

    # deletes element identified by item_id (and all its children due to foreign key reinforcement in database)
    def delete(self, item_id: int) -> None:
        _ = self._exec(f"DELETE FROM {self._table} WHERE id=:id", [(":id", item_id)])

    # Helper function that generates new default name that is not present in the table yet
    def valid_new_name(self) -> str:
        default_value = self._default_values.get(self._default_name, self.tr("New"))
        for i in range(Setup.MAX_TIMESTAMP):
            new_name = f"{default_value} {i}" if i else default_value
            exists = self._read(f"SELECT id FROM {self._table} WHERE {self._default_name}=:default_value",
                                [(":default_value", new_name)])
            if exists is None:
                return new_name
        raise RuntimeError("No free name is left for a new element")

    def insertRows(self, row, count, parent=None):
        if parent is None:
            return False
        if not parent.isValid():
            parent_id = self.ROOT_PID
        else:
            parent_id = parent.internalId()
        self._start_editing()
        self.beginInsertRows(parent, row, row + count - 1)
        try:
            self._exec(f"INSERT INTO {self._table}(pid, {self._default_name}) VALUES (:pid, :default_value)",
                       [(":pid", parent_id), (":default_value", self.valid_new_name())])
        finally:   # views are left in a wrong state without it
            self.endInsertRows()
            self.layoutChanged.emit()
        return True

    def removeRows(self, row, count, parent=None):
        if self._drag_and_drop:  # This is an automatically triggered action - keep the element but refresh the view
            self._drag_and_drop = False
            self.dataChanged.emit(QModelIndex(), QModelIndex(), Qt.DisplayRole)  # the call is required to enable commit/rollback buttons in UI
            self.layoutChanged.emit()
            return True
        if parent is None:
            return False
        # index() knows which element a row shows, in the tree and in the flat list of a filter alike
        indexes = [self.index(x, 0, parent) for x in range(row, row + count)]
        if not all(x.isValid() for x in indexes):   # the hidden root has no index: its removal would take the whole tree
            return False
        self._start_editing()
        self.beginRemoveRows(parent, row, row + count - 1)
        try:
            for index in indexes:
                self.delete(index.internalId())
        except JalQueryError:
            return False
        finally:   # views are left in a wrong state without it
            self.endRemoveRows()
            self.layoutChanged.emit()
        return True

    def addElement(self, index, in_group=0):  # in_group is used for plain model only, not tree
        row = index.row()
        self._insert_row(row, index.parent())

    def addChildElement(self, index):
        self._insert_row(0, index)

    def _insert_row(self, row: int, parent: QModelIndex) -> None:
        if not self.insertRows(row, 1, parent):
            raise RuntimeError(f"Failed to insert a row into '{self._table}'")

    # Returns True if deletion was executed successfully, otherwise - False
    def removeElement(self, index) -> bool:
        return self.removeRows(index.row(), 1, index.parent())

    def submitAll(self):
        if self._editing:
            self._editing = False
            self.commit_transaction()
        self.layoutChanged.emit()
        return True

    def revertAll(self):
        if self._editing:
            self._editing = False
            self.rollback_transaction()
            self._flat_key = None   # a rollback isn't counted as a write
        self.layoutChanged.emit()

    # find item by ID and return its index (caller is responsible for view operations, e.g. expanding parents)
    def locateItem(self, item_id):
        order_by = self._order_by()
        if self._filter_text:   # the row in the flat list that index() shows in filter mode
            siblings = self._filter_text
        else:
            siblings = f"pid IN (SELECT pid FROM {self._table} WHERE id=:id)"
        row = self._read(f"SELECT row_number FROM ("
                         f"SELECT ROW_NUMBER() OVER ({order_by}) AS row_number, id "
                         f"FROM {self._table} WHERE {siblings}) "
                         f"WHERE id=:id", [(":id", item_id)])
        if row is None:
            return QModelIndex()
        return self.createIndex(row-1, 0, id=item_id)

    def setFilter(self, text):
        self._filter_text = text
        self.layoutChanged.emit()
