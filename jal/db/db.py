from typing import Union
from decimal import Decimal, InvalidOperation
from enum import auto
import os
import re
import logging
import functools
import glob
import shutil
import sqlite3
import numbers
import importlib
import sqlparse
from contextlib import closing, contextmanager
from configparser import ConfigParser, Error as ConfigError
from packaging.version import Version
from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtSql import QSql, QSqlDatabase, QSqlQuery, QSqlTableModel
from jal.constants import Setup, PredefinedAgents, PredefinedCategory
from jal.db.cache import DbCache
from jal.db.helpers import format_decimal


# ----------------------------------------------------------------------------------------------------------------------
# No translation of the file because these routines might be used before QApplication initialization
class JalDBError:
    NoError = auto()
    DbInitFailure = auto()
    OutdatedSqlite = auto()
    OutdatedDbSchema = auto()
    NewerDbSchema = auto()
    DbDriverFailure = auto()
    NoDeltaFile = auto()
    SQLFailure = auto()
    UpdateScriptFailure = auto()
    _messages = {
        NoError: "No error",
        DbInitFailure: "Database initialization failure.",
        OutdatedSqlite: "You need SQLite version >= " + Setup.SQLITE_MIN_VERSION,
        OutdatedDbSchema: "Database schema version is outdated. Please update it or use older application version.",
        NewerDbSchema: "Unsupported database schema. Please update the application.",
        DbDriverFailure: "Sqlite driver initialization failed.",
        NoDeltaFile: "DB delta file not found.",
        SQLFailure: "SQL command was executed with error.",
        UpdateScriptFailure: "Database update script failed."
    }

    def __init__(self, code, details=''):
        self.code = code
        self.message = self._messages[code]
        self.details = details


# ----------------------------------------------------------------------------------------------------------------------
# Raised when the database refuses a statement; the statement itself has changed nothing
class JalQueryError(RuntimeError):
    pass


# ----------------------------------------------------------------------------------------------------------------------
class JalSqlError:
    def __init__(self, msg):
        self.translations = {
            'FOREIGN KEY constraint failed': self.tr("Data are referenced in another place and can't be modified")
        }
        if msg in self.translations:
            self._message = self.translations[msg]
            self._custom = True
        else:
            self._message = msg
            self._custom = False

    @staticmethod
    def tr(text):
        return QApplication.translate("JalSqlError", text)

    def show(self):
        if JalDB.raise_errors:
            raise JalQueryError(self._message)
        QMessageBox().warning(None, self.tr("Database error"), self._message, QMessageBox.Ok)

    def custom(self):
        return self._custom

    def message(self):
        return self._message


