from zoneinfo import available_timezones
from decimal import Decimal, InvalidOperation
from PySide6.QtWidgets import (QApplication, QWidget, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
                               QLineEdit, QDateTimeEdit, QTableView, QTreeView, QComboBox, QMessageBox)
from PySide6.QtCore import Qt, QModelIndex, QEvent, QLocale, QDateTime, QDate, QRect, QSize, QTime, QTimeZone, Signal
from PySide6.QtGui import QDoubleValidator, QBrush, QFont, QIcon, QKeyEvent, QPalette, QGuiApplication
from PySide6.QtSql import QSqlQueryModel, QSqlRelationalDelegate
from jal.constants import IconOwner, Setup, YesNo
from jal.widgets.reference_selector import ReferenceSelectorWidget
from jal.db.clock import local_datetime, local_time, local_zone, window_bound
from jal.db.helpers import is_day_marker, localize_decimal, localize_compact_amount, delocalize_decimal, format_decimal, \
    reads_as_decimal
from jal.db.account import JalAccount
from jal.db.icon import JalIcons
from jal.widgets.element_icons import ElementIcons
from jal.db.asset import JalAsset
from jal.db.symbol import JalSymbol
from jal.widgets.custom.elided_edit import ElidedEdit
from jal.widgets.icons import JalIcon
from jal.db.display_format import DateFormat, RowPadding
from jal.widgets.helpers import grid_row_height, grid_icon_size, plain_headers, refresh_grids
from jal.widgets.theme import Theme, Meaning


# ----------------------------------------------------------------------------------------------------------------------
# How many LINES the row an index belongs to is laid out for, as the model answers it. A cell may hold fewer values
# than that - a payment with no tax has one amount in a two-line row - and those values belong to the first lines of
# the row, beside the text that made it tall, not to the middle of the empty space. A model that lays its rows out
# in lines answers this role; anything else leaves the cell to be split by what it holds.
ROW_LINES_ROLE = Qt.UserRole + 100


# ----------------------------------------------------------------------------------------------------------------------
# The number of bands a cell of several values is split into: the lines the row was made tall for, and never fewer
# than the values there are to draw.
def cell_bands(index, values: int) -> int:
    lines = index.model().data(index, ROW_LINES_ROLE)
    try:
        return max(int(lines), values)
    except (TypeError, ValueError):
        return values


# ----------------------------------------------------------------------------------------------------------------------
# The mode an icon is drawn in by a delegate that paints it itself. It repeats the rule QStyledItemDelegate applies
# to the decoration it draws for a cell, so a picture painted by hand fades with a disabled view and follows a
# selected row exactly as the one the style draws beside it does.
def item_icon_mode(option) -> QIcon.Mode:
    if not (option.state & QStyle.State_Enabled):
        return QIcon.Mode.Disabled
    if option.state & QStyle.State_Selected:
        return QIcon.Mode.Selected
    return QIcon.Mode.Normal


# ----------------------------------------------------------------------------------------------------------------------
# Draws the background a view item stands on - the selection highlight, the alternating row colour, the hover state -
# through the style that owns them. A delegate that overrides paint() completely has to do this itself: nothing else
# will, and a cell that skips it simply doesn't look selected while the rest of its row does.
def draw_item_panel(painter, option):
    widget = option.widget
    style = widget.style() if widget is not None else QApplication.style()
    style.drawPrimitive(QStyle.PE_PanelItemViewItem, option, painter, widget)


# ----------------------------------------------------------------------------------------------------------------------
# Base class to provide different delegates for WidgetDataMappers in operations widgets
# Separate delegate class is subclassed for every operation widget with own definition of self.delegates for columns
class WidgetMapperDelegateBase(QStyledItemDelegate):
    unreadable = Signal()   # an amount editor holds text that isn't a number; it was left out of the model

    def __init__(self, parent=None):
        super().__init__(parent=parent)

        self.timestamp_delegate = TimestampDelegate()
        self.decimal_long_delegate = FloatDelegate(2, allow_tail=True)
        self.decimal_delegate = FloatDelegate(2)
        self.symbol_delegate = SymbolDelegate()
        self.default = QStyledItemDelegate()

        self.delegates = {}

    def get_delegate(self, index):
        column_name = index.model().record().fieldName(index.column())
        return self.delegate_for(column_name)

    def delegate_for(self, field_name: str):
        return self.delegates.get(field_name, self.default)

    # An amount editor whose text isn't a number keeps it, for the save to refuse, rather than storing a zero
    @staticmethod
    def is_unreadable(delegate, editor) -> bool:
        return isinstance(delegate, FloatDelegate) and isinstance(editor, QLineEdit) \
            and not reads_as_decimal(editor.text())

    def paint(self, painter, option, index):
        delegate = self.get_delegate(index)
        delegate.paint(painter, option, index)

    def createEditor(self, aParent, option, index):
        delegate = self.get_delegate(index)
        delegate.createEditor(aParent, option, index)

    def setEditorData(self, editor, index):
        delegate = self.get_delegate(index)
        delegate.setEditorData(editor, index)
        if isinstance(editor, ElidedEdit):   # Qt's own delegate sets a text past ElidedEdit.setText()
            editor.show_start()

    def setModelData(self, editor, model, index):
        delegate = self.get_delegate(index)
        if self.is_unreadable(delegate, editor):
            self.unreadable.emit()
            return
        delegate.setModelData(editor, model, index)


