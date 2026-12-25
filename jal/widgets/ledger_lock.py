import os
import logging
from PySide6.QtCore import QLockFile, QSysInfo
from PySide6.QtWidgets import QApplication, QMessageBox
from jal.db.db import JalDB, ConfigError
from jal.widgets.ledger_folder import system_language


# ----------------------------------------------------------------------------------------------------------------------
# Keeps a second JAL from opening the same ledger: each would write to it and trust its own caches.
# The lock is a file beside the database that exists while JAL runs; the one of a crashed JAL is replaced silently.
class LedgerLock:
    SUFFIX = ".lock"

    def __init__(self):
        self._lock = None

    @staticmethod
    def tr(text):
        return QApplication.translate("LedgerLock", text)

    # Returns False if the ledger is in use and must not be opened. The user is told about it.
    def acquire(self) -> bool:
        try:
            db_file = os.path.realpath(JalDB.get_db_path())   # a link to the same file has to meet the same lock
        except ConfigError:
            return True     # init_db() reports it
        self._lock = QLockFile(db_file + self.SUFFIX)
        self._lock.setStaleLockTime(0)     # otherwise the lock would expire while JAL is still running
        if self._lock.tryLock(0):
            return True
        if self._lock.error() != QLockFile.LockError.LockFailedError:   # no place for the file, not a second JAL
            logging.warning(f"Can't create a lock file: {db_file + self.SUFFIX}")
            return True
        pid, host, _ = self._lock.getLockInfo()
        with system_language():
            if not host or host == QSysInfo.machineHostName():
                self._show_in_use(db_file, pid)
                return False
            if not self._ask_other_computer(db_file, host):
                return False
        if self._lock.removeStaleLockFile() and self._lock.tryLock(0):
            return True
        with system_language():
            self._show_in_use(db_file, pid)
        return False

    def release(self):
        if self._lock is not None:
            self._lock.unlock()

    def _show_in_use(self, db_file: str, pid: int):
        QMessageBox.warning(None, "JAL",
                            LedgerLock.tr("This ledger is already open in another JAL window:") +
                            f"\n{db_file}\n\n" +
                            LedgerLock.tr("If there is no such window, end this process or delete the .lock file beside "
                                          "the ledger. Process: ") + f"{pid}")

    def _ask_other_computer(self, db_file: str, host: str) -> bool:
        return QMessageBox.warning(None, "JAL",
                                   LedgerLock.tr("This ledger is open on another computer, or JAL didn't close properly "
                                                 "there: ") + f"{host}\n{db_file}\n\n" +
                                   LedgerLock.tr("Changes made on two computers at the same time get lost. "
                                                 "Open it anyway?"),
                                   QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes
