import os
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QDialog, QWidget, QFormLayout, QHBoxLayout, QVBoxLayout, QLabel, QLineEdit, QSpinBox,
                               QCheckBox, QComboBox, QFileDialog, QListWidgetItem, QPushButton, QStyle,
                               QToolButton, QTreeWidget, QTreeWidgetItem)
from jal.ui.ui_preferences_dlg import Ui_PreferencesDlg
import jal.db.currency   # registers its page
from jal.models.common_models import AccountListModel
from jal.db.settings import JalSettings
from jal.db.settings_registry import SettingsRegistry, SettingType
from jal.optional_packages import OptionalPackage, OptionalPackages
from jal.widgets.account_dialog import AccountListDialog
from jal.widgets.helpers import layout_step, restore_dialog_layout, save_dialog_layout
from jal.widgets.icons import JalIcon
from jal.widgets.reference_selector import ReferenceSelectorWidget


# ----------------------------------------------------------------------------------------------------------------------
# The path to store for a picked folder: relative to the database if they are on the same disk
def near_database_path(folder: str) -> str:
    db_folder = os.path.dirname(os.path.abspath(JalSettings.path(JalSettings.PATH_DB_FILE)))
    try:
        if os.stat(folder).st_dev == os.stat(db_folder).st_dev:
            return os.path.relpath(folder, db_folder).replace(os.sep, '/')
    except (OSError, ValueError):
        pass    # there is no relative path to it
    return folder


# ----------------------------------------------------------------------------------------------------------------------
# A path of a folder with a button that opens the system dialog to pick it.
# With near_database=True a picked folder that is on the disk of the database is written relative to the database
class FolderSelectorWidget(QWidget):
    def __init__(self, parent=None, near_database=False):
        super().__init__(parent)
        self._near_database = near_database
        self._db_folder = os.path.dirname(os.path.abspath(JalSettings.path(JalSettings.PATH_DB_FILE)))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(max(1, layout_step(self) // 2))
        self.name = QLineEdit(self)
        layout.addWidget(self.name)
        self.button = QToolButton(self)
        self.button.setIcon(JalIcon[JalIcon.DETAILS])
        self.button.setAutoRaise(True)  # flat until hovered
        self.button.clicked.connect(self.on_button_clicked)
        layout.addWidget(self.button)
        self.setFocusProxy(self.name)

    def text(self) -> str:
        return self.name.text()

    def setText(self, text: str):
        self.name.setText(text)

    def on_button_clicked(self):
        current = os.path.normpath(os.path.join(self._db_folder, os.path.expanduser(self.text().strip())))
        folder = QFileDialog.getExistingDirectory(self, self.tr("Select folder"),
                                                  current if os.path.isdir(current) else self._db_folder)
        if folder:
            self.setText(near_database_path(folder) if self._near_database else folder)


# ----------------------------------------------------------------------------------------------------------------------
# Makes the columns as wide as their texts, the user may drag them from there. The last one takes the room that is left
def _fit_columns(tree: QTreeWidget):
    for column in range(tree.columnCount() - 1):
        tree.resizeColumnToContents(column)


# ----------------------------------------------------------------------------------------------------------------------
# A list of TickItem with a field to search in it. A locked row shows its tick and doesn't let it be changed.
class TickListWidget(QWidget):
    SEARCH_FROM = 20    # a shorter list is seen without a search

    def __init__(self, parent, columns: list, items: list):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.search = QLineEdit(self)
        self.search.setPlaceholderText(self.tr("Search"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.search.setVisible(len(items) >= self.SEARCH_FROM)
        layout.addWidget(self.search)
        self.list = QTreeWidget(self)
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setHeaderLabels(columns)
        layout.addWidget(self.list)
        for item in items:
            row = QTreeWidgetItem(self.list, list(item.texts))
            row.setData(0, Qt.UserRole, item.key)
            if item.locked:
                row.setFlags(row.flags() & ~Qt.ItemIsUserCheckable)
            row.setCheckState(0, Qt.Checked if item.ticked else Qt.Unchecked)
            row.setToolTip(len(columns) - 1, item.texts[-1])
        _fit_columns(self.list)
        self.setFocusProxy(self.search if len(items) >= self.SEARCH_FROM else self.list)

    def _rows(self) -> list:
        return [self.list.topLevelItem(i) for i in range(self.list.topLevelItemCount())]

    def ticked(self) -> set:
        return {x.data(0, Qt.UserRole) for x in self._rows() if x.checkState(0) == Qt.Checked}

    def _filter(self, text: str):
        text = text.strip().casefold()
        for row in self._rows():
            row.setHidden(not any(text in row.text(i).casefold() for i in range(self.list.columnCount())))


# ----------------------------------------------------------------------------------------------------------------------
# The optional packages with what each is for and whether it is there, and the command that installs the missing ones
class PackagesWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        states = {OptionalPackage.INSTALLED: self.tr("installed"), OptionalPackage.MISSING: self.tr("not installed"),
                  OptionalPackage.NO_LIBRARY: self.tr("installed, but the system library '%s' is missing")}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.list = QTreeWidget(self)
        self.list.setRootIsDecorated(False)
        self.list.setHeaderLabels([self.tr("Package"), self.tr("What it is for"), self.tr("State")])
        for package in OptionalPackages.all():
            state = states[package.state()].replace("%s", package.library)
            QTreeWidgetItem(self.list, [package.name, package.translated_purpose(), state])
        _fit_columns(self.list)
        layout.addWidget(self.list)
        command = OptionalPackages.install_command()
        self.command = QLineEdit(command, self)
        self.command.setReadOnly(True)
        self.command.setCursorPosition(0)
        self.copy = QPushButton(self.tr("Copy"), self)
        self.copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.command.text()))
        self.hint = QLabel(self.tr("To install what is missing run this command and start JAL again:"), self)
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        row = QHBoxLayout()
        row.addWidget(self.command)
        row.addWidget(self.copy)
        layout.addLayout(row)
        for widget in (self.hint, self.command, self.copy):
            widget.setVisible(bool(command))


# ----------------------------------------------------------------------------------------------------------------------
# Modal dialog that shows every setting registered in SettingsRegistry, one page per registered page name.
# The dialog knows nothing about any particular setting: pages, labels and editors are built from the registered
# descriptors, so a module that registers a new setting gets it displayed without a change here.
# Values are written to the database only when the dialog is accepted, so 'Cancel' discards every change.
class PreferencesDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.ui = Ui_PreferencesDlg()
        self.ui.setupUi(self)
        self._editors = {}    # SettingDescriptor.key -> editor widget
        self._settings = []   # what is shown: a module loaded later may register more

        for page in SettingsRegistry.pages():
            settings = SettingsRegistry.settings_of_page(page)
            self.ui.PagesStack.addWidget(self._build_page(settings))
            QListWidgetItem(settings[0].translated_page(), self.ui.PagesList)
        self._fit_pages_list()
        self.ui.PagesList.currentRowChanged.connect(self.ui.PagesStack.setCurrentIndex)
        if self.ui.PagesList.count():
            self.ui.PagesList.setCurrentRow(0)
        restore_dialog_layout(self, type(self).__name__)

    # The page list is exactly as wide as its widest page name.
    # The scroll bar's own width is added because the list is likely to need one.
    def _fit_pages_list(self):
        pages = self.ui.PagesList
        scrollbar = pages.style().pixelMetric(QStyle.PM_ScrollBarExtent, None, pages)
        pages.setFixedWidth(pages.sizeHintForColumn(0) + 2 * pages.frameWidth() + scrollbar)

    # Builds one page of the dialog as a form of 'label: editor' rows
    def _build_page(self, settings: list) -> QWidget:
        page = QWidget(self)
        layout = QFormLayout(page)
        for setting in settings:
            editor = self._build_editor(setting)
            if setting.tooltip:
                editor.setToolTip(setting.translated_tooltip())
            self._editors[setting.key] = editor
            self._settings.append(setting)
            if setting.type in (SettingType.TickList, SettingType.Packages):
                editor.list.setObjectName(setting.key)     # its column widths are stored under this name
                if len(settings) > 1:     # a list alone on a page is named by the page
                    layout.addRow(QLabel(setting.translated_label(), page))
                layout.addRow(editor)
            else:
                layout.addRow(setting.translated_label(), editor)
        return page

    # Creates the editor that matches the type of the setting, loaded with its current value
    def _build_editor(self, setting) -> QWidget:
        value = setting.value()
        if setting.type == SettingType.Boolean:
            editor = QCheckBox(self)
            editor.setChecked(value)
        elif setting.type == SettingType.Integer:
            editor = QSpinBox(self)
            # Integer settings are counts, sizes and intervals, so they are deliberately kept non-negative.
            # A setting that needs another range should carry it in its descriptor rather than widen this default.
            editor.setRange(0, 2147483647)
            editor.setValue(value)
        elif setting.type == SettingType.Account:
            editor = ReferenceSelectorWidget(self, validate=False)
            editor.setup_selector(AccountListModel, AccountListDialog, self)
            editor.selected_id = value
        elif setting.type == SettingType.Choice:
            editor = QComboBox(self)
            for option_value, option_label in setting.translated_options():
                editor.addItem(option_label, userData=option_value)
            # A stored value that is not on the list any more leaves the choice at the first option rather than empty
            editor.setCurrentIndex(max(editor.findData(value), 0))
        elif setting.type == SettingType.Folder:
            editor = FolderSelectorWidget(self, near_database=setting.near_database)
            editor.setText(value)
        elif setting.type == SettingType.TickList:
            editor = TickListWidget(self, setting.translated_columns(), value)
        elif setting.type == SettingType.Packages:
            editor = PackagesWidget(self)
        else:
            editor = QLineEdit(self)
            editor.setText(value)
        return editor

    # Stores the edited values. Called on 'Ok' only, as the button box is connected to accept() in the .ui file.
    def accept(self) -> None:
        for setting in self._settings:
            setting.set_value(self._editor_value(setting))
        super().accept()

    def done(self, result) -> None:
        save_dialog_layout(self, type(self).__name__)
        super().done(result)

    def _editor_value(self, setting):
        editor = self._editors[setting.key]
        if setting.type == SettingType.Boolean:
            return editor.isChecked()
        if setting.type == SettingType.Integer:
            return editor.value()
        if setting.type == SettingType.Choice:
            return editor.currentData()
        if setting.type == SettingType.Account:
            return editor.selected_id
        if setting.type == SettingType.TickList:
            return editor.ticked()
        if setting.type == SettingType.Packages:
            return None
        return editor.text().strip()
