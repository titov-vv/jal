import os
import sys
import logging
import traceback
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from PySide6.QtCore import Signal, Slot, QObject, QDate
from PySide6.QtWidgets import QDialog, QMessageBox, QApplication
from jal import __version__
from jal.constants import BookAccount, Setup, SymbolId, PredefinedAsset
from jal.db.helpers import format_decimal
from jal.db.db import JalDB
from jal.db.account import JalAccount
from jal.db.lots import LedgerLotStore, LotEngine
from jal.db.portfolio import PortfolioLots
from jal.db.asset import JalAsset
from jal.db.settings import JalSettings
from jal.db.operations import LedgerTransaction, LedgerError, LedgerAssetShortage
from jal.db.rebase_residue import RebaseResidue
from jal.db.clock import day_start
from jal.widgets.helpers import ts2dt, ts2d, set_date_formats
from jal.ui.ui_rebuild_window import Ui_ReBuildDialog


# ----------------------------------------------------------------------------------------------------------------------
# Class to display window with ledger rebuild configuration options
class RebuildDialog(QDialog):
    # Range of operations to rebuild, as it is stored in the settings
    SETTINGS_KEY = "RebuildLedgerRange"
    RANGE_ALL = 0
    RANGE_FRONTIER = 1
    RANGE_DATE = 2

    def __init__(self, parent, frontier):
        super().__init__(parent)
        self.ui = Ui_ReBuildDialog()
        self.ui.setupUi(self)
        set_date_formats(self)

        self._range_buttons = {self.RANGE_ALL: self.ui.AllRadioButton,
                               self.RANGE_FRONTIER: self.ui.LastRadioButton,
                               self.RANGE_DATE: self.ui.DateRadionButton}
        stored_range = JalSettings().getInt(self.SETTINGS_KEY, self.RANGE_FRONTIER)
        self._range_buttons.get(stored_range, self.ui.LastRadioButton).setChecked(True)
        self.frontier = frontier
        frontier_text = ts2d(frontier)
        self.ui.FrontierDateLabel.setText(frontier_text)
        self.ui.CustomDateEdit.setDate(QDate.currentDate())

        # center dialog with respect to parent window
        x = parent.x() + parent.width()/2 - self.width()/2
        y = parent.y() + parent.height()/2 - self.height()/2
        self.setGeometry(x, y, self.width(), self.height())

    def selectedRange(self) -> int:
        for value, button in self._range_buttons.items():
            if button.isChecked():
                return value
        return self.RANGE_ALL

    def accept(self):
        JalSettings().setValue(self.SETTINGS_KEY, self.selectedRange())
        super().accept()

    def getTimestamp(self):
        if self.ui.LastRadioButton.isChecked():
            return self.frontier
        elif self.ui.DateRadionButton.isChecked():
            return day_start(self.ui.CustomDateEdit.date())   # the day the user picked, as their own clock began it
        else:  # self.AllRadioButton.isChecked()
            return 0