# ----------------------------------------------------------------------------------------------------------------------
class JalDB:
    # Every (symbol, account, timestamp) an operation puts on the books - the counterpart of the ledger sequence
    # view, which lists the same operations by account only. A symbol that is optional for an operation (the asset of
    # a cash transfer, a fee paid in no asset at all) is NULL here and drops out on the join that reads this.
    # Meant for the few questions the ledger can't answer because they are about operations it doesn't cover yet
    # (JalSymbol._symbols_beyond_ledger, JalAsset.first_operation_timestamp) - it is not a substitute for the ledger
    # anywhere the ledger does answer, and reading it costs a scan of every operation table.
    _OPERATION_SYMBOLS = \
        "SELECT symbol_id, account_id, timestamp FROM trades " \
        "UNION ALL SELECT symbol_id, account_id, timestamp FROM asset_payments " \
        "UNION ALL SELECT symbol_id, account_id, timestamp FROM asset_incomes " \
        "UNION ALL SELECT symbol_id, account_id, timestamp FROM asset_actions " \
        "UNION ALL SELECT symbol_id, account_id, timestamp FROM chain_actions " \
        "UNION ALL SELECT symbol_id, account_id, timestamp FROM opening_balances " \
        "UNION ALL SELECT r.symbol_id, a.account_id, a.timestamp FROM asset_action_results AS r " \
        "LEFT JOIN asset_actions AS a ON a.oid=r.action_id " \
        "UNION ALL SELECT symbol_id, withdrawal_account, withdrawal_timestamp FROM transfers " \
        "UNION ALL SELECT symbol_id, deposit_account, deposit_timestamp FROM transfers " \
        "UNION ALL SELECT out_symbol_id, account_id, timestamp FROM conversions " \
        "UNION ALL SELECT in_symbol_id, account_id, timestamp FROM conversions " \
        "UNION ALL SELECT out_symbol_id, account_id, timestamp FROM swaps " \
        "UNION ALL SELECT in_symbol_id, COALESCE(in_account_id, account_id), COALESCE(in_timestamp, timestamp) FROM swaps " \
        "UNION ALL SELECT out_symbol_id, out_account_id, out_timestamp FROM bridges " \
        "UNION ALL SELECT in_symbol_id, COALESCE(in_account_id, out_account_id), COALESCE(in_timestamp, out_timestamp) FROM bridges " \
        "UNION ALL SELECT f.symbol_id, f.account_id, o.timestamp FROM fees AS f " \
        "LEFT JOIN operations AS o ON o.id=f.operation_id"
    raise_errors = False      # True raises the errors that a user gets in a message or in the log: for tests
    db_folder = ''            # folder of the database, if not the one the application finds itself: for tests and tools
    _tables = []
    _sql_call_count = 0
    _trace_sql_requests = os.environ.get('TRACE_SQL', '').upper() == 'YES'
    _transaction_depth = 0    # nesting level of explicit transactions (see start_transaction())
    _operation_tally = None   # {table: [stored, skipped]} while a statement import counts what it does
    _statements = None        # {(sql_text, forward_only): prepared query} while statements are reused
    _statements_users = 0     # nesting depth of start_statement_reuse()
    PATH_APP = auto()
    PATH_DB_FILE = auto()
    PATH_LANG = auto()
    PATH_ICONS = auto()
    PATH_LANG_FILE = auto()
    PATH_TAX_REPORT_TEMPLATE = auto()
    PATH_TEMPLATES = auto()

    def __init__(self, **kwargs):
        super().__init__()

    @staticmethod
    def tr(text):
        return QApplication.translate("JalDB", text)

    @staticmethod
    def get_app_path() -> str:
        return os.path.dirname(os.path.dirname(os.path.realpath(__file__))) + os.sep

    # Returns the database folder that jal.ini names, raises ConfigError if the file doesn't name one
    @staticmethod
    def _ini_database_path(ini_file: str) -> str:
        try:
            return JalDB._read_ini(ini_file).get("main", "database_path")
        except ConfigError as e:
            raise ConfigError(f"{ini_file}: {e.message}") from None

    # JAL writes the file in UTF-8, but one made by hand may have the encoding of the system
    @staticmethod
    def _read_ini(ini_file: str) -> ConfigParser:
        for encoding in ('utf-8-sig', None):
            config = ConfigParser()
            try:
                config.read(ini_file, encoding=encoding)
                return config
            except UnicodeDecodeError:
                pass
        raise ConfigError("unknown text encoding")

    # Names the database folder in jal.ini, raises OSError or ConfigError
    @staticmethod
    def set_ini_database_path(folder: str):
        ini_file = JalDB.ini_file()
        config = JalDB._read_ini(ini_file)
        if not config.has_section("main"):
            config.add_section("main")
        config.set("main", "database_path", folder.replace('%', '%%'))   # a single '%' is a reference to another value
        os.makedirs(os.path.dirname(ini_file), exist_ok=True)
        with open(ini_file, 'w', encoding='utf-8') as file:
            config.write(file)

    # Full path of jal.ini, whether it exists or not
    @staticmethod
    def ini_file() -> str:
        return os.path.join(QStandardPaths.writableLocation(QStandardPaths.ConfigLocation), Setup.INI_FILE)

    # The folder of a new ledger, outside the installed package: that one may be read-only or deleted by an upgrade
    @staticmethod
    def user_data_folder() -> str:
        return os.path.join(os.path.normpath(QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation)), "jal")

    @staticmethod
    def is_source_tree() -> bool:
        return os.path.isfile(os.path.join(os.path.dirname(os.path.normpath(JalDB.get_app_path())), "setup.py"))

    @staticmethod
    def get_db_path() -> str:
        if JalDB.db_folder:
            return os.path.join(JalDB.db_folder, Setup.DB_PATH)
        return JalDB._find_db_path()

    # A ledger that is in the package folder already stays in use, and a source tree keeps its own one there
    @staticmethod
    def _find_db_path() -> str:
        if os.path.isfile(JalDB.ini_file()):
            return JalDB._ini_database_path(JalDB.ini_file()) + os.sep + Setup.DB_PATH
        in_package = JalDB.get_app_path() + Setup.DB_PATH
        if os.path.isfile(in_package) or JalDB.is_source_tree():
            return in_package
        return os.path.join(JalDB.user_data_folder(), Setup.DB_PATH)

    # -------------------------------------------------------------------------------------------------------------------
    # This function:
    # 1) checks that DB file is present and contains some data
    #    if not - it will initialize DB with help of SQL-script
    # 2) checks that DB looks like a valid one:
    #    if schema version is invalid it will close DB
    # 'db_file' opens a database other than the one this installation keeps its data in - a tool that is pointed at
    # a file by its caller (see tools/shift_clock.py) rather than at the file the application itself uses.
    # Returns: LedgerInitError(code == NoError(0) if db was initialized successfully)
    def init_db(self, db_file: str = '') -> JalDBError:
        db = QSqlDatabase.addDatabase("QSQLITE", Setup.DB_CONNECTION)
        if not db.isValid():
            return JalDBError(JalDBError.DbDriverFailure)
        try:
            db_file = db_file if db_file else self.get_db_path()
        except ConfigError as e:
            return JalDBError(JalDBError.DbInitFailure, details=str(e))
        db.setDatabaseName(db_file)
        db.setConnectOptions("QSQLITE_ENABLE_REGEXP=1")
        db.open()
        if db.isOpenError():
            error = db.lastError()
            return JalDBError(JalDBError.DbInitFailure, details=f"{error.driverText()}: {error.databaseText()}, file: {db_file}")
        sqlite_version = self.get_engine_version()
        if Version(sqlite_version) < Version(Setup.SQLITE_MIN_VERSION):
            db.close()
            return JalDBError(JalDBError.OutdatedSqlite)
        JalDB._transaction_depth = 0    # a freshly opened database has nothing pending, whatever was left behind
        self.invalidate_cache()         # ... and nothing cached from the one that was open before
        JalDB._tables = db.tables(QSql.Tables) + db.tables(QSql.Views)  # Bitwise 'OR' somehow doesn't work here :(
        if not JalDB._tables:
            logging.info("Loading DB initialization script")
            error = self.run_sql_script(self.get_app_path() + Setup.INIT_SCRIPT_PATH)
            if error.code != JalDBError.NoError:
                return error
        if self._read("SELECT value FROM settings WHERE name='CleanDB'") == 'yes':
            db.close()
            os.remove(db_file)
            db.open()
            error = self.run_sql_script(self.get_app_path() + Setup.INIT_SCRIPT_PATH)
            if error.code != JalDBError.NoError:
                return error
        try:
            schema_version = int(self._read("SELECT value FROM settings WHERE name='SchemaVersion'"))
        except ValueError:
            schema_version = 0
        if schema_version > Setup.DB_REQUIRED_VERSION:   # checked first: such a db may declare a script this version hasn't got
            db.close()
            return JalDBError(JalDBError.NewerDbSchema,
                              details=f"(expected: {Setup.DB_REQUIRED_VERSION}, got: {schema_version})")
        # An upgrade that died between a delta and its companion left the companion pending. It is finished
        # here, before update_db_schema() applies the next delta: the declaration is a single row that the
        # next delta overwrites, and the schema step it belongs to is already committed.
        error = self._run_update_script()
        if error.code != JalDBError.NoError:
            return error
        if schema_version < Setup.DB_REQUIRED_VERSION:
            db.close()
            return JalDBError(JalDBError.OutdatedDbSchema)
        self.enable_sync()
        self.enable_fk(True)
        return JalDBError(JalDBError.NoError)

    # ------------------------------------------------------------------------------------------------------------------
    # Returns current version of sqlite library
    def get_engine_version(self):
        return self._read("SELECT sqlite_version()")

    # Returns last inserted id
    def last_insert_id(self):
        return self._read("SELECT last_insert_rowid()")

    # ------------------------------------------------------------------------------------------------------------------
    # This function returns SQLite connection used by JAL or fails with RuntimeError exception
    @staticmethod
    def connection():
        db = QSqlDatabase.database(Setup.DB_CONNECTION)
        if not db.isValid():
            raise RuntimeError(f"DB connection '{Setup.DB_CONNECTION}' is invalid")
        if not db.isOpen():
            logging.fatal(f"DB connection '{Setup.DB_CONNECTION}' is not open")
        return db

    # -------------------------------------------------------------------------------------------------------------------
    @classmethod
    def retranslate(cls):
        translated_data = [PredefinedAgents, PredefinedCategory]
        for data_set in translated_data:
            for item_id, name in data_set().get_all_names().items():
                cls._exec(data_set.db_update_query, [(":id", item_id), (":name", name)])
        # Here should be db commit, but it isn't actually required as main window will save settings on closure

    # -------------------------------------------------------------------------------------------------------------------
    # Executes an SQL query from given sql_text
    # params is a list of tuples (":param", value) which are used to prepare SQL query
    # Current transaction will be committed if 'commit' set to true
    # Parameter 'forward_only' may be used for optimization
    # return value - QSqlQuery object (to allow iteration through result), JalQueryError is raised if it fails
    # 'reuse' takes a prepared query from the statement cache, if one is active; only for a caller that doesn't
    # iterate the returned query, as the next call with the same text re-binds it
    @classmethod
    def _exec(cls, sql_text, params=None, forward_only=True, commit=False, reuse=False):
        if params is None:
            params = []
        db = cls.connection()
        key = (sql_text, forward_only) if reuse and JalDB._statements is not None else None
        query = JalDB._statements.get(key) if key else None
        if query is None:
            query = QSqlQuery(db)
            query.setForwardOnly(forward_only)
            if not query.prepare(sql_text):
                error_text = query.lastError().text()
                logging.error(f"SQL query preparation failure: '{error_text}' for query '{sql_text}'")
                raise JalQueryError(error_text)
            if key:
                JalDB._statements[key] = query
        assert len(cls._param_names(sql_text)) == len(params), \
            f"SQL: wrong number of parameters {params} for '{sql_text}'"
        for param in params:
            # SQLite has no decimal type, so exact amounts live in TEXT columns and Qt has no binding for Decimal.
            # The conversion belongs here, at the single point every query binds through.
            # format_decimal() is the one canonical spelling of a Decimal in this database - it normalizes, so a
            # round number is stored in exponent form ('40' -> '4E+1'). That is the agreed convention: anything
            # comparing these columns as strings has to expect it. Decimal() and SQLite's CAST both read it back.
            # A float is spelled the same way, and not left to Qt
            if isinstance(param[1], float):
                value = format_decimal(Decimal(str(param[1])))
            else:
                value = format_decimal(param[1]) if isinstance(param[1], Decimal) else param[1]
            query.bindValue(param[0], value)
            assert query.boundValue(param[0]) == value, f"SQL: failed to assign parameter {param} in '{sql_text}'"
        if JalDB._trace_sql_requests:
            cls._log_query(query)
        if not query.exec():
            if key:
                del JalDB._statements[key]
            error_text = query.lastError().databaseText()   # text() would add the words of the driver to it
            logging.error(f"SQL failure: '{error_text}' for query '{sql_text}' with params '{params}'")
            error = JalSqlError(error_text)
            if error.custom() and not sql_text.lstrip().upper().startswith("INSERT"):   # it explains why a row stays
                error.show()
            raise JalQueryError(error.message())
        if commit and not JalDB._transaction_depth:
            db.commit()
        return query

    @staticmethod
    @functools.lru_cache(maxsize=1024)
    def _param_names(sql_text) -> set:
        return set(re.findall(r":(\w+)", sql_text, re.IGNORECASE))

    # Between start and stop, _read(), _read_to_list() and _exec(reuse=True) keep their prepared queries and
    # re-bind them; the cache is dropped by the outermost stop, so no query outlives the connection.
    # Set on JalDB itself: an assignment through a subclass would shadow it for that subclass only
    @staticmethod
    def start_statement_reuse():
        if JalDB._statements_users == 0:
            JalDB._statements = {}
        JalDB._statements_users += 1

    @staticmethod
    def stop_statement_reuse():
        JalDB._statements_users -= 1
        if JalDB._statements_users == 0:
            for query in JalDB._statements.values():
                query.finish()
            JalDB._statements = None

    # -------------------------------------------------------------------------------------------------------------------
    # Logs given query as SQL statement with parameters
    @classmethod
    def _log_query(cls, query):
        JalDB._sql_call_count = JalDB._sql_call_count + 1
        query_text = query.lastQuery()
        for k, v in zip(query.boundValueNames(), query.boundValues()):
            v = f"'{v}'" if type(v) == str else v
            query_text = query_text.replace(k, str(v))
        logging.debug(f"Trace SQL {JalDB._sql_call_count}: {query_text}")

    # ------------------------------------------------------------------------------------------------------------------
    # Reads the result of 'sql_test' query from the database (with given params - the same as for _exec() method)
    # returns result of the query or None if result is empty
    # named = False: result is packed into a list of field values
    # named = True: result is packet into a dictionary with field names as keys
    # check_unique = True: checks that only 1 record was returned by query, otherwise returns None
    @classmethod
    def _read(cls, sql_text, params=None, named=False, check_unique=False):
        query = cls._exec(sql_text, params, reuse=True)
        try:
            if query.next():
                res = cls._read_record(query, named=named)
                if check_unique and query.next():
                    return None  # More than one record in result when only one expected
                return res
            else:
                return None
        finally:
            query.finish()   # a reused query must not stay an active SELECT

    # Number of rows changed since the database was opened
    @classmethod
    def total_changes(cls) -> int:
        return cls._read("SELECT total_changes()")

    # ------------------------------------------------------------------------------------------------------------------
    # Method takes current active record of given query and returns its values as:
    # named = False: a list of field values
    # named = True: a dictionary with field names as keys
    @classmethod
    def _read_record(cls, query, named=False, cast=None):
        if cast is None:
            cast = []
        values = {} if named else []
        if cast:
            assert len(cast) == query.record().count()
        for i in range(query.record().count()):
            value = cast[i](query.value(i)) if cast else query.value(i)
            if named:
                values[query.record().fieldName(i)] = value
            else:
                values.append(value)
        if values:
            if len(values) == 1 and not named:
                return values[0]
            else:
                return values
        else:
            return None

    # Executes query and return result as a list of lists or dictionaries if named=True
    @classmethod
    def _read_to_list(cls, sql_text, params=None, named=False) -> list:
        result = []
        query = cls._exec(sql_text, params, reuse=True)
        while query.next():
            result.append(cls._read_record(query, named=named))
        query.finish()
        return result

    # Returns SQL condition "column IN (...)" with 'key_field' values of 'table' rows whose 'text_field' contains 'text'.
    # Matched in Python as SQLite LIKE ignores case for ASCII letters only.
    @classmethod
    def contains_condition(cls, column: str, table: str, key_field: str, text_field: str, text: str) -> str:
        text = text.casefold()
        rows = cls._read_to_list(f"SELECT {key_field}, {text_field} FROM {table}")
        keys = [str(key) for key, value in rows if value is not None and text in str(value).casefold()]
        return f"{column} IN ({','.join(keys)})"

    # ------------------------------------------------------------------------------------------------------------------
    # Empties every cache of database data (see jal/db/cache.py), whichever class it is called on
    @staticmethod
    def invalidate_cache():
        DbCache.clear_all()

    # ------------------------------------------------------------------------------------------------------------------
    # Every commit waits for the disk, so a power loss can't corrupt the database.
    # A write outside a transaction is a commit of its own: wrap a loop of writes in transaction().
    def enable_sync(self):
        _ = self._exec("PRAGMA synchronous = FULL")

    # ------------------------------------------------------------------------------------------------------------------
    # Enables DB foreign keys if enable == True and disables it otherwise
    def enable_fk(self, enable):
        if enable:
            _ = self._exec("PRAGMA foreign_keys = ON")
        else:
            _ = self._exec("PRAGMA foreign_keys = OFF")

    # DB is rebuilt for many test cases. Parsing/formatting with sqlparse is an expensive operation.
    # This function caches (small, static) script files themselves, so results are cached per file path -
    # content of a given script file never changes during the process lifetime.
    @staticmethod
    @functools.lru_cache(maxsize=None)
    def _cleaned_statements(script_file):
        with open(script_file, 'r', encoding='utf-8') as sql_script:
            statements = sqlparse.split(sql_script)
        return tuple(sqlparse.format(statement, strip_comments=True) for statement in statements)

    # Method loads sql script into database
    def run_sql_script(self, script_file) -> JalDBError:
        try:
            statements = self._cleaned_statements(script_file)
        except FileNotFoundError:
            return JalDBError(JalDBError.NoDeltaFile, script_file)
        for clean_statement in statements:
            try:
                self._exec(clean_statement, commit=False)
            except JalQueryError:
                QSqlQuery(self.connection()).exec("ROLLBACK")   # is refused if the script has no transaction open
                self.connection().close()
                return JalDBError(JalDBError.SQLFailure, f"FAILED: {clean_statement}")
            logging.debug(f"EXECUTED OK:\n{clean_statement}")
        return JalDBError(JalDBError.NoError)

    # A schema delta that needs more than SQL declares a code companion by writing its own number into the
    # 'RunUpdateScript' setting; this method runs jal/updates/jal_delta_<N>.py::update() and clears the declaration
    # afterwards.
    # The declaration is the delta number and not a 0/1 flag because one upgrade run may apply several deltas -
    # a boolean would let a later delta overwrite an earlier declaration and silently skip a conversion of
    # money data. A value left behind also names the script that was interrupted.
    # This is the channel for unattended conversion that belongs to a schema step and has to happen before the
    # application is live against the converted rows; 'RebuildDB' and 'MessageOnce' remain the channels for
    # what the user is asked about once the main window is up.
    # A companion is 'def update() -> None', uses JalDB() as the rest of the application does, raises on
    # failure, imports no UI and commits its own transaction. It runs with the schema already at N, and it
    # must be idempotent - the declaration is cleared only after update() returns, so a crash in the middle
    # of its writes means it runs again on the next start.
    def _run_update_script(self) -> JalDBError:
        step = self._read("SELECT value FROM settings WHERE name='RunUpdateScript'")
        if not step:
            return JalDBError(JalDBError.NoError)
        script = f"{Setup.UPDATE_PREFIX}{step}"
        logging.info(f"Running update script {script}")
        try:
            importlib.import_module(f"jal.updates.{script}").update()
        except Exception as e:   # any failure of the script is a failure of the upgrade
            logging.error(f"Update script {script} failed: {e}")
            self.connection().close()
            return JalDBError(JalDBError.UpdateScriptFailure, details=f"{script}: {e}")
        self._exec("DELETE FROM settings WHERE name='RunUpdateScript'", commit=True)
        return JalDBError(JalDBError.NoError)

    # Copies the open database to backup/jal_<kind><suffix>.sqlite beside it and keeps the last copies of that kind.
    # The copy gets its name only when it is complete. Raises sqlite3.Error or OSError.
    def _save_copy(self, kind: str, suffix: str) -> str:
        db_file = os.path.abspath(self.connection().databaseName())
        folder = os.path.join(os.path.dirname(db_file), Setup.BACKUP_FOLDER)
        os.makedirs(folder, exist_ok=True)
        copy = os.path.join(folder, f"jal_{kind}{suffix}.sqlite")
        incomplete = copy + ".tmp"
        try:
            with closing(sqlite3.connect(db_file)) as source, closing(sqlite3.connect(incomplete)) as target:
                shutil.copymode(db_file, incomplete)
                source.backup(target)
            os.replace(incomplete, copy)
        finally:
            if os.path.exists(incomplete):
                os.remove(incomplete)
        copies = glob.glob(os.path.join(glob.escape(folder), f"jal_{kind}*.sqlite"))
        for outdated in sorted(copies, key=os.path.getmtime, reverse=True)[Setup.BACKUP_COPIES:]:
            os.remove(outdated)
        return copy

    # Saves a copy of the database before it is changed as a whole.
    # Returns False if there is no copy and the user doesn't want to go on without it.
    def copy_before_change(self, kind: str, suffix: str) -> bool:
        try:
            logging.info(JalDB.tr("A copy of the database was saved: ") + self._save_copy(kind, suffix))
        except (sqlite3.Error, OSError) as e:
            logging.error(JalDB.tr("Can't save a copy of the database: ") + str(e))
            return QMessageBox().warning(None, JalDB.tr("No backup copy"),
                                         JalDB.tr("Can't save a copy of the database: ") + f"{e}\n" +
                                         JalDB.tr("Do you want to continue without it?"),
                                         QMessageBox.Yes, QMessageBox.No) == QMessageBox.Yes
        return True

    # updates current db schema to the latest available with help of scripts in 'updates' folder
    def update_db_schema(self) -> JalDBError:
        if QMessageBox().warning(None, QApplication.translate('DB', "Database format is outdated"),
                                 QApplication.translate('DB', "Do you agree to upgrade your data to newer format?"),
                                 QMessageBox.Yes, QMessageBox.No) == QMessageBox.No:
            return JalDBError(JalDBError.OutdatedDbSchema)
        db = self.connection()
        version = self._read("SELECT value FROM settings WHERE name='SchemaVersion'")
        try:
            schema_version = int(version)
        except (TypeError, ValueError):
            return JalDBError(JalDBError.DbInitFailure, details=f"(db schema: {version})")
        # One copy per version: a repeated attempt can't push out the copy of the version it started from
        if not self.copy_before_change("v", str(schema_version)):
            return JalDBError(JalDBError.OutdatedDbSchema)
        for step in range(schema_version, Setup.DB_REQUIRED_VERSION):
            delta_file = self.get_app_path() + Setup.UPDATES_PATH + os.sep + Setup.UPDATE_PREFIX + f"{step + 1}.sql"
            logging.info(f"Applying delta schema {step}->{step + 1} from {delta_file}")
            error = self.run_sql_script(delta_file)
            if error.code != JalDBError.NoError:
                db.close()
                return error
            # Right here and not after the loop: the declaration is a single row, so the next delta would
            # overwrite it, and the application must not be live against half-converted rows.
            error = self._run_update_script()
            if error.code != JalDBError.NoError:
                db.close()
                return error
        self.enable_sync()
        self.enable_fk(True)
        return JalDBError(JalDBError.NoError)

    # Does everything inside the 'with' block or, if it raises, nothing of it; the exception goes on to the caller
    @contextmanager
    def transaction(self):
        self.start_transaction()
        try:
            yield
        except BaseException:
            self.rollback_transaction()
            raise
        self.commit_transaction()

    # Opens an explicit transaction; commits of regular queries are suppressed until commit/rollback_transaction().
    # Calls nest: an inner level is an SQLite savepoint deciding only its own edits; each start needs one decision.
    def start_transaction(self):
        if JalDB._transaction_depth:
            self._savepoint("SAVEPOINT", JalDB._transaction_depth)
        elif not self.connection().transaction():
            raise JalQueryError(f"Failed to start transaction: '{self.connection().lastError().text()}'")
        JalDB._transaction_depth += 1

    def commit_transaction(self):
        if not JalDB._transaction_depth:
            logging.warning("Commit requested with no transaction open")
            return
        JalDB._transaction_depth -= 1
        if JalDB._transaction_depth:
            self._savepoint("RELEASE", JalDB._transaction_depth)
        elif not self.connection().commit():
            error_text = self.connection().lastError().text()
            self.connection().rollback()   # a refused commit leaves the transaction open
            self.invalidate_cache()
            raise JalQueryError(f"Failed to commit transaction: '{error_text}'")

    def rollback_transaction(self):
        if not JalDB._transaction_depth:
            logging.warning("Rollback requested with no transaction open")
        else:
            JalDB._transaction_depth -= 1
            if JalDB._transaction_depth:
                self._savepoint("ROLLBACK TO", JalDB._transaction_depth)
                self._savepoint("RELEASE", JalDB._transaction_depth)   # ROLLBACK TO leaves the savepoint open
            elif not self.connection().rollback():
                logging.warning(f"Failed to rollback transaction: '{self.connection().lastError().text()}'")
        self.invalidate_cache()   # a cache may hold rows that were rolled back

    @classmethod
    def in_transaction(cls) -> bool:
        return JalDB._transaction_depth > 0

    def _savepoint(self, command: str, level: int):
        query = QSqlQuery(self.connection())
        if not query.exec(f"{command} jal_level_{level}"):
            raise JalQueryError(f"Failed to {command} jal_level_{level}: '{query.lastError().text()}'")

    def commit(self):
        if not JalDB._transaction_depth:
            self.connection().commit()

    # This method creates a db record in 'table' name that describes relevant operation.
    # 'data' is a dict that contains operation data and dict 'fields' describes it having
    # 'mandatory'=True if this piece must be present, 'validation'=True if it is used to check if operation is
    # present in database already (and 'default' is used for this check if no value provided in 'data')
    # 'duplicate_before' bounds that check - see locate_operation()
    # 'otype' names the kind of operation being stored.
    def create_operation(self, table_name, fields, data, duplicate_before=None, otype=None):
        self.validate_operation_data(table_name, fields, data)
        oid = self.locate_operation(table_name, fields, data, duplicate_before)
        if oid:
            self.log_duplicate(table_name, data)
            # A child that may ARRIVE LATER is still stored.
            children = [x for x in fields if fields[x].get('children') and fields[x].get('append_on_duplicate')]
        else:
            oid = self.insert_operation(table_name, fields, data, otype)
            self._count_operation(table_name, 0)
            children = [x for x in fields if fields[x].get('children')]
        for child in children:
            for item in data.get(child, []):
                item[fields[child]['child_pid']] = oid
                if fields[child].get('child_index'):   # what orders the children of one parent - never given by the caller
                    item[fields[child]['child_index']] = \
                        self._next_child_index(fields[child]['child_table'], fields[child]['child_pid'],
                                               oid, fields[child]['child_index'])
                # No bound for the children: they are keyed by the parent id, so an existing child row of another
                # parent can't be mistaken for one of these.
                # And no 'otype': a child is not an operation and gets no row in the root
                self.create_operation(fields[child]['child_table'], fields[child]['child_fields'], item)
        return oid

    @staticmethod
    def log_duplicate(table_name, data):
        logging.warning(JalDB.tr("Operation already present in db and was skipped: ") + f"{table_name}, {data}")
        JalDB._count_operation(table_name, 1)

    # Counts a stored (0) or a skipped (1) record of 'table_name' while an import keeps a tally
    @staticmethod
    def _count_operation(table_name, outcome):
        if JalDB._operation_tally is not None:
            JalDB._operation_tally.setdefault(table_name, [0, 0])[outcome] += 1

    # The next free ordering value among the children of one parent, so that a child appended later sits after the
    # ones stored before it and no two of them share a place.
    def _next_child_index(self, table_name, pid_field, oid, index_field) -> int:
        return int(self._read(f"SELECT COALESCE(MAX({index_field}), -1) + 1 FROM {table_name} WHERE {pid_field}=:oid",
                              [(":oid", oid)]))

    # Verify that 'data' contains no more fields than described in 'fields'
    # Next it checks that 'data' has all fields described with 'mandatory'=True in 'fields'
    # and that a list of children marked 'non_empty' holds at least one of them.
    # Every value is brought to the 'type' of its field in place - see typed_value()
    def validate_operation_data(self, table_name, fields, data):
        if 'id' in data:
            data.pop('id')
        delta = set(data.keys()) - set(fields.keys())
        if len(delta):
            raise ValueError(f"Extra field(s) {delta} in {data} for table {table_name}")
        for field in fields:
            if fields[field]['mandatory'] and field not in data:
                raise KeyError(f"Mandatory field '{field}' for table '{table_name}' is missing in {data}")
            if fields[field].get('non_empty') and not data.get(field):
                raise ValueError(f"Field '{field}' for table '{table_name}' is empty in {data}")
            if field not in data or fields[field].get('children'):
                continue
            try:
                data[field] = self.typed_value(fields[field]['type'], data[field], fields[field]['mandatory'])
            except ValueError as e:
                raise ValueError(f"Field '{field}' for table '{table_name}': {e} in {data}")

    # Returns 'value' as 'kind' (int, bool, str or Decimal) or raises ValueError.
    # An amount becomes Decimal whatever it came as, so that _exec() stores it in the canonical spelling that
    # locate_operation() compares as text. None, and '' for an amount, are "no value" and pass where not mandatory.
    @staticmethod
    def typed_value(kind, value, mandatory: bool = True):
        if value is None or (kind is Decimal and value == ''):
            if mandatory:
                raise ValueError("a value is missing")
            return value
        if kind is Decimal:
            amount = None
            if isinstance(value, Decimal):
                amount = value
            elif isinstance(value, (numbers.Integral, float, str)) and not isinstance(value, bool):
                try:
                    amount = Decimal(str(value))   # through str: Decimal(float) would keep the binary expansion
                except InvalidOperation:
                    pass
            if amount is None or not amount.is_finite():
                raise ValueError(f"{type(value).__name__} '{value}' is not an amount")
            return amount
        if isinstance(value, numbers.Integral):   # also a numpy integer from pandas
            if kind is int:
                return int(value)
            if kind is bool and value in (0, 1):
                return bool(value)
            if kind is str and not isinstance(value, bool):
                return str(value)
        if kind is str and isinstance(value, str):
            return value
        raise ValueError(f"{type(value).__name__} '{value}' is not {kind.__name__}")

    # Returns oid if given operation is present in 'table_name' already and 0 if not
    # Check happens based on field values that marked with 'validation'=True in 'fields' dict
    #
    # 'duplicate_before' is the highest oid that may answer the question. Without it the search covers the whole
    # table, which asks "does an identical row exist anywhere" - and that is the wrong question for an importer: a
    # row it wrote itself a moment ago is not a duplicate but the SECOND MOVEMENT of a transaction that moved the
    # asset twice (a multisend paying two addresses, or a contract paying one address twice - see the comment in
    # Statement._import_transfers). Bounded to the operations that were stored BEFORE the import started, the check
    # recognizes a re-import and nothing else, which is all it was ever meant to do. The bound is the same one
    # Transfer.find_by_movement() and Transfer.find_pending_counterpart() take, for the same reason.
    # Callers that pass nothing keep the unbounded behaviour - a statement that can't identify a movement of its own
    # has this check as its only guard against re-import.
    def locate_operation(self, table_name, fields, data, duplicate_before=None) -> int:
        query_text = f"SELECT oid FROM {table_name} WHERE "
        params = []
        validation_fields = [x for x in fields if 'validation' in fields[x] and fields[x]['validation']]
        if not validation_fields:
            return 0
        for field in validation_fields:
            if field not in data:
                if 'default' in fields[field]:
                    data[field] = fields[field]['default']   # set to default value
                else:
                    raise KeyError(f"Mandatory field '{field}' for table '{table_name}' is missing in {data} and have no default value")
            if fields[field].get('ignored_with') and data.get(fields[field]['ignored_with']) is not None:
                continue   # not part of the identity of a row that holds a value in the field it names
            if data[field] is None:
                query_text += f"{field} IS NULL AND "
            elif fields[field].get('matches_empty') and data[field] != '':
                # A row stored before the importer learned to record this identifier carries none, and it is the same
                # operation all the same - every other field says so. Without this the identifier alone would make a
                # re-import store a second copy of everything that predates it. It is one-way: a row that HAS an
                # identifier is never answered by an operation that carries a different one.
                query_text += f"({field} = :{field} OR {field} = '') AND "
                params.append((f":{field}", data[field]))
            else:
                query_text += f"{field} = :{field} AND "
                params.append((f":{field}", data[field]))
        query_text = query_text[:-len(" AND ")]   # cut extra tail
        if duplicate_before is not None:
            query_text += " AND oid<=:duplicate_before"
            params.append((":duplicate_before", duplicate_before))
        oid = self._read(query_text, params)
        if oid:
            return int(oid)
        return 0

    # Registers a new operation of type 'otype' in the root table and returns the id it was given.
    # It does NOT commit: the allocation belongs to whatever transaction its caller has open, and an operation and
    # its root row have to be written together or not at all.
    def allocate_operation_id(self, otype: int) -> int:
        query = self._exec("INSERT INTO operations (otype) VALUES (:otype)", [(":otype", otype)])
        return query.lastInsertId()

    # Method stores given operation in the database 'table_name'.
    # Returns 'id' of inserted operation.
    # With 'otype' given the row is an operation and its id comes from the root; without it the row is a child of
    # one and keeps its own table's numbering.
    def insert_operation(self, table_name, fields, data, otype=None) -> int:
        query_text = f"INSERT INTO {table_name} ("
        params = []
        values_text = "VALUES ("
        if otype is not None:
            oid = self.allocate_operation_id(otype)
            query_text += "oid, "
            values_text += ":oid, "
            params.append((":oid", oid))
        for field in fields:
            if 'children' in fields[field] and fields[field]['children']:
                continue   # Skip children for separate processing by create_operation()
            if field in data:
                query_text += f"{field}, "
                values_text += f":{field}, "
                params.append((f":{field}", data[field]))   # Decimal is converted where every query binds, in _exec()
        query_text = query_text[:-2] + ") " + values_text[:-2] + ")"
        query = self._exec(query_text, params, commit=True)
        return query.lastInsertId()


# -------------------------------------------------------------------------------------------------------------------
# Subclassing to hide db connection details
class JalModel(QSqlTableModel, JalDB):
    def __init__(self, parent, table_name):
        super().__init__(parent=parent, db=self.connection())
        self.setTable(table_name)
        self._table = table_name

    # Returns value of 'field_name' where 'key_field' is equal to 'search_value'.
    # The value is taken with a query of its own and not by filtering the model itself: a model may be the one a
    # widget is currently showing (DbLookupComboBox reads its key this way), and re-selecting it under the widget
    # resets the row the widget has selected - which then reads back as the first row of the table.
    def get_value(self, field_name: str, key_field: str, search_value: Union[int, str]) -> str:
        if ' ' in field_name or ' ' in key_field:
            return ''
        value = self._read(f"SELECT {field_name} FROM {self._table} WHERE {key_field}=:search_value",
                           [(":search_value", search_value)])
        return '' if value is None else value
