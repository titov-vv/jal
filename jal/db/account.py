import json
import re
from decimal import Decimal
from types import SimpleNamespace
from jal.db.db import JalDB
from jal.db.asset import JalAsset
import jal.db.operations
import jal.db.closed_trade
import jal.db.chain_balance
import jal.db.receivable
import jal.db.lots
from jal.constants import Setup, BookAccount, PredefinedAsset, PredefinedAgents, PredefinedAccountType, AccountStatus, AccountData, AssetLocation, \
    PredefinedCategory
from jal.db.clock import ZONE_SPAN
from jal.db.country import JalCountry
from jal.db.tag import JalTag
from jal.db.token_blacklist import normalize_address, is_valid_address
from jal.db.helpers import localize_amount, now_ts
from jal.db.cache import DbCache


class JalAccount(JalDB):
    db_cache = DbCache()
    MONEY_FLOW = 1
    ASSETS_FLOW = 2

    # The glyph each account type is marked with - a package file (atype_*.ico in jal/img).
    _TYPE_ICONS = {
        PredefinedAccountType.Cash: "atype_cash.ico",
        PredefinedAccountType.Bank: "atype_bank.ico",
        PredefinedAccountType.Card: "atype_card.ico",
        PredefinedAccountType.Broker: "atype_broker.ico",
        PredefinedAccountType.Wallet: "atype_wallet.ico",
        PredefinedAccountType.Deposit: "atype_deposit.ico",
        PredefinedAccountType.CEX: "atype_cex.ico",
        PredefinedAccountType.Staking: "atype_staking.ico",
    }

    # Account types an on-chain address may resolve to. A wallet is the obvious one; a staking box is the other,
    # because the container it stands for HAS an address of its own - a validator's stake account, or the contract
    # a custody protocol holds the asset in - and a movement into or out of that address is a movement into or out
    # of the box. Everything else (a bank account, an exchange) is reached by no address at all.
    _ADDRESSED_TYPES = [PredefinedAccountType.Wallet, PredefinedAccountType.Staking]

    def __init__(self, account_id: int = 0) -> None:
        super().__init__()
        self._id = account_id
        self._record = self.db_cache.get_data(self._load_account_data, (self._id,))

    # The account as it is cached, parsed once: 'row' is its 'accounts' row with the 'account_data' attributes
    # attached under the 'data' key as {datatype: value}, None if there is no such account; the rest are the values
    # read from it, a default standing in for an absent attribute. Read-only. Keyed by account id.
    @classmethod
    def _load_account_data(cls, account_id: int) -> SimpleNamespace:
        row = cls._read("SELECT * FROM accounts WHERE id=:id", [(":id", account_id)], named=True)
        attributes = {}
        if row is not None:
            query = cls._exec("SELECT datatype, value FROM account_data WHERE account_id=:id ORDER BY datatype",
                              [(":id", account_id)])
            while query.next():
                datatype, value = cls._read_record(query, cast=[int, str])
                attributes[datatype] = value
            row['data'] = attributes
        record = SimpleNamespace(row=row)
        record.name = row['name'] if row is not None else None
        record.currency_id = row['currency_id'] if row is not None else None
        # An account that does not exist is Closed, not Active: JalAccount(0) is the "no such account"
        # sentinel that is passed around all over the application, and it must answer is_active() with False.
        record.status = int(row['status']) if row is not None else AccountStatus.Closed
        record.investing = bool(row['investing']) if row is not None else False
        record.organization_id = int(row['organization_id']) if row is not None else PredefinedAgents.Empty
        record.reconciled = int(row['reconciled_on']) if row is not None else 0
        record.type = int(row['account_type']) if row is not None else PredefinedAccountType.Cash
        record.number = attributes.get(AccountData.Number, '')
        record.country_id = int(attributes[AccountData.Country]) if AccountData.Country in attributes else 0
        record.precision = int(attributes[AccountData.Precision]) if AccountData.Precision in attributes else Setup.DEFAULT_ACCOUNT_PRECISION
        credit = attributes.get(AccountData.Credit, '0')
        record.credit_limit = Decimal(credit) if credit else Decimal('0')
        record.address = attributes.get(AccountData.Address, '')
        try:
            record.chain = int(attributes[AccountData.Chain])
        except (KeyError, TypeError, ValueError):
            record.chain = AssetLocation.UNDEFINED
        try:
            record.deposit_end = int(attributes[AccountData.DepositEnd])
        except (KeyError, TypeError, ValueError):
            record.deposit_end = 0
        try:
            record.deposit_rate = Decimal(attributes[AccountData.DepositRate])
        except (KeyError, TypeError, ArithmeticError):
            record.deposit_rate = Decimal('0')
        try:
            record.tag_id = int(attributes[AccountData.Tag])
        except (KeyError, TypeError, ValueError):
            record.tag_id = 0
        # 0 stands for "not known", which is what every account created before these attributes existed carries.
        # It is not the same as "opened at the epoch" and no reader may treat it as a date.
        try:
            record.opened_on = int(attributes[AccountData.OpenDate])
        except (KeyError, TypeError, ValueError):
            record.opened_on = 0
        try:
            record.closed_on = int(attributes[AccountData.CloseDate])
        except (KeyError, TypeError, ValueError):
            record.closed_on = 0
        return record

    # Returns a JalAccount matching 'number'+'currency' in 'data', or an empty JalAccount (id()==0) if not found
    @classmethod
    def find(cls, data: dict) -> "JalAccount":
        if 'number' not in data or 'currency' not in data:
            return cls(0)
        return cls(cls._find_account(data))

    @classmethod
    def _find_account(cls, data: dict) -> int:
        account_id = cls._read("SELECT a.id FROM accounts a "
                               "JOIN account_data d ON d.account_id=a.id AND d.datatype=:number_type "
                               "WHERE d.value=:account_number AND a.currency_id=:currency",
                               [(":number_type", AccountData.Number),
                                (":account_number", data['number']), (":currency", data['currency'])],
                               check_unique=True)
        return account_id if account_id else 0

    # The one account in use whose card has these last 4 digits, in the given currency (any if 0); an empty JalAccount
    # if none or several match. One card may stand for several accounts, one per currency, which the currency settles
    @classmethod
    def find_by_card(cls, digits: str, currency_id: int = 0) -> "JalAccount":
        found = []
        hidden = ','.join(str(int(x)) for x in PredefinedAccountType.hidden_types())
        query = cls._exec("SELECT a.id, d.value FROM accounts a "
                          "JOIN account_data d ON d.account_id=a.id AND d.datatype=:card_type "
                          "WHERE (a.currency_id=:currency OR :currency=0) AND a.status>=:min_status "
                          f"AND a.account_type NOT IN ({hidden})",
                          [(":card_type", AccountData.CardDigits), (":currency", currency_id),
                           (":min_status", AccountStatus.Background)])
        while query.next():
            account_id, value = cls._read_record(query, cast=[int, str])
            if digits in re.findall(r'(?<!\d)\d{4}(?!\d)', value):
                found.append(account_id)
        return cls(found[0]) if len(found) == 1 else cls(0)

    # The accounts not closed, deposit boxes included, that are marked with 'identity' (ImportIdentity) as ImportId
    @classmethod
    def find_by_import_id(cls, identity: int) -> list:
        accounts = []
        query = cls._exec("SELECT a.id FROM accounts a "
                          "JOIN account_data d ON d.account_id=a.id AND d.datatype=:import_type "
                          "WHERE d.value=:identity AND a.status>=:min_status ORDER BY a.id",
                          [(":import_type", AccountData.ImportId), (":identity", str(identity)),
                           (":min_status", AccountStatus.Background)])
        while query.next():
            accounts.append(cls(cls._read_record(query, cast=[int])))
        return accounts

    # Method returns a list of JalAccount objects with given filters (combined with AND):
    # investing_only - return only investing accounts (false by default)
    # min_status - the lowest AccountStatus to return, i.e. the widest view is AccountStatus.Closed. The default
    #              keeps out what has been closed and returns everything still in use, which is what 'active_only'
    #              meant when the status was a boolean.
    # currency_id - return only accounts with given currency (or all if 0)
    # include_hidden - also return accounts of the types the user never sees (PredefinedAccountType._HIDDEN, i.e.
    #                  deposit boxes). It is False by default so that a caller which doesn't know about them - and
    #                  every caller written before they existed - keeps behaving exactly as it did.
    @classmethod
    def get_all_accounts(cls, investing_only: bool = False, min_status: int = AccountStatus.Background,
                         currency_id: int = 0, include_hidden: bool = False) -> list:
        accounts = []
        all_types = 0 if investing_only else 1
        sql_txt = "SELECT id FROM accounts WHERE investing >= (1-:all_types) AND status >= :min_status"
        sql_parameters = [(":all_types", all_types), (":min_status", min_status)]
        if not include_hidden:
            hidden = ','.join(str(int(x)) for x in PredefinedAccountType.hidden_types())
            sql_txt += f" AND account_type NOT IN ({hidden})"
        if currency_id:
            sql_txt += " AND currency_id=:currency_id"
            sql_parameters += [(":currency_id", currency_id)]
        query = cls._exec(sql_txt, sql_parameters)
        while query.next():
            account_id = cls._read_record(query, cast=[int])
            accounts.append(JalAccount(account_id))
        return accounts

    @classmethod
    def any_exists(cls) -> bool:
        return cls._read("SELECT id FROM accounts LIMIT 1") is not None

    # The account that holds 'address' on the given chain, or None when there is no single such account.
    # Both the chain and the address must match: one address is commonly registered once per chain, and the assets a
    # movement carries stay on the chain they moved on. An address matching several accounts of one chain is left
    # unresolved - nothing here can tell which of them a movement belongs to, and guessing books money into the wrong
    # account (ChainFetcher._own_wallet refuses it the same way while a statement is being built).
    #
    # Hidden accounts are searched too: a staking box is hidden from every picker precisely because it is not an
    # account the user handles by hand, and yet it is the one thing an address may resolve to besides a wallet -
    # which is what settles a stake or an unstake without asking anybody (see _ADDRESSED_TYPES).
    @classmethod
    def at_address(cls, location_id: int, address: str):
        address = normalize_address(location_id, address)
        if not address or not location_id:
            return None
        matched = [x for x in cls.get_all_accounts(include_hidden=True)
                   if x.account_type() in cls._ADDRESSED_TYPES and x.chain() == location_id
                   and normalize_address(location_id, x.address()) == address]
        return matched[0] if len(matched) == 1 else None

    # Investing accounts with an operation in [begin, end) that is a tax event or a base-impacting cost - the SQL twin of
    # LedgerTransaction.taxable(), kept in step with it by tests/test_tax_status.py. Trades are read from the deals
    # they closed, so the ledger has to be built. The window is widened by ZONE_SPAN at each end because it is put to
    # the database in stored instants while a report counts its period on its jurisdiction's clock: offering an account
    # too many is harmless, the report itself decides which period each operation falls in.
    @classmethod
    def get_taxable_accounts(cls, begin: int, end: int) -> list:
        operations = jal.db.operations
        begin -= ZONE_SPAN
        end += ZONE_SPAN
        no_event_incomes = ','.join(str(x) for x in (operations.AssetIncome.DustAttack,
                                                     operations.AssetIncome.RebaseAdjustment))
        lost_positions = ','.join(str(x) for x in operations.CorporateAction.NoResults)
        accounts = []
        query = cls._exec(
            "SELECT id FROM accounts WHERE investing=1 AND id IN ("
            "SELECT account_id FROM asset_payments WHERE timestamp>=:y_b AND timestamp<=:y_e "
            "UNION "
            f"SELECT account_id FROM asset_incomes WHERE timestamp>=:y_b AND timestamp<=:y_e AND type NOT IN ({no_event_incomes}) "
            "UNION "
            "SELECT account_id FROM trades_closed WHERE close_otype=:trade AND close_timestamp>=:y_b AND close_timestamp<=:y_e "
            "UNION "
            "SELECT account_id FROM swaps WHERE timestamp>=:y_b AND timestamp<=:y_e "
            "UNION "
            "SELECT account_id FROM conversions WHERE timestamp>=:y_b AND timestamp<=:y_e "
            "UNION "
            "SELECT a.account_id FROM asset_actions AS a JOIN asset_action_results AS r ON r.action_id=a.oid "
            f"WHERE a.timestamp>=:y_b AND a.timestamp<=:y_e AND a.type NOT IN ({lost_positions}) AND r.keep_date=0 "
            "UNION "
            "SELECT a.account_id FROM actions AS a JOIN action_details AS d ON d.pid=a.oid "
            "WHERE a.timestamp>=:y_b AND a.timestamp<=:y_e AND d.category_id IN (:interest, :fees)"
            ") ORDER BY id",
            [(":y_b", begin), (":y_e", end), (":trade", operations.LedgerTransaction.Trade),
             (":interest", PredefinedCategory.Interest), (":fees", PredefinedCategory.Fees)])
        while query.next():
            account_id = cls._read_record(query, cast=[int])
            accounts.append(JalAccount(account_id))
        return accounts

    def dump(self):
        return self._record.row

    def dump_actions(self):
        actions = []
        query = self._exec("SELECT * FROM actions WHERE account_id=:id", [(":id", self._id)])
        while query.next():
            actions.append(self._read_record(query))
        for action in actions:
            query = self._exec("SELECT * FROM action_details WHERE pid=:oid", [(":oid", action[0])])
            while query.next():
                action.append(self._read_record(query))
        return actions

    # Returns everything from 'asset_payments' table associated with current account - used in test cases only
    def dump_asset_payments(self):
        payments = []
        query = self._exec("SELECT * FROM asset_payments WHERE account_id=:id", [(":id", self._id)])
        while query.next():
            payments.append(self._read_record(query))
        return payments

    # Returns everything from 'asset_incomes' table associated with current account - used in test cases only
    def dump_asset_incomes(self):
        incomes = []
        query = self._exec("SELECT * FROM asset_incomes WHERE account_id=:id", [(":id", self._id)])
        while query.next():
            incomes.append(self._read_record(query))
        return incomes

    # Returns everything from 'trades' table associated with current account - used in test cases only
    def dump_trades(self):
        trades = []
        query = self._exec("SELECT * FROM trades WHERE account_id=:id", [(":id", self._id)])
        while query.next():
            trades.append(self._read_record(query))
        return trades

    # Returns every fee borne by this account - used in test cases only
    def dump_fees(self):
        fees = []
        query = self._exec("SELECT * FROM fees WHERE account_id=:id ORDER BY operation_id, idx", [(":id", self._id)])
        while query.next():
            fees.append(self._read_record(query))
        return fees

    # Returns everything from 'transfers' table associated with current account - used in test cases only
    def dump_transfers(self):
        transfers = []
        query = self._exec(
            "SELECT * FROM transfers WHERE withdrawal_account=:id OR deposit_account=:id "
            "OR oid IN (SELECT operation_id FROM fees WHERE account_id=:id)",
            [(":id", self._id)])
        while query.next():
            transfers.append(self._read_record(query))
        return transfers

    def dump_corporate_actions(self):
        actions = []
        query = self._exec("SELECT * FROM asset_actions WHERE account_id=:id", [(":id", self._id)])
        while query.next():
            actions.append(self._read_record(query))
        for action in actions:
            query = self._exec("SELECT * FROM asset_action_results WHERE action_id=:id", [(":id", action[0])])
            while query.next():
                action.append(self._read_record(query))
        return actions

    # Returns database id of the account
    def id(self) -> int:
        return self._id

    # Returns the account type (one of PredefinedAccountType values)
    def account_type(self) -> int:
        return self._record.type

    # Returns the translated name of the account type
    def type_name(self) -> str:
        return PredefinedAccountType().get_name(self._record.type)

    # Returns the icon filename (a JalIcon key) for this account's type
    def type_icon(self) -> str:
        return self._TYPE_ICONS.get(self._record.type, '')

    # Returns the on-chain address of a wallet account ('' if the account has none)
    def address(self) -> str:
        return self._record.address

    # Returns the blockchain of a wallet account as one of AssetLocation.BLOCKCHAINS (UNDEFINED if not set)
    def chain(self) -> int:
        return self._record.chain

    # Maturity date of a deposit box (0 if it isn't known)
    def deposit_end(self) -> int:
        return self._record.deposit_end

    # Nominal interest rate of a deposit box, per cent per annum (0 if it isn't known)
    def deposit_rate(self) -> Decimal:
        return self._record.deposit_rate

    # How much attention the account is due, and whether it is still in use at all - one of AccountStatus.
    # A deposit box that was emptied is set to Closed, which is what keeps the pile of past deposits out of every
    # default view (they all ask for a status above Closed).
    def set_status(self, status: int) -> None:
        if not self._id:
            return
        _ = self._exec("UPDATE accounts SET status=:status WHERE id=:id",
                       [(":status", int(status)), (":id", self._id)])
        self._record = self.db_cache.update_data(self._load_account_data, (self._id,))

    # Returns the icon filename (a JalIcon key) for a given account type
    @classmethod
    def get_type_icon(cls, type_id: int) -> str:
        return cls._TYPE_ICONS.get(type_id, '')

    @classmethod
    # Returns account types actually used by accounts, as {type_id(int): type_name(str)}
    def get_all_types(cls) -> dict:
        types = {}
        names = PredefinedAccountType()
        query = cls._exec("SELECT DISTINCT account_type FROM accounts")
        while query.next():
            type_id = cls._read_record(query, cast=[int])
            types[type_id] = names.get_name(type_id)
        return types

    # Returns name of the account
    def name(self) -> str:
        return self._record.name

    # Returns number of the account, empty ('') for an account that has none
    def number(self) -> str:
        return self._record.number

    # Returns currency id of the account
    def currency(self) -> int:
        return self._record.currency_id

    # Returns the account status, one of AccountStatus
    def status(self) -> int:
        return self._record.status

    # Returns True if the account is still in use - i.e. anything but closed. This is the test that decides whether
    # an account may take new operations and whether it is counted at all, and it is deliberately NOT the test for
    # how prominently it is shown - that one is is_foreground() below.
    def is_active(self) -> bool:
        return self._record.status > AccountStatus.Closed

    # Returns True if the account is one of those the user works with day to day, so it earns a row of its own in
    # the balances and holdings views. A background account is active but folded away into a single summary row.
    def is_foreground(self) -> bool:
        return self._record.status >= AccountStatus.Active

    # The accounts that ever transferred into this one
    def transfer_sources(self) -> list:
        accounts = self._read_to_list(
            "SELECT DISTINCT withdrawal_account FROM transfers "
            "WHERE deposit_account=:account AND NOT withdrawal_account IS NULL", [(":account", self._id)])
        return [JalAccount(int(x)) for x in accounts]

    # Date the account was opened, 0 if it isn't known
    def opened_on(self) -> int:
        return self._record.opened_on

    # Date the account was closed, 0 if it isn't known (which includes every account that is still open)
    def closed_on(self) -> int:
        return self._record.closed_on

    def organization(self) -> int:
        return self._record.organization_id

    # Returns country object for the account
    def country(self) -> JalCountry:
        return JalCountry(self._record.country_id)

    def set_organization(self, peer_id: int) -> None:
        if not peer_id:
            peer_id = PredefinedAgents.Empty   # 'organization_id' is NOT NULL DEFAULT (1)
        _ = self._exec("UPDATE accounts SET organization_id=:peer_id WHERE id=:id",
                       [(":id", self._id), (":peer_id", peer_id)])
        self._record = self.db_cache.update_data(self._load_account_data, (self._id,))

    def reconciled_at(self) -> int:
        return self._record.reconciled

    def reconcile(self, timestamp: int):
        _ = self._exec("UPDATE accounts SET reconciled_on=:timestamp WHERE id = :account_id",
                       [(":timestamp", timestamp), (":account_id", self._id)])
        self._record = self.db_cache.update_data(self._load_account_data, (self._id,))

    # What the blockchain held differently at the last fetch, or {} if nothing did or the account was reconciled since.
    # For the format see AccountData.BalanceCheck.
    def chain_differences(self) -> dict:
        try:
            check = json.loads(self.get_data(AccountData.BalanceCheck) or '{}')
        except json.JSONDecodeError:
            return {}
        return check if check.get('timestamp', 0) > self.reconciled_at() else {}

    def precision(self) -> int:
        return self._record.precision

    def credit_limit(self) -> Decimal:
        return self._record.credit_limit

    # The tag put on the account by the user. JalTag(0) if the account carries none.
    def tag(self) -> JalTag:
        return JalTag(self._record.tag_id)

    def set_tag(self, tag_id: int) -> None:
        if self._record.tag_id == tag_id:
            return
        self.set_data(AccountData.Tag, tag_id if tag_id else None)

    # Returns a raw per-account attribute value from 'account_data' (or 'default' if it is not set)
    def get_data(self, datatype: int, default=None):
        if self._record.row is None:
            return default
        return self._record.row['data'].get(datatype, default)

    # Writes (or, when 'value' is None, removes) a per-account attribute in 'account_data' and refreshes the cache
    def set_data(self, datatype: int, value) -> None:
        if not self._id:
            return
        if value is None:
            _ = self._exec("DELETE FROM account_data WHERE account_id=:id AND datatype=:datatype",
                           [(":id", self._id), (":datatype", datatype)])
        else:
            _ = self._exec("INSERT OR REPLACE INTO account_data(account_id, datatype, value) "
                           "VALUES(:id, :datatype, :value)",
                           [(":id", self._id), (":datatype", datatype), (":value", str(value))])
        self._record = self.db_cache.update_data(self._load_account_data, (self._id,))

    # Operations that are deleted together with the account (the ones that cascade from it)
    _OWN_OPERATIONS = ("SELECT oid FROM actions WHERE account_id=:id "
                       "UNION SELECT oid FROM asset_payments WHERE account_id=:id "
                       "UNION SELECT oid FROM asset_incomes WHERE account_id=:id "
                       "UNION SELECT oid FROM asset_actions WHERE account_id=:id "
                       "UNION SELECT oid FROM chain_actions WHERE account_id=:id "
                       "UNION SELECT oid FROM opening_balances WHERE account_id=:id "
                       "UNION SELECT oid FROM trades WHERE account_id=:id "
                       "UNION SELECT oid FROM conversions WHERE account_id=:id "
                       "UNION SELECT oid FROM swaps WHERE account_id=:id OR in_account_id=:id "
                       "UNION SELECT oid FROM bridges WHERE out_account_id=:id OR in_account_id=:id "
                       "UNION SELECT oid FROM transfers WHERE withdrawal_account=:id OR deposit_account=:id")

    def operations_count(self) -> int:
        return self._read(f"SELECT COUNT(*) FROM ({self._OWN_OPERATIONS})", [(":id", self._id)])

    # Number of operations_count() operations that have another account on their other side
    def shared_operations_count(self) -> int:
        return self._read(
            "SELECT COUNT(*) FROM ("
            "SELECT oid FROM swaps WHERE :id IN (account_id, in_account_id) AND account_id!=in_account_id "
            "UNION SELECT oid FROM bridges WHERE :id IN (out_account_id, in_account_id) AND out_account_id!=in_account_id "
            "UNION SELECT oid FROM transfers WHERE :id IN (withdrawal_account, deposit_account) "
            "AND withdrawal_account!=deposit_account)", [(":id", self._id)])

    # Number of operations of other accounts that have a fee paid by this one
    def fees_for_others_count(self) -> int:
        return self._read("SELECT COUNT(DISTINCT operation_id) FROM fees WHERE account_id=:id "
                          f"AND operation_id NOT IN ({self._OWN_OPERATIONS})", [(":id", self._id)])

    # Returns timestamp of last operation recorded for the account
    # If future=True then include future operations
    def last_operation_date(self, future=False) -> int:
        limit = Setup.MAX_TIMESTAMP if future else now_ts()
        last_timestamp = self._read("SELECT MAX(timestamp) FROM ledger_sequence "
                                    "WHERE account_id=:account_id AND timestamp<=:now",
                                    [(":account_id", self._id), (":now", limit)])
        last_timestamp = 0 if last_timestamp == '' else last_timestamp
        return last_timestamp

    # Days between the last reconciliation and the last operation of the account.
    # An account that was never reconciled is counted from its first operation.
    def days_unreconciled(self) -> float:
        since = self.reconciled_at()
        if not since:
            since = self._read("SELECT MIN(timestamp) FROM ledger_sequence WHERE account_id=:account_id",
                               [(":account_id", self._id)]) or 0
        return (self.last_operation_date() - since) / 86400

    # Returns a list of dictionaries {"asset" JalAsset object, "amount": qty of asset, "value" initial asset value}
    # corresponding to assets present on account at given timestamp
    def assets_list(self, timestamp: int) -> list:
        assets = []
        query = self._exec(
            "WITH _last_ids AS ("
            "SELECT MAX(id) AS id, asset_id FROM ledger "
            "WHERE account_id=:account_id AND timestamp<=:timestamp AND book_account=:assets GROUP BY asset_id"
            ") "
            "SELECT l.asset_id, amount_acc, value_acc "
            "FROM ledger l JOIN _last_ids d ON l.id=d.id "
            "WHERE amount_acc!='0'",
            [(":account_id", self._id), (":timestamp", timestamp), (":assets", BookAccount.Assets)])
        while query.next():
            try:
                asset_id, amount, value = self._read_record(query, cast=[int, Decimal, Decimal])
            except TypeError:  # Skip if None is returned (i.e. there are no assets)
                continue
            assets.append({"asset": JalAsset(asset_id), "amount": amount, "value": value})
        return assets

    # Timestamp of the account's first ledger row, 0 if it has none
    def ledger_start(self) -> int:
        first = self._read("SELECT MIN(timestamp) FROM ledger WHERE account_id=:account_id", [(":account_id", self._id)])
        return 0 if first is None else int(first)

    # Return amount of asset accumulated on account at given timestamp (ordered by timestamp first: no sort in the index)
    def get_asset_amount(self, timestamp: int, asset_id: int) -> Decimal:
        asset =JalAsset(asset_id)
        if asset.type() == PredefinedAsset.Money:
            money = self._read("SELECT amount_acc FROM ledger "
                               "WHERE account_id=:account_id AND asset_id=:asset_id AND timestamp<=:timestamp "
                               "AND book_account=:money ORDER BY timestamp DESC, id DESC LIMIT 1",
                               [(":account_id", self._id), (":asset_id", asset_id),
                                (":timestamp", timestamp), (":money", BookAccount.Money)])
            money = Decimal('0') if money is None else Decimal(money)
            debt = self._read("SELECT amount_acc FROM ledger "
                              "WHERE account_id=:account_id AND asset_id=:asset_id AND timestamp<=:timestamp "
                              "AND book_account=:liabilities ORDER BY timestamp DESC, id DESC LIMIT 1",
                              [(":account_id", self._id), (":asset_id", asset_id),
                               (":timestamp", timestamp), (":liabilities", BookAccount.Liabilities)])
            debt = Decimal('0') if debt is None else Decimal(debt)
            return money + debt
        else:
            value = self._read("SELECT amount_acc FROM ledger "
                               "WHERE account_id=:account_id AND asset_id=:asset_id AND timestamp<=:timestamp "
                               "AND book_account=:assets ORDER BY timestamp DESC, id DESC LIMIT 1",
                               [(":account_id", self._id), (":asset_id", asset_id),
                                (":timestamp", timestamp), (":assets", BookAccount.Assets)])
            amount = Decimal(value) if value is not None else Decimal('0')
            return amount

    # Adds up a single decimal column of the given query. Amounts are kept as TEXT, so SQL SUM() would coerce them
    # to float and drop the digits an 18-decimal token needs; a NULL column is skipped by the query, as SUM() does.
    def _sum_column(self, sql, params) -> Decimal:
        total = Decimal('0')
        query = self._exec(sql, params)
        while query.next():
            total += self._read_record(query, cast=[Decimal])
        return total

    def get_category_turnover(self, category_id, begin, end) -> Decimal:
        return self._sum_column("SELECT amount FROM ledger WHERE account_id=:account_id AND category_id=:category "
                                "AND timestamp>=:begin AND timestamp<=:end AND amount IS NOT NULL",
                                [(":account_id", self._id), (":category", category_id), (":begin", begin), (":end", end)])

    # Returns a list of JalClosedTrade objects recorded for the account which represents normally closed trades
    # 'close_otypes' selects which kinds of closing operation to include; it defaults to Trade only, so tax reports
    # (which don't pass it) stay unchanged. The Deals report passes (Trade, Swap) to also show swap-realized deals.
    def closed_trades_list(self, asset=None, close_otypes=None, store=None, realized=False) -> list:
        if close_otypes is None:
            close_otypes = (jal.db.operations.LedgerTransaction.Trade,)
        store = jal.db.lots.LedgerLotStore() if store is None else store
        trades = []
        for deal_id in store.deals(self._id, None if asset is None else asset.id(), close_otypes, realized):
            trades.append(jal.db.closed_trade.JalClosedTrade(deal_id, store=store))
        return trades

    # Returns a list of JalOpenTrades that represents all trades that were opened for given asset at given timestamp
    # LedgerTransaction might be Trade, AssetPayment, CorporateAction or Transfer
    # Returns the latest open trades if timestamp is omitted.
    def open_trades_list(self, asset, timestamp=None, store=None) -> list:
        return jal.db.lots.LotEngine(store).lots(self, asset, timestamp)

    # Returns amount that was paid for an asset that was hold on the account during time between start_ts and end_ts,
    # valued as the ledger booked it
    # Asset payment is counted if its ex-date is between start and end or, if ex-date is missing, the timestamp of
    # payment is between start and end timestamps
    def asset_payments_amount(self, asset, start_ts, end_ts) -> Decimal:
        payments = jal.db.operations.AssetPayment.get_list(self._id, asset.id())
        payments += jal.db.operations.AssetIncome.get_list(self._id, asset.id())
        payments = [x for x in payments if (start_ts <= x.ex_date() <= end_ts) or (x.ex_date() == 0 and (start_ts <= x.timestamp() <= end_ts))]
        return sum([x.booked_value() for x in payments], Decimal('0'))

    # This account's share of the payments for 'asset' that the broker booked to its other accounts holding none of
    # it; the broker's accounts that held the asset share each payment by the quantity they held
    def linked_payments_amount(self, asset, start_ts, end_ts) -> Decimal:
        amount = Decimal('0')
        if self._record.organization_id == PredefinedAgents.Empty:
            return amount
        accounts = [x for x in self.get_all_accounts(investing_only=True, min_status=AccountStatus.Closed,
                                                     include_hidden=True)
                    if x.organization() == self._record.organization_id]
        for payer in [x for x in accounts if x.id() != self._id]:
            for payment in jal.db.operations.AssetPayment.get_list(payer.id(), asset.id()):
                if not start_ts <= (payment.ex_date() or payment.timestamp()) <= end_ts:
                    continue
                held_on = payment.ex_date() - 1 if payment.ex_date() else payment.timestamp()
                if payer.get_asset_amount(held_on, asset.id()):
                    continue
                held = {x.id(): x.get_asset_amount(held_on, asset.id()) for x in accounts}
                if held[self._id] > 0:
                    total = sum((x for x in held.values() if x > 0), Decimal('0'))
                    amount += payment.amount(currency_id=self._record.currency_id) * held[self._id] / total
        return amount

    # This method is used only in TaxesFlowRus.prepare_flow_report() to get money/asset flow for russian tax report
    # direction is "in" or "out"
    # flow_type: MONEY_FLOW or ASSETS_FLOW to get flow of money or assets value
    # The window is half-open [begin, end), like JalCategory.get_operations(): a movement stamped at 'end'
    # belongs to the next period and must not be counted in this one as well.
    def get_flow(self, begin, end, flow_type, direction):
        signs = {'in': +1, 'out': -1}
        sign = signs[direction]
        # Postings are selected without their sign and both summed and filtered as Decimal below - the column is TEXT
        # and any arithmetic left to SQL, the sign test included, would go through float.
        sql = {
            self.MONEY_FLOW: f"SELECT amount FROM ledger WHERE amount IS NOT NULL AND (book_account={BookAccount.Money} OR book_account={BookAccount.Liabilities})",
            self.ASSETS_FLOW: f"SELECT value FROM ledger WHERE value IS NOT NULL AND book_account={BookAccount.Assets} AND otype!={jal.db.operations.LedgerTransaction.CorporateAction}"
        }
        total = Decimal('0')
        query = self._exec(sql[flow_type] + " AND account_id=:account_id AND timestamp>=:begin AND timestamp<:end",
                           [(":account_id", self._id), (":begin", begin), (":end", end)])
        while query.next():
            amount = sign * self._read_record(query, cast=[Decimal])
            if amount > 0:   # Only what moves in the asked direction makes the flow
                total += amount
        return total

    # What the account's balance at 'timestamp' is made of, in the account's currency:
    # - 'money' and 'assets' are what the ledger holds;
    # - 'accrued' is what is earned but not booked yet: growth measured on chain without any operation (interest folded
    #   into an Aave aToken, a validator's rewards, see JalChainBalance.accrual()) and what a distributor owes the
    #   account (e.g. unclaimed Merkl rewards, see JalReceivable.claims()).
    # 'gaps' is a ValuationGaps that collects what has no quote or an old one
    def valuation(self, timestamp: int, gaps=None) -> dict:
        value, accrued = Decimal('0'), Decimal('0')
        for asset_data in self.assets_list(timestamp):
            asset = asset_data['asset']
            quote_ts, quote = asset.quote(timestamp, self.currency())
            if gaps is not None:
                gaps.add(asset, self.currency(), quote_ts, timestamp)
            value += asset_data['amount'] * quote
            accrued += jal.db.chain_balance.JalChainBalance().accrual(self._id, asset.id(), timestamp)['delta'] * quote
        accrued += jal.db.receivable.JalReceivable().value(self._id, timestamp, self.currency(), gaps)
        return {'money': self.get_asset_amount(timestamp, self.currency()), 'assets': value, 'accrued': accrued}

    def balance(self, timestamp: int, gaps=None) -> Decimal:
        return sum(self.valuation(timestamp, gaps).values(), Decimal('0'))

    # What closing the account at 'timestamp' writes off: the cash as a Spending and every asset as a Write-off, both
    # to the Losses category. Returns (refusals, records): why it can't be closed, and the [(otype, data)] to create.
    def closure_plan(self, timestamp: int, note: str = '') -> tuple:
        refusals = []
        if not self.is_active():
            refusals.append(JalDB.tr("The account is closed already"))
        last_operation = self._last_operation_timestamp()
        if last_operation >= timestamp:
            refusals.append(JalDB.tr("The account has operations at or after the closure date"))
        if self._read("SELECT ledger_frontier FROM frontier") < last_operation:
            refusals.append(JalDB.tr("The ledger isn't up to date, rebuild it first"))
        records = []
        for asset_id, amount in self._book_amounts(BookAccount.Liabilities, timestamp):
            refusals.append(JalDB.tr("The account has a debt: ") + f"{localize_amount(-amount)} {JalAsset(asset_id).symbol()}")
        for asset_id, amount in self._book_amounts(BookAccount.Money, timestamp):
            symbol = JalAsset(asset_id).symbol()
            if asset_id != self._record.currency_id:
                refusals.append(JalDB.tr("The account holds money in another currency: ") + f"{localize_amount(amount)} {symbol}")
            elif amount < Decimal('0'):
                refusals.append(JalDB.tr("The account has a negative balance: ") + f"{localize_amount(amount)} {symbol}")
            else:
                records.append((jal.db.operations.LedgerTransaction.IncomeSpending, {
                    'timestamp': timestamp, 'account_id': self._id, 'peer_id': self._record.organization_id, 'note': note,
                    'lines': [{'category_id': PredefinedCategory.Losses, 'amount': -amount, 'note': note}]}))
        for position in self.assets_list(timestamp):
            asset, amount = position['asset'], position['amount']
            if amount < Decimal('0'):
                refusals.append(JalDB.tr("The account has a short position: ") + f"{localize_amount(amount)} {asset.symbol()}")
                continue
            symbol_id = asset.listing_id(self._record.currency_id) or asset.active_symbol_ids()[0]
            records.append((jal.db.operations.LedgerTransaction.CorporateAction, {
                'timestamp': timestamp, 'account_id': self._id, 'type': jal.db.operations.CorporateAction.WriteOff,
                'symbol_id': symbol_id, 'qty': amount, 'note': note, 'outcome': []}))
        for claim in jal.db.receivable.JalReceivable().claims(self._id, timestamp):
            refusals.append(JalDB.tr("The account is still owed: ")
                            + f"{localize_amount(claim['amount'])} {JalAsset(claim['asset_id']).symbol()} ({claim['source']})")
        return refusals, records

    # Closes the account as closure_plan() describes and sets it Closed; the ledger is to be rebuilt from 'timestamp'
    # by the caller. Returns the refusals, nothing is written when there are any.
    def close(self, timestamp: int, note: str = '') -> list:
        refusals, records = self.closure_plan(timestamp, note)
        if refusals:
            return refusals
        self.start_transaction()
        try:
            for otype, data in records:
                jal.db.operations.LedgerTransaction.create_new(otype, data)
            self.set_status(AccountStatus.Closed)
        except Exception:
            self.rollback_transaction()
            raise
        self.commit_transaction()
        return []

    # The latest moment an operation touches the account, read from the operation tables themselves:
    # 'ledger_sequence' is refreshed by a rebuild only and misses whatever was written since
    def _last_operation_timestamp(self) -> int:
        parts = " UNION ALL ".join(f"SELECT timestamp, account_id FROM ({x.sequence_parts()})"
                                   for x in jal.db.operations.LedgerTransaction.operation_classes())
        last = self._read(f"SELECT MAX(timestamp) FROM ({parts}) WHERE account_id=:account_id",
                          [(":account_id", self._id)])
        return 0 if last in ('', None) else int(last)

    # Non-zero amounts that the given book holds for the account at 'timestamp', as [(asset_id, amount)]
    def _book_amounts(self, book: int, timestamp: int) -> list:
        query = self._exec("WITH _last_ids AS (SELECT MAX(id) AS id FROM ledger "
                           "WHERE account_id=:account_id AND timestamp<=:timestamp AND book_account=:book "
                           "GROUP BY asset_id) "
                           "SELECT l.asset_id, l.amount_acc FROM ledger l JOIN _last_ids d ON l.id=d.id",
                           [(":account_id", self._id), (":timestamp", timestamp), (":book", book)])
        amounts = []
        while query.next():
            asset_id, amount = self._read_record(query, cast=[int, Decimal])
            if amount != Decimal('0'):
                amounts.append((asset_id, amount))
        return amounts


