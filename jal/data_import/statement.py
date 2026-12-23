import json
import os
import re
import logging
from datetime import datetime, timezone
from decimal import Decimal, localcontext
from copy import deepcopy
from collections import defaultdict
from typing import NamedTuple

from PySide6.QtCore import QObject
from jal import __version__
from jal.constants import Setup, AssetLocation, PredefinedAccountType, PredefinedAsset, PredefinedAgents, SymbolId, \
    TransferMark, AccountData, ImportIdentity
from jal.db.db import JalDB
from jal.db.clock import local_time, ZONE_SPAN
from jal.db.helpers import is_day_marker, remove_exponent, wall_clock_timestamp
from jal.db.settings import JalSettings
from jal.db.account import JalAccount, JalAccountCreator
from jal.db.asset import JalAsset, JalAssetCreator
from jal.db.symbol import JalSymbol
from jal.db.token_blacklist import normalize_address, JalTokenBlacklist
from jal.db.operations import LedgerTransaction, AssetPayment, AssetIncome, ChainAction, CorporateAction, \
    IncomeSpending, Trade, Transfer, Bridge, FeeKind
from jal.db.bridge_matcher import BridgeMatcher
from jal.db.lending_interest import split_welded_interest
from jal.db.transfer_settlement import TransferSettlement
from jal.net.moex import MOEX


# JAL Statement Format - internal JSON representation of a statement that parsers produce
# and Statement.import_into_db() consumes.
# Symbols are nested inside asset records (JSF.SYMBOLS is the per-asset list key) and carry
# their own identifiers (isin/reg_number/cusip), matching the DB layout where identifiers
# belong to symbols. Asset-wide attributes (expiry, principal) stay on the asset record.
class JSF:
    PERIOD = "period"
    ACCOUNTS = "accounts"
    ASSETS = "assets"
    SYMBOLS = "symbols"     # not a top-level section: the list of symbol records inside an asset record
    DB_IDS = "db_ids"       # optional: statement id -> jal db id matches per domain, consumed into the id map on load
    TRADES = "trades"
    TRANSFERS = "transfers"
    SWAPS = "swaps"
    BRIDGES = "bridges"     # each record is the SENDING leg of a cross-chain move (a pending half-bridge)
    CONVERSIONS = "conversions"   # basis-preserving same-account exchange (wrap, lending supply/withdraw, staking)
    CORP_ACTIONS = "corporate_actions"
    ASSET_PAYMENTS = "asset_payments"
    INCOME_SPENDING = "income_spending"

    ASSET_MONEY = "money"
    ASSET_STOCK = "stock"
    ASSET_ADR = "adr"
    ASSET_ETF = "etf"
    ASSET_BOND = "bond"
    ASSET_FUTURES = "futures"
    ASSET_OPTION = "option"
    ASSET_WARRANT = "warrant"
    ASSET_RIGHTS = "right"
    ASSET_CRYPTO = "crypto"
    ASSET_CFD = "cfd"
    ASSET_MLP = "mlp"
    ASSET_COMMODITY = "commodity"

    ACTION_MERGER = "merger"
    ACTION_SPLIT = "split"
    ACTION_SPINOFF = "spin-off"
    ACTION_SYMBOL_CHANGE = "symbol_change"
    ACTION_BOND_MATURITY = "bond_maturity"    # Isn't used in reality as will be put as ordinary sell operation
    ACTION_DELISTING = "delisting"
    ACTION_RIGHTS_ISSUE = "rights_issue"      # Not in use as doesn't create any financial consequences

    PAYMENT_DIVIDEND = "dividend"
    PAYMENT_INTEREST = "interest"
    PAYMENT_STOCK_DIVIDEND = "stock_dividend"
    PAYMENT_STOCK_VESTING = 'stock_vesting'
    PAYMENT_FEE = 'fee'
    PAYMENT_DEPOSITARY_FEE = 'depositary_fee'           # a depositary's charge for holding a receipt (an ADR fee)
    PAYMENT_POSITION_FINANCING = 'position_financing'   # the cost of keeping a position open (a CFD borrow fee)
    PAYMENT_TRANSACTION_TAX = 'transaction_tax'         # a tax on a trade charged apart from it, not linked to it
    PAYMENT_GAS_FEE = 'gas_fee'                 # gas burned by a transaction that moved nothing
    PAYMENT_STAKING_REWARD = 'staking_reward'   # coins received for staking
    PAYMENT_LENDING_INTEREST = 'lending_interest'   # interest a lending position paid in its receipt token
    PAYMENT_REWARD = 'reward'                   # coins received for anything else (referral/platform bonus, rebate)
    PAYMENT_DUST_ATTACK = 'dust_attack'         # unsolicited native-coin dust below the per-chain threshold
    PAYMENT_TOKEN_RENT = 'token_rent'            # native coin locked as the rent of a token account
    PAYMENT_TOKEN_RENT_RETURN = 'token_rent_return'   # ... and the same coin back when that account is closed

    # What a gas record says HAPPENED, when its producer knows. Optional: a record that names none keeps the
    # generic value, which is what a fetcher that can't tell the events apart yet produces.
    EVENT_AUTHORIZATION = 'authorization'          # a right was granted to a contract
    EVENT_FAILED = 'failed_transaction'            # it reverted, so the gas bought nothing
    EVENT_POSITION_COMMAND = 'position_command'    # a lifecycle command on a position - a cooldown, an unstake
    EVENT_NO_OP = 'no_op'                          # it did what it was asked, and that moved nothing
    EVENT_CONTRACT_CALL = 'contract_call'          # nothing finer is known

    def __init__(self):
        pass

    @staticmethod
    def convert_predefined_asset_type(asset_type):
        asset_types = {
            PredefinedAsset.Stock: JSF.ASSET_STOCK,
            PredefinedAsset.Bond: JSF.ASSET_BOND,
            PredefinedAsset.ETF: JSF.ASSET_ETF,
            PredefinedAsset.Derivative: JSF.ASSET_FUTURES,
            PredefinedAsset.Commodity: JSF.ASSET_COMMODITY
        }
        return asset_types[asset_type]


class Statement_ImportError(Exception):
    pass

# Possible statement module capabilities
class Statement_Capabilities:
    MULTIPLE_LOAD = 1


# A record that was recognized but not imported, see Statement._skip()
class SkippedRecord(NamedTuple):
    reason: str
    identifier: str
    timestamp: int
    details: str


# The questions an import asks the user, answered from preset values; jal.widgets.import_questions asks with dialogs.
# The presets never merge, rename or discard anything.
class ImportQuestions:
    def __init__(self):
        self.older_statement = True                              # go on with a statement older than the ledger
        self.same_security = False                               # a symbol change without FIGIs keeps two assets
        self.rename = False                                      # a stored asset keeps its name
        self.token_action = (Statement.TOKEN_CREATE_NEW, 0)      # an unmatched token becomes a new asset
        self.import_accounts = {}                                # {import identity: account id}, 0 if not there
        self.venue = AssetLocation.UNDEFINED                     # a record without a venue gets a new listing
        self.venue_fill = False                                  # a listing without a venue stays without one
        self.card_decisions = None                               # card rows: None cancels the import
        self.tax_payments = None                                 # taxes without a payment stay without one

    def ask_older_statement(self, title: str, text: str) -> bool:
        return self.older_statement

    def ask_same_security(self, title: str, text: str) -> bool:
        return self.same_security

    def ask_rename(self, title: str, text: str) -> bool:
        return self.rename

    # Returns (Statement.TOKEN_*, target asset id); 'options' are (asset id, label) pairs, the first 'suggested' ones
    # offered first, 'cross_chain' the ids among them already listed on another chain and 'occupied' those that
    # can't take the token at all
    def ask_token_action(self, name: str, ticker: str, chain: str, address: str, options: list, suggested: int,
                         cross_chain: set, occupied: set) -> tuple:
        return self.token_action

    def ask_import_account(self, identity: int, text: str, box: bool) -> int:
        return self.import_accounts.get(identity, 0)

    # Returns one of 'venues', or AssetLocation.UNDEFINED; 'names' has one more entry, the new listing
    def ask_venue(self, title: str, text: str, venues: list, names: list) -> int:
        return self.venue

    def ask_venue_fill(self, title: str, text: str) -> bool:
        return self.venue_fill

    # Returns one decision per row ({'import', 'peer', 'category', 'description'}), or None to cancel
    def ask_card_decisions(self, title: str, rows: list, proposal: list):
        return self.card_decisions

    # Returns the chosen payment id or None for each row ({'records', 'asset', 'reason'}), or None to cancel;
    # offers(row, {row: payment id}) gives the payments a row may take with the other rows placed so
    def ask_tax_payments(self, rows: list, offers):
        return self.tax_payments


