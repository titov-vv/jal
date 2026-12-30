from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
from jal.db.backup_restore import JalBackup


# ----------------------------------------------------------------------------------------------------------------------
# What is asked about the database as a whole: jal/db shows no windows and gets the answers from here.

# Asks if the database may be changed although its copy wasn't saved because of the 'error'
def go_on_without_copy(error: str) -> bool:
    return QMessageBox().warning(None, QApplication.translate("JalDB", "No backup copy"),
                                 QApplication.translate("JalDB", "Can't save a copy of the database: ") + f"{error}\n" +
                                 QApplication.translate("JalDB", "Do you want to continue without it?"),
                                 QMessageBox.Yes, QMessageBox.No) == QMessageBox.Yes


# Asks if a long rebuild of the ledger may start now
def rebuild_is_confirmed(operations_count: int) -> bool:
    return QMessageBox().warning(None, QApplication.translate("Ledger", "Confirmation"), f"{operations_count}" +
                                 QApplication.translate("Ledger", " operations require rebuild. Do you want to do it right now?"),
                                 QMessageBox.Yes, QMessageBox.No) != QMessageBox.No


# Asks where to save a backup and saves it
def create_backup(backup: JalBackup) -> None:
    archives = QApplication.translate("JalBackup", "Archives (*.tgz)")
    filename, selected = QFileDialog.getSaveFileName(None, QApplication.translate("JalBackup", "Save backup to:"), ".", archives)
    if not filename:
        return
    if selected == archives and not filename.endswith('.tgz'):
        filename += '.tgz'
    backup.save_to(filename)


# Asks for a backup and replaces the database with it. The application is closed after that through its 'window'.
def restore_backup(backup: JalBackup, window) -> None:
    filename, _selected = QFileDialog.getOpenFileName(None, QApplication.translate("JalBackup", "Select file with backup"),
                                                      ".", QApplication.translate("JalBackup", "Archives (*.tgz)"))
    if not filename or not backup.restore_from(filename, go_on_without_copy):
        return
    QMessageBox().information(window, QApplication.translate("JalBackup", "Data restored"),
                              QApplication.translate("JalBackup", "Database was loaded from the backup.\n") +
                              QApplication.translate("JalBackup", "You should restart application to apply changes\n"
                                                                  "Application will be terminated now"),
                              QMessageBox.Ok)
    window.close()