class JalAccountCreator(JalDB):
    # Creates a new account, or - if an account with the same 'number' already exists under a different
    # currency - clones that account into 'currency_id' instead (name is then derived from the existing
    # account's name with the currency symbol swapped, ignoring 'name' below; see _copy_similar_account()).
    def __init__(self, currency_id: int, number: str, name: str = '', investing: int = 0,
                 organization: int = PredefinedAgents.Empty, country: str = '',
                 precision: int = Setup.DEFAULT_ACCOUNT_PRECISION,
                 account_type: int = PredefinedAccountType.Cash,
                 address: str = '', chain: int = AssetLocation.UNDEFINED) -> None:
        super().__init__()
        # Chain and address are checked before anything is written: the account row is inserted and committed
        # below, so a failure raised later would leave a half-created account behind.
        address = self._validated_address(account_type, address, chain)
        similar_id = None
        # Cloning by account number exists for a broker account held in several currencies. A wallet is identified
        # by its address and never by a number, and the clone path doesn't store attributes at all - going through
        # it would produce a wallet without an address, bypassing the mandatory set checked above.
        if number and account_type != PredefinedAccountType.Wallet:
            similar_id = self._read("SELECT account_id FROM account_data WHERE datatype=:number_type AND value=:number",
                                    [(":number_type", AccountData.Number), (":number", number)])
        if similar_id:
            self._id = self._copy_similar_account(similar_id, currency_id)
        else:
            if not name:
                name = number + '.' + JalAsset(currency_id).symbol()
            query = self._exec(
                "INSERT INTO accounts (name, status, investing, currency_id, organization_id, account_type) "
                "VALUES(:name, :status, :investing, :currency, :organization, :account_type)",
                [(":name", name), (":status", AccountStatus.Active), (":investing", investing),
                 (":currency", currency_id), (":organization", organization),
                 (":account_type", account_type)], commit=True)
            self._id = query.lastInsertId()
            self._store_attributes(number=number, country=country, precision=precision, account_type=account_type,
                                   address=address, chain=chain)
        # Refresh the newly created row in JalAccount's shared cache. A plain JalAccount(self._id) would
        # self-load on a cache miss, but doing it explicitly also overwrites a possibly stale (e.g. None)
        # entry cached for this id before the account existed.
        JalAccount.db_cache.update_data(JalAccount._load_account_data, (self._id,))

    def id(self) -> int:
        return self._id

    # Finalizes staging and returns a normal, cacheable JalAccount for subsequent use.
    def commit(self) -> JalAccount:
        return JalAccount(self._id)

    # Checks the chain/address pair given to the constructor and returns the address in the form it has to be
    # stored in. SQLite compares TEXT case-sensitively, so an address is always kept in the canonical form of its
    # chain - otherwise a lookup by the very same address may fail to find it back.
    # Raises ValueError on anything that can't be stored, before any row is written.
    @staticmethod
    def _validated_address(account_type: int, address: str, chain: int) -> str:
        if account_type == PredefinedAccountType.Wallet:
            # The whole mandatory set of a wallet is checked here and not only in _enforce_mandatory_attributes():
            # that one runs after the account row has been inserted and committed, so relying on it alone would
            # leave a half-created wallet behind whenever it fires.
            if chain not in AssetLocation.BLOCKCHAINS:
                raise ValueError(f"A wallet account requires a blockchain, got '{chain}'")
            if not address:
                raise ValueError("A wallet account requires an address")
        if not address:
            return ''
        address = normalize_address(chain, address)
        if not is_valid_address(chain, address):
            raise ValueError(f"'{address}' is not a valid address of {AssetLocation().get_name(chain)}")
        return address

    # Per-type mandatory attributes, keyed by account type -> [AccountData.* ...]. A wallet is useless without
    # knowing which address on which chain it tracks, and both are needed before any transaction can be fetched.
    _MANDATORY_ATTRIBUTES = {
        PredefinedAccountType.Wallet: [AccountData.Address, AccountData.Chain]
    }

    # Writes the sparse per-account attributes into 'account_data' (only values that differ from their default),
    # then enforces the per-type mandatory minimal set for the import/programmatic creation path.
    def _store_attributes(self, number: str, country: str, precision: int, account_type: int,
                          address: str = '', chain: int = AssetLocation.UNDEFINED) -> None:
        if number:
            self._store_attribute(AccountData.Number, number)
        if country:
            country_id = self._read("SELECT id FROM countries WHERE code=:code", [(":code", country)])
            if country_id:
                self._store_attribute(AccountData.Country, country_id)
        if precision != Setup.DEFAULT_ACCOUNT_PRECISION:
            self._store_attribute(AccountData.Precision, precision)
        if chain != AssetLocation.UNDEFINED:
            self._store_attribute(AccountData.Chain, chain)
        if address:
            self._store_attribute(AccountData.Address, address)
        self._enforce_mandatory_attributes(account_type)

    def _store_attribute(self, datatype: int, value) -> None:
        _ = self._exec("INSERT INTO account_data(account_id, datatype, value) VALUES(:id, :datatype, :value)",
                       [(":id", self._id), (":datatype", datatype), (":value", str(value))])

    # Raises ValueError if the created account lacks an attribute its type requires (e.g. a Wallet without an
    # address). No-op while _MANDATORY_ATTRIBUTES is empty; the crypto steps populate it.
    def _enforce_mandatory_attributes(self, account_type: int) -> None:
        names = AccountData()
        for datatype in self._MANDATORY_ATTRIBUTES.get(account_type, []):
            present = self._read("SELECT id FROM account_data WHERE account_id=:id AND datatype=:datatype",
                                 [(":id", self._id), (":datatype", datatype)])
            if not present:
                raise ValueError(f"Account {self._id} of type {account_type} is missing required attribute "
                                 f"'{names.get_name(datatype)}'")

    # Creates a new account based on 'similar_id', with currency swapped to 'currency_id'.
    # Name is auto-generated by swapping the old currency symbol for the new one in the similar account's name.
    def _copy_similar_account(self, similar_id: int, currency_id: int) -> int:
        similar = JalAccount(similar_id)
        old_currency = JalAsset(similar.currency())
        new_currency = JalAsset(currency_id)
        if similar.name()[-len(old_currency.symbol()):] == old_currency.symbol():
            name = similar.name()[:-len(old_currency.symbol())] + new_currency.symbol()
        else:
            name = similar.name() + '.' + new_currency.symbol()
        query = self._exec(
            "INSERT INTO accounts (name, currency_id, status, investing, organization_id, account_type) "
            "SELECT :name, :currency, status, investing, organization_id, account_type "
            "FROM accounts WHERE id=:id", [(":id", similar.id()), (":name", name), (":currency", new_currency.id())])
        new_id = query.lastInsertId()
        # Clone the source account's per-account attributes (number/credit/country/precision, ...) too
        self._exec("INSERT INTO account_data (account_id, datatype, value) "
                   "SELECT :new_id, datatype, value FROM account_data WHERE account_id=:old_id",
                   [(":new_id", new_id), (":old_id", similar_id)])
        return new_id