# ----------------------------------------------------------------------------------------------------------------------
# Custom DateTimeEdit that is able to reset value to None
# i.e. it handles keypress '-', sets timestamp to 0 that effectively cleans the field
class DateTimeEditWithReset(QDateTimeEdit):
    def __init__(self, parent):
        super().__init__(parent)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key_Minus:
            self.setDateTime(QDateTime(QDate(1970, 1, 1), QTime(0, 0, 0), Qt.UTC))  # = 0 timestamp
        super().keyPressEvent(event)



# ----------------------------------------------------------------------------------------------------------------------
# Keeps a cell editor open while the whole application is inactive: a desktop keyboardlayout switcher takes the
# keyboard away for a moment, and Qt commits and closes the editor of a window that was deactivated.
class KbSafeEditorMixin:
    def eventFilter(self, editor, event):
        if (event.type() == QEvent.FocusOut and event.reason() == Qt.ActiveWindowFocusReason
                and QGuiApplication.applicationState() != Qt.ApplicationActive):
            return False
        return super().eventFilter(editor, event)


# The delegates an in-cell editor of jal descends from instead of the Qt classes
class KbSafeItemDelegate(KbSafeEditorMixin, QStyledItemDelegate):
    pass


# ----------------------------------------------------------------------------------------------------------------------
# Compound delegate of an attribute grid ('asset_data', 'account_data'): the 'datatype' column picks an attribute of
# 'types', the 'value' column shows an editor for the picked attribute's type. A subclass adds the types of its owner
# through _own_editor(), _set_own_editor() and _own_value().
class AttributeDelegate(KbSafeItemDelegate):
    def __init__(self, types, key_column, value_column, tag_model_class, tag_dialog_class, parent=None):
        super().__init__(parent=parent)
        self._types = types
        self._key = key_column
        self._value = value_column
        self._tag_model_class = tag_model_class
        self._tag_dialog_class = tag_dialog_class

    def _row_datatype(self, index):
        return index.model().data(index.sibling(index.row(), self._key), role=Qt.EditRole)

    def _value_type(self, index):
        return self._types.get_type(self._row_datatype(index))

    # Editor for a type of the subclass' own, None for the types handled here
    def _own_editor(self, datatype_of, parent):
        return None

    # Loads a value into an editor of the subclass' own, False for the types handled here
    def _set_own_editor(self, editor, datatype_of, raw) -> bool:
        return False

    # Value of an editor of the subclass' own as it is stored, None for the types handled here
    def _own_value(self, editor, datatype_of):
        return None

    def createEditor(self, aParent, option, index):
        # Attributes maintained by the application are shown but never edited: no editor makes the row read-only
        if self._types.is_internal(self._row_datatype(index)):
            return None
        if index.column() == self._key:
            editor = QComboBox(aParent)
            self._types.load2combo(editor)
            return editor
        assert index.column() == self._value, "AttributeDelegate is bound to an unexpected column"
        datatype_of = self._value_type(index)
        editor = self._own_editor(datatype_of, aParent)
        if editor is not None:
            return editor
        if datatype_of in ("str", "int", "float"):
            return QLineEdit(aParent)
        if datatype_of == "bool":
            editor = QComboBox(aParent)
            YesNo().load2combo(editor)
            return editor
        if datatype_of == "date":
            editor = DateTimeEditWithReset(aParent)
            # A date attribute states a day, which is the same day on every clock - so it is edited on none
            editor.setTimeZone(QTimeZone(QTimeZone.UTC))
            editor.setDisplayFormat(DateFormat.date(qt=True))
            return editor
        if datatype_of == "tag":
            editor = ReferenceSelectorWidget(aParent, validate=False)
            editor.setup_selector(self._tag_model_class, self._tag_dialog_class, aParent)
            return editor
        raise RuntimeError(f"Unknown attribute type '{datatype_of}'")

    def setEditorData(self, editor, index):
        if index.column() == self._key:
            editor.setCurrentIndex(editor.findData(index.model().data(index, Qt.EditRole)))
            return
        datatype_of = self._value_type(index)
        raw = index.model().data(index, Qt.EditRole)
        if self._set_own_editor(editor, datatype_of, raw):
            return
        if datatype_of == "str":
            editor.setText(raw if raw else '')
        elif datatype_of == "int":
            try:
                editor.setText(str(int(raw)))
            except (TypeError, ValueError):
                editor.setText('0')
        elif datatype_of == "float":
            try:
                amount = Decimal(raw)
            except (InvalidOperation, TypeError):
                amount = Decimal('0')
            editor.setText(localize_decimal(amount))
        elif datatype_of == "bool":
            try:
                editor.setCurrentIndex(max(editor.findData(int(raw)), 0))
            except (TypeError, ValueError):
                editor.setCurrentIndex(editor.findData(YesNo.No))
        elif datatype_of == "date":
            try:
                editor.setDateTime(QDateTime.fromSecsSinceEpoch(int(raw), QTimeZone(QTimeZone.UTC)))
            except (TypeError, ValueError):   # A row that has just been given this type carries no date yet
                editor.setDateTime(QDateTime(QDate.currentDate(), QTime(0, 0), QTimeZone(QTimeZone.UTC)))
        elif datatype_of == "tag":
            try:
                editor.selected_id = int(raw)
            except (TypeError, ValueError):
                editor.selected_id = 0
        else:
            raise RuntimeError(f"Unknown attribute type '{datatype_of}'")

    def setModelData(self, editor, model, index):
        if index.column() == self._key:
            datatype = editor.currentData()
            # An attribute type may be present only once, so a type another row already has is refused here: left
            # to the database it would only surface as a failed submit, when the dialog is being closed by 'OK'.
            if model.is_type_used(datatype, skip_row=index.row()):
                QMessageBox().warning(None, self.tr("Attribute not changed"),
                                      self.tr("This attribute is already present: ") + self._types.get_name(datatype),
                                      QMessageBox.Ok)
                return
            model.setData(index, datatype)
            model.setData(index.sibling(index.row(), self._value), model.initial_value(datatype))
            return
        datatype_of = self._value_type(index)
        value = self._own_value(editor, datatype_of)
        if value is not None:
            model.setData(index, value)
        elif datatype_of == "str":
            model.setData(index, editor.text())
        elif datatype_of == "int":
            model.setData(index, str(QLocale().toInt(editor.text())[0]))
        elif datatype_of == "float":
            model.setData(index, str(QLocale().toDouble(editor.text())[0]))
        elif datatype_of == "bool":
            model.setData(index, str(editor.currentData()))
        elif datatype_of == "date":
            model.setData(index, str(editor.dateTime().toSecsSinceEpoch()))
        elif datatype_of == "tag":
            model.setData(index, str(editor.selected_id))
        else:
            raise RuntimeError(f"Unknown attribute type '{datatype_of}'")


