import os
import tempfile
from contextlib import contextmanager
from PySide6.QtCore import QLocale, QTranslator
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
from jal.constants import Setup
from jal.db.db import JalDB, ConfigError


# Messages shown before the database is open use the language of the system, as the chosen one is kept in the database
@contextmanager
def system_language():
    translator = QTranslator()
    if translator.load(f"{JalDB.get_app_path()}{Setup.LANG_PATH}{os.sep}{QLocale().name()[:2]}.qm"):
        QApplication.installTranslator(translator)
    try:
        yield
    finally:
        QApplication.removeTranslator(translator)


# ----------------------------------------------------------------------------------------------------------------------
# The window shown before a new ledger is created: it tells the folder and lets the user take another one, which is
# then written to jal.ini. A folder that has a ledger already gets it opened.
class LedgerFolder:
    @staticmethod
    def tr(text):
        return QApplication.translate("LedgerFolder", text)

    # Returns False if the user doesn't want to go on. Nothing is asked if there is nothing to create.
    @classmethod
    def confirm(cls) -> bool:
        try:
            initial = os.path.dirname(JalDB.get_db_path())
        except ConfigError:
            return True     # init_db() reports it
        if os.path.isfile(os.path.join(initial, Setup.DB_PATH)):
            return True
        if not os.path.isfile(JalDB.ini_file()):
            if JalDB.is_source_tree():     # jal.ini would redirect the other copies of JAL as well
                return True
        elif not os.path.isdir(initial):   # it may be an unmounted disk: init_db() fails and reports it
            return True
        with system_language():
            return cls._ask(initial)

    @classmethod
    def _ask(cls, initial: str) -> bool:
        folder = initial
        while True:
            answer = cls._show(folder)
            if answer == QMessageBox.RejectRole:
                return False
            if answer == QMessageBox.ActionRole:
                start = folder if os.path.isdir(folder) else os.path.expanduser('~')
                picked = QFileDialog.getExistingDirectory(None, LedgerFolder.tr("Select folder for the ledger"), start)
                folder = os.path.normpath(picked) if picked else folder
                continue
            try:
                if folder == initial:
                    os.makedirs(folder, mode=0o700, exist_ok=True)
                    return True
                with tempfile.TemporaryFile(dir=folder):    # jal.ini must not name a folder JAL can't write to
                    pass
                JalDB.set_ini_database_path(folder)
                return True
            except (OSError, ConfigError) as e:
                QMessageBox.critical(None, "JAL", LedgerFolder.tr("This folder can't be used: ") + f"{folder}\n{e}")

    # Returns the role of the button pressed
    @classmethod
    def _show(cls, folder: str) -> QMessageBox.ButtonRole:
        exists = os.path.isfile(os.path.join(folder, Setup.DB_PATH))
        window = QMessageBox()
        window.setIcon(QMessageBox.Information)
        window.setWindowTitle("JAL")
        window.setText(LedgerFolder.tr("There is a ledger in this folder, it will be opened:") if exists else
                       LedgerFolder.tr("A new ledger will be created in this folder:"))
        hint = LedgerFolder.tr("All your data is kept there in one file, jal.sqlite. "
                               "If you have a ledger already, choose its folder.")
        window.setInformativeText(f"{folder}\n\n{hint}")
        accept = window.addButton(LedgerFolder.tr("Open") if exists else LedgerFolder.tr("Create"), QMessageBox.AcceptRole)
        window.addButton(LedgerFolder.tr("Another folder..."), QMessageBox.ActionRole)
        window.setEscapeButton(window.addButton(LedgerFolder.tr("Exit"), QMessageBox.RejectRole))
        window.setDefaultButton(accept)
        window.exec()
        return window.buttonRole(window.clickedButton())
