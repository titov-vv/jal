from jal.constants import Setup
import sqlite3
import logging
import ntpath
import os
import posixpath
import re
from contextlib import closing
from pathlib import Path
from dateutil import tz
from datetime import date, datetime
import shutil
from tempfile import TemporaryDirectory, mkstemp
import tarfile
from PySide6.QtCore import QT_TRANSLATE_NOOP
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
from jal.db.db import JalDB
from jal.db.settings import JalSettings
from jal.db.settings_registry import SettingsRegistry, SettingDescriptor, SettingType

AUTO_BACKUP_FOLDER_SETTING = "AutoBackupFolder"

SettingsRegistry.register(SettingDescriptor(
    key=AUTO_BACKUP_FOLDER_SETTING,
    page=QT_TRANSLATE_NOOP("Preferences", "Backup"),
    label=QT_TRANSLATE_NOOP("Preferences", "Folder for automatic backups"),
    type=SettingType.Folder, near_database=True,
    tooltip=QT_TRANSLATE_NOOP("Preferences",
                              "A backup is saved here when JAL is closed after a change. Leave it empty to use the "
                              "'backup' folder beside the database; a folder on another disk is safer. A relative "
                              "path, like ../backups, starts at the folder of the database and suits every system.")))


# ------------------------------------------------------------------------------
class JalBackup:
    tmp_prefix = 'jal_'
    backup_label = 'JAL SQLITE backup. Created: '
    date_fmt = '%Y/%m/%d %H:%M:%S%z'
    sqlite_header = b'SQLite format 3\x00'
    saved_mark = 'AutoBackupDone'    # setting: 1 if the previous session left nothing without a backup
    owner_file = 'jal_auto_owner.txt'   # names the database the automatic backups of the folder belong to
    auto_name = re.compile(r'jal_auto_(\d{4}-\d{2}-\d{2})\.tgz')

    def __init__(self, parent):
        self.parent = parent
        self.file = JalSettings.path(JalSettings.PATH_DB_FILE)
        self.backup_name = None
        self._backup_label_date = ''
        self._unsaved = False       # a previous session left changes without a backup
        self._changes_at_start = 0
        self.restored = False       # the database file was replaced, the session has nothing to save any more

    def tr(self, text):
        return QApplication.translate("JalBackup", text)

    # Function returns True if all of following conditions are met (otherwise returns False):
    # - backup contains exactly the required files, each once and each a regular file (no links)
    # - backup contains file 'label' with valid content
    # - backup file 'jal.sqlite' starts with SQLite header
    def validate_backup(self):
        try:
            with tarfile.open(self.backup_name, "r:gz") as tar:
                members = self._backup_members(tar)
                if members is None:
                    return False

                # Check correctness of backup label
                label_content = tar.extractfile(members['label']).read().decode("utf-8")
                logging.debug("Backup file label: " + label_content)
                if label_content[:len(self.backup_label)] == self.backup_label:
                    self._backup_label_date = label_content[len(self.backup_label):]
                else:
                    logging.warning(self.tr("Backup label not recognized"))
                    return False
                try:
                    _ = datetime.strptime(self._backup_label_date, self.date_fmt)
                except ValueError:
                    logging.warning(self.tr("Can't validate backup date"))
                    return False

                if tar.extractfile(members[Setup.DB_PATH]).read(len(self.sqlite_header)) != self.sqlite_header:
                    logging.warning(self.tr("Backup doesn't contain SQLite database"))
                    return False
        except (tarfile.TarError, OSError, UnicodeDecodeError) as e:
            logging.warning(self.tr("Can't read backup file: ") + str(e))
            return False
        return True

    # Returns {name: member} if archive holds exactly the expected regular files, None otherwise
    def _backup_members(self, tar):
        expected = [Setup.DB_PATH, 'label']
        members = tar.getmembers()
        names = [x.name for x in members]
        if sorted(names) != sorted(expected) or not all(x.isfile() for x in members):
            logging.debug("Backup content expected: " + str(expected) +
                          "\nBackup content actual: " + str([(x.name, x.type) for x in members]))
            return None
        return {x.name: x for x in members}

    # Writes the archive under a temporary name first, so a failure leaves an existing file as it was.
    # Raises sqlite3.Error or OSError.
    def do_backup(self):
        incomplete = self.backup_name + '.tmp'
        try:
            self._write_archive(incomplete)
            os.replace(incomplete, self.backup_name)
        finally:
            if os.path.exists(incomplete):
                os.remove(incomplete)

    def _write_archive(self, archive_name):
        with TemporaryDirectory(prefix=self.tmp_prefix) as tmp_path:
            with open(tmp_path + os.sep + 'label', 'w') as label:
                label.write(f"{self.backup_label}{datetime.now().replace(tzinfo=tz.tzlocal()).strftime(self.date_fmt)}")
            # Copy database file
            source_uri = Path(self.file).absolute().as_uri() + '?mode=rw'   # 'rw' doesn't create a missing file
            with closing(sqlite3.connect(source_uri, uri=True)) as source, \
                    closing(sqlite3.connect(tmp_path + os.sep + Setup.DB_PATH)) as copy:
                source.backup(copy)
                check = copy.execute("PRAGMA quick_check(1)").fetchone()[0]
                if check != 'ok':
                    raise sqlite3.DatabaseError(check)
            # Pack files, the fastest level: the best one saves 8 % of the size for 10 times the time
            with open(archive_name, 'wb') as archive:
                with tarfile.open(fileobj=archive, mode="w:gz", compresslevel=1) as tar:
                    tar.add(tmp_path + os.sep + 'label', arcname='label')
                    tar.add(tmp_path + os.sep + Setup.DB_PATH, arcname=Setup.DB_PATH)
                archive.flush()
                os.fsync(archive.fileno())

    # Called once at start. The mark is taken away until the session ends well, so a crash leaves it unset.
    def start_session(self):
        self._unsaved = not JalSettings().getBool(self.saved_mark) or JalDB.total_changes() > 0
        JalSettings().setValue(self.saved_mark, 0)
        self._changes_at_start = JalDB.total_changes()

    # True if there is anything to back up. To be read before the window layout is saved, as that is a change too.
    def is_needed(self) -> bool:
        if self.restored or JalSettings().getStr('CleanDB') == 'yes':   # such a backup would delete itself when restored
            return False
        return self._unsaved or JalDB.total_changes() > self._changes_at_start

    # Full path of the folder given in settings, '' if it is an absolute path of another operating system
    @staticmethod
    def resolve_folder(folder: str, db_folder: str, windows: bool) -> str:
        path = ntpath if windows else posixpath
        windows_absolute = re.match(r'[A-Za-z]:|\\\\', folder) is not None
        if windows_absolute != windows and (windows_absolute or re.match(r'/(?!/)', folder)):
            return ''
        if not windows:
            folder = folder.replace('\\', '/')   # a relative path may have been typed on Windows
        return path.normpath(path.join(db_folder, os.path.expanduser(folder)))

    def own_folder(self) -> str:
        return os.path.join(os.path.dirname(os.path.abspath(self.file)), Setup.BACKUP_FOLDER)

    def auto_folder(self, report=False) -> str:
        setting = JalSettings().getStr(AUTO_BACKUP_FOLDER_SETTING)
        if not setting:
            return self.own_folder()
        folder = self.resolve_folder(setting, os.path.dirname(os.path.abspath(self.file)), os.name == 'nt')
        if not folder and report:
            logging.warning(self.tr("The backup folder belongs to another operating system, the default one is used: ")
                            + setting)
        return folder or self.own_folder()

    def use_own_folder(self):
        self.use_folder('')

    def use_folder(self, folder: str):
        JalSettings().setValue(AUTO_BACKUP_FOLDER_SETTING, folder)

    # The database as seen from the backup folder: the same on every system that opens the same disk
    def _owner_id(self, folder: str) -> str:
        db_file = os.path.realpath(self.file)
        try:
            return Path(os.path.relpath(db_file, os.path.realpath(folder))).as_posix()
        except ValueError:      # another drive on Windows
            return Path(db_file).as_posix()

    # Returns the database that the folder holds backups of, '' if it is this one or none
    def other_owner(self) -> str:
        folder = self.auto_folder()
        if folder == self.own_folder():
            return ''
        try:
            with open(os.path.join(folder, self.owner_file), encoding='utf-8', errors='replace') as file:
                owner = file.read().strip()
        except (FileNotFoundError, NotADirectoryError):
            return ''
        except OSError as e:
            return str(e)       # can't be told, so it isn't taken for our own
        if not owner or owner == self._owner_id(folder):
            return ''
        return os.path.normpath(os.path.join(os.path.realpath(folder), owner))

    # Saves the backup of the day, replacing an earlier one. Returns an error text, empty if all is well.
    def save_automatic(self) -> str:
        folder = self.auto_folder(report=True)
        try:
            if folder == self.own_folder():
                os.makedirs(folder, exist_ok=True)
            elif not os.path.isdir(folder):          # isn't created: it may be on a disk that is not connected
                return self.tr("The folder doesn't exist: ") + folder
            self.backup_name = os.path.join(folder, f"jal_auto_{date.today().isoformat()}.tgz")
            self.do_backup()
            with open(os.path.join(folder, self.owner_file), 'w', encoding='utf-8') as file:
                file.write(self._owner_id(folder) + '\n')
        except (sqlite3.Error, tarfile.TarError, OSError) as e:
            return f"{folder}: {e}"
        logging.info(self.tr("Backup saved in: ") + self.backup_name)
        self._remove_outdated(folder)
        return ''

    # Called at the end of a session that has nothing left without a backup
    def end_session(self):
        JalSettings().setValue(self.saved_mark, 1)

    def _remove_outdated(self, folder: str):
        backups = {}
        try:
            for name in os.listdir(folder):
                match = self.auto_name.fullmatch(name)
                try:
                    if match:
                        backups[date.fromisoformat(match.group(1))] = name
                except ValueError:
                    pass    # not a date - not our file
            for day in set(backups) - self.days_to_keep(backups):
                os.remove(os.path.join(folder, backups[day]))
        except OSError as e:
            logging.warning(self.tr("Can't remove an outdated backup: ") + str(e))

    # The last backup of each of the latest days, months and years that have one
    @staticmethod
    def days_to_keep(days) -> set:
        keep = set()
        for period, count in ((lambda x: x, Setup.AUTO_BACKUP_DAYS),
                              (lambda x: (x.year, x.month), Setup.AUTO_BACKUP_MONTHS),
                              (lambda x: x.year, Setup.AUTO_BACKUP_YEARS)):
            last = {period(x): x for x in sorted(days)}   # a later day replaces an earlier one of its period
            keep.update(sorted(last.values())[-count:])
        return keep

    def do_restore(self):
        tmp_file = None
        try:
            with tarfile.open(self.backup_name, "r:gz") as tar:
                members = self._backup_members(tar)
                if members is None:
                    logging.warning(self.tr("Wrong format of backup file"))
                    return False
                source = tar.extractfile(members[Setup.DB_PATH])
                header = source.read(len(self.sqlite_header))
                if header != self.sqlite_header:
                    logging.warning(self.tr("Backup doesn't contain SQLite database"))
                    return False
                # Temporary file is created next to the database to allow atomic replace
                fd, tmp_file = mkstemp(prefix=self.tmp_prefix, dir=os.path.dirname(os.path.abspath(self.file)))
                with os.fdopen(fd, 'wb') as target:
                    target.write(header)
                    shutil.copyfileobj(source, target)
            os.replace(tmp_file, self.file)
        except (tarfile.TarError, OSError) as e:
            if tmp_file is not None and os.path.exists(tmp_file):
                os.remove(tmp_file)
            logging.warning(self.tr("Failed to restore backup file") + ": " + str(e))
            return False
        return True

    def get_filename(self, save=True):
        self.backup_name = None
        if save:
            filename, filter = QFileDialog.getSaveFileName(None, self.tr("Save backup to:"),
                                                           ".", self.tr("Archives (*.tgz)"))
            if filename:
                if filter == self.tr("Archives (*.tgz)") and filename[-4:] != '.tgz':
                    filename = filename + '.tgz'
        else:
            filename, _filter = QFileDialog.getOpenFileName(None, self.tr("Select file with backup"),
                                                            ".", self.tr("Archives (*.tgz)"))
        if filename:
            self.backup_name = filename

    def create(self):
        self.get_filename(True)
        if self.backup_name is None:
            return
        try:
            self.do_backup()
        except (sqlite3.Error, tarfile.TarError, OSError) as e:
            logging.error(self.tr("Can't save a backup: ") + str(e))
            return
        logging.info(self.tr("Backup saved in: ") + self.backup_name)

    # Asks if the database may be changed although its copy wasn't saved because of the 'error'
    @staticmethod
    def go_on_without_copy(error: str) -> bool:
        return QMessageBox().warning(None, JalDB.tr("No backup copy"),
                                     JalDB.tr("Can't save a copy of the database: ") + f"{error}\n" +
                                     JalDB.tr("Do you want to continue without it?"),
                                     QMessageBox.Yes, QMessageBox.No) == QMessageBox.Yes

    def restore(self):
        self.get_filename(False)
        if self.backup_name is None:
            return
        if not self.validate_backup():
            logging.error(self.tr("Wrong format of backup file"))
            return

        if not JalDB().copy_before_change("before_restore_", datetime.now().strftime("%Y%m%d_%H%M%S"),
                                          self.go_on_without_copy):
            return
        JalDB.connection().close()
        if not self.do_restore():
            JalDB.connection().open()   # Original database is intact - continue with it
            return
        self.restored = True
        logging.info(self.tr("Backup restored from: ") + self.backup_name + self._backup_label_date
                     + self.tr(" into ") + self.file)

        QMessageBox().information(self.parent, self.tr("Data restored"),
                                  self.tr("Database was loaded from the backup.\n") +
                                  self.tr("You should restart application to apply changes\n"
                                                    "Application will be terminated now"),
                                  QMessageBox.Ok)
        self.parent.close()