class KbSafeRelationalDelegate(KbSafeEditorMixin, QSqlRelationalDelegate):
    pass


# ----------------------------------------------------------------------------------------------------------------------
# QTreeView doesn't draw grid lines and have no normal method to implement it
# So the purpose of this delegate is solely to draw dotted box around report cell
class GridLinesDelegate(KbSafeItemDelegate):
    _left_border = False

    def __init__(self, parent=None):
        self._parent = parent
        super().__init__(parent=parent)

    # Draws a thick line on the left of the column, to set it and the next ones apart from the others
    def setLeftBorder(self, border: bool):
        self._left_border = border

    def paint_grid(self, painter, option, index):
        if issubclass(type(self._parent), QTreeView):  # Extra code for tree views - to draw grid lines
            painter.save()
            pen = painter.pen()
            pen.setWidth(1)
            pen.setStyle(Qt.DotLine)
            pen.setColor(Theme.separator())
            painter.setPen(pen)
            painter.drawRect(option.rect)
            painter.restore()

    def paint(self, painter, option, index):
        self.paint_grid(painter, option, index)
        super().paint(painter, option, index)
        if self._left_border:    # over the background of the cell
            rect = option.rect
            painter.fillRect(rect.left() - 1, rect.top(), 2, rect.height(), Theme.text(Meaning.MUTED))

    # A tree has no vertical header and thus no default section size: its row is as tall as the tallest sizeHint()
    # among the columns of that row. Reporting the height a table gives its rows keeps a tree and a table in the
    # same window at one row height, and keeps both following the font. I.e. allows to have consistent UI look.
    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        if option.widget is not None:
            size.setHeight(max(size.height(), grid_row_height(option.widget)))
        return size


# ----------------------------------------------------------------------------------------------------------------------
# Delegate to convert timestamp from unix-time to QDateTime and display it in the date layout the user has chosen.
# 'date_only' drops the time part - a settlement date, a quote date and the like carry no meaningful time of day.
# The layout is read for every cell rather than kept here, so that a change of the preference shows at once.
class TimestampDelegate(GridLinesDelegate):
    def __init__(self, date_only: bool = False, parent=None):
        super().__init__(parent=parent)
        self._parent = parent
        self._date_only = date_only

    def displayText(self, value, locale, day_only: bool = False):
        if isinstance(value, str):  # int value comes here in form of string in case of SQL aggregate function results
            try:
                value = int(value)
            except ValueError:
                return self.tr("<invalid>")
        text_format = DateFormat.date() if self._date_only or day_only else DateFormat.datetime()
        text = local_time(value, day_only).strftime(text_format) if value else ''
        return text

    # displayText() is handed the value alone, so a row that says its timestamp states a day is answered here, where
    # the row is still in reach.
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if self._states_day(index):
            option.text = self.displayText(index.data(Qt.EditRole), option.locale, day_only=True)

    # Whether the row itself says its timestamp states a DAY rather than a moment. An operation that can hold the
    # answer keeps it beside the timestamp, in a column named after it (see jal_init.sql); a row with no such column
    # says nothing and the value is left to answer for itself (see is_day_marker).
    # Only an SQL model is asked: the question is about a table column, and a model that isn't backed by one has no
    # such column to name. Asked of any model that happens to have a record() of its own - a report model keeps one
    # that returns its own row - the call lands on a method that means something entirely different.
    @staticmethod
    def _states_day(index) -> bool:
        model = index.model()
        if not isinstance(model, QSqlQueryModel):
            return False
        flag = model.record().fieldName(index.column()) + '_day_only'
        record = model.record(index.row())
        return bool(record.value(flag)) if record.indexOf(flag) >= 0 else False

    def createEditor(self, aParent, option, index):
        editor = DateTimeEditWithReset(aParent)
        editor.setDisplayFormat(DateFormat.date(qt=True) if self._date_only
                                else DateFormat.datetime(qt=True))
        return editor

    # The editor is put on the clock the value it is given is read on, and Qt converts in both directions from
    # there: it renders the user's own reading and hands back the instant the digits left in it stand for.
    def setEditorData(self, editor, index):
        timestamp = index.model().data(index, Qt.EditRole)
        if timestamp is None or timestamp == '':   # None is an SQL NULL - an optional date that isn't known yet
            QStyledItemDelegate.setEditorData(self, editor, index)
        else:
            day_only = self._states_day(index)
            editor.setTimeZone(local_zone(timestamp, day_only))
            editor.setDateTime(local_datetime(timestamp, day_only))

    def setModelData(self, editor, model, index):
        timestamp = editor.dateTime().toSecsSinceEpoch()
        # A value that states a day is edited on no clock at all (see local_zone), so a time of day typed into one
        # would be stored as if it were Greenwich. A value that says so for itself keeps saying it - what is edited
        # there is which day it is - while one that only spelled it in the value stops being a day the moment it is
        # given a time, and what is left in the editor is then the user's own reading of a moment.
        if editor.timeZone() == QTimeZone(QTimeZone.UTC) and not self._states_day(index) and not is_day_marker(timestamp):
            timestamp = window_bound(timestamp)
        model.setData(index, timestamp)


# -----------------------------------------------------------------------------------------------------------------------
# Delegate for float numbers formatting
# By default has 6 decimal places that may be controlled with 'tolerance' parameter
# 'allow_tail' - display more digits for numbers that have more digits than 'tolerance'
#                and only 'tolerance' digits otherwise
# 'colors' - make Green/Red background for positive/negative values
# 'percent' - multiply values by 100 in order to display percents
# 'empty_zero' - display nothing instead of number 0
class FloatDelegate(GridLinesDelegate):
    DEFAULT_TOLERANCE = 6

    def __init__(self, tolerance=None, allow_tail=True, colors=False, percent=False, empty_zero=False, compact=False,
                 parent=None):
        self._parent = parent
        super().__init__(parent=parent)
        try:
            self._tolerance = int(tolerance)
        except (ValueError, TypeError):
            self._tolerance = self.DEFAULT_TOLERANCE
        self._allow_tail = allow_tail
        self._colors = colors
        self._color = None
        self._percent = percent
        self._empty_zero = empty_zero
        self._compact = compact   # tiny amounts are shown as '0,0₆21', see localize_compact_amount()
        self._validator = QDoubleValidator()
        self._validator.setLocale(QLocale().system())

    def displayText(self, value, locale):
        try:
            amount = Decimal(value)
        except (TypeError, ValueError, InvalidOperation):
            amount = None
        if amount is None or amount.is_nan():
            return localize_decimal(amount)
        if self._percent:
            amount *= Decimal('100')
        if amount > Decimal('0'):
            self._color = Theme.fill(Meaning.POSITIVE)
        elif amount < Decimal('0'):
            self._color = Theme.fill(Meaning.NEGATIVE)
        else:
            self._color = None
            if self._empty_zero:
                return ''
        if self._compact and amount:
            if not self._allow_tail:
                return localize_compact_amount(amount, precision=self._tolerance)
            if amount.adjusted() < -Setup.MAX_AMOUNT_PRECISION:   # every digit is kept, as the tail would show it
                return localize_compact_amount(amount, precision=0, digits=len(amount.normalize().as_tuple().digits))
        decimal_places = -amount.normalize().as_tuple().exponent
        decimal_places = decimal_places if self._allow_tail and (decimal_places > self._tolerance) else self._tolerance
        return localize_decimal(amount, decimal_places)

    # this is required when edit operation is called from QTableView
    def createEditor(self, aParent, option, index):
        float_editor = QLineEdit(aParent)
        float_editor.setValidator(self._validator)
        return float_editor

    def setEditorData(self, editor, index):
        try:
            amount = Decimal(index.model().data(index, Qt.EditRole))
        except (InvalidOperation, TypeError):   # Set to zero if we have None in database
            amount = Decimal('0')
        formatted_text = localize_decimal(amount, precision=self._tolerance, percent=self._percent)
        if self._allow_tail:
            full_text = localize_decimal(amount, percent=self._percent)
            if len(full_text) > len(formatted_text):
                formatted_text = full_text
        editor.setText(formatted_text)

    def setModelData(self, editor, model, index):
        if not reads_as_decimal(editor.text()):   # the cell keeps its value rather than taking a zero
            return
        model.setData(index, format_decimal(delocalize_decimal(editor.text(), percent=self._percent)))

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.displayAlignment = Qt.AlignRight | Qt.AlignVCenter
        # Qt asks no text of an empty cell, so _color still holds the one of the row drawn before it
        if self._colors and self._color is not None and index.data() is not None:
            option.backgroundBrush = QBrush(self._color)


# ----------------------------------------------------------------------------------------------------------------------
# This is special delegate that have only one purpose - to apply filters for Symbol widgets in operations.
# Currently only currency_id is sent for Asset dialog initialization.
class SymbolDelegate(KbSafeItemDelegate):
    def setEditorData(self, editor, index):
        account_id_idx = index.sibling(index.row(), index.model().fieldIndex('account_id'))
        account_currency = JalAccount(index.model().data(account_id_idx, Qt.EditRole)).currency()
        editor.set_dialog_params({"currency_id": account_currency})
        QStyledItemDelegate.setEditorData(self, editor, index)


# ----------------------------------------------------------------------------------------------------------------------
# Toggle True/False by mouse click and display status by relevant icon
class BoolDelegate(GridLinesDelegate):
    def __init__(self, parent=None):
        self._parent = parent
        super().__init__(parent=parent)

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.displayAlignment = Qt.AlignCenter

    def paint(self, painter, option, index):
        value = index.model().data(index, Qt.DisplayRole)
        draw_item_panel(painter, option)   # otherwise a selected row loses its highlight in this column
        painter.save()
        if value:
            icon = JalIcon[JalIcon.OK]
        else:
            icon = JalIcon[JalIcon.CANCEL]
        icon.paint(painter, option.rect, Qt.AlignVCenter | Qt.AlignCenter, item_icon_mode(option))
        painter.restore()
        self.paint_grid(painter, option, index)

    def editorEvent(self, event, model, option, index):
        if not (index.flags() & Qt.ItemIsEditable):  # honor the model: don't toggle a read-only cell on click
            return super().editorEvent(event, model, option, index)
        if event.type() == QEvent.MouseButtonPress:
            if model.data(index, Qt.DisplayRole):  # Toggle value - from 1 to 0 and from 0 to 1
                model.setData(index, 0)
            else:
                model.setData(index, 1)
        return True


# -----------------------------------------------------------------------------------------------------------------------
# Picks an IANA time zone name (e.g. 'Europe/Berlin'). The names offered are the ones the zone database installed on
# this machine knows, i.e. exactly those that ZoneInfo() will accept afterwards - a name typed by hand couldn't promise
# that. The empty name comes first and means "not stated" (see the 'residence' table).
class TimezoneDelegate(GridLinesDelegate):
    def createEditor(self, aParent, option, index):
        combobox = QComboBox(aParent)
        combobox.addItems([''] + sorted(available_timezones()))
        return combobox

    def setEditorData(self, editor, index):
        editor.setCurrentIndex(editor.findText(index.model().data(index, Qt.EditRole) or ''))

    def setModelData(self, editor, model, index):
        model.setData(index, editor.currentText())


# -----------------------------------------------------------------------------------------------------------------------
# This delegate is used to present user with a lookup combobox for selection from predefined constant values
# Constructor parameter 'constant_class' indicates which constant set to be used
# (it should be a descendant of PredefinedList class)
class ConstantLookupDelegate(KbSafeItemDelegate):
    def __init__(self, constant_class, parent=None):
        self._parent = parent
        super().__init__(parent=parent)
        self.constants = constant_class()

    def displayText(self, value, locale):
        return self.constants.get_name(value)

    def createEditor(self, aParent, option, index):
        combobox = QComboBox(aParent)
        self.constants.load2combo(combobox)
        return combobox

    def setEditorData(self, editor, index):
        idx = editor.findData(index.model().data(index, Qt.EditRole))
        if idx != -1:
            editor.setCurrentIndex(idx)

    def setModelData(self, editor, model, index):
        model.setData(index, editor.currentData())


# -----------------------------------------------------------------------------------------------------------------------
# Class to allow lookup values selection from reference models
# Parameters:
#   model_class - class of the data model to get values from (from common_models.py). The delegate keeps an instance
#                 of it to display the values of the column.
#   dialog_class - class of the selection dialog to be used for selection (from reference_dialogs.py). It is passed
#                  on to the selector widget, which builds it when the user first asks for it.
#   selector_parent, model_args, dialog_args - passed on to ReferenceSelectorWidget.setup_selector()
class LookupSelectorDelegate(KbSafeItemDelegate):
    def __init__(self, parent, model_class, dialog_class, selector_parent=None, model_args=None, dialog_args=None):
        super().__init__(parent=parent)
        self._selector = None
        assert model_class is not None
        assert dialog_class is not None
        self._selector_model_class = model_class
        self._selector_dialog_class = dialog_class
        self._selector_parent = selector_parent
        self._selector_model_args = model_args
        self._selector_dialog_args = dialog_args
        self._selector_model = model_class(parent, **(model_args or {}))

    def displayText(self, value, locale):
        item_name = self._selector_model.getValue(value)
        if item_name is None:
            return ''
        else:
            return item_name

    def createSelector(self, parent) -> None:
        self._selector = ReferenceSelectorWidget(parent, validate=False)
        self._selector.setup_selector(self._selector_model_class, self._selector_dialog_class,
                                      self._selector_parent, self._selector_model_args, self._selector_dialog_args)

    def createEditor(self, aParent, option, index):
        self.createSelector(aParent)
        assert self._selector is not None, "Selector isn't created in LookupSelectorDelegate descendant"
        return self._selector

    def setEditorData(self, editor: QWidget, index: QModelIndex) -> None:
        editor.selected_id = index.data()

    # Value that gets written into the model for a valid selection - subclasses may translate it
    def _stored_value(self, editor):
        return editor.selected_id

    def setModelData(self, editor, model, index):
        if editor.selected_id:  # Check if lookup index is valid or 0
            model.setData(index, self._stored_value(editor))
        else:
            model.setData(index, None)  # replace invalid index with NULL value


