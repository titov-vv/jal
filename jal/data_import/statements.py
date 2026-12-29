import logging
from collections import defaultdict

from PySide6.QtCore import QObject, Signal, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import QFileDialog, QMessageBox
from jal.db.settings import JalSettings, FolderFor
from jal.db.settings_registry import ModuleChoice, SettingsRegistry, SettingDescriptor, SettingType
from jal.module_loader import provided_classes
from jal.widgets.helpers import menu_label, sort_menu_items
from jal.data_import.statement import Statement_ImportError, Statement_Capabilities, ImportQuestions


# ----------------------------------------------------------------------------------------------------------------------
class Statements(QObject):
    load_completed = Signal(int, defaultdict)
    load_failed = Signal()

    def __init__(self, parent, questions: ImportQuestions = None):
        super().__init__()
        self.parent = parent
        self._questions = questions or ImportQuestions()   # who answers the questions of an import

        self.items = []
        self.load_statements_list()

    def load_statements_list(self):
        for module, statement_class in provided_classes("jal.data_import.broker_statements", "JAL_STATEMENT_CLASS"):
            statement = statement_class()
            self.items.append({
                'name': statement.name + (self.tr(" (old layout)") if statement.old_layout else ''),
                'module': module,
                'loader_class': statement_class.__name__,
                'icon': statement.icon_name,
                'filename_filter': statement.filename_filter
            })
        self.items = sort_menu_items(self.items, lambda item: item['name'])

    # method is called directly from menu, so it contains QAction that was triggered
    def load(self, action):
        statement_loader = self.items[action.data()]
        folder = JalSettings().getRecentFolder(FolderFor.Statement, '.')
        statement_files, active_filter = QFileDialog.getOpenFileNames(None, self.tr("Select statement files to import"),
                                                                      folder, statement_loader['filename_filter'])
        if not statement_files:
            return
        JalSettings().setRecentFolder(FolderFor.Statement, statement_files[0])

        module = statement_loader['module']
        class_instance = getattr(module, statement_loader['loader_class'])
        if len(statement_files) > 1:
            if Statement_Capabilities.MULTIPLE_LOAD not in class_instance.capabilities():
                logging.warning(statement_loader['name'] +
                                self.tr(" - module doesn't support multiple statements load."))
                return
            statement_files = class_instance.order_statements(statement_files)
        if not statement_files:
            return
        for statement_file in statement_files:
            statement = class_instance()
            statement.questions = self._questions
            try:
                statement.load(statement_file)
                logging.info(self.tr("Statement file loaded successfully"))
                statement.validate_format()
                statement.match_db_ids()
                logging.info(self.tr("Importing statement into database..."))
                totals = statement.import_into_db()
                logging.info(self.tr("Statement import completed successfully"))
            except Statement_ImportError as e:
                logging.error(self.tr("Import failed: ") + str(e))
                QMessageBox().critical(None, self.tr("Import failed"), str(e), QMessageBox.Ok)
                self.load_failed.emit()
                return
        self.load_completed.emit(statement.period()[1], totals)


# ----------------------------------------------------------------------------------------------------------------------
# Which statements are listed in the import menu
class StatementChoice(ModuleChoice):
    KEY = "HiddenStatements"

    def modules(self) -> list:
        return [(x['module'], (menu_label(x['name']), x['filename_filter'])) for x in Statements(None).items]


SettingsRegistry.register(SettingDescriptor(
    key=StatementChoice.KEY,
    page=QT_TRANSLATE_NOOP("Preferences", "Import"),
    label=QT_TRANSLATE_NOOP("Preferences", "Statements in the menu"),
    type=SettingType.TickList, source=StatementChoice,
    columns=(QT_TRANSLATE_NOOP("Preferences", "Statement"), QT_TRANSLATE_NOOP("Preferences", "File")),
    tooltip=QT_TRANSLATE_NOOP("Preferences", "Only the ticked ones are listed in Import - Statement.")))
