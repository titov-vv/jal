import sys
import os
import logging
import traceback
from PySide6.QtCore import Qt, QLibraryInfo, QTranslator, qInstallMessageHandler, QtMsgType
from PySide6.QtWidgets import QApplication, QMessageBox
from jal import __version__
from jal.widgets.main_window import MainWindow
from jal.widgets.first_start_dialog import FirstStartDialog
from jal.widgets.ledger_folder import LedgerFolder
from jal.widgets.ledger_lock import LedgerLock
from jal.widgets.desktop_theme import follow_desktop_color_scheme
from jal.widgets.database_questions import go_on_without_copy, rebuild_is_confirmed
from jal.db.ledger import Ledger
from jal.db.db import JalDB, JalDBError
from jal.net.web_request import WebRequest
from jal.db.settings import JalSettings

#-----------------------------------------------------------------------------------------------------------------------
def exception_logger(exctype, value, tb):
    info = traceback.format_exception(exctype, value, tb)
    logging.critical(f"EXCEPTION: {info}")
    sys.__excepthook__(exctype, value, tb)


def make_error_window(error: JalDBError):
    window = QMessageBox()
    window.setAttribute(Qt.WA_DeleteOnClose)
    window.setWindowTitle("JAL: Start-up aborted")
    window.setIcon(QMessageBox.Critical)
    window.setText(error.message)
    window.setInformativeText(error.details)
    return window

# Upgrades the database to the current format if the user agrees
def upgrade_database() -> JalDBError:
    if QMessageBox().warning(None, QApplication.translate('DB', "Database format is outdated"),
                             QApplication.translate('DB', "Do you agree to upgrade your data to newer format?"),
                             QMessageBox.Yes, QMessageBox.No) == QMessageBox.No:
        return JalDBError(JalDBError.OutdatedDbSchema)
    return JalDB().update_db_schema(go_on_without_copy)

def setup_root_logging():
    root_logger = logging.getLogger()
    log_level = os.environ.get('LOGLEVEL', 'INFO').upper()
    root_logger.setLevel(log_level)
    logging.getLogger('urllib3').setLevel(logging.INFO)   # its debug lines show addresses with API keys
    qInstallMessageHandler(systemWideQtLogHandler)

def systemWideQtLogHandler(level, context, message):
    # Mapping Qt message levels to Python logging levels
    level_map = {
        QtMsgType.QtDebugMsg: logging.DEBUG,
        QtMsgType.QtInfoMsg: logging.INFO,
        QtMsgType.QtWarningMsg: logging.WARNING,
        QtMsgType.QtCriticalMsg: logging.ERROR,
        QtMsgType.QtFatalMsg: logging.CRITICAL,
    }

    category = context.category if hasattr(context, 'file') else ""
    ctx_str = f"{str(context)}:{category}"
    logging.log(
        level_map.get(level, logging.ERROR),
        f"[QT] {message} | {ctx_str}"[:250]
    )

#-----------------------------------------------------------------------------------------------------------------------
def main():
    setup_root_logging()
    translator_installed = False
    sys.excepthook = exception_logger
    # Matches jal.desktop so Wayland can find the window icon. Goes before QApplication(): its constructor calls the
    # XDG portal, which refuses to register the name after that.
    QApplication.setDesktopFileName("jal")
    app = QApplication(sys.argv)   # sys.argv is passed to enable Qt built-in options: -style, -stylesheet, -platform, etc.
    app.setApplicationName("JAL")          # Without it macOS shows the interpreter name in the application menu
    instance = os.environ.get('JAL_INSTANCE', '').strip()   # Marks the window when several jal copies run side by side
    app.setApplicationDisplayName("JAL" + (f" [{instance}]" if instance else ""))   # The user-visible name: the macOS application menu and window titles use it
    app.setApplicationVersion(__version__)
    app.setOrganizationName("jal")
    follow_desktop_color_scheme(app)       # Qt alone may miss the light/dark preference of Linux desktop
    Ledger.ask_before_rebuild(rebuild_is_confirmed)

    lock = LedgerLock()    # taken before the database is opened: that may upgrade it already
    if not LedgerFolder.confirm() or not lock.acquire():
        return
    error = JalDB().init_db()
    # Goes before the translations are loaded, as it chooses the language
    answered = error.code == JalDBError.NoError and FirstStartDialog.ask()
    # Qt's own translation has to be loaded separately: it carries the text of the standard buttons that
    # QDialogButtonBox and QMessageBox create themselves ("Cancel", "Save", "Discard", ...), which never pass
    # through jal's .qm file. It may be absent from a given Qt installation - the buttons then stay English.
    qt_translator = QTranslator(app)
    translator = QTranslator(app)
    if error.code in (JalDBError.NoError, JalDBError.OutdatedDbSchema):   # the language is a setting of an open database
        if qt_translator.load("qtbase_" + JalSettings().getLanguage(), QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
            app.installTranslator(qt_translator)
        if translator.load(JalSettings.path(JalDB.PATH_LANG_FILE)):
            if app.installTranslator(translator):
                translator_installed = True
    if answered:
        JalDB().retranslate()   # the predefined names of a new database are in English
    if error.code == JalDBError.OutdatedDbSchema:
        error = upgrade_database()   # this call isn't a part of JalDB.init_db() intentionally - to provide translation of UI message
    if error.code != JalDBError.NoError:
        window = make_error_window(error)
    else:
        window = MainWindow(translator)
    if instance:
        window.setWindowTitle(f"{window.windowTitle()} [{instance}]")   # The window manager shows the widget title, not the display name
    window.show()
    # The last line of defence for the web-requests that are still running: the main window waits for them when it
    # is closed, but the event loop can also end without that happening (a session shutdown, an exit() from
    # elsewhere), and a request outliving the interpreter aborts the process - see WebRequest.wait_for_all().
    app.aboutToQuit.connect(WebRequest.wait_for_all)
    app.exec()
    if translator_installed:
        app.removeTranslator(translator)
    lock.release()


#-----------------------------------------------------------------------------------------------------------------------
if __name__ == "__main__":
    main()