# ===================================================================================================================
# Subclasses dictionary to store last amount/value for [book, account, asset]
# Differs from dictionary in a way that __getitem__() method uses DB-stored values for initialization
# Parameter 'timestamp' is used in tests only - in order to get a slice from ledger in past
class LedgerAmounts(dict, JalDB):
    def __init__(self, total_field=None, timestamp=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if total_field is None:
            raise ValueError("Uninitialized field in LedgerAmounts")
        if timestamp is None:
            self.__time_filter__ = ''
        else:
            self.__time_filter__ = f"AND timestamp <= {timestamp:d}"
        self.total_field = total_field

    def __getitem__(self, key):
        # predefined indices in key tuple
        BOOK = 0
        ACCOUNT = 1
        ASSET = 2

        try:
            return super().__getitem__(key)
        except KeyError:
            amount = self._read(f"SELECT {self.total_field} FROM ledger "
                                f"WHERE book_account = :book AND account_id = :account_id AND asset_id = :asset_id "
                                f"{self.__time_filter__} "
                                f"ORDER BY id DESC LIMIT 1",
                                [(":book", key[BOOK]), (":account_id", key[ACCOUNT]), (":asset_id", key[ASSET])])
            amount = Decimal(amount) if amount is not None else Decimal('0')
            super().__setitem__(key, amount)
            return amount


# ===================================================================================================================
class Ledger(QObject, JalDB):
    updated = Signal()
    show_progress = Signal(bool)     # Signal is emitted when ledger wants to start or stop display progress
    update_progress = Signal(float)  # Signal is emitted to report current % of execution
    SILENT_REBUILD_THRESHOLD = 1000
    MAX_ABSORBED_RESIDUES = 32       # Loop protection. A rebase residue is booked one per closing of a position, so a ledger may legitimately hold several.
    MAX_UNBALANCED_LISTED = 10       # Operations named in the log when a rebuilt ledger does not balance

    def __init__(self):
        super().__init__()
        self._cancelled = False
        self.amounts = LedgerAmounts("amount_acc")    # store last amount for [book, account, asset]
        self.values = LedgerAmounts("value_acc")      # together with corresponding value
        self.lots = LotEngine()                       # the lot matching every operation of the rebuild goes through
        # The LedgerError that ended the last rebuild, or None when it ran to the end. The message of it is logged
        # for the user either way; the exception itself is kept so that a caller who knows how to make the stop good
        # can act on what it carries (absorb_residues() below) instead of parsing the text back out.
        self.stopped_by = None

    # Returns timestamp of last operations that were calculated into ledger
    def getCurrentFrontier(self):
        current_frontier = self._read("SELECT ledger_frontier FROM frontier")
        if current_frontier == '':
            current_frontier = 0
        return current_frontier

    # Every operation's parts, each branch asked of the class that owns it and tagged with the rank that class
    # declares. This is what the 'operation_sequence' view used to be, and moving it here is what makes a new
    # operation type or a new part a code change instead of a migration.
    # The order is the domain rule and nothing raises when it comes out wrong - FIFO simply consumes the wrong lots
    # and the basis is silently off. 'seq' is NOT 'otype': a corporate action is processed BEFORE a trade and
    # before a transfer of the same second, so that a split resizes the lots before a sale consumes them.
    @classmethod
    def _sequence_population(cls) -> str:
        branches = [f"SELECT {x.LedgerRank} AS seq, m.* FROM ({x.sequence_parts()}) AS m"
                    for x in LedgerTransaction.operation_classes()]
        return ("SELECT oid, opart, timestamp, account_id FROM (" + " UNION ALL ".join(branches) + ") "
                "ORDER BY timestamp, seq, opart, oid")

    # True if there are no operations at all
    @classmethod
    def is_empty(cls) -> bool:
        return cls._read("SELECT seq_no FROM ledger_sequence LIMIT 1") is None

    # Rebuilds 'ledger_sequence' from scratch. False when an operation has no row in 'operations': the foreign
    # key refuses it, and a rebuild over an empty sequence would zero the whole ledger in silence.
    @classmethod
    def refresh_sequence(cls) -> bool:
        _ = cls._exec("DELETE FROM ledger_sequence")
        return cls._exec("INSERT INTO ledger_sequence (operation_id, opart, timestamp, account_id) "
                         + cls._sequence_population()) is not None

    # A database can arrive without a sequence - a schema upgrade, a re-clocked file, a rebuild the user declined -
    # and until one is built no operation is listed at all.
    def refresh_sequence_if_missing(self):
        if JalSettings().getInt('RebuildDB') == 1 or self.is_empty():
            self.refresh_sequence()

    @classmethod
    def get_operations_sequence(cls, begin: int, end: int, account_id: int = 0) -> list:
        sequence = []
        query_text = "SELECT o.otype, s.operation_id AS oid, s.opart, s.timestamp, s.account_id " \
                     "FROM ledger_sequence AS s JOIN operations AS o ON o.id=s.operation_id " \
                     "WHERE s.timestamp>=:begin AND s.timestamp<=:end"
        params = [(":begin", begin), (":end", end)]
        if account_id:
            query_text += " AND s.account_id=:account"
            params += [(":account", account_id)]
        query = cls._exec(query_text + " ORDER BY s.seq_no", params, forward_only=True)
        while query.next():
            sequence.append(cls._read_record(query, named=True))
        return sequence

    @classmethod
    # Names an operation refers to without showing them - its assets (name, symbols, ISIN; not currencies), peer,
    # categories, tags and income/spending notes - as {operation id: lower-case text} for the given time range
    def get_search_names(cls, begin: int, end: int) -> dict:
        names = {}
        not_money = f"a.type_id!={PredefinedAsset.Money}"
        for table, sql in (('asset', f"SELECT id, full_name FROM assets a WHERE {not_money}"),
                           ('asset', "SELECT s.asset_id, s.symbol FROM asset_symbol s "
                                     f"JOIN assets a ON a.id=s.asset_id WHERE {not_money}"),
                           ('asset', "SELECT s.asset_id, i.id_value FROM symbol_ids i "
                                     "JOIN asset_symbol s ON s.id=i.symbol_id JOIN assets a ON a.id=s.asset_id "
                                     f"WHERE i.id_type={SymbolId.ISIN} AND {not_money}"),
                           ('peer', "SELECT id, name FROM agents"),
                           ('category', "SELECT id, name FROM categories"),
                           ('tag', "SELECT id, tag FROM tags")):
            query = cls._exec(sql, forward_only=True)
            while query.next():
                item_id, name = cls._read_record(query)
                names.setdefault((table, item_id), []).append(name)
        operations = defaultdict(set)
        query = cls._exec("SELECT DISTINCT oid, asset_id, peer_id, category_id, tag_id FROM ledger "
                          "WHERE timestamp>=:begin AND timestamp<=:end", [(":begin", begin), (":end", end)],
                          forward_only=True)
        while query.next():
            oid, *ids = cls._read_record(query)
            operations[oid].update(x for x in zip(('asset', 'peer', 'category', 'tag'), ids) if x[1])
        notes = defaultdict(list)
        query = cls._exec("SELECT a.oid, a.note FROM actions a WHERE a.timestamp>=:begin AND a.timestamp<=:end "
                          "UNION ALL SELECT a.oid, d.note FROM action_details d JOIN actions a ON a.oid=d.pid "
                          "WHERE a.timestamp>=:begin AND a.timestamp<=:end",
                          [(":begin", begin), (":end", end)], forward_only=True)
        while query.next():
            oid, note = cls._read_record(query)
            if note and oid in operations:
                notes[oid].append(note)
        return {oid: "\n".join([name for key in keys for name in names.get(key, [])] + notes[oid]).casefold()
                for oid, keys in operations.items()}

    @classmethod
    # Returns a list of [otype, oid, opart, timestamp, account_id, amount] ordered by timestamp
    # collected from 'ledger' table with given WHERE statement set as condition and parameters
    def _get_operations_by_filter(cls, condition, parameters) -> list:
        operations = []
        query = cls._exec(
            f"SELECT otype, oid, opart, timestamp, account_id, amount, category_id, tag_id, peer_id FROM ledger "
            f"{condition} ORDER BY timestamp", parameters, forward_only=True)
        while query.next():
            operations.append(cls._read_record(query, named=True))
        return operations

    @classmethod
    # Return a list of [otype, oid, subtype, timestamp, account_id] of operations that have peer_id involved
    def get_operations_by_peer(cls, begin: int, end: int, peer_id: int) -> list:
        condition = "WHERE peer_id=:peer AND timestamp>=:begin AND timestamp<=:end"
        parameters = [(":begin", begin), (":end", end), (":peer", peer_id)]
        return cls._get_operations_by_filter(condition, parameters)

    @classmethod
    # Return a list of [otype, oid, subtype, timestamp, account_id] of operations that have category_id involved,
    # or any category below it if subcategories is True
    def get_operations_by_category(cls, begin: int, end: int, category_id: int, subcategories: bool = False) -> list:
        categories = "=:category"
        if subcategories:
            categories = (" IN (WITH RECURSIVE tree(id) AS (SELECT :category UNION "
                          "SELECT c.id FROM categories c JOIN tree t ON c.pid=t.id) SELECT id FROM tree)")
        condition = f"WHERE category_id{categories} AND timestamp>=:begin AND timestamp<=:end"
        parameters = [(":begin", begin), (":end", end), (":category", category_id)]
        return cls._get_operations_by_filter(condition, parameters)

    @classmethod
    # Return a list of [otype, oid, subtype, timestamp, account_id] of operations that have tag_id involved
    def get_operations_by_tag(cls, begin: int, end: int, tag_id: int) -> list:
        condition = "WHERE tag_id=:tag AND timestamp>=:begin AND timestamp<=:end"
        parameters = [(":begin", begin), (":end", end), (":tag", tag_id)]
        return cls._get_operations_by_filter(condition, parameters)

    # Add one more transaction to 'book' of ledger.
    # Parameters:
    # operation - ledger operation that is being processed
    # book - ledger accounting book that is being modified by operation
    # amount - money or asset amount that is being processed
    # part - identifier of operation part, specific for each operation type and may have different meaning (0 is default value)
    # If book is Assets and value is not None then amount contains Asset Quantity and Value contains amount
    #    of money in current account currency. Otherwise, Amount contains only money value.
    # Returns non-zero value if accumulated_value differs from 0.0 when accumulated account is 0.0
    def appendTransaction(self, operation, book, amount, part=0, asset_id=None, value=None, category=None, peer=None, tag=None) -> Decimal:
        rounding_error = Decimal('0')
        if book == BookAccount.Assets and asset_id is None:
            raise ValueError(self.tr("No asset defined for: ") + f"{operation.dump()}")
        account = JalAccount(operation.account_id())
        if asset_id is None:
            asset_id = account.currency()
        if (book == BookAccount.Costs or book == BookAccount.Incomes) and category is None:
            raise ValueError(self.tr("No category set for: ") + f"{operation.dump()}")
        if (book == BookAccount.Costs or book == BookAccount.Incomes) and peer is None:
            raise ValueError(self.tr("No peer set for: ") + f"{operation.dump()}")
        tag = tag if tag else None  # Get rid of possible empty values
        # Round values according to account decimal precision
        precision = account.precision()
        amount = round(amount, precision)
        value = Decimal('0') if value is None else round(value, precision)
        self.amounts[(book, operation.account_id(), asset_id)] += amount
        self.values[(book, operation.account_id(), asset_id)] += value
        if (abs(amount) + abs(value)) == Decimal('0'):
            return rounding_error  # we have zero amount - no reason to put it into ledger (return 0.0)
        if (book == BookAccount.Assets) and \
                (self.amounts[(book, operation.account_id(), asset_id)] == Decimal('0')) and \
                (self.values[(book, operation.account_id(), asset_id)] != Decimal('0')):
            rounding_error = Decimal('0') - self.values[(book, operation.account_id(), asset_id)]
            self.values[(book, operation.account_id(), asset_id)] += rounding_error
            value += rounding_error   # the row carries what moved its accumulator
        _ = self._exec("INSERT INTO ledger (timestamp, otype, oid, opart, book_account, asset_id, "
                       "account_id, amount, value, amount_acc, value_acc, peer_id, category_id, tag_id) "
                       "VALUES(:timestamp, :otype, :oid, :opart, :book, :asset_id, :account_id, "
                       ":amount, :value, :amount_acc, :value_acc, :peer_id, :category_id, :tag_id)",
                       [(":timestamp", operation.timestamp()), (":otype", operation.type()),
                        (":oid", operation.oid()), (":opart", part), (":book", book), (":asset_id", asset_id),
                        (":account_id", operation.account_id()),
                        (":amount", format_decimal(amount)), (":value", format_decimal(value)),
                        (":amount_acc", format_decimal(self.amounts[(book, operation.account_id(), asset_id)])),
                        (":value_acc", format_decimal(self.values[(book, operation.account_id(), asset_id)])),
                        (":peer_id", peer), (":category_id", category), (":tag_id", tag)], reuse=True)
        return rounding_error

    # Returns Amount measured in current account currency or asset that 'book' has at current ledger frontier
    def getAmount(self, book, account_id, asset_id=None):
        if asset_id is None:
            asset_id = JalAccount(account_id).currency()
        return self.amounts[(book, account_id, asset_id)]

    def takeCredit(self, operation, account_id, operation_amount):
        money_available = self.getAmount(BookAccount.Money, account_id)
        credit = Decimal('0')
        if money_available < operation_amount:
            credit = operation_amount - money_available
            self.appendTransaction(operation, BookAccount.Liabilities, -credit)
        return credit

    def returnCredit(self, operation, account_id, operation_amount):
        current_credit_value = -self.getAmount(BookAccount.Liabilities, account_id)
        debit = Decimal('0')
        if current_credit_value > Decimal('0'):
            if current_credit_value >= operation_amount:
                debit = operation_amount
            else:
                debit = current_credit_value
        if debit > Decimal('0'):
            self.appendTransaction(operation, BookAccount.Liabilities, debit)
        return debit

    # Rebuild transaction sequence and recalculate all amounts
    # timestamp:
    # -1 - re-build from last valid operation (from ledger frontier)
    #      will asks for confirmation if we have more than SILENT_REBUILD_THRESHOLD operations require rebuild
    # 0 - re-build from scratch
    # any - re-build all operations after given timestamp
    def rebuild(self, from_timestamp=-1):
        self._cancelled = False
        self.stopped_by = None
        exception_happened = False
        crashed = False           # an unexpected exception: the rebuild is rolled back
        incomplete_reason = ''    # Set if the rebuild stopped for a recoverable reason (see LedgerError below)
        last_timestamp = 0
        self.amounts.clear()
        self.values.clear()
        self.lots.forget()
        PortfolioLots.forget()
        # First, build the sequence of operations (it takes <<1 sec, so it is fine here). Nothing is deleted yet,
        # so a sequence that can't be built leaves the existing ledger as it was.
        if not self.refresh_sequence():
            logging.error(self.tr("Processing order can't be built, ledger is left untouched"))
            return
        if from_timestamp >= 0:
            frontier = from_timestamp
            operations_count = self._read("SELECT COUNT(*) FROM ledger_sequence WHERE timestamp >= :frontier",
                                          [(":frontier", frontier)])
        else:
            frontier = self.getCurrentFrontier()
            operations_count = self._read("SELECT COUNT(*) FROM ledger_sequence WHERE timestamp >= :frontier",
                                          [(":frontier", frontier)])
            if operations_count > self.SILENT_REBUILD_THRESHOLD:
                if QMessageBox().warning(None, self.tr("Confirmation"), f"{operations_count}" +
                                         self.tr(" operations require rebuild. Do you want to do it right now?"),
                                         QMessageBox.Yes, QMessageBox.No) == QMessageBox.No:
                    JalSettings().setValue('RebuildDB', 1)
                    return
        if operations_count == 0:
            logging.info(self.tr("Ledger is empty"))
            return
        self.show_progress.emit(True)
        logging.info(self.tr("Re-building ledger since: ") + f"{ts2dt(frontier)}")
        start_time = datetime.now()
        self.start_transaction()   # inside an editor's transaction it is a savepoint: the editor decides the rest
        self.start_statement_reuse()
        try:
            LedgerLotStore().wipe_from(frontier)
            _ = self._exec("DELETE FROM ledger WHERE timestamp >= :frontier", [(":frontier", frontier)])
            _ = self._exec("DELETE FROM ledger_totals WHERE timestamp >= :frontier", [(":frontier", frontier)])
            try:
                # 'seq_no' is the processing order itself, assigned when the rows were stored above
                query = self._exec("SELECT o.otype, s.operation_id AS oid, s.opart, s.timestamp, s.account_id "
                                   "FROM ledger_sequence AS s JOIN operations AS o ON o.id=s.operation_id "
                                   "WHERE s.timestamp >= :frontier ORDER BY s.seq_no", [(":frontier", frontier)])
                while query.next():
                    data = self._read_record(query, named=True)
                    last_timestamp = data['timestamp']
                    operation = LedgerTransaction().get_operation(data['otype'], data['oid'], data['opart'])
                    operation.processLedger(self)
                    self.update_progress.emit(100.0 * query.at() / operations_count)
                    QApplication.processEvents()
                    if self._cancelled:
                        exception_happened = True
                        logging.warning(self.tr("Interrupted by user"))
                        break
            except LedgerError as e:
                # An expected stop: the data is sound but something the ledger needs isn't there yet (a quote to value
                # an operation, a setting that isn't filled in, ...). The ledger simply ends earlier than it might, so
                # the user gets the reason and what to do about it - not a traceback of a crash.
                self.stopped_by = e
                if "pytest" in sys.modules:  # Throw exception if we are in test mode or handle it if we are live
                    raise e
                incomplete_reason = str(e)
            except Exception as e:
                crashed = exception_happened = True
                if "pytest" in sys.modules:  # Throw exception if we are in test mode or handle it if we are live
                    raise e
                logging.error(f"{traceback.format_exc()}")  # Full log for anything unexpected
            finally:
                self.show_progress.emit(False)
            if not crashed:
                # Fill ledger totals values
                # NOFIXME: Table 'ledger_totals' may be replaced by a view. But it will impact performance heavily as
                # this view won't have indices for optimal performance
                _ = self._exec(
                    "INSERT INTO ledger_totals"
                    "(otype, oid, timestamp, book_account, asset_id, account_id, amount_acc, value_acc) "
                    "SELECT otype, oid, timestamp, book_account, asset_id, account_id, amount_acc, value_acc "
                    "FROM ledger "
                    "WHERE id IN (SELECT MAX(id) FROM ledger WHERE timestamp >= :frontier "
                    "GROUP BY otype, oid, book_account, account_id, asset_id)", [(":frontier", frontier)])
                JalSettings().setValue('RebuildDB', 0)
        except LedgerError:   # re-raised in test mode only; it keeps what was written
            raise
        except BaseException:
            crashed = True
            raise
        finally:   # a crash is rolled back, a LedgerError or a cancel keeps what was written
            self.stop_statement_reuse()
            self.lots.forget()
            if crashed:
                self.rollback_transaction()
                self.amounts.clear()
                self.values.clear()
                PortfolioLots.forget()
            else:
                self.commit_transaction()
        if crashed:
            logging.error(self.tr("Exception happened. Ledger was left as it was before the rebuild. "
                                  "Please correct errors listed in log"))
        elif exception_happened:
            logging.error(self.tr("Exception happened. Ledger is incomplete. Please correct errors listed in log"))
        elif incomplete_reason:
            # A warning and not an error - the ledger is incomplete but nothing went wrong and the user has a way
            # to finish it, so it is reported in the gentler colour of the log viewer and status bar
            logging.warning(self.tr("Ledger is incomplete, it stopped at ") + f"{ts2dt(last_timestamp)}: "
                            + incomplete_reason)
        else:
            logging.info(self.tr("Ledger is complete. Elapsed time: ") + f"{datetime.now() - start_time}" +
                         self.tr(", new frontier: ") + f"{ts2dt(last_timestamp)}")
            self.report_position_mismatches()
            self.report_unbalanced_operations(frontier)

        self.updated.emit()

    # Every ledger posting is rounded to the precision of its account (see appendTransaction) while an open lot keeps
    # all the digits it has, so a position held on an account whose precision is smaller than its asset really uses
    # ends up described by two different numbers. Nothing shows it while the position is held - it surfaces on the
    # disposal that closes it, which either comes up short and stops the whole rebuild or leaves a dust lot that no
    # future operation can consume. It is reported here, where every position is up to date, and only when the gap is
    # bigger than what the FIFO matching absorbs (Setup.LOT_QTY_TOLERANCE): that is exactly the gap a future disposal
    # would NOT pass over silently.
    def report_position_mismatches(self):
        lots = defaultdict(Decimal)
        # Summed in Python because the amounts are decimals kept as TEXT and SQL SUM() would coerce them to float.
        for account_id, asset_id, qty in LedgerLotStore().slices():
            lots[(account_id, asset_id)] += qty
        query = self._exec("SELECT account_id, asset_id, amount_acc FROM ledger WHERE book_account=:assets "
                           "AND id IN (SELECT MAX(id) FROM ledger WHERE book_account=:assets "
                           "GROUP BY account_id, asset_id)", [(":assets", BookAccount.Assets)])
        while query.next():
            account_id, asset_id, amount = self._read_record(query, cast=[int, int, Decimal])
            held = lots[(account_id, asset_id)]
            if abs(held - amount) <= LotEngine.tolerance(amount):
                continue
            account = JalAccount(account_id)
            logging.warning(self.tr("Open lots don't add up to the position, check the account precision: ")
                            + f"{account.name()} - {JalAsset(asset_id).symbol()}: "
                            + f"{held} vs {amount}, precision {account.precision()}")

    # Every operation nets to zero per account currency over all books: money rows by amount, asset rows by value.
    # Checks each operation with a row since 'frontier', all of its rows included.
    def report_unbalanced_operations(self, frontier: int):
        sums = defaultdict(Decimal)
        dates = {}
        # Summed in Python because the amounts are decimals kept as TEXT and SQL SUM() would coerce them to float.
        query = self._exec("SELECT l.otype, l.oid, l.timestamp, l.book_account, l.asset_id, l.amount, l.value, "
                           "a.currency_id FROM ledger AS l JOIN accounts AS a ON a.id=l.account_id "
                           "WHERE l.oid IN (SELECT DISTINCT oid FROM ledger WHERE timestamp >= :frontier)",
                           [(":frontier", frontier)], forward_only=True)
        while query.next():
            otype, oid, timestamp, book, asset_id, amount, value, currency_id = self._read_record(query)
            carries_asset = book == BookAccount.Assets or (book == BookAccount.Transfers and asset_id != currency_id)
            sums[(otype, oid, currency_id)] += Decimal(value if carries_asset else amount)
            dates[oid] = min(timestamp, dates.get(oid, timestamp))
        unbalanced = sorted([(dates[oid], otype, oid, currency_id, total)
                             for (otype, oid, currency_id), total in sums.items() if total])
        operations = {}
        for timestamp, otype, oid, currency_id, total in unbalanced:
            if oid not in operations:
                part = self._read("SELECT opart FROM ledger_sequence WHERE operation_id=:oid ORDER BY seq_no LIMIT 1",
                                  [(":oid", oid)])
                operations[oid] = LedgerTransaction.get_operation(otype, oid, part if part else 0)
        lines = [f"{ts2dt(timestamp)} {operations[oid].name()} #{oid}, {total} {JalAsset(currency_id).symbol()}"
                 for timestamp, otype, oid, currency_id, total in unbalanced]
        for line in lines[:self.MAX_UNBALANCED_LISTED]:
            logging.warning(self.tr("Operation doesn't balance in the ledger: ") + line)
        if len(unbalanced) > self.MAX_UNBALANCED_LISTED:
            logging.warning(self.tr("More operations don't balance in the ledger: ")
                            + f"{len(unbalanced) - self.MAX_UNBALANCED_LISTED}")
        if unbalanced:
            self._save_balance_dump(lines, list(operations.values()))

    # Writes what an unbalanced operation is made of into a text file beside the database, for a bug report
    def _save_balance_dump(self, lines: list, operations: list):
        dump_name = os.path.dirname(JalSettings.path(JalSettings.PATH_DB_FILE)) + os.sep + Setup.LEDGER_DUMP + \
                    datetime.now().strftime("%y-%m-%d_%H-%M-%S") + ".txt"
        separator = "-" * 64 + "\n"
        books = {v: k for k, v in vars(BookAccount).items() if isinstance(v, int)}
        columns = "SELECT l.id, l.timestamp, l.opart, l.book_account, l.account_id, l.asset_id, l.amount, l.value, " \
                  "l.amount_acc, l.value_acc FROM ledger AS l "

        def rows(query) -> str:
            text = ''
            while query.next():
                row_id, timestamp, opart, book, account_id, asset_id, amount, value, amount_acc, value_acc = \
                    self._read_record(query)
                account = JalAccount(account_id)
                text += f"  #{row_id} {ts2dt(timestamp)} part {opart} {books.get(book, book)} '{account.name()}' " \
                        f"(precision {account.precision()}) {JalAsset(asset_id).symbol()}: amount {amount}, value {value}, " \
                        f"amount_acc {amount_acc}, value_acc {value_acc}\n"
            return text

        try:
            schema = self._read("SELECT value FROM settings WHERE name='SchemaVersion'")
            with open(dump_name, 'w', encoding='utf-8') as dump_file:
                dump_file.write(f"JAL ledger balance dump, {datetime.now().strftime('%y/%m/%d %H:%M:%S')}\n")
                dump_file.write(f"JAL {__version__}, schema {schema}\n" + separator)
                dump_file.write("Unbalanced:\n" + "\n".join(lines) + "\n")
                for operation in operations:
                    dump_file.write(separator + f"{operation.name()} #{operation.oid()}\n{operation.dump()}\n")
                    dump_file.write("Postings:\n" + rows(self._exec(
                        columns + "WHERE l.otype=:otype AND l.oid=:oid ORDER BY l.id",
                        [(":otype", operation.type()), (":oid", operation.oid())])))
                    # the position each posting found: the last row of its book, account and asset before the operation
                    dump_file.write("Before:\n" + rows(self._exec(
                        columns + "WHERE l.id IN (SELECT MAX(p.id) FROM ledger AS p JOIN ledger AS o "
                        "ON o.book_account=p.book_account AND o.account_id=p.account_id AND o.asset_id=p.asset_id "
                        "WHERE o.otype=:otype AND o.oid=:oid AND p.id < (SELECT MIN(id) FROM ledger "
                        "WHERE otype=:otype AND oid=:oid) GROUP BY p.book_account, p.account_id, p.asset_id) "
                        "ORDER BY l.id", [(":otype", operation.type()), (":oid", operation.oid())])))
            logging.warning(self.tr("Details of unbalanced operations are saved in ") + dump_name)
        except Exception as e:
            logging.error(self.tr("Failed to write ledger balance dump into: ") + dump_name + ": " + str(e))

    # Finishes a ledger that halted one crumb short of the withdrawal that closes a rebasing position - see
    # RebaseResidue for what is and isn't booked here. The pass drives the rebuild itself because the halt is the
    # only place the numbers exist: the ledger reports where it stopped and by how much, the residue is booked, and
    # the next rebuild resumes past it. A position opened and closed several times leaves one residue per closing,
    # so this repeats until the ledger completes, refuses or fails - never more times than there are conversions to
    # stop at. Returns how many residues were booked.
    # 'interrupted' is asked between the passes, each of which is a full rebuild, and tells that the caller was
    # stopped; a Stop pressed on the ledger itself is taken through on_cancel() and needs no callback.
    def absorb_residues(self, interrupted=None) -> int:
        absorbed = 0
        reconciler = RebaseResidue()
        for _ in range(self.MAX_ABSORBED_RESIDUES):
            try:
                self.rebuild()
            except LedgerError:
                pass          # under pytest rebuild() re-raises what it stopped on; 'stopped_by' is set either way
            except Exception as error:   # a failure here must not fail whatever asked for the rebuild
                logging.warning(self.tr("Rebase residue could not be checked: ") + f"{error}")
                return absorbed
            if self._cancelled or (interrupted is not None and interrupted()):
                logging.warning(self.tr("Absorption of rebase residues was interrupted by user"))
                return absorbed
            if not isinstance(self.stopped_by, LedgerAssetShortage):
                return absorbed   # the ledger is complete, or stopped on something this can't make good
            if not reconciler.absorb(self.stopped_by):
                return absorbed
            absorbed += 1
        logging.warning(self.tr("Too many rebase residues in a row - the ledger was left incomplete"))
        return absorbed

    def showRebuildDialog(self, parent):
        rebuild_dialog = RebuildDialog(parent, self.getCurrentFrontier())
        if rebuild_dialog.exec():
            self.rebuild(from_timestamp=rebuild_dialog.getTimestamp())

    @Slot()
    def on_cancel(self):
        self._cancelled = True