# -----------------------------------------------------------------------------------------------------------------------
# Variant of LookupSelectorDelegate for columns that store an asset id while the user thinks in symbols:
# selector model/dialog operate on symbols and symbol<->asset conversion happens at the delegate boundary.
class AssetSelectorDelegate(LookupSelectorDelegate):
    def displayText(self, value, locale):
        return JalAsset(value).symbol()   # active symbols of the asset, comma-separated

    def setEditorData(self, editor: QWidget, index: QModelIndex) -> None:
        symbol_ids = JalAsset(index.data()).active_symbol_ids()
        editor.selected_id = symbol_ids[0] if symbol_ids else 0

    def _stored_value(self, editor):
        return JalSymbol(editor.selected_id).asset().id()


# ----------------------------------------------------------------------------------------------------------------------
# This is a helper function for ColoredAmountsDelegate.
# It returns True if given number has move decimal places than Setup.DEFAULT_ACCOUNT_PRECISION
def long_fraction(x: Decimal) -> bool:
    if x is None:
        return False
    try:
        if x.is_nan():
            return False
    except AttributeError:
        return False
    return abs(x - round(x, Setup.DEFAULT_ACCOUNT_PRECISION)) > Decimal('0')

# ----------------------------------------------------------------------------------------------------------------------
# The role a model answers with the icon of the group its row was put into, drawn before everything else the cell
# holds. Kept here rather than on either model because both trees that use it answer it the same way.
TAG_ICON_ROLE = Qt.UserRole + 101


# Draws a row that carries a group mark as well as its own picture: the mark first, then the cell exactly as it
# would look without one. Everything after the mark - the identity icon, the text and its elision, the fonts and
# the selection colours - is left to the base delegate on a rect moved to the right, so a tagged row and an
# untagged one differ by the mark and by nothing else.
class TaggedIconDelegate(GridLinesDelegate):
    def _mark(self, index) -> QIcon:
        icon = index.model().data(index, TAG_ICON_ROLE)
        return icon if isinstance(icon, QIcon) and not icon.isNull() else QIcon()

    # The space the mark takes, or zero for a row that has none - such a row keeps no place for it (see
    # account_tag_icon), which is the one way this delegate changes the layout of the cell.
    @staticmethod
    def _indent(option) -> int:
        return ElementIcons.grid_size() + option.fontMetrics.horizontalAdvance(" ")

    def paint(self, painter, option, index):
        mark = self._mark(index)
        if mark.isNull():
            super().paint(painter, option, index)
            return
        self.paint_grid(painter, option, index)
        draw_item_panel(painter, option)   # the strip the mark takes needs the row highlight as much as the text does
        size = ElementIcons.grid_size()
        mark.paint(painter, QRect(option.rect.left(), option.rect.top() + int((option.rect.height() - size) / 2),
                                  size, size), Qt.AlignCenter, item_icon_mode(option))
        shifted = QStyleOptionViewItem(option)
        shifted.rect = option.rect.adjusted(self._indent(option), 0, 0, 0)
        QStyledItemDelegate.paint(self, painter, shifted, index)

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        if not self._mark(index).isNull():
            size.setWidth(size.width() + self._indent(option))
        return size


# ----------------------------------------------------------------------------------------------------------------------
# The transaction a row belongs to as [number, timestamp], or None for a row that names none.
TRANSACTION_ROLE = Qt.UserRole + 102
TAX_OVERRIDE_ROLE = Qt.UserRole + 103   # True for a row whose operation has a tax treatment override
PORTFOLIO_ROLE = Qt.UserRole + 104      # The portfolio (tag) id of a row's operation, 0 for none
FEE_VALUE_ROLE = Qt.UserRole + 105      # Text of a fee row's market value in its account's currency, '' for none


# The mark of a portfolio: its tag's picture, or the tag glyph for a tag that has none
def portfolio_icon(tag_id: int) -> QIcon:
    icon = ElementIcons.icon(IconOwner.Tag, tag_id, ElementIcons.grid_size())
    return icon if not icon.isNull() else JalIcon[JalIcon.TAG]


# How a row joins its neighbours as the view shows them: (tied to the row above, tied to the row below, the row above
# names the same account). Rows are tied by one number within one second. The neighbours are asked of the model the
# index belongs to - the proxy of a filtered view - so a tie never points at a row the filter hid.
def transaction_link(index) -> tuple:
    this = index.data(TRANSACTION_ROLE)
    if not this:
        return False, False, False
    tied = lambda other: bool(other) and list(other) == list(this)
    above = index.siblingAtRow(index.row() - 1)
    tied_above = tied(above.data(TRANSACTION_ROLE))
    tied_below = tied(index.siblingAtRow(index.row() + 1).data(TRANSACTION_ROLE))
    account = lambda x: str(x.siblingAtColumn(1).data() or '').split('\n')[0]
    return tied_above, tied_below, tied_above and account(above) == account(index)


# Draws the rows of one transaction as a group in the first three columns of the operations list. The first row stays
# as it is; every next one loses what it repeats - the time, the number and an account equal to the one above - and
# is tied to the first one by a line, with its own icon moved aside. Its notes are drawn as secondary text.
# A tax treatment override puts the tax glyph at the right end of the notes, a portfolio its tag at the right end
# of the account; a fee's market value is drawn right-aligned in the notes as secondary text.
class TransactionTieDelegate(GridLinesDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.column() == 2 and index.data(TAX_OVERRIDE_ROLE):
            option.icon = JalIcon[JalIcon.TAX]
            option.features |= QStyleOptionViewItem.HasDecoration
            option.decorationPosition = QStyleOptionViewItem.Right
        if index.column() == 2 and index.data(FEE_VALUE_ROLE):   # notes give way to the fee value
            room = self._text_rect(option).width() - option.fontMetrics.horizontalAdvance(
                index.data(FEE_VALUE_ROLE) + "  ")
            option.text = option.fontMetrics.elidedText(option.text, Qt.ElideRight, max(room, 0))
        if index.column() == 1 and index.data(PORTFOLIO_ROLE):
            option.icon = portfolio_icon(index.data(PORTFOLIO_ROLE))
            option.features |= QStyleOptionViewItem.HasDecoration
            option.decorationPosition = QStyleOptionViewItem.Right
        above, _, same_account = transaction_link(index)
        if not above:
            return
        if index.column() == 0:
            option.text = ''
            option.icon = QIcon()
            option.features &= ~QStyleOptionViewItem.HasDecoration
        elif index.column() == 1 and same_account:
            # The style gets the lines joined by U+2028, and the lines below the account stay where they are
            option.text = '\u2028'.join([''] + option.text.split('\u2028')[1:])
        elif index.column() == 2 and (option.state & QStyle.State_Enabled) \
                and not (option.state & QStyle.State_Selected):
            for group in (QPalette.Active, QPalette.Inactive):
                option.palette.setColor(group, QPalette.Text, Theme.text(Meaning.MUTED))

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        if index.column() == 2 and index.data(FEE_VALUE_ROLE):
            self._paint_fee_value(painter, option, index)
        if index.column() != 0:
            return
        above, below, _ = transaction_link(index)
        if not above and not below:
            return
        own = QStyleOptionViewItem(option)
        QStyledItemDelegate.initStyleOption(self, own, index)   # the layout the row has when it isn't tied
        widget = option.widget
        style = widget.style() if widget is not None else QApplication.style()
        icon_rect = style.subElementRect(QStyle.SE_ItemViewItemDecoration, own, widget)
        if not icon_rect.isValid():
            return
        x = icon_rect.center().x()
        painter.save()
        pen = painter.pen()
        if not (option.state & QStyle.State_Enabled):
            pen.setColor(option.palette.color(QPalette.Disabled, QPalette.Text))
        elif option.state & QStyle.State_Selected:
            pen.setColor(option.palette.highlightedText().color())
        else:
            pen.setColor(Theme.text(Meaning.MUTED))
        painter.setPen(pen)
        if not above:   # the first row of a group only starts the line below its icon
            painter.drawLine(x, icon_rect.bottom() + 1, x, option.rect.bottom())
        else:
            y = icon_rect.center().y()
            painter.drawLine(x, option.rect.top(), x, option.rect.bottom() if below else y)
            shift = icon_rect.width() + option.fontMetrics.horizontalAdvance(" ")
            painter.drawLine(x, y, icon_rect.left() + shift - 1, y)
            icon = index.data(Qt.DecorationRole)
            if isinstance(icon, QIcon) and not icon.isNull():
                icon.paint(painter, icon_rect.translated(shift, 0), Qt.AlignCenter, item_icon_mode(option))
        painter.restore()

    # The area the style puts a cell's text in, less the margins it keeps inside it
    def _text_rect(self, option) -> QRect:
        widget = option.widget
        style = widget.style() if widget is not None else QApplication.style()
        margin = style.pixelMetric(QStyle.PM_FocusFrameHMargin, None, widget) + 1
        return style.subElementRect(QStyle.SE_ItemViewItemText, option, widget).adjusted(margin, 0, -margin, 0)

    # Not struck through on a failed operation: the fee was paid all the same
    def _paint_fee_value(self, painter, option, index):
        own = QStyleOptionViewItem(option)
        self.initStyleOption(own, index)
        font = QFont(own.font)
        font.setStrikeOut(False)
        painter.save()
        painter.setFont(font)
        if not (option.state & QStyle.State_Enabled):
            painter.setPen(option.palette.color(QPalette.Disabled, QPalette.Text))
        elif option.state & QStyle.State_Selected:
            painter.setPen(option.palette.highlightedText().color())
        else:
            painter.setPen(Theme.text(Meaning.MUTED))
        painter.drawText(self._text_rect(own), int(Qt.AlignRight | Qt.AlignVCenter), index.data(FEE_VALUE_ROLE))
        painter.restore()


# ----------------------------------------------------------------------------------------------------------------------
# Draws the last column of the operations list: one ticker per line, each with the logo of the listing it names
# before it. A cell here may hold two or three lines (a trade names the account currency and the asset, a swap names
# what went out, what came in and the fee), so a single decoration centred against the whole cell would belong to
# none of them - the cell is split into a band per line instead, the way ColoredAmountsDelegate splits the amounts
# these tickers stand beside.
class TickerIconsDelegate(GridLinesDelegate):
    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self._parent = parent

    def paint(self, painter, option, index):
        self.paint_grid(painter, option, index)
        draw_item_panel(painter, option)   # otherwise a selected row loses its highlight in this column
        text = index.model().data(index, Qt.DisplayRole)
        if not text:
            return
        lines = text.split("\n")
        listings = index.model().data(index, Qt.DecorationRole)
        if not isinstance(listings, list) or len(listings) != len(lines):
            listings = [0] * len(lines)    # a column that says nothing about its listings gets no icons, not wrong ones
        size = ElementIcons.grid_size()
        gap = painter.fontMetrics().horizontalAdvance(" ")
        painter.save()
        if option.state & QStyle.State_Selected:
            pen = painter.pen()
            pen.setColor(option.palette.highlightedText().color())
            painter.setPen(pen)
        height = option.rect.height() / cell_bands(index, len(lines))
        for i, line in enumerate(lines):
            top = int(option.rect.top() + i * height)
            icon = ElementIcons.decoration(IconOwner.Symbol, listings[i], size)
            indent = gap
            if icon is not None:   # None where a line has no icon - a missing one takes no space of its own
                # The mode is spelled out because this delegate paints the icon itself: a glyph takes its colour
                # from it, and on a selected row that is the difference between being read and being lost in the
                # highlight. A stored picture is faded by the style in a disabled view and tinted in a selected row.
                icon.paint(painter, QRect(option.rect.left(), int(top + (height - size) / 2), size, size),
                           Qt.AlignCenter, item_icon_mode(option))
                indent = size + gap
            text_rect = QRect(option.rect.left() + indent, top, option.rect.width() - indent, int(height))
            painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter,
                             painter.fontMetrics().elidedText(line, Qt.ElideRight, text_rect.width()))
        painter.restore()