# -----------------------------------------------------------------------------------------------------------------------
class Statement(QObject):   # derived from QObject to have proper string translation
    # How far a Russian broker's stated amount may sit from price * quantity before the price is re-derived from
    # the amount - used to distinguish a bond price from a percent of face, i.e. 100.57 against a 1005.70.
    RU_PRICE_TOLERANCE = Decimal('0.0001')
    PRICE_PRECISION = 28   # SIGNIFICANT digits of a derived price; stored prices are matched as text on re-import

    currency_substitutions = {}
    # Operation sections whose records reference symbols, see _operation_symbol_ids()
    _SYMBOL_SECTIONS = (JSF.TRANSFERS, JSF.SWAPS, JSF.BRIDGES, JSF.CONVERSIONS, JSF.ASSET_PAYMENTS, JSF.TRADES,
                        JSF.CORP_ACTIONS)
    # The zone whose wall clock this source's timestamps are readings of. It is a property of the SOURCE rather than of
    # the file, so every module states its own here and the reading is turned once, at the boundary, into the instant
    # JAL stores - see _moment() below.
    # An empty name means the source's zone isn't known and its digits are taken as UTC, which is what leaves an
    # undeclared source stored exactly where it always was.
    source_timezone = ''
    # The end-of-day stamps this source puts on an accounting day, on top of the ones every source shares (see
    # is_day_marker). They are not times of day and they belong to this source alone, so only the module that knows
    # the source can name them - and _moment() leaves what they stamp exactly as it was written.
    source_day_markers = ()
    # The asset fee types of a statement and the AssetPayment subtype each of them is stored as
    ASSET_FEE_TYPES = {JSF.PAYMENT_FEE: AssetPayment.AssetFee, JSF.PAYMENT_DEPOSITARY_FEE: AssetPayment.DepositaryFee,
                       JSF.PAYMENT_POSITION_FINANCING: AssetPayment.PositionFinancing,
                       JSF.PAYMENT_TRANSACTION_TAX: AssetPayment.TransactionTax}
    # True when a transfer of this statement is uniquely identified by the transaction it happened in, i.e. its
    # 'number' is a transaction hash. Only then may a transfer that is already in the database be recognized as the
    # same movement and skipped instead of stored again (see _transfer_already_imported).
    # It is off for a broker statement: 'number' there is a free-form reference the broker chose, and two genuinely
    # separate transfers of the same size on the same day may well carry the same one - dropping the second would
    # lose a real operation. A blockchain fetcher turns it on, a tx hash being the identity of the transaction.
    _transfers_are_unique_per_transaction = False
    # Outcomes of the cross-chain token prompt (see _resolve_cross_chain_token): merge into an existing asset,
    # create a brand-new asset, or discard (blacklist) the token.
    TOKEN_MERGE, TOKEN_CREATE_NEW, TOKEN_DISCARD = 1, 2, 3
    ID_KEYS = ['isin', 'reg_number', 'cusip', 'figi', 'conid']   # identifiers that symbol records may carry
    # FIGI is stored for any asset, but an asset is found by it only when the record has no other identifier
    MATCH_KEYS = ['isin', 'reg_number', 'cusip']
    _identifier_types = {'isin': SymbolId.ISIN, 'reg_number': SymbolId.REG_CODE, 'cusip': SymbolId.CUSIP,
                         'figi': SymbolId.FIGI, 'conid': SymbolId.CONID}
    _asset_types = {
        JSF.ASSET_MONEY: PredefinedAsset.Money,
        JSF.ASSET_STOCK: PredefinedAsset.Stock,
        JSF.ASSET_ADR: PredefinedAsset.Stock,
        JSF.ASSET_ETF: PredefinedAsset.ETF,
        JSF.ASSET_BOND: PredefinedAsset.Bond,
        JSF.ASSET_FUTURES: PredefinedAsset.Derivative,
        JSF.ASSET_OPTION: PredefinedAsset.Derivative,
        JSF.ASSET_WARRANT: PredefinedAsset.Derivative,
        JSF.ASSET_CFD: PredefinedAsset.Derivative,
        JSF.ASSET_CRYPTO: PredefinedAsset.Crypto,
        JSF.ASSET_MLP: PredefinedAsset.Stock
    }
    _corp_actions = {
        JSF.ACTION_MERGER: CorporateAction.Merger,
        JSF.ACTION_SPLIT: CorporateAction.Split,
        JSF.ACTION_SPINOFF: CorporateAction.SpinOff,
        JSF.ACTION_SYMBOL_CHANGE: CorporateAction.SymbolChange,
        JSF.ACTION_DELISTING: CorporateAction.Delisting
    }
    _sources = {
        'NYSE': AssetLocation.NYSE_EXCHANGE,
        'ARCA': AssetLocation.NYSE_EXCHANGE,
        'NASDAQ': AssetLocation.NASDAQ_EXCHANGE,
        'US': AssetLocation.NYSE_EXCHANGE,
        'TSE': AssetLocation.TMX_EXCHANGE,
        'SBF': AssetLocation.EURONEXT_EXCHANGE,
        'AMEX': AssetLocation.NYSE_EXCHANGE,
        'MOEX': AssetLocation.MOEX_EXCHANGE,
        'COIN': AssetLocation.ETH_BLOCKCHAIN,   # stub - crypto isn't really implemented yet
        'BVME': AssetLocation.MILAN_EXCHANGE,
        'BVME.ETF': AssetLocation.MILAN_EXCHANGE,
        'WSE': AssetLocation.WSE_EXCHANGE
    }

    def __init__(self):
        super().__init__()
        self._data = {}
        # Maps statement-local ids onto JAL db ids, per id domain. Filled by match_db_ids() for
        # elements that already exist in the db and by import_into_db() for newly created ones.
        # Statement data itself is never mutated by matching/import - a dump of self._data always
        # shows exactly what the producer built.
        self._id_map = {}
        self._reset_id_map()
        self._stored_times = {}   # {oid: timestamp} of stored incomes/spendings the statement states another time for
        self.questions = ImportQuestions()   # the caller replaces it to ask the user
        self._unknown_venues = set()   # venue names a statement used that aren't in _sources, logged once each
        self._new_names = {}           # statement asset id -> the name it is renamed to on import
        self._skipped = {}           # {reason: count} of records that were recognized but not imported
        self._skipped_records = []   # SkippedRecord for each of them
        self._section_loaders = {
            JSF.PERIOD: self._check_period,
            JSF.ASSETS: self._import_assets,
            JSF.ACCOUNTS: self._import_accounts,
            JSF.INCOME_SPENDING: self._import_imcomes_and_spendings,
            JSF.TRANSFERS: self._import_transfers,
            JSF.TRADES: self._import_trades,
            JSF.SWAPS: self._import_swaps,
            JSF.BRIDGES: self._import_bridges,
            JSF.CONVERSIONS: self._import_conversions,
            JSF.ASSET_PAYMENTS: self._import_asset_payments,
            JSF.CORP_ACTIONS: self._import_corporate_actions
        }

    def _reset_id_map(self):
        self._id_map = {JSF.ACCOUNTS: {}, JSF.ASSETS: {}, JSF.SYMBOLS: {}, JSF.ASSET_PAYMENTS: {}}

    # Returns db id that was matched for given statement id in 'domain' (0 if not matched)
    def mapped_id(self, domain: str, statement_id: int) -> int:
        return self._id_map[domain].get(statement_id, 0)

    # Registers a statement id -> db id match in 'domain'
    def set_mapped_id(self, domain: str, statement_id: int, db_id: int) -> None:
        self._id_map[domain][statement_id] = db_id

    # Returns the statement id assigned to a db payment with given oid (reserves a new one on
    # first call). Producers use it to reference existing db payments (e.g. tax updates for
    # dividends that were imported earlier) - the reserved id stays stable within the statement.
    def statement_payment_id(self, db_oid: int) -> int:
        for statement_id, oid in self._id_map[JSF.ASSET_PAYMENTS].items():
            if oid == db_oid:
                return statement_id
        statement_id = self._next_id(JSF.ASSET_PAYMENTS)
        self.set_mapped_id(JSF.ASSET_PAYMENTS, statement_id, db_oid)
        return statement_id

    # Saves 'debug_info' into a timestamped text file beside the database, after a header of versions and statement
    # period and the 'refusal' text if one is given. Returns the file name, empty if nothing was written
    def save_debug_info(self, **kwargs) -> str:
        if 'debug_info' not in kwargs:
            return ''
        dump_name = os.path.dirname(JalSettings.path(JalSettings.PATH_DB_FILE)) + os.sep + Setup.STATEMENT_DUMP + \
                    datetime.now().strftime("%y-%m-%d_%H-%M-%S") + ".txt"
        separator = "----------------------------------------------------------------\n"
        try:
            with open(dump_name, 'w', encoding='utf-8') as dump_file:
                dump_file.write(f"JAL statement dump, {datetime.now().strftime('%y/%m/%d %H:%M:%S')}\n")
                dump_file.write(self._dump_header())
                dump_file.write(separator)
                if kwargs.get('refusal'):
                    dump_file.write("Refusal:\n" + separator + kwargs['refusal'] + "\n" + separator)
                dump_file.write(str(kwargs['debug_info']))
            logging.warning(self.tr("Debug information is saved in ") + dump_name)
            return dump_name
        except Exception as e:
            logging.error(self.tr("Failed to write statement dump into: ") + dump_name + ": " + str(e))
            return ''

    # JAL and database schema versions and the statement period - the first line of a statement dump
    def _dump_header(self) -> str:
        try:
            schema = JalDB._read("SELECT value FROM settings WHERE name='SchemaVersion'")
        except Exception:   # the dump is written even if the database can't say
            schema = '?'
        day = lambda x: datetime.fromtimestamp(x, tz=timezone.utc).strftime('%Y-%m-%d') if x else '-'
        start, end = self.period()
        return f"JAL {__version__}, schema {schema}, statement period {day(start)} - {day(end)}\n"

    # Records that something was recognized but produced no operation. Nothing is dropped silently: the counts are
    # reported back to the user, so a record the import could not place is visible instead of just missing.
    # 'timestamp' is 0 if the time isn't known, 'details' says what is known of the record beyond the reason.
    def _skip(self, reason: str, identifier: str = '', timestamp: int = 0, details: str = '') -> None:
        self._skipped[reason] = self._skipped.get(reason, 0) + 1
        self._skipped_records.append(SkippedRecord(reason, identifier, timestamp, details))
        logging.debug(f"Record is not imported ({reason}): {identifier}")

    def skipped(self) -> dict:
        return dict(self._skipped)

    def skipped_records(self) -> list:
        return list(self._skipped_records)

    # Drops the one-ended money transfers of the given statement account that are stored already, and returns their
    # statement ids. A stored transfer of the same amount in the same direction on the same day of the user's clock
    # is taken for the movement, the closest in time first and each one once.
    def _drop_stored_transfers(self, statement_account: int) -> set:
        transfers = [x for x in self._data[JSF.TRANSFERS]
                     if sorted(x['account'][:2]) == [0, statement_account]]
        if not transfers:
            return set()
        begin, end = self.period()
        stored = Transfer.money_movements(self.mapped_id(JSF.ACCOUNTS, statement_account),
                                          begin - ZONE_SPAN, end + ZONE_SPAN)
        candidates = []
        for transfer in transfers:
            incoming = transfer['account'][1] == statement_account
            day = local_time(transfer['timestamp']).date()
            for movement in stored:
                if movement['incoming'] == incoming and movement['amount'] == transfer['deposit'] \
                        and local_time(movement['timestamp']).date() == day:
                    candidates.append((abs(movement['timestamp'] - transfer['timestamp']), transfer['id'],
                                       movement['oid']))
        recognized, used = set(), set()
        for _distance, transfer_id, oid in sorted(candidates):
            if transfer_id not in recognized and oid not in used:
                recognized.add(transfer_id)
                used.add(oid)
        self._data[JSF.TRANSFERS] = [x for x in self._data[JSF.TRANSFERS] if x['id'] not in recognized]
        return recognized

    # Returns a specific capabilities that is supported by some statement modules
    @staticmethod
    def capabilities() -> set:
        return set()

    # returns tuple (start_timestamp, end_timestamp)
    def period(self):
        if JSF.PERIOD in self._data:
            return self._data[JSF.PERIOD][0], self._data[JSF.PERIOD][1]
        else:
            return 0, 0

    # A moment this source reported, as the instant JAL stores - the single place a statement's wall-clock reading
    # becomes a timestamp.
    #
    # Except when the reading states a DAY rather than a moment in it: a source that writes midnight, or that stamps
    # its own end-of-day marker on an accounting day, is naming the day and nothing else. Such a reading is stored as
    # it was written, because converting it could only move it to another day - and the day is what a payment is
    # taxed in, what a re-import recognises as already stored, and what a tax correction finds its dividend by.
    def _moment(self, moment: datetime) -> int:
        if self._states_day(moment):
            return int(moment.replace(tzinfo=timezone.utc).timestamp())
        return wall_clock_timestamp(moment, self.source_timezone)

    # Whether a reading this source wrote names a day rather than a moment in it.
    def _states_day(self, moment: datetime) -> bool:
        return is_day_marker(int(moment.replace(tzinfo=timezone.utc).timestamp()), self.source_day_markers)

    # A calendar date this source reported - a settlement day, an ex-date, the bounds of the reporting period. Unlike
    # a moment it carries no time of day to convert, and shifting it can only turn it into a different date, so it is
    # stored as the midnight it already is whatever zone the source keeps.
    @staticmethod
    def _date(day: datetime) -> int:
        return int(day.replace(tzinfo=timezone.utc).timestamp())

    # Named groups of a text that has to match the pattern; the import stops with the given message otherwise.
    # The message quotes the text, or the record it comes from if one is given.
    def _parsed(self, pattern: str, text: str, error: str, record=None, ignore_case: bool = True) -> dict:
        parts = re.match(pattern, text, re.IGNORECASE if ignore_case else 0)
        if parts is None:
            raise Statement_ImportError(error + f"'{text if record is None else record}'")
        return parts.groupdict()

    # The price of a trade that its source reports the total money of. A source states the price it quoted, rounded
    # to its own number of decimals, and that price times the reported quantity doesn't give back the money that
    # actually moved - the quantity is what the amount bought, not the other way round. So the quotient of the two
    # is the price, and PRICE_PRECISION is the width it is kept at.
    # A whole number in an XLS statement stays an int (statement_xls.py re-spells only float cells), so both sides
    # are widened here. A float is rejected rather than widened: Decimal(float) expands the binary double.
    @staticmethod
    def _derived_price(amount, quantity) -> Decimal:   # both sides are a Decimal or an int
        assert not isinstance(amount, float) and not isinstance(quantity, float), "Derived price needs exact operands"
        with localcontext() as context:
            context.prec = Statement.PRICE_PRECISION
            return remove_exponent(abs(Decimal(amount)) / abs(Decimal(quantity)))

    # Finds an account in jal database and returns its id
    def _map_db_account(self, account_id: int) -> int:
        account = [x for x in self._data[JSF.ACCOUNTS] if x["id"] == account_id][0]
        currency_symbol = self._single_symbol_record_of(account['currency'])['symbol']
        db_currency = JalAsset.find({'symbol': currency_symbol, 'type': PredefinedAsset.Money}).id()
        db_account = JalAccount.find({'number': account['number'], 'currency': db_currency}).id()
        return db_account

    # Finds an asset in jal database by statement symbol reference and returns its id
    def _map_db_asset_by_symbol(self, symbol_id: int) -> int:
        symbol = self._symbol(symbol_id)
        db_asset = JalAsset.find({'isin': symbol.get('isin', ''), 'symbol': symbol['symbol']}).id()
        return db_asset

    # Loads JSON statement format from file defined by 'filename'
    def load(self, filename: str) -> None:
        self._data = {}
        self._reset_id_map()
        try:
            with open(filename, 'r', encoding='utf-8') as statement_file:
                try:
                    self._data = json.load(statement_file, parse_float=Decimal)
                except json.JSONDecodeError:
                    logging.error(self.tr("Failed to read JSON from file: ") + filename)
        except Exception as err:
            raise Statement_ImportError(self.tr("Failed to read file: ") + str(err))
        # Statements that reference elements already existing in jal db carry those matches in an
        # optional 'db_ids' section (JSON keys are strings - convert back to int)
        for domain, matches in self._data.pop(JSF.DB_IDS, {}).items():
            if domain not in self._id_map:
                logging.warning(self.tr("Unsupported db_ids domain: ") + domain)
                continue
            for statement_id, db_id in matches.items():
                self.set_mapped_id(domain, int(statement_id), db_id)
        unsupported_sections = [x for x in self._data if x not in self._section_loaders]
        if unsupported_sections:
            for section in unsupported_sections:
                self._data.pop(section)
            logging.warning(self.tr("Some sections are not supported: ") + f"{unsupported_sections}")

    # Checks that statement elements that are already present in jal database and fills self._id_map
    # with statement id -> db id matches. self._data is not modified.
    def match_db_ids(self):
        self._match_currencies()
        self._match_assets()
        self._attach_identity_listings()
        self._match_accounts()

    # A split that changes the ISIN and a symbol change only rename what is held: the received listing joins the asset of
    # the withdrawn one. Not when their FIGIs differ, not when the database keeps the two as separate assets already,
    # and for a symbol change without both FIGIs only if the user says it is the same security.
    def _attach_identity_listings(self):
        for action in self._data.get(JSF.CORP_ACTIONS, []):
            if action['type'] not in (JSF.ACTION_SPLIT, JSF.ACTION_SYMBOL_CHANGE) or len(action['outcome']) != 1:
                continue
            withdrawn = self._symbol_asset(action['symbol'])
            received = self._symbol_asset(action['outcome'][0]['symbol'])
            if withdrawn is received:
                continue
            stored = self.mapped_id(JSF.ASSETS, received['id'])
            if stored and stored != self.mapped_id(JSF.ASSETS, withdrawn['id']):
                continue
            figis = {self._symbol(action['symbol']).get('figi', ''),
                     self._symbol(action['outcome'][0]['symbol']).get('figi', '')}
            if len(figis - {''}) == 2:
                logging.info(self.tr("Kept as two assets, as their FIGIs differ: ") + action.get('description', ''))
                continue
            if '' in figis and action['type'] == JSF.ACTION_SYMBOL_CHANGE and not self.confirm_same_security(action):
                continue
            self._merge_assets(withdrawn, received)

    # Moves the symbols of 'source' into 'target' and drops 'source': operations name symbols, so nothing else moves.
    # A new asset takes the newer name; a stored one only when the user agrees.
    def _merge_assets(self, target: dict, source: dict) -> None:
        name = source.get('name', '')
        if name and name != target.get('name', ''):
            if not self.mapped_id(JSF.ASSETS, target['id']):
                target['name'] = name
            elif self.confirm_rename(target.get('name', ''), name):
                self._new_names[target['id']] = name
        target[JSF.SYMBOLS].extend(source[JSF.SYMBOLS])
        self._data[JSF.ASSETS].remove(source)
        self._id_map[JSF.ASSETS].pop(source['id'], None)

    # Asks whether a symbol change that can't be checked by FIGI is the same security under a new name
    def confirm_same_security(self, action: dict) -> bool:
        return self.questions.ask_same_security(
            self.tr("Symbol change"), action.get('description', '') + "\n"
            + self.tr("Is this the same security under a new name? 'No' keeps two assets."))

    # Asks whether a stored asset takes the name it got at a rename
    def confirm_rename(self, old_name: str, new_name: str) -> bool:
        return self.questions.ask_rename(self.tr("Asset name"),
                                         self.tr("Rename the asset?") + f"\n{old_name} -> {new_name}")

    def _match_currencies(self):
        for asset in self._data[JSF.ASSETS]:
            if asset['type'] != JSF.ASSET_MONEY or self.mapped_id(JSF.ASSETS, asset['id']):
                continue
            asset_id = self._db_currency_id(asset['id'])
            if asset_id:
                self.set_mapped_id(JSF.ASSETS, asset['id'], asset_id)

    # Returns the db id of a statement currency (0 if the database doesn't have it)
    def _db_currency_id(self, currency_id) -> int:
        db_id = self.mapped_id(JSF.ASSETS, currency_id)
        if not db_id:
            symbol = self._single_symbol_record_of(currency_id)
            db_id = JalAsset.find({'symbol': symbol['symbol'], 'type': PredefinedAsset.Money}).id()
        return db_id

    # Returns the first non-empty value of 'key' among symbol records of the asset ('' if none)
    def _asset_identifier(self, asset: dict, key: str) -> str:
        for symbol in asset[JSF.SYMBOLS]:
            if symbol.get(key):
                return symbol[key]
        return ''

    # Matches a symbol record that carries a contract address ('address' + 'location', produced by the chain
    # fetchers) against the database. The address is the only trustworthy identity of a token: its ticker and its
    # name are chosen by whoever deployed the contract, so anyone may publish a token calling itself 'USDC'.
    # Returns the db asset id or 0 when the token isn't known yet.
    @staticmethod
    def _match_by_address(symbol: dict) -> int:
        id_type = AssetLocation.address_id_of(symbol['location'])
        if id_type is None:
            return 0
        address = normalize_address(symbol['location'], symbol['address'])
        db_symbol = JalSymbol.find_by_identifier(id_type, address)
        return db_symbol.asset().id() if db_symbol.id() else 0

    # The asset that already lists one of these tickers at the very location the statement names (an exchange), or 0.
    # It settles a ticker that several assets carry, which the plain ticker match below leaves unmatched.
    def _match_by_listing(self, asset: dict) -> int:
        found = set()
        for symbol in asset[JSF.SYMBOLS]:
            if not symbol.get('location'):
                continue
            found.update(JalDB._read_to_list(
                "SELECT DISTINCT s.asset_id FROM asset_symbol s JOIN assets a ON a.id=s.asset_id "
                "WHERE s.symbol=:symbol COLLATE NOCASE AND s.location_id=:location AND a.type_id=:type",
                [(":symbol", symbol['symbol']), (":location", symbol['location']),
                 (":type", self._asset_types[asset['type']])]))
        return int(found.pop()) if len(found) == 1 else 0

    # Matches non-money assets against the db: by isin first, then by reg_number/cusip, then by
    # symbol ticker (with identifier mismatch guards)
    def _match_assets(self):
        # A copy of the list is iterated because a 'discard' outcome of the cross-chain token prompt removes the
        # asset record (and the operations referencing it) from self._data while the loop is still running.
        for asset in list(self._data[JSF.ASSETS]):
            if asset['type'] == JSF.ASSET_MONEY or self.mapped_id(JSF.ASSETS, asset['id']):
                continue
            # A token is matched by contract address and by nothing else. The ticker fallback further down must
            # never run for it: tickers are attacker-controlled on a blockchain, so matching by one would merge a
            # freshly deployed token calling itself 'USDC' into the real USDC asset and its position.
            addressed = [s for s in asset[JSF.SYMBOLS] if s.get('address') and s.get('location')]
            if addressed:
                for symbol in addressed:
                    asset_id = self._match_by_address(symbol)
                    if asset_id:
                        self.set_mapped_id(JSF.ASSETS, asset['id'], asset_id)
                        break
                if not self.mapped_id(JSF.ASSETS, asset['id']):
                    self._resolve_cross_chain_token(asset, addressed)
                continue
            isin = self._asset_identifier(asset, 'isin')
            reg_number = self._asset_identifier(asset, 'reg_number')
            cusip = self._asset_identifier(asset, 'cusip')
            if isin:
                asset_id = JalAsset.find({'isin': isin}).id()
                if asset_id:
                    self.set_mapped_id(JSF.ASSETS, asset['id'], asset_id)
                    continue
            search = {}
            if reg_number:
                search['reg_number'] = reg_number
            if cusip:
                search['cusip'] = cusip
            if search:
                asset_id = JalAsset.find(search).id()
                if asset_id:
                    self.set_mapped_id(JSF.ASSETS, asset['id'], asset_id)
                    continue
            figi = self._asset_identifier(asset, 'figi')
            if figi and not isin and not search:
                asset_id = JalAsset.find({'figi': figi}).id()
                if asset_id:
                    self.set_mapped_id(JSF.ASSETS, asset['id'], asset_id)
                    continue
            asset_id = self._match_by_listing(asset)
            if asset_id:
                self.set_mapped_id(JSF.ASSETS, asset['id'], asset_id)
                continue
            for symbol in asset[JSF.SYMBOLS]:
                search_data = {'symbol': symbol['symbol'], 'type': self._asset_types[asset['type']]}
                if isin:
                    search_data['isin'] = isin
                if 'expiry' in asset:
                    search_data['expiry'] = asset['expiry']
                db_asset = JalAsset.find(search_data)
                db_id = db_asset.id()
                if db_id:
                    # an identifier the asset has on none of its listings means another security
                    if any(value and db_asset.identifiers_of(id_type) and value not in db_asset.identifiers_of(id_type)
                           for id_type, value in ((SymbolId.ISIN, isin), (SymbolId.REG_CODE, reg_number),
                                                  (SymbolId.CUSIP, cusip))):
                        continue
                    self.set_mapped_id(JSF.ASSETS, asset['id'], db_id)
                    break

    # An addressed token (chain fetcher output) reached this point without a contract-address match, so it is a token
    # JAL has never seen on this chain. It may be a coin the user already holds - the same token on another chain
    # (USDT on Ethereum and on Tron), or one that was RENAMED on this chain (Tether's 'USDT' is called 'USD₮0' on
    # Arbitrum) - or a genuinely new coin, or a scam. Only the user can tell, so they are asked once per new token.
    # Every outcome records an address identifier (merge/create -> _import_assets writes this chain's address) or a
    # blacklist row (discard), so the same token resolves automatically on later imports - no curated registry.
    #
    # The question is asked WHATEVER the ticker says. It used to be asked only when some existing asset carried the
    # very same ticker, which is exactly the case a rename isn't: 'USD₮0' collides with nothing, so no question was
    # asked and a second asset was created for a coin already held - counted apart in every report and unsettleable
    # across (a transfer moves ONE asset). A ticker match is a good suggestion and a poor filter, so it now ranks the
    # candidates rather than deciding whether there are any.
    def _resolve_cross_chain_token(self, asset: dict, addressed: list) -> None:
        action, target = self.select_token_action(asset, addressed, self._crypto_ticker_candidates(addressed))
        if action == self.TOKEN_MERGE and target:
            if target in self._occupied_merge_targets(addressed, [target]):
                raise Statement_ImportError(self.tr("Token can't be merged into an asset that lists the same ticker "
                                                    "on this chain under another contract: ")
                                            + f"{addressed[0]['symbol']} {addressed[0]['address']}")
            self.set_mapped_id(JSF.ASSETS, asset['id'], target)
        elif action == self.TOKEN_DISCARD:
            self._discard_token(asset, addressed)
        # TOKEN_CREATE_NEW (and a merge without a target): leave unmapped so a new asset is created on import

    # The existing crypto assets worth suggesting for this token, best first. An exact ticker match comes first, then
    # one whose ticker is the same thing written differently - see _comparable_ticker(). Neither is evidence and
    # nothing acts on them: they only put the likely answer at the top of a list the user chooses from.
    def _crypto_ticker_candidates(self, addressed: list) -> list:
        exact, alike = [], []
        for symbol in addressed:
            for asset_id in JalAsset.get_crypto_assets_by_symbol(symbol['symbol']):
                if asset_id not in exact:
                    exact.append(asset_id)
        tickers = [self._comparable_ticker(symbol['symbol']) for symbol in addressed]
        for candidate in JalAsset.get_crypto_assets():
            if candidate['id'] in exact or candidate['id'] in alike or not candidate['symbol']:
                continue
            known = self._comparable_ticker(candidate['symbol'])
            if known and any(t and (t.startswith(known) or known.startswith(t)) for t in tickers):
                alike.append(candidate['id'])
        return exact + alike

    # A ticker reduced to what two spellings of one coin have in common: case ignored, the decorative glyphs a
    # rebranding reaches for folded back to the letter they stand for, and everything that isn't a letter or a digit
    # dropped. 'USD₮0' becomes 'usdt0', which the ticker 'USDT' of the coin it was renamed from is a prefix of.
    #
    # This is a resemblance and is used as nothing more - it only offers a candidate for the user to accept. Acting
    # on it would be unsafe for the very reason the address is the identity: a ticker is chosen by whoever deploys
    # the token, and a lookalike is as easy to deploy as a copy.
    @staticmethod
    def _comparable_ticker(ticker: str) -> str:
        lookalikes = {'₮': 't', '₿': 'b', '€': 'e', '$': 's', '₽': 'r', '£': 'l', '¥': 'y'}
        folded = ''.join(lookalikes.get(x, x) for x in ticker.lower())
        return ''.join(x for x in folded if x.isalnum())

    # Asks the user whether an unmatched addressed token should merge into an existing crypto asset, become a new
    # asset, or be discarded. Returns (action, target_asset_id); target is only meaningful for a merge.
    def select_token_action(self, asset: dict, addressed: list, candidates: list) -> tuple:
        token = addressed[0]
        # The suggestions first and then everything else, because a merge target the ticker didn't point at is
        # exactly what a renamed coin needs and there is nothing else to find it by
        suggested = [asset_id for asset_id in candidates]
        rest = [x['id'] for x in JalAsset.get_crypto_assets() if x['id'] not in suggested]
        options = [(asset_id, self._candidate_label(asset_id)) for asset_id in suggested + rest]
        return self.questions.ask_token_action(asset.get('name', ''), token['symbol'],
                                               AssetLocation().get_name(token['location']), token['address'], options,
                                               len(suggested),
                                               self._cross_chain_merge_targets(addressed, suggested + rest),
                                               self._occupied_merge_targets(addressed, suggested + rest))

    # The candidates whose live listing of this ticker and currency on the token's chain already holds another
    # contract address: a listing holds one, so the token's address could never be stored there
    def _occupied_merge_targets(self, addressed: list, candidates: list) -> set:
        occupied = set()
        for token in addressed:
            id_type = AssetLocation.address_id_of(token['location'])
            if id_type is None:
                continue
            currency = self.mapped_id(JSF.ASSETS, token['currency'])
            for asset_id in candidates:
                for symbol_id in JalAsset(asset_id).active_symbol_ids():
                    listing = JalSymbol(symbol_id)
                    if listing.location() == token['location'] and listing.identifier(id_type) \
                            and listing.symbol().casefold() == token['symbol'].casefold() \
                            and (not currency or listing.currency() == currency):
                        occupied.add(asset_id)
        return occupied

    # The candidates that are already listed on a chain this token isn't on, so that merging into one of them would
    # put two chains under a single asset - and therefore under a single quote series, because quotes are keyed by
    # asset and not by listing. That is what a bridged token needs and what a yield-bearing one must not have: two
    # deployments of a vault share (Fluid's fUSDT, an aToken, any ERC-4626 receipt) are separate contracts whose
    # exchange rates drift apart, and one series can only carry one of them. Nothing here decides anything - only
    # the user knows which kind of token this is, so the dialog warns and asks.
    def _cross_chain_merge_targets(self, addressed: list, candidates: list) -> set:
        token_chains = {symbol['location'] for symbol in addressed}
        cross_chain = set()
        for asset_id in candidates:
            for symbol_id in JalAsset(asset_id).active_symbol_ids():
                location = JalSymbol(symbol_id).location()
                if location in AssetLocation.BLOCKCHAINS and location not in token_chains:
                    cross_chain.add(asset_id)
                    break
        return cross_chain

    # Human-readable description of a merge candidate: its name and the chains it is already listed on.
    def _candidate_label(self, asset_id: int) -> str:
        asset = JalAsset(asset_id)
        chains = []
        for symbol_id in asset.active_symbol_ids():
            chain = AssetLocation().get_name(JalSymbol(symbol_id).location())
            if chain and chain not in chains:
                chains.append(chain)
        name = asset.name() or asset.symbol()
        return f"{name} [{', '.join(chains)}]" if chains else name

    # Discards a token the user doesn't want: its address is blacklisted (so future fetches skip it silently) and the
    # asset together with every operation referencing it is removed from this statement - an operation involving a
    # discarded token (a swap leg, a transfer) can't be imported without it.
    def _discard_token(self, asset: dict, addressed: list) -> None:
        for symbol in addressed:
            JalTokenBlacklist.add(symbol['location'], symbol['address'], name_hint=symbol.get('symbol', ''), auto=False)
        discarded = {symbol['id'] for symbol in asset[JSF.SYMBOLS]}
        self._drop_operations_referencing(discarded)
        self._data[JSF.ASSETS] = [a for a in self._data[JSF.ASSETS] if a['id'] != asset['id']]

    # Removes every operation that references any of the given symbol ids from all operation sections.
    def _drop_operations_referencing(self, symbol_ids: set) -> None:
        for section in self._SYMBOL_SECTIONS:
            if section not in self._data:
                continue
            self._data[section] = [operation for operation in self._data[section]
                                   if not (self._operation_symbol_ids(section, operation) & symbol_ids)]

    # Symbol ids referenced by any operation of this statement, a gas record's subject included
    def _used_symbol_ids(self) -> set:
        used = {symbol_id for section in self._SYMBOL_SECTIONS for operation in self._data.get(section, [])
                for symbol_id in self._operation_symbol_ids(section, operation)}
        used.update(x['subject'] for x in self._data.get(JSF.ASSET_PAYMENTS, []) if x.get('subject') is not None)
        return used

    # Returns the set of symbol ids referenced by an operation of the given section.
    @staticmethod
    def _operation_symbol_ids(section: str, operation: dict) -> set:
        symbol_ids = set()
        if section == JSF.TRANSFERS:
            symbol_ids.update(operation.get('symbol', []))
            if operation.get('fee_symbol') is not None:
                symbol_ids.add(operation['fee_symbol'])
        elif section in (JSF.SWAPS, JSF.CONVERSIONS):
            symbol_ids.update([operation['out_symbol'], operation['in_symbol']])
            if operation.get('fee_symbol') is not None:
                symbol_ids.add(operation['fee_symbol'])
        elif section == JSF.BRIDGES:      # a half carries a single 'symbol' (what it sent) plus an optional fee
            symbol_ids.add(operation['symbol'])
            if operation.get('fee_symbol') is not None:
                symbol_ids.add(operation['fee_symbol'])
        elif section in (JSF.ASSET_PAYMENTS, JSF.TRADES):
            symbol_ids.add(operation['symbol'])
            if operation.get('fee_symbol') is not None:
                symbol_ids.add(operation['fee_symbol'])
        elif section == JSF.CORP_ACTIONS:
            symbol_ids.add(operation['symbol'])
            symbol_ids.update(item['symbol'] for item in operation.get('outcome', []))
        return symbol_ids

    # Matches accounts by number+currency. An account that matches nothing is created by _import_accounts() - a
    # statement always names the account it is about, so there has never been anything to ask the user here.
    def _match_accounts(self):
        for account in self._data[JSF.ACCOUNTS]:
            if self.mapped_id(JSF.ACCOUNTS, account['id']):
                continue
            account_data = account.copy()
            account_data['currency'] = self.mapped_id(JSF.ASSETS, account['currency'])
            account_id = JalAccount.find(account_data).id()
            if account_id:
                self.set_mapped_id(JSF.ACCOUNTS, account['id'], account_id)

    # The account the rows of 'identity' (ImportIdentity) in 'currency' go into: the one marked with it, or the one the
    # user picks when none is, which is marked then. 'box' narrows the choice to deposit boxes.
    def _account_by_import_id(self, identity: int, currency: str, box: bool = False) -> int:
        title = ImportIdentity().get_name(identity)
        found = [x for x in JalAccount.find_by_import_id(identity) if JalAsset(x.currency()).symbol() == currency]
        if len(found) > 1:
            raise Statement_ImportError(self.tr("Several accounts are marked with the same import ID: ")
                                        + f"{title}/{currency}: " + ', '.join(x.name() for x in found))
        if found:
            return found[0].id()
        account = JalAccount(self._pick_import_account(identity, title, currency, box))
        if not account.id():
            raise Statement_ImportError(self.tr("No account is chosen for the import: ") + f"{title}/{currency}")
        account_currency = JalAsset(account.currency()).symbol()
        if account_currency != currency:
            raise Statement_ImportError(self.tr("The account chosen for the import is in another currency: ")
                                        + f"{account.name()}/{account_currency} vs {currency}")
        marked = account.get_data(AccountData.ImportId)
        if marked is not None:
            raise Statement_ImportError(self.tr("The account chosen for the import is marked for another one: ")
                                        + f"{account.name()}/" + ImportIdentity().get_name(int(marked)))
        account.set_data(AccountData.ImportId, identity)
        JalDB().commit()
        return account.id()

    def _pick_import_account(self, identity: int, title: str, currency: str, box: bool) -> int:
        text = self.tr("No account is marked to receive these statement rows yet: ") + f"{title}, {currency}.\n" \
            + self.tr("Choose it - it will be marked with this import ID for the next imports.")
        return self.questions.ask_import_account(identity, text, box)

    def validate_format(self):
        if not isinstance(self._data, dict):
            raise Statement_ImportError(self.tr("Statement is not a valid JSF document"))
        for section, content in self._data.items():
            if section == JSF.PERIOD:
                if not (isinstance(content, list) and len(content) == 2):
                    raise Statement_ImportError(self.tr("Statement period is invalid"))
                continue
            if not isinstance(content, list) or any(not isinstance(x, dict) or 'id' not in x for x in content):
                raise Statement_ImportError(self.tr("Invalid statement section: ") + section)
        for asset in self._data.get(JSF.ASSETS, []):
            if 'type' not in asset or not isinstance(asset.get(JSF.SYMBOLS), list):
                raise Statement_ImportError(self.tr("Invalid asset record: ") + f"{asset}")

    # Store content of JSON statement into database (inside one db transaction - a failure in the
    # middle of the import leaves no partial data behind).
    # Returns a dict of dict with amounts:
    # { account_1: { asset_1: X, asset_2: Y, ...}, account_2: { asset_N: Z, ...}, ... }
    def import_into_db(self):
        db = JalDB()
        db.start_transaction()
        JalDB._operation_tally = tally = {}
        try:
            self._correct_stored_times()
            for section in self._section_loaders:
                if section in self._data:
                    self._section_loaders[section](self._data[section])
            # A statement that brings the counterpart of a leg stored as pending settles it, and the pairing is a
            # question about the whole database rather than about this statement - the two legs of one movement may
            # well have arrived in two different imports. It runs inside the same transaction, so an import either
            # lands settled or doesn't land at all. Only a statement whose 'number' is a transaction hash may take
            # part: pairing on a free-form reference number would be a guess.
            if self._transfers_are_unique_per_transaction:
                TransferSettlement().settle_all()
        except Exception:
            db.rollback_transaction()
            raise
        finally:
            JalDB._operation_tally = None
        db.commit_transaction()
        self._log_summary(tally)
        if self._stored_times:
            logging.info(self.tr("Operation times corrected from the statement: ") + f"{len(self._stored_times)}")

        totals = defaultdict(dict)
        for account in self._data[JSF.ACCOUNTS]:
            if 'cash_end' in account:
                account_id = self.mapped_id(JSF.ACCOUNTS, account['id'])
                currency_id = self.mapped_id(JSF.ASSETS, account['currency'])
                totals[account_id][currency_id] = account['cash_end']
        return totals

    # Remembers the time of a row the user confirmed to be the given stored income/spending
    def _keep_stored_time(self, operation: dict, timestamp: int) -> None:
        if operation['timestamp'] != timestamp:
            self._stored_times[operation['oid']] = timestamp

    def _correct_stored_times(self) -> None:
        for oid, timestamp in self._stored_times.items():
            IncomeSpending(oid).update_timestamp(timestamp)

    # One line saying how many operations of each kind the import stored and how many it found already present
    def _log_summary(self, tally: dict) -> None:
        kinds = {"actions": self.tr("incomes/spendings"), "transfers": self.tr("transfers"),
                 "trades": self.tr("trades"), "swaps": self.tr("swaps"), "bridges": self.tr("bridges"),
                 "conversions": self.tr("conversions"), "asset_payments": self.tr("asset payments"),
                 "asset_incomes": self.tr("asset incomes"), "asset_actions": self.tr("corporate actions"),
                 "chain_actions": self.tr("chain actions")}
        parts = [f"{kinds[table]} {tally[table][0]} / {tally[table][1]}" for table in kinds if table in tally]
        if parts:
            logging.info(self.tr("Operations imported (new / already present): ") + "; ".join(parts))
        else:
            logging.info(self.tr("Statement brought no operations"))

    def _check_period(self, period):
        if len(period) != 2:
            raise Statement_ImportError(self.tr("Statement period is invalid"))
        if JSF.ACCOUNTS not in self._data:
            return
        for account in self._data[JSF.ACCOUNTS]:
            account_id = self.mapped_id(JSF.ACCOUNTS, account['id'])
            if account_id:  # Checks if report is after last transaction recorded for account.
                jal_account = JalAccount(account_id)
                if period[0] < jal_account.last_operation_date():
                    if not self.questions.ask_older_statement(
                            self.tr("Confirmation"),
                            self.tr("Statement period starts before last recorded operation for the account ")
                            + f'"{jal_account.name()}"\n' + self.tr("Continue import?")):
                        raise Statement_ImportError(self.tr("Statement import was cancelled"))

    # Creates/updates assets together with their symbols and identifiers.
    # Symbols are added in statement id order (i.e. in the order the producer discovered them,
    # across all assets) so that db ids of new asset_symbol rows don't depend on asset grouping.
    def _import_assets(self, assets):
        offered = set(self._new_names)   # stored assets whose name was asked about already
        stored = set()
        for asset in assets:
            db_id = self.mapped_id(JSF.ASSETS, asset['id'])
            if db_id:
                stored.add(asset['id'])
                db_asset = JalAsset(db_id)
                db_asset.update_data({k: asset[k] for k in ('name', 'country', 'expiry', 'principal') if k in asset})
                if asset['id'] in self._new_names:
                    db_asset.rename(self._new_names[asset['id']])
            else:
                asset_type = self._asset_types[asset['type']]
                db_asset = JalAssetCreator(asset_type, asset.get('name', ''), asset.get('country', '')).commit()
                if not db_asset.id():
                    raise Statement_ImportError(self.tr("Can't create asset: ") + f"{asset}")
                self.set_mapped_id(JSF.ASSETS, asset['id'], db_asset.id())
                db_asset.update_data({k: asset[k] for k in ('expiry', 'principal', 'rebasing', 'protocol')
                                      if k in asset})
        symbols = [(asset, symbol) for asset in assets for symbol in asset[JSF.SYMBOLS]]
        for asset, symbol in sorted(symbols, key=lambda x: x[1]['id']):
            db_asset = JalAsset(self.mapped_id(JSF.ASSETS, asset['id']))
            if asset['type'] == JSF.ASSET_MONEY:
                currency = db_asset.id()   # Money symbols are denominated in their own asset
                location = AssetLocation.BANK_ACCOUNT
            else:
                currency = self.mapped_id(JSF.ASSETS, symbol['currency'])
                if not currency:
                    raise Statement_ImportError(self.tr("Unmatched currency for symbol: ") + f"{symbol}")
                # A chain fetcher states the location outright; a broker statement names a trading venue that
                # is looked up in the table of known sources.
                location = symbol['location'] if symbol.get('location') else \
                    self._sources.get(symbol.get('note', ''), AssetLocation.UNDEFINED)
                venue_name = symbol.get('note', '') if not symbol.get('location') else ''
                if venue_name and venue_name not in self._sources and venue_name not in self._unknown_venues:
                    self._unknown_venues.add(venue_name)
                    logging.info(self.tr("Trading venue isn't known to JAL, its listings are kept without one: ")
                                 + venue_name)
                if location not in AssetLocation.CRYPTO_LOCATIONS:
                    location = self._listing_venue(db_asset, symbol, currency, location)
                if not JalAsset.listing_currency(currency, location):
                    raise Statement_ImportError(self.tr("The ledger has no currency this venue is quoted in: ")
                                                + f"{symbol['symbol']} ({AssetLocation().get_name(location)})")
            period = {self._identifier_types[k]: symbol.get(k) for k in ('isin', 'reg_number', 'cusip', 'conid')}
            known = {x['id'] for x in db_asset.dump().get('symbols', [])}
            symbol_id = db_asset.add_symbol(symbol['symbol'], currency, location_id=location,
                                            active=symbol.get('active', True), identifiers=period)
            self.set_mapped_id(JSF.SYMBOLS, symbol['id'], symbol_id)
            # A new listing of a stored security is a moment its name may have changed - asked once per asset
            if asset['id'] in stored and asset['id'] not in offered and symbol_id not in known \
                    and asset['type'] != JSF.ASSET_MONEY and location not in AssetLocation.CRYPTO_LOCATIONS \
                    and asset.get('name') \
                    and asset['name'] != db_asset.name():
                offered.add(asset['id'])
                if self.confirm_rename(db_asset.name(), asset['name']):
                    db_asset.rename(asset['name'])
            for key in self.ID_KEYS:
                if symbol.get(key):
                    db_asset.update_identifier(symbol_id, self._identifier_types[key], symbol[key])
            # The contract address is stored under the identifier type of its own chain, so that the token stays
            # findable by address later - by the next fetch and by the quote downloader alike
            if symbol.get('address'):
                address_id = AssetLocation.address_id_of(location)
                if address_id is not None:
                    self._link_address(db_asset, symbol_id, address_id, normalize_address(location, symbol['address']))
            # A Hyperliquid token may additionally be deployed on HyperEVM and then carries a contract address
            # there as well. That address is not the token's identity - it is optional and belongs to another
            # chain - but it is the key the quote source indexes most Hyperliquid tokens by, so it is kept
            # alongside the identity. See llama_coin_keys() for why both forms are needed.
            if symbol.get('evm_address'):
                db_asset.update_identifier(symbol_id, SymbolId.HL_EVM_ADDRESS,
                                           normalize_address(location, symbol['evm_address']))

    # An address names at most one live listing of the asset: a live row with the same ticker in another currency keeps
    # it, while a live row under another ticker is a rename on the same contract and is superseded
    @staticmethod
    def _link_address(db_asset, symbol_id: int, id_type: int, address: str) -> None:
        listing = JalSymbol(symbol_id)
        twins = [x for x in JalSymbol.listings_by_identifier(id_type, address)
                 if x.id() != symbol_id and x.active() and x.asset().id() == db_asset.id()]
        if listing.active():
            if any(x.symbol() == listing.symbol() for x in twins):
                return
            for twin in twins:
                db_asset.add_symbol(twin.symbol(), twin.currency(), twin.location(), active=False)
        db_asset.update_identifier(symbol_id, id_type, address)

    # The venue of a security's listing: the record's own, or - when it names none - the venue of the one live listing
    # with its ticker and currency. Asks when that is unclear: several venues, or a venue to write onto a listing that
    # has none (a different conid means a different listing, so that is not asked about).
    def _listing_venue(self, db_asset, symbol: dict, currency: int, location: int) -> int:
        live = [x for x in db_asset.dump().get('symbols', []) if x['active'] and x['currency_id'] == currency
                and x['symbol'].upper() == symbol['symbol'].upper()]
        if any(x['location_id'] == location for x in live):
            return location
        if location == AssetLocation.UNDEFINED:
            venues = sorted({x['location_id'] for x in live})
            if len(venues) == 1:
                return venues[0]
            return self.select_venue(symbol['symbol'], venues) if venues else location
        conid = symbol.get('conid', '')
        unnamed = [x for x in live if x['location_id'] == AssetLocation.UNDEFINED
                   and JalSymbol(x['id']).identifier(SymbolId.CONID) in ('', conid)]
        if len(unnamed) == 1 and self.confirm_venue(symbol['symbol'], location):
            JalSymbol(unnamed[0]['id']).set_location(location)
        return location

    # Asks which of the asset's venues a record without one means; 0 makes a new listing at the unknown venue
    def select_venue(self, ticker: str, venues: list) -> int:
        names = [AssetLocation().get_name(x) for x in venues] + [self.tr("New listing, venue unknown")]
        return self.questions.ask_venue(self.tr("Trading venue"),
                                        self.tr("The statement doesn't say where this was traded: ") + ticker,
                                        venues, names)

    # Asks whether the venue a record names is the one of the asset's listing that has none
    def confirm_venue(self, ticker: str, location: int) -> bool:
        return self.questions.ask_venue_fill(self.tr("Trading venue"), self.tr("Is this listing traded on ")
                                             + AssetLocation().get_name(location) + "? " + ticker)

    def _import_accounts(self, accounts):
        for account in accounts:
            if self.mapped_id(JSF.ACCOUNTS, account['id']):
                continue
            currency_id = self.mapped_id(JSF.ASSETS, account['currency'])
            if not currency_id:
                raise Statement_ImportError(self.tr("Unmatched currency for account: ") + f"{account}")
            account_data = account.copy()
            account_data['investing'] = 1
            account_data['currency'] = currency_id
            new_account = JalAccount.find(account_data)
            if not new_account.id():
                new_account = JalAccountCreator(
                    currency_id=account_data['currency'], number=account_data['number'],
                    name=account_data.get('name', ''), investing=account_data['investing'],
                    organization=account_data.get('organization', PredefinedAgents.Empty),
                    country=account_data.get('country', ''),
                    precision=account_data.get('precision', Setup.DEFAULT_ACCOUNT_PRECISION),
                    # A statement that knows what kind of account it describes says so; one that doesn't keeps the
                    # type every import created before this was threaded through, so no existing parser changes.
                    account_type=account_data.get('account_type', PredefinedAccountType.Cash)
                ).commit()
            if new_account.id():
                self.set_mapped_id(JSF.ACCOUNTS, account['id'], new_account.id())
            else:
                raise Statement_ImportError(self.tr("Can't create account: ") + f"{account}")

    def _import_imcomes_and_spendings(self, actions):
        for action in actions:
            operation = deepcopy(action)
            operation['account_id'] = self.mapped_id(JSF.ACCOUNTS, operation.pop('account'))
            if not operation['account_id']:
                raise Statement_ImportError(self.tr("Unmatched account for income/spending: ") + f"{action}")
            operation['peer_id'] = operation.pop('peer')   # peers are always direct db references
            if operation['peer_id'] == 0:
                operation['peer_id'] = JalAccount(operation['account_id']).organization()
            if 'description' in operation:
                operation['note'] = operation.pop('description')
            for line in operation['lines']:
                line['category_id'] = line.pop('category')   # categories are always direct db references
                if line['category_id'] <= 0:
                    raise Statement_ImportError(self.tr("Invalid category for income/spending: ") + f"{action}")
                line['note'] = line.pop('description')
            LedgerTransaction.create_new(LedgerTransaction.IncomeSpending, operation)

    def _import_transfers(self, transfers):
        # Only a transfer that was in the database before this import started may be recognized as a movement that is
        # already recorded. Two legs of one and the same transaction - a contract paying the same address twice - are
        # two separate movements that happen to look alike, and the second must not be swallowed by the first.
        stored_before = Transfer.last_oid() if self._transfers_are_unique_per_transaction else 0
        # The generic duplicate check of create_operation() needs the very same boundary, and for the very same
        # reason: unbounded, it asks whether an identical row exists ANYWHERE, so it swallows the second of two
        # movements that one transaction made look alike - and that is the whole of the sentence above. A statement
        # that can't identify a movement at all keeps the check unbounded ('None'), because it is its only guard
        # against a re-import.
        duplicate_before = stored_before if self._transfers_are_unique_per_transaction else None
        for transfer in transfers:
            operation = deepcopy(transfer)
            accounts = []
            for account in operation['account']:
                account_id = self.mapped_id(JSF.ACCOUNTS, account) if account else 0
                if account and not account_id:
                    raise Statement_ImportError(self.tr("Unmatched account for transfer: ") + f"{transfer}")
                accounts.append(account_id)
            symbols = []
            for symbol in operation['symbol']:
                symbol_id = self.mapped_id(JSF.SYMBOLS, symbol)
                if not symbol_id:
                    raise Statement_ImportError(self.tr("Unmatched symbol for transfer: ") + f"{transfer}")
                symbols.append(symbol_id)
            asset_ids = [self.mapped_id(JSF.ASSETS, self._symbol_asset(x)['id']) for x in operation['symbol']]
            asset_types = [JalAsset(x).type() for x in asset_ids]
            if asset_types[0] != asset_types[1]:
                raise Statement_ImportError(self.tr("Impossible to convert asset type in transfer: ") + f"{transfer}")
            # An arrival that is already booked as the leg of a cross-chain operation is not a transfer to be stored
            # at all. The guard is the same as the one that allows a movement to be recognized at all - 'number' has
            # to be a transaction hash - but not 'stored_before', which is 0 both for a statement that has no hashes
            # AND for a database that holds no transfer yet, and the second of those is exactly when a first arrival
            # is met.
            if self._transfers_are_unique_per_transaction and self._arrival_already_adopted(operation, accounts,
                                                                                            symbols):
                continue
            # An end that the statement doesn't name is stored as NULL, not asked about. The import is the moment of
            # LEAST information - the counterpart may live on a chain that isn't fetched until next month - and an
            # answer given here is indistinguishable from a right one afterwards, because it produces a
            # complete-looking transfer. A NULL leg instead stays visibly unsettled until its counterpart is met.
            accounts = [account_id if account_id else None for account_id in accounts[:2]] + accounts[2:]
            if accounts[0] is None and accounts[1] is None:
                raise Statement_ImportError(self.tr("Both ends of a transfer are unknown: ") + f"{transfer}")
            # An address stands for the end that has no account. A record naming both of its accounts has no such
            # end, so whatever address it also carries describes an account that is already named.
            if accounts[0] is not None and accounts[1] is not None:
                operation.pop('counterparty_address', None)
            if asset_types[0] != PredefinedAsset.Money:
                operation['symbol_id'] = symbols[0]
            # Across currencies an asset transfer's 'deposit' is the cost basis it opens at, and no statement states
            # it (importers put the quantity there) - it is stored as zero, which the unsettled transfers report lists
            no_basis = asset_types[0] != PredefinedAsset.Money and accounts[0] is not None \
                and accounts[1] is not None and JalAccount(accounts[0]).currency() != JalAccount(accounts[1]).currency()
            if no_basis:
                operation['deposit'] = Decimal('0')
            operation.pop('symbol')
            # A fee paid in an asset rather than in the money of the fee account - on-chain gas, which is burned
            # in the native coin of the chain and may differ from the asset being transferred.
            if 'fee_symbol' in operation:
                fee_symbol_id = self.mapped_id(JSF.SYMBOLS, operation.pop('fee_symbol'))
                if not fee_symbol_id:
                    raise Statement_ImportError(self.tr("Unmatched fee symbol for transfer: ") + f"{transfer}")
                operation['fee_symbol_id'] = fee_symbol_id
            if 'description' in operation:
                operation['note'] = operation.pop('description')
                if accounts[0] is not None and accounts[1] is not None:   # stored settled, there is nothing to do
                    operation['note'] = TransferMark.settled_note(operation['note'])
            operation['withdrawal_timestamp'] = operation['deposit_timestamp'] = operation.pop('timestamp')
            operation['withdrawal_account'] = accounts[0]
            operation['deposit_account'] = accounts[1]
            operation['fee_account'] = accounts[2]
            operation.pop('account')
            if not operation['fee']:
                operation.pop('fee_account')
                operation.pop('fee')
                operation.pop('fee_symbol_id', None)   # A zero fee has no asset to be paid in either
            if stored_before and self._transfer_already_imported(operation, stored_before):
                continue
            if stored_before and self._complete_pending_transfer(operation, stored_before) != self.NOT_PENDING:
                continue
            # A money leg whose far end was filled in after an earlier import is the same movement still
            if Transfer.find_money_leg(operation, duplicate_before):
                JalDB.log_duplicate("transfers", operation)
                continue
            newest = Transfer.last_oid()
            stored = LedgerTransaction.create_new(LedgerTransaction.Transfer, operation,
                                                  duplicate_before=duplicate_before)
            if no_basis and stored.oid() > newest:    # a duplicate answers with the transfer stored before
                logging.warning(self.tr("Transfer crosses currencies and is stored at zero cost basis, state it in "
                                        "the transfer: ") + f"{transfer}")

    # True if this incoming movement is already booked as the ARRIVING LEG of a cross-chain operation - a bridge or a
    # cross-chain swap that was completed from what the routing aggregator reported, possibly long before the chain it
    # landed on was ever fetched (jal/net/arrival_reconciler.py). Storing it again would credit the assets twice.
    #
    # The leg is recognized by the transaction hash of the arrival together with the asset it moved: one transaction
    # may deliver several assets at once (a token plus a gas top-up), and only the one that was adopted is already in
    # the ledger - the others are movements of their own and must be stored. What the chain now says is checked
    # against what was booked, and any disagreement is logged for the user (BridgeMatcher.reconcile_arrival): the
    # chain is the authority, the aggregator's report was only a description of it.
    @staticmethod
    def _arrival_already_adopted(operation: dict, accounts: list, symbols: list) -> bool:
        if not operation.get('number') or accounts[1] == 0:
            return False    # an arrival names the transaction it came in and the account it landed on
        recognized, complaint = BridgeMatcher().reconcile_arrival(
            operation['number'], symbols[1], accounts[1], operation['withdrawal'], operation['timestamp'])
        if recognized and complaint:
            logging.warning(complaint)
        return recognized

    # True if the movement this operation describes is already in the database - in which case it must not be stored
    # a second time. The fee it brings is attached to the stored transfer if that one was recorded without any.
    #
    # A transfer is the only operation with two sides, so it is the only one a statement can meet twice: a movement
    # between two accounts JAL knows appears once in the statement of each of them. On a blockchain that is the
    # everyday case - a transfer between two of the user's own wallets is fetched from the wallet that sent it AND
    # from the wallet that received it, and both fetches describe the same on-chain transaction. Re-fetching a
    # history that was imported before (after a cursor reset) reaches this the same way.
    @staticmethod
    def _transfer_already_imported(operation: dict, stored_before: int) -> bool:
        oid = Transfer.find_by_movement(operation, stored_before) \
              or Transfer.find_completed_counterpart(operation, stored_before)
        if not oid:
            return False
        stored = LedgerTransaction.get_operation(LedgerTransaction.Transfer, oid, Transfer.Outgoing)
        if 'fee' in operation:
            stored.update_fee(operation['fee'], operation.get('fee_account', 0), operation.get('fee_symbol_id'))
        JalDB.log_duplicate("transfers", operation)
        return True

    # What happened when this record met a transfer that an earlier import stored knowing only ONE of its ends: the
    # movement was not stored that way at all, or it was and is now complete, or it was and could not be completed.
    #
    # The third outcome is the reason these are three answers rather than two. The stored leg is found by the
    # transaction the movement happened in, so meeting it is an identification and not a resemblance - and if the
    # completion is then refused, storing this record as a new transfer would put the very same movement into the
    # ledger twice, on top of the leg that is still sitting there pending. Whatever the refusal was about, a second
    # copy is never the answer to it.
    NOT_PENDING, SETTLED, REFUSED = 0, 1, 2

    # This is where a record that names both ends settles a pending leg; two records that each name only one end are
    # paired after the import instead, by TransferSettlement. The two can't be one mechanism: what tells this case
    # apart from a multisend paying two addresses is that the pending leg was stored EARLIER, which only holds while
    # the import that writes the completing record is running - see Transfer.find_pending_counterpart().
    def _complete_pending_transfer(self, operation: dict, stored_before: int) -> int:
        oid = Transfer.find_pending_counterpart(operation, stored_before)
        if not oid:
            return self.NOT_PENDING
        stored = LedgerTransaction.get_operation(LedgerTransaction.Transfer, oid, Transfer.Outgoing)
        if stored.settle_with(operation):
            return self.SETTLED
        # settle_with() has already said in the log what it objected to, so only the leg is named here. It stays
        # pending and visible in the worklist of unsettled movements, which is where it can be dealt with - and this
        # record is deliberately left out of the ledger rather than added beside it.
        self._skip(self.tr("transfers that could not be settled with the leg already stored"),
                   operation.get('number', ''), operation.get('timestamp', 0))
        logging.error(self.tr("Transfer was not settled and was not stored, its leg stays pending: ")
                      + f"#{oid} {operation.get('number', '')}")
        return self.REFUSED

    def _import_trades(self, trades):
        # A trade oder can be filled in several identical trades (depending on exchange), so the duplicate check
        # of create_operation() is bounded to what the database held BEFORE this import started.
        duplicate_before = Trade.last_oid()
        for trade in trades:
            operation = deepcopy(trade)
            operation['account_id'] = self.mapped_id(JSF.ACCOUNTS, operation.pop('account'))
            if not operation['account_id']:
                raise Statement_ImportError(self.tr("Unmatched account for trade: ") + f"{trade}")
            operation['symbol_id'] = self.mapped_id(JSF.SYMBOLS, operation.pop('symbol'))
            if not operation['symbol_id']:
                raise Statement_ImportError(self.tr("Unmatched symbol for trade: ") + f"{trade}")
            operation['qty'] = operation.pop('quantity')
            if 'cancelled' in operation and operation['cancelled']:
                del operation['cancelled']          # Remove extra data
                operation['qty'] = -operation['qty']    # Change side as cancellation is an opposite operation
                oid = LedgerTransaction().find_operation(LedgerTransaction.Trade, operation)
                if oid:
                    LedgerTransaction.get_operation(LedgerTransaction.Trade, oid).delete()
                continue
            LedgerTransaction.create_new(LedgerTransaction.Trade, operation, duplicate_before=duplicate_before)

    def _import_swaps(self, swaps):
        for swap in swaps:
            operation = deepcopy(swap)
            operation['account_id'] = self.mapped_id(JSF.ACCOUNTS, operation.pop('account'))
            if not operation['account_id']:
                raise Statement_ImportError(self.tr("Unmatched account for swap: ") + f"{swap}")
            if operation.get('in_account') is not None:     # the asset arrives on another account, in the same transaction
                operation['in_account_id'] = self.mapped_id(JSF.ACCOUNTS, operation.pop('in_account'))
                if not operation['in_account_id']:
                    raise Statement_ImportError(self.tr("Unmatched account for swap: ") + f"{swap}")
                operation['in_timestamp'] = operation['timestamp']
                operation['in_tx_hash'] = operation.get('tx_hash', '')
            else:
                operation.pop('in_account', None)
            operation['out_symbol_id'] = self.mapped_id(JSF.SYMBOLS, operation.pop('out_symbol'))
            operation['in_symbol_id'] = self.mapped_id(JSF.SYMBOLS, operation.pop('in_symbol'))
            if not operation['out_symbol_id'] or not operation['in_symbol_id']:
                raise Statement_ImportError(self.tr("Unmatched symbol for swap: ") + f"{swap}")
            if operation.get('fee_symbol') is not None:
                operation['fee_symbol_id'] = self.mapped_id(JSF.SYMBOLS, operation.pop('fee_symbol'))
            else:
                operation.pop('fee_symbol', None)
            if 'description' in operation:
                operation['note'] = operation.pop('description')
            LedgerTransaction.create_new(LedgerTransaction.Swap, operation)

    # Imports the SENDING leg of a cross-chain move as a pending half-bridge: its receiving leg stays NULL until the
    # user adopts the arriving transfer into it (BridgeMatcher), which also decides whether the pair is a bridge or an
    # asset-changing cross-chain swap. Only this leg is ever produced by a fetcher - an arriving asset can't be
    # recognized as belonging to a cross-chain move, so it is imported as a plain transfer.
    def _import_bridges(self, bridges):
        for bridge in bridges:
            source = deepcopy(bridge)
            account_id = self.mapped_id(JSF.ACCOUNTS, source.pop('account'))
            if not account_id:
                raise Statement_ImportError(self.tr("Unmatched account for bridge: ") + f"{bridge}")
            symbol_id = self.mapped_id(JSF.SYMBOLS, source.pop('symbol'))
            if not symbol_id:
                raise Statement_ImportError(self.tr("Unmatched symbol for bridge: ") + f"{bridge}")
            operation = {'out_timestamp': source['timestamp'], 'out_account_id': account_id,
                         'out_symbol_id': symbol_id, 'out_qty': source['qty'],
                         'out_tx_hash': source.get('tx_hash', '')}
            if source.get('fee_symbol') is not None:
                operation['fee_symbol_id'] = self.mapped_id(JSF.SYMBOLS, source['fee_symbol'])
                operation['fee_qty'] = source['fee_qty']
            if source.get('description'):
                operation['note'] = source['description']
            if Bridge.departure_is_stored(operation):
                JalDB.log_duplicate("bridges", operation)
                continue
            LedgerTransaction.create_new(LedgerTransaction.Bridge, operation)

    # Imports a basis-preserving exchange of one asset into another on the same account (a wrap, a lending
    # supply/withdrawal, liquid staking). Its record has the same shape as a same-chain swap - the difference is
    # entirely in how the ledger treats it, so it is a section of its own rather than a flag on a swap.
    # Interest a rebasing receipt token welded onto the movement is booked apart - see split_welded_interest().
    def _import_conversions(self, conversions):
        for conversion in conversions:
            operation = deepcopy(conversion)
            operation['account_id'] = self.mapped_id(JSF.ACCOUNTS, operation.pop('account'))
            if not operation['account_id']:
                raise Statement_ImportError(self.tr("Unmatched account for conversion: ") + f"{conversion}")
            operation['out_symbol_id'] = self.mapped_id(JSF.SYMBOLS, operation.pop('out_symbol'))
            operation['in_symbol_id'] = self.mapped_id(JSF.SYMBOLS, operation.pop('in_symbol'))
            if not operation['out_symbol_id'] or not operation['in_symbol_id']:
                raise Statement_ImportError(self.tr("Unmatched symbol for conversion: ") + f"{conversion}")
            if operation.get('fee_symbol') is not None:
                operation['fee_symbol_id'] = self.mapped_id(JSF.SYMBOLS, operation.pop('fee_symbol'))
            else:
                operation.pop('fee_symbol', None)
            if 'description' in operation:
                operation['note'] = operation.pop('description')
            interest = split_welded_interest(operation)
            if interest:
                LedgerTransaction.create_new(LedgerTransaction.AssetIncome, interest)
            LedgerTransaction.create_new(LedgerTransaction.Conversion, operation)

    def _import_asset_payments(self, payments):
        for payment in payments:
            operation = deepcopy(payment)
            operation['account_id'] = self.mapped_id(JSF.ACCOUNTS, operation.pop('account'))
            if not operation['account_id']:
                raise Statement_ImportError(self.tr("Unmatched account for payment: ") + f"{payment}")
            symbol = operation.pop('symbol')
            operation['symbol_id'] = self.mapped_id(JSF.SYMBOLS, symbol)
            if not operation['symbol_id']:
                raise Statement_ImportError(self.tr("Unmatched symbol for payment: ") + f"{payment}")
            operation['note'] = operation.pop('description')
            # A payment may be charged a fee of its own - the gas of the claim it records, which is not always paid
            # by the wallet that received it. Named exactly as a transfer's is, and mapped the same way.
            if 'fee_symbol' in operation:
                fee_symbol_id = self.mapped_id(JSF.SYMBOLS, operation.pop('fee_symbol'))
                if not fee_symbol_id:
                    raise Statement_ImportError(self.tr("Unmatched fee symbol for payment: ") + f"{payment}")
                operation['fee_symbol_id'] = fee_symbol_id
            if 'fee_account' in operation:
                operation['fee_account'] = self.mapped_id(JSF.ACCOUNTS, operation['fee_account'])
                if not operation['fee_account']:
                    raise Statement_ImportError(self.tr("Unmatched fee account for payment: ") + f"{payment}")
            db_payment_id = self.mapped_id(JSF.ASSET_PAYMENTS, payment['id'])
            if operation['type'] == JSF.PAYMENT_DIVIDEND:
                if db_payment_id:  # Dividend exists, only tax to be updated
                    dividend = LedgerTransaction.get_operation(LedgerTransaction.AssetPayment, db_payment_id)
                    dividend.update_tax(operation['tax'], operation.get('number', ''))
                else:
                    operation['type'] = AssetPayment.Dividend
                    LedgerTransaction.create_new(LedgerTransaction.AssetPayment, operation)
            elif operation['type'] == JSF.PAYMENT_INTEREST:
                operation['type'] = AssetPayment.BondInterest
                LedgerTransaction.create_new(LedgerTransaction.AssetPayment, operation)
            elif operation['type'] == JSF.PAYMENT_STOCK_DIVIDEND:
                if db_payment_id:  # The grant exists, only tax to be updated
                    dividend = LedgerTransaction.get_operation(LedgerTransaction.AssetIncome, db_payment_id)
                    dividend.update_tax(operation['tax'], operation.get('number', ''))
                else:
                    operation['type'] = AssetIncome.StockDividend
                    LedgerTransaction.create_new(LedgerTransaction.AssetIncome, operation)
            elif operation['type'] == JSF.PAYMENT_STOCK_VESTING:
                operation['type'] = AssetIncome.StockVesting
                LedgerTransaction.create_new(LedgerTransaction.AssetIncome, operation)
            elif operation['type'] in self.ASSET_FEE_TYPES:
                operation['type'] = self.ASSET_FEE_TYPES[operation['type']]
                LedgerTransaction.create_new(LedgerTransaction.AssetPayment, operation)
            elif operation['type'] in (JSF.PAYMENT_GAS_FEE, JSF.PAYMENT_TOKEN_RENT):
                LedgerTransaction.create_new(LedgerTransaction.ChainAction, self._as_chain_action(operation))
            elif operation['type'] == JSF.PAYMENT_STAKING_REWARD:
                operation['type'] = AssetIncome.StakingReward
                LedgerTransaction.create_new(LedgerTransaction.AssetIncome, operation)
            elif operation['type'] == JSF.PAYMENT_LENDING_INTEREST:
                operation['type'] = AssetIncome.LendingInterest
                LedgerTransaction.create_new(LedgerTransaction.AssetIncome, operation)
            elif operation['type'] == JSF.PAYMENT_REWARD:
                operation['type'] = AssetIncome.Reward
                LedgerTransaction.create_new(LedgerTransaction.AssetIncome, operation)
            elif operation['type'] == JSF.PAYMENT_DUST_ATTACK:
                operation['type'] = AssetIncome.DustAttack
                LedgerTransaction.create_new(LedgerTransaction.AssetIncome, operation)
            elif operation['type'] == JSF.PAYMENT_TOKEN_RENT_RETURN:
                operation['type'] = AssetIncome.TokenRentReturn
                LedgerTransaction.create_new(LedgerTransaction.AssetIncome, operation)
            else:
                raise Statement_ImportError(self.tr("Unsupported payment type: ") + f"{payment}")

    # What a gas record says in the statement format and what a chain action stores are the same facts read the
    # other way round: the asset and the amount are what the event COST, not what it moved, so they become its fee.
    # 'subject' names what the event was about and is stored only when the statement matched it to an asset JAL
    # already has - otherwise the address stays in the note and no asset record is created for it.
    # What the record says by default, as (the event, what sort of charge its cost is). A rent is paid in the same
    # coin as gas and is told apart from it by nothing but this.
    _CHAIN_EVENTS = {JSF.PAYMENT_GAS_FEE: (ChainAction.ContractCall, FeeKind.Gas),
                     JSF.PAYMENT_TOKEN_RENT: (ChainAction.TokenAccountRent, FeeKind.Rent)}
    _EVENTS = {JSF.EVENT_AUTHORIZATION: ChainAction.Authorization, JSF.EVENT_FAILED: ChainAction.FailedTransaction,
               JSF.EVENT_POSITION_COMMAND: ChainAction.PositionCommand, JSF.EVENT_NO_OP: ChainAction.NoOp,
               JSF.EVENT_CONTRACT_CALL: ChainAction.ContractCall}

    def _as_chain_action(self, operation: dict) -> dict:
        event, kind = self._CHAIN_EVENTS[operation['type']]
        action = {key: operation[key] for key in ('timestamp', 'account_id', 'note') if key in operation}
        action['number'] = operation.get('number', '')
        action['type'] = self._EVENTS[operation['event']] if operation.get('event') else event
        action['symbol_id'] = self.mapped_id(JSF.SYMBOLS, operation['subject']) if operation.get('subject') else None
        action['fee'] = operation['amount']
        action['fee_symbol_id'] = operation['symbol_id']
        action['fee_account'] = operation['account_id']
        action['fee_kind'] = kind
        return action

    def _import_corporate_actions(self, actions):
        for action in actions:
            operation = deepcopy(action)
            operation['account_id'] = self.mapped_id(JSF.ACCOUNTS, operation.pop('account'))
            if not operation['account_id']:
                raise Statement_ImportError(self.tr("Unmatched account for corporate action: ") + f"{action}")
            operation['symbol_id'] = self.mapped_id(JSF.SYMBOLS, operation.pop('symbol'))
            if not operation['symbol_id']:
                raise Statement_ImportError(self.tr("Unmatched symbol for corporate action: ") + f"{action}")
            operation['qty'] = operation.pop('quantity')
            operation['note'] = operation.pop('description')
            for item in operation['outcome']:
                item['symbol_id'] = self.mapped_id(JSF.SYMBOLS, item.pop('symbol'))
                if not item['symbol_id']:
                    raise Statement_ImportError(self.tr("Unmatched symbol for corporate action: ") + f"{action}")
                item['qty'] = item.pop('quantity')
                item['value_share'] = item.pop('share')
            try:
                operation['type'] = self._corp_actions[operation.pop('type')]
            except KeyError:
                raise Statement_ImportError(self.tr("Unsupported corporate action: ") + f"{action}")
            LedgerTransaction.create_new(LedgerTransaction.CorporateAction, operation)

    def _find_account_id(self, number, currency):
        try:
            code = self.currency_substitutions[currency]
        except KeyError:
            code = currency
        currency_id = self.currency_id(code)
        match = [x for x in self._data[JSF.ACCOUNTS] if 'number' in x and x['number'] == number and x['currency'] == currency_id]
        if match:
            if len(match) == 1:
                return match[0]['id']
            else:
                raise Statement_ImportError(self.tr("Multiple accounts found: ") + f"{number}/{currency}")
        new_id = self._next_id(JSF.ACCOUNTS)
        new_account = {"id": new_id, "number": number, 'currency': currency_id}
        self._data[JSF.ACCOUNTS].append(new_account)
        return new_id

    # Returns the next free element id for given section (also skips ids that were reserved in
    # self._id_map for db-matched elements that aren't put into self._data)
    def _next_id(self, section: str) -> int:
        ids = [x['id'] for x in self._data.get(section, [])]
        ids += list(self._id_map.get(section, {}).keys())
        return max([0] + ids) + 1

    # Returns the next free symbol record id (symbol ids are unique across all assets)
    def _next_symbol_id(self) -> int:
        ids = [s['id'] for a in self._data.get(JSF.ASSETS, []) for s in a[JSF.SYMBOLS]]
        ids += list(self._id_map.get(JSF.SYMBOLS, {}).keys())
        return max([0] + ids) + 1

    # Returns asset dictionary by asset id
    def _asset(self, asset_id) -> dict:
        asset = self._find_in_list(self._data[JSF.ASSETS], 'id', asset_id)
        if asset is None:
            raise Statement_ImportError(self.tr("Asset id not found") + f"{asset_id}")
        return asset

    # Returns symbol dictionary by symbol id (symbols are nested inside asset records)
    def _symbol(self, symbol_id) -> dict:
        for asset in self._data[JSF.ASSETS]:
            for symbol in asset[JSF.SYMBOLS]:
                if symbol['id'] == symbol_id:
                    return symbol
        raise Statement_ImportError(self.tr("Symbol id not found: ") + f"{symbol_id}")

    # Returns the asset dictionary that owns symbol record with given id
    def _symbol_asset(self, symbol_id) -> dict:
        for asset in self._data[JSF.ASSETS]:
            for symbol in asset[JSF.SYMBOLS]:
                if symbol['id'] == symbol_id:
                    return asset
        raise Statement_ImportError(self.tr("Symbol id not found: ") + f"{symbol_id}")

    # Returns the asset dictionary that has a symbol with 'key' identifier equal to 'value' (None if not found)
    def _asset_by_identifier(self, key: str, value) -> dict | None:
        matches = [a for a in self._data[JSF.ASSETS] if any(s.get(key) == value for s in a[JSF.SYMBOLS])]
        if matches:
            if len(matches) == 1:
                return matches[0]
            else:
                raise Statement_ImportError(self.tr("Multiple match for ") + f"'{key}'='{value}': {matches}")
        return None

    # The only asset that carries the given FIGI: a FIGI outlives a change of ISIN, so several assets may share it
    def _asset_by_figi(self, figi: str) -> dict | None:
        matches = [a for a in self._data[JSF.ASSETS] if any(s.get('figi') == figi for s in a[JSF.SYMBOLS])]
        return matches[0] if len(matches) == 1 else None

    # Helper function that takes list of dictionaries and returns one element where key=value
    # exception is raised if multiple elements found
    # Returns None if nothing was found in the list
    def _find_in_list(self, data_list, key, value) -> dict | None:
        filtered = [x for x in data_list if key in x and x[key] == value]
        if filtered:
            if len(filtered) == 1:
                return filtered[0]
            else:
                raise Statement_ImportError(self.tr("Multiple match for ") + f"'{key}'='{value}': {filtered}")
        return None

    # Method finds currency in current statement data. New currency is created if no currency was found.
    # Returns currency id
    def currency_id(self, currency_symbol) -> int:
        match = [x for x in self._data[JSF.ASSETS] if x['type'] == JSF.ASSET_MONEY
                 and any(s['symbol'] == currency_symbol for s in x[JSF.SYMBOLS])]
        if match:
            if len(match) == 1:
                return match[0]['id']
            else:
                raise Statement_ImportError(self.tr("Multiple currency match for ") + f"{currency_symbol}")
        else:
            asset_id = self._next_id(JSF.ASSETS)
            symbol = {"id": self._next_symbol_id(), "symbol": currency_symbol}
            self._data[JSF.ASSETS].append(
                {"id": asset_id, "type": JSF.ASSET_MONEY, "name": currency_symbol, JSF.SYMBOLS: [symbol]})
            return asset_id

    # Returns the single symbol record that belongs to given asset. Operations must
    # reference an exact symbol, so multiple candidates are a hard failure.
    def _single_symbol_record_of(self, asset_id) -> dict:
        symbols = self._asset(asset_id)[JSF.SYMBOLS]
        if len(symbols) != 1:
            raise Statement_ImportError(self.tr("Can't find exact symbol for asset: ") + f"{asset_id}: {symbols}")
        return symbols[0]

    # Returns the id of the single symbol record that belongs to given asset
    def _single_symbol_of(self, asset_id) -> int:
        return self._single_symbol_record_of(asset_id)['id']

    # Same as currency_id() but returns the id of the currency symbol record, not the money asset
    def currency_symbol_id(self, currency_symbol) -> int:
        return self._single_symbol_of(self.currency_id(currency_symbol))

    # Method finds asset in current statement data. New asset is created if no asset was found.
    # Returns asset id
    def asset_id(self, asset_info) -> int:
        asset = None
        asset_info = {k: v for k, v in asset_info.items() if v}  # drop keys with empty values
        for key in self.MATCH_KEYS:
            if asset is None and key in asset_info:
                asset = self._asset_by_identifier(key, asset_info[key])
        if asset is None and 'figi' in asset_info and not any(key in asset_info for key in self.MATCH_KEYS):
            asset = self._asset_by_figi(asset_info['figi'])
        has_code = any(asset_info.get(key, '') for key in self.MATCH_KEYS)
        if not has_code and asset is None and 'symbol' in asset_info:
            symbols = [(a, s) for a in self._data[JSF.ASSETS] for s in a[JSF.SYMBOLS]
                       if s['symbol'] == asset_info['symbol']]
            if len(symbols) > 1:
                raise Statement_ImportError(
                    self.tr("Multiple match for ") + f"'symbol'='{asset_info['symbol']}': {symbols}")
            if symbols:
                asset = symbols[0][0]
        if asset is None and asset_info.get('search_offline', False):   # If allowed fetch asset data from database
            db_asset = JalAsset.find(asset_info)
            if db_asset.id():
                # This ticker is not shown but STORED - _import_assets() writes it back as a listing of its own - so
                # an asset that is listed under more than one ticker in this currency has to be refused rather than
                # answered with the several of them run together, which would create a listing under a ticker that
                # exists nowhere (see JalAsset.tickers).
                tickers = db_asset.tickers(self._db_currency_id(asset_info['currency']))
                if len(tickers) > 1:
                    raise Statement_ImportError(self.tr("Asset found in the database is listed under several tickers, "
                                                        "it can't be matched by one: ") + f"{db_asset.name()}: {tickers}")
                symbol = {'id': self._next_symbol_id(), 'symbol': tickers[0] if tickers else '',
                          'currency': asset_info['currency']}
                listing_isin = JalSymbol(db_asset.listing_id(self._db_currency_id(asset_info['currency']))).identifier(
                    SymbolId.ISIN)
                if listing_isin:
                    symbol['isin'] = listing_isin
                self._uppend_keys_from(symbol, asset_info, ['reg_number', 'cusip'])
                asset = {'id': self._next_id(JSF.ASSETS), 'type': JSF.convert_predefined_asset_type(db_asset.type()),
                         'name': db_asset.name(), JSF.SYMBOLS: [symbol]}
                self._data[JSF.ASSETS].append(asset)
                self.set_mapped_id(JSF.ASSETS, asset['id'], db_asset.id())
                return asset['id']
        if asset is None and 'search_online' in asset_info:
            if asset_info['search_online'] == "MOEX":
                search_data = {}
                self._uppend_keys_from(search_data, asset_info, ['isin', 'reg_number'])
                if 'symbol' in asset_info:
                    search_data['name'] = asset_info['symbol']   # Search as by name as it is more flexible
                symbol = MOEX().find_asset(**search_data)
                if not symbol and 'symbol' in asset_info:
                    symbol = asset_info['symbol']
                currency = asset_info['currency'] if 'currency' in asset_info else None  # Keep currency
                moex_asset = MOEX().asset_info(symbol=symbol)
                if not moex_asset:
                    raise Statement_ImportError(self.tr("Can't find asset on moex.com: ") + f"'{asset_info}'")
                try:
                    moex_asset['type'] = JSF.convert_predefined_asset_type(moex_asset['type'])
                except KeyError:
                    raise Statement_ImportError(self.tr("Unsupported asset type from moex.com: ") + f"'{moex_asset}'")
                moex_asset['currency'] = JalAsset.get_base_currency() if currency is None else currency
                moex_asset['note'] = "MOEX"
                return self.asset_id(moex_asset)  # Call itself once again to cross-check downloaded data
            else:
                raise Statement_ImportError(self.tr("Unknown online search source: ") + asset_info['search_online'])
        if asset is None:
            if asset_info.get('should_exist', False):
                raise Statement_ImportError(self.tr("Can't locate asset in statement data: ") + f"'{asset_info}'")
            asset = {"id": self._next_id(JSF.ASSETS)}
            self._uppend_keys_from(asset, asset_info, ['type', 'name', 'country', 'expiry', 'principal'])
            asset[JSF.SYMBOLS] = []
            self._data[JSF.ASSETS].append(asset)
            if 'symbol' in asset_info:
                symbol = {"id": self._next_symbol_id()}
                # 'location' names the venue outright, as a chain fetcher and an exchange statement both can; 'note'
                # names a trading venue that _import_assets looks up in its table of known sources instead.
                self._uppend_keys_from(symbol, asset_info, ['symbol', 'currency', 'note', 'location'] + self.ID_KEYS)
                asset[JSF.SYMBOLS].append(symbol)
        else:
            if 'type' in asset and asset['type'] != JSF.ASSET_MONEY:
                self.update_asset_data(asset['id'], asset_info)
        return asset['id']

    # Method finds/creates asset in current statement data (same as asset_id()) and pins the exact
    # symbol record that matches asset_info. Returns symbol id.
    # Operations must reference an exact symbol, so any ambiguity here is a hard failure.
    def symbol_id(self, asset_info) -> int:
        asset_id = self.asset_id(asset_info)
        symbols = self._asset(asset_id)[JSF.SYMBOLS]
        if len(symbols) == 1:  # Exactly one symbol exists for the asset - no ambiguity possible
            return symbols[0]['id']
        if asset_info.get('symbol'):
            symbols = [x for x in symbols if x['symbol'] == asset_info['symbol']]
        if asset_info.get('currency'):
            symbols = [x for x in symbols if 'currency' not in x or x['currency'] == asset_info['currency']]
        if len(symbols) != 1:
            raise Statement_ImportError(self.tr("Can't resolve an exact symbol for: ") + f"'{asset_info}': {symbols}")
        return symbols[0]['id']

    # takes key from keys one by one and copies it from src to dst if it exists in src
    def _uppend_keys_from(self, dst, src, keys):
        for key in keys:
            if key in src:
                dst[key] = src[key]

    def update_asset_data(self, asset_id, asset_info):
        asset = self._find_in_list(self._data[JSF.ASSETS], "id", asset_id)
        self._uppend_keys_from(asset, asset_info, ['name', 'country', 'expiry', 'principal'])
        if 'symbol' not in asset_info:   # no listing named - the identifiers go to every symbol of the asset
            for symbol in asset[JSF.SYMBOLS]:
                self._uppend_keys_from(symbol, asset_info, self.ID_KEYS)
            return
        own = [x for x in asset[JSF.SYMBOLS] if x['symbol'] == asset_info['symbol'] and (
            'currency' not in asset_info or x.get('currency') == asset_info['currency'])]
        if own:
            own = own[0]
        else:
            own = {"id": self._next_symbol_id()}
            self._uppend_keys_from(own, asset_info, ['symbol', 'currency', 'note', 'alt_symbol', 'location'])
            asset[JSF.SYMBOLS].append(own)
        # A record's identifiers belong to its own listing (existing values are never overwritten); a FIGI also to
        # the listings of the same ISIN, as they are one period of the security
        self._uppend_keys_from(own, asset_info, self.ID_KEYS)
        for symbol in asset[JSF.SYMBOLS]:
            if symbol is not own and own.get('isin') and symbol.get('isin') == own['isin']:
                self._uppend_keys_from(symbol, asset_info, ['figi'])

    # Removes asset and all links to it from self._data (operations link assets via symbol records)
    def remove_asset(self, asset_id):
        asset = self._asset(asset_id)
        for symbol in asset[JSF.SYMBOLS]:
            self._delete_with_id("symbol", symbol['id'])
        self._data[JSF.ASSETS].remove(asset)
        self._id_map[JSF.ASSETS].pop(asset_id, None)

    # Deletes operation if it's 'tag_name' key matches 'value'
    def _delete_with_id(self, tag_name, value):
        operation_sections = [JSF.TRADES, JSF.TRANSFERS, JSF.SWAPS, JSF.BRIDGES, JSF.CONVERSIONS, JSF.CORP_ACTIONS,
                              JSF.ASSET_PAYMENTS, JSF.INCOME_SPENDING]
        for section in operation_sections:
            if section in self._data:
                self._data[section] = [x for x in self._data[section] if not self._key_match(x, tag_name, value)]

    # returns True if dictionary 'element' has 'key' that matches 'value' or is a list with 'value'
    def _key_match(self, element, key, value):
        for tag in element:
            if tag == key:
                if type(element[tag]) == list:
                    for x in element[tag]:
                        if x == value:
                            return True
                else:
                    if element[tag] == value:
                        return True
        return False

    # Removes all keys listed in extra_keys_list from operation_dict
    def drop_extra_fields(self, operation_dict, extra_keys_list):
        for key in extra_keys_list:
            if key in operation_dict:
                del operation_dict[key]