# Display several numbers that provided by the model in form of a list
# Each number is displayed on its own line
# colors - display positive/negative values with green/red color
# signs - display +/- sign before the number if True or only "-" if False
class ColoredAmountsDelegate(KbSafeItemDelegate):
    def __init__(self, parent=None, colors=True, signs=True):
        self._view = parent
        self._colors = colors
        self._signs = signs
        super().__init__(parent=parent)

    def paint(self, painter, option, index):
        draw_item_panel(painter, option)  # otherwise a selected row loses its highlight in this column
        data = index.model().data(index)
        if not data:
            return
        painter.save()
        # While a row is selected the style's own pairing wins: the semantic green and red are derived to be
        # readable on the table's ground, not on the highlight color, so they would be the wrong ink for it.
        selected = bool(option.state & QStyle.State_Selected)
        color = option.palette.highlightedText().color() if selected else index.model().data(index, role=Qt.ForegroundRole)
        bands = cell_bands(index, len(data))
        height = option.rect.height() / bands
        for i, item in enumerate(data):
            band = QRect(option.rect.left(), int(option.rect.top() + i * height), option.rect.width(), int(height))
            self.draw_value(band, painter, item, color, colored=self._colors and not selected)
        painter.restore()

    # Displays given value as formatted number with required color (or Green/Red if colored is True)
    # If value is None - do nothing, If value is Decimal.NaN - displays Setup.NULL_VALUE
    def draw_value(self, rect, painter, value, color=None, colored=True):
        text = localize_compact_amount(value, sign=self._signs)
        pen = painter.pen()
        try:
            if self._view.isEnabled():
                if colored:
                    if value is not None and not value.is_nan():
                        if value >= 0:
                            pen.setColor(Theme.text(Meaning.POSITIVE))
                        else:
                            pen.setColor(Theme.text(Meaning.NEGATIVE))
                else:
                    if color is not None:
                        pen.setColor(color)
            painter.setPen(pen)
            painter.drawText(rect, Qt.AlignRight | Qt.AlignVCenter, text)
            if long_fraction(value):  # Underline the decimal part - the significant digits of a compact amount
                shift = painter.fontMetrics().horizontalAdvance(text[-Setup.DEFAULT_ACCOUNT_PRECISION:])
                painter.drawLine(rect.right() - shift, rect.bottom(), rect.right(), rect.bottom())
        except (TypeError, AttributeError):
            pass


# ----------------------------------------------------------------------------------------------------------------------
# Gives every grid inside the given widget (a form as a rule) the same row height and the same icon size.
# A table takes the height from its vertical header, but a tree has none - there it comes from the sizeHint() of
# the delegate that paints the row, so a tree is given GridLinesDelegate as its default delegate for the columns
# that don't set one of their own.
# The icon size has to be set explicitly on both: a view that was never told one clamps every decoration to the
# style's 16 px, whatever the font is doing.
def set_grids_metrics(widget):
    for table in widget.findChildren(QTableView):
        height = grid_row_height(table)
        # The floor goes with the height: a font-derived metric can't be written into a .ui file, and the 20 px
        # the forms declare there would hold a row above the font on a small one.
        table.verticalHeader().setMinimumSectionSize(height)
        table.verticalHeader().setDefaultSectionSize(height)
        table.setIconSize(QSize(grid_icon_size(table), grid_icon_size(table)))
        if type(table.itemDelegate()) is QStyledItemDelegate:   # Qt's default closes a cell editor on a layout switch
            table.setItemDelegate(KbSafeItemDelegate(table))          # So we need to replace it
        plain_headers(table)
    for tree in widget.findChildren(QTreeView):
        if not isinstance(tree.itemDelegate(), GridLinesDelegate):
            tree.setItemDelegate(GridLinesDelegate(tree))
        tree.setIconSize(QSize(grid_icon_size(tree), grid_icon_size(tree)))
        plain_headers(tree)

# Puts the row padding that was just chosen in the preferences dialog into use without a restart. A tree asks its
# delegate for a height on every layout, so it only has to be told to lay out again, but a table keeps the height it
# was given in its vertical header and has to be walked once more.
def refresh_row_heights():
    RowPadding.invalidate()
    JalIcons.invalidate_indent()   # the space a row keeps for an icon is a preference as well
    for widget in QApplication.topLevelWidgets():
        set_grids_metrics(widget)
    refresh_grids(relayout=True)
