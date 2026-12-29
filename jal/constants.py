from dataclasses import dataclass
from PySide6.QtCore import Property, QObject, QLocale
from PySide6.QtWidgets import QComboBox


#-----------------------------------------------------------------------------------------------------------------------
# This class contains a list of predefined constants used by JAL
# Tags of a note on a transfer that still has to be settled: "<tag> <protocol>: <hint>. <details>"
# A tag isn't translated, so the operations list can be filtered on it; the hint is.
class TransferMark:
    CUSTODY = '[custody]'    # the asset is held for the wallet elsewhere - merge the legs or convert them
    BRIDGE = '[bridge]'      # one leg of a cross-chain move - merge it with the half on the other chain

    # The note without the tag and the hint. The hint is translated, so it is told by its place and not by its text.
    @classmethod
    def settled_note(cls, note):
        tag = next((x for x in (cls.CUSTODY, cls.BRIDGE) if note and note.startswith(x + ' ')), None)
        if tag is None:
            return note
        head, _, details = note[len(tag) + 1:].partition('. ')
        protocol = head.partition(': ')[0] if ': ' in head else ''
        return '. '.join(x for x in (protocol, details) if x)


class Setup:
    INI_FILE = "jal.ini"
    DB_PATH = "jal.sqlite"
    BACKUP_FOLDER = "backup"        # beside the database, holds the copies made before an upgrade or a restore
    BACKUP_COPIES = 3               # how many copies of each kind are kept
    AUTO_BACKUP_DAYS = 7            # automatic backups kept: the last one of each of so many days ...
    AUTO_BACKUP_MONTHS = 12         # ... months ...
    AUTO_BACKUP_YEARS = 5           # ... and years that have a backup
    DB_CONNECTION = "JAL.DB"
    DB_REQUIRED_VERSION = 94
    SQLITE_MIN_VERSION = "3.35"
    MAIN_WND_NAME = "JAL_MainWindow"
    SPLITTER_STATE_PREFIX = "SplitterState_"
    COLUMNS_STATE_PREFIX = "ColumnsState_"
    DIALOG_GEOMETRY_PREFIX = "DlgGeometry_"
    INIT_SCRIPT_PATH = 'jal_init.sql'
    UPDATES_PATH = 'updates'
    ICONS_PATH = "img"
    IMPORT_PATH = "data_import"
    EXPORT_PATH = "data_export"
    NDFL3_TEMPLATE_PATH = "ru_ndfl3"
    LANG_PATH = "languages"
    REPORT_PATH = "reports"
    STATEMENT_PATH = "broker_statements"
    RECEIPT_PATH = "shop_receipts"
    STATEMENT_DUMP = "statement_error_log_"
    LEDGER_DUMP = "ledger_balance_log_"
    TEMPLATE_PATH = "templates"
    TAX_REPORT_PATH = "tax_reports"
    UPDATE_PREFIX = 'jal_delta_'
    DEFAULT_ACCOUNT_PRECISION = 2
    # Most decimals shown for an amount whose precision isn't fixed by the account - a crypto quantity needs more
    # than the two digits of a money sum, but far fewer than the 18 a token may carry (see localize_amount()).
    MAX_AMOUNT_PRECISION = 8
    NULL_VALUE = '-.--'
    MAX_TIMESTAMP = 9999999999
    TOKEN_LIST_REFRESH_INTERVAL = 7 * 24 * 60 * 60   # How often allow/block token lists are re-downloaded, seconds
    TOKEN_DUST_THRESHOLD = '1'                       # Incoming token transfer below this value is treated as dust
    # Relative difference between two quantities of the same asset below which they are considered to be the same
    # number, used when open positions are matched by FIFO (see LotEngine._walk). It has to sit
    # between the rounding of a quantity adjustment (~1E-32 of the amount, the precision of the decimal context) and
    # the smallest difference that may be real (one unit of an 18-decimals token, ~1E-22 of a four-digit amount).
    LOT_QTY_TOLERANCE = '1E-25'
    # Absolute floor of that tolerance: a crumb of a bigger amount may surface in a tiny disposal; below one unit
    # of an 18-decimals token, so never a real quantity
    LOT_QTY_CRUMB = '1E-20'
    # Bounds on the quantity a rebasing receipt token may be found to have gained without announcing it, which is
    # what AssetIncome.RebaseAdjustment books (see RebaseResidue.absorb()). The shortage has to pass BOTH.
    # The relative one is the real gate and needs no quote: the residue is the truncation of a scaled balance, some
    # units of the token's last decimal against a whole position - 6E-11 in the case this was built from - while the
    # smallest genuinely missing operation would be many orders of magnitude larger. The value one is a second fence
    # for a big position in a valuable token, where even 1E-9 of it could be money; it applies only when the asset
    # can be priced at all, since an unpriced one is already held by the relative bound.
    REBASE_RESIDUE_TOLERANCE = '1E-9'                # of the quantity the operation converts
    REBASE_RESIDUE_MAX_VALUE = '0.01'                # in the account's currency
    COST_RESIDUE_TOLERANCE = '1E-9'                  # of a position's value: a cost below it is a rounding residue
    ICON_STORED_SIZE = 64
    REPO_URL = "https://github.com/titov-vv/jal"
    DOCS_URL = "https://titov-vv.github.io/jal/"   # GitHub Pages site built from the repository's docs/ folder
    DOC_MANUAL = "manual"
    DOC_README = "docs"
    DOC_FAQ = "faq"
    DOC_ERRORS = "err"
    HELP_DOCUMENTS = {                     # Pages that the Help menu opens in a browser, as paths relative to DOCS_URL.
        DOC_MANUAL: {'en': "manual/"},                                         # A document that has no page in the language
        DOC_README: {'en': "", 'ru': "README.ru"},                             # currently selected falls back to the english
        DOC_FAQ: {'en': "manual/13-troubleshooting", 'ru': "FAQ.ru"},          # one - the manual is english-only for now.
        DOC_ERRORS: {'en': "error_description", 'ru': "error_description.ru"}
    }

# ----------------------------------------------------------------------------------------------------------------------
# Constants to define presentation of database columns in UI views.

class CmWidth:
    WIDTH_STRETCH = -1  # special value for column width to indicate stretching to fill available space
    WIDTH_DATETIME = -2  # special value for datetime column width
    WIDTH_DATE = -3      # special value for date column width


class CmReference:
    TAG = 1
    PEER = 2
    ASSET_VIA_SYMBOL = 4  # column stores an asset id, but user selects it via one of asset's symbols

class CmDelegate:
    BOOL = 'bool'
    CONSTANT = 'constant'  # fixed code enum (delegate_details = a PredefinedList subclass, e.g. PredefinedAccountType)
    FLOAT = 'float'
    GRID = 'grid'
    LOOKUP = 'lookup'
    REFERENCE = 'reference'
    TIMESTAMP = 'timestamp'  # a full timestamp shown as a date and the time of day
    DATE = 'date'            # a timestamp shown as a date alone, without the time of day
    TIMEZONE = 'timezone'    # an IANA time zone name, picked from the ones the system knows

@dataclass
class CmColumn:    # column metadata for custom models
    name: str                    # DB column name
    header: str                  # Column header title
    width: int | None = None     # Width of the column
    hide: bool = False           # True = hide the column from the view
    sort: bool = False           # True = enable sorting by this column
    group: bool = False          # True = enable grouping by this column
    default: bool = False        # True = this is the default column to show as item name
    details: bool = False        # True = this column contains details to show in item related widgets
    icon: bool = False           # True = this column shows the icon of the element its row stands for, before the text
    delegate_type: str | None = None            # one of CmDelegate values that defines formatting/editing delegate for the column
    delegate_details: str | int | None = None   # additional details for delegate (e.g. number of decimal places for FLOAT delegate)

#-----------------------------------------------------------------------------------------------------------------------
# This class is initialized with global values that is used by JAL
class JalGlobals:
    number_decimal_point = None
    number_group_separator = None

    def __init__(self):
        if self.number_decimal_point is None:
            JalGlobals.init_values()

    @classmethod
    def init_values(cls):
        cls.number_decimal_point = QLocale().decimalPoint()
        cls.number_group_separator = QLocale().groupSeparator()


#-----------------------------------------------------------------------------------------------------------------------
class BookAccount:  # PREDEFINED BOOK ACCOUNTS
    Costs = 1
    Incomes = 2
    Money = 3
    Assets = 4
    Liabilities = 5
    Transfers = 6
    # 7 was 'Savings' - the book that held term deposit money while a deposit was an operation. A deposit is an
    # account of its own now (PredefinedAccountType.Deposit), so its money sits in the ordinary Money book and the
    # "not spendable cash" distinction comes from the account type instead. The number is left unused on purpose:
    # re-using it would silently re-interpret any 'ledger' row that a stale cache still holds.
    Opening = 8   # The other side of what was owned when the records began, neither income nor spending


class PredefinedList:
    _INTERNAL = []   # Values that the application maintains itself - they are shown but never chosen by the user

    def __init(self):
        self._names = {}

    def __contains__(self, key) -> bool:  # Overriding 'in' operator
        return key in self._names

    @classmethod
    def is_internal(cls, type_id) -> bool:
        return type_id in cls._INTERNAL

    def get_name(self, name_id, default='') -> str:
        try:
            return self._names[name_id]
        except KeyError:
            return default

    def get_all_names(self) -> dict:
        return self._names

    # Internal values are not offered for selection - only the application writes them
    def load2combo(self, combobox, with_empty=False):
        combobox.clear()
        if with_empty:
            combobox.addItem('', userData=None)
        for item in self._names:
            if self.is_internal(item):
                continue
            combobox.addItem(self._names[item], userData=item)


class PredefinedAgents(PredefinedList, QObject):  # These constant is linked with 'agents' table initial value and should be present in DB
    db_update_query = "UPDATE agents SET name=:name WHERE id=:id"
    Empty = 1            # Protected by JalPeer and PeerTreeModel

    def __init__(self):
        super().__init__()
        self._names = {
            self.Empty: self.tr("None")
        }

class PredefinedCategory(PredefinedList, QObject):  # These constants are linked with 'categories' table initial values and should be present in DB
    db_update_query = "UPDATE categories SET name=:name WHERE id=:id"
    Income = 1             # Protected by JalCategory and CategoryTreeModel
    Spending = 2
    Profits = 3
    # 4 was "Starting balance", which is an operation of its own now (OpeningBalance)
    Fees = 5
    Taxes = 6
    Dividends = 7
    Interest = 8
    Profit = 9
    Discounts = 10
    Losses = 11

    def __init__(self):
        super().__init__()
        self._names = {
            self.Income: self.tr("Income"),
            self.Spending: self.tr("Spending"),
            self.Profits: self.tr("Profits"),
            self.Fees: self.tr("Fees"),
            self.Taxes: self.tr("Taxes"),
            self.Dividends: self.tr("Dividends"),
            self.Interest: self.tr("Interest"),
            self.Profit: self.tr("Results of investments"),
            self.Discounts: self.tr("Discounts"),
            self.Losses: self.tr("Losses")
        }

class PredefinedTags(PredefinedList, QObject):   # Legacy 'Account type' tag seed rows (2-5); superseded by PredefinedAccountType. Kept only to document the still-seeded tag rows; no longer referenced in code.
    db_update_query = "UPDATE tags SET tag=:name WHERE id=:id"
    AccountType = 1
    CashAccount = 2
    BankAccount = 3
    CardAccount = 4
    BrokerAccount = 5

    def __init__(self):
        super().__init__()
        self._names = {
            self.AccountType: self.tr("Account type"),
            self.CashAccount: self.tr("Cash"),
            self.BankAccount: self.tr("Bank account"),
            self.CardAccount: self.tr("Card"),
            self.BrokerAccount: self.tr("Broker account")
        }


class PredefinedAccountType(PredefinedList, QObject):
    Cash = 2
    Bank = 3
    Card = 4
    Broker = 5
    Wallet = 6     # Crypto wallet
    Deposit = 7    # A term deposit "box": money handed over to a bank for a term, kept as an account of its own
    CEX = 8        # Centralized crypto exchange: assets are held by the exchange, not on a chain the user controls
    Staking = 9    # A staking "box": an ASSET held for the wallet by a container it was staked into - a validator's
                   # stake account, a venue's staking balance, a custody contract that issues no receipt token. The
                   # same "a box is an account" pattern as Deposit, one step further: what it
                   # holds is an asset rather than money, so nothing here is denominated in the account's currency.

    # Types the user never picks and never creates by hand - the application writes such accounts itself (a deposit
    # box is created by the Deposits window, a staking box by the Staked positions one). They are filtered out of
    # every account picker by one baseline filter in AccountListModel, which every selector in the application goes
    # through, and of the account type combo box.
    _HIDDEN = [Deposit, Staking]

    def __init__(self):
        super().__init__()
        self._names = {
            self.Cash: self.tr("Cash"),
            self.Bank: self.tr("Bank account"),
            self.Card: self.tr("Card"),
            self.Broker: self.tr("Broker account"),
            self.Wallet: self.tr("Wallet"),
            self.Deposit: self.tr("Term deposit"),
            self.CEX: self.tr("Crypto exchange"),
            self.Staking: self.tr("Staking")
        }

    @classmethod
    def is_hidden(cls, type_id) -> bool:
        return type_id in cls._HIDDEN

    # Account types that are never offered to the user, as a list of ids
    @classmethod
    def hidden_types(cls) -> list:
        return list(cls._HIDDEN)

    # Hidden types are not offered for selection - only the application creates accounts of them
    def load2combo(self, combobox, with_empty=False):
        combobox.clear()
        if with_empty:
            combobox.addItem('', userData=None)
        for item in self._names:
            if self.is_hidden(item):
                continue
            combobox.addItem(self._names[item], userData=item)


# How much attention an account is due, and whether it is still in use at all. Values are ORDINAL and every filter
# asks for 'status >= <minimum>', so a wider view is simply a lower bound - which keeps the check a plain indexed
# comparison on the paths that run once per account. They are spaced by ten so a level can be inserted between two
# of them without renumbering what is already stored.
class AccountStatus(PredefinedList, QObject):
    Closed = 0       # Ceased to exist: no new operations are expected, it is kept for the historical record only
    Background = 10  # Holds real value but needs no daily attention - shown as one folded group, not row by row
    Active = 20      # In regular use, shown in full

    def __init__(self):
        super().__init__()
        self._names = {
            self.Closed: self.tr("Closed"),
            self.Background: self.tr("Background"),
            self.Active: self.tr("Active")
        }
        # What a view calls the same value when it stands for "show this and everything above it"
        self._visibility_names = {
            self.Active: self.tr("Active accounts only"),
            self.Background: self.tr("With background accounts"),
            self.Closed: self.tr("With closed accounts")
        }

    # {minimal status: name of the view it opens}, from the narrowest view to the widest
    def visibility_names(self) -> dict:
        return self._visibility_names


# How a swap is booked, stored in 'swaps.treatment': a sale realizes the result, a conversion carries the lots over
class SwapTreatment(PredefinedList, QObject):
    Auto = 0         # Resolved at every rebuild from AssetData.PeggedTo of the two assets
    Sale = 1
    Conversion = 2

    def __init__(self):
        super().__init__()
        self._names = {
            self.Auto: self.tr("Auto"),
            self.Sale: self.tr("Sale"),
            self.Conversion: self.tr("Conversion")
        }


class PredefinedAsset(PredefinedList, QObject):
    Money = 1
    Stock = 2
    Bond = 3
    ETF = 4
    Commodity = 5
    Derivative = 6
    Forex = 7
    Fund = 8
    Crypto = 9

    def __init__(self):
        super().__init__()
        self._names = {
            self.Money: self.tr("Money"),
            self.Stock: self.tr("Shares"),
            self.Bond: self.tr("Bonds"),
            self.ETF: self.tr("ETFs"),
            self.Commodity: self.tr("Commodities"),
            self.Derivative: self.tr("Derivatives"),
            self.Forex: self.tr("Forex"),
            self.Fund: self.tr("Funds"),
            self.Crypto: self.tr("Crypto-currency")
        }


# Possible types of symbol identifiers that are used in "symbol_ids" table
class SymbolId(PredefinedList, QObject):
    UUID = 0
    FIGI = 1
    ISIN = 2
    ITIN = 3
    CUSIP = 4
    REG_CODE = 5  # Registration code of the security
    ISO4217_CODE = 6  # Currency code according to ISO 4217 standard
    ETH_ADDRESS = 7  # Ethereum contract address
    ARB_ADDRESS = 8  # Arbitrum contract address
    SOL_ADDRESS = 9  # Solana SPL mint address
    TRX_ADDRESS = 10  # Tron TRC-20 contract address
    HL_ADDRESS = 11  # Hyperliquid (HyperCore) token id - the canonical identity of a spot token
    # A Hyperliquid token may additionally be deployed on HyperEVM, and then it has a contract address there too.
    # It is a second identifier rather than the identity: it is optional (HYPE has none) and it belongs to another
    # chain. It is kept because DeFiLlama indexes most Hyperliquid tokens by it - see llama_coin_key().
    HL_EVM_ADDRESS = 12
    AVAX_ADDRESS = 13  # Avalanche C-chain contract address
    CONID = 14  # Interactive Brokers contract id - it names one listing, not the security

    def __init__(self):
        super().__init__()
        self._names = {
            self.UUID: self.tr("UUID"),
            self.FIGI: self.tr("FIGI"),
            self.ISIN: self.tr("ISIN"),
            self.ITIN: self.tr("ITIN"),
            self.CUSIP: self.tr("CUSIP"),
            self.REG_CODE: self.tr("Reg.code"),
            self.ISO4217_CODE: self.tr("ISO4217 currency code"),
            self.ETH_ADDRESS: self.tr("ETH address"),
            self.ARB_ADDRESS: self.tr("ARB address"),
            self.SOL_ADDRESS: self.tr("SOL address"),
            self.TRX_ADDRESS: self.tr("TRX address"),
            self.HL_ADDRESS: self.tr("HL token id"),
            self.HL_EVM_ADDRESS: self.tr("HyperEVM address"),
            self.AVAX_ADDRESS: self.tr("AVAX address"),
            self.CONID: self.tr("IBKR conid")
        }


class AssetData(PredefinedList, QObject):
    Tag = 1  # Retired: asset tags were removed; the value is never reused
    ExpiryDate = 2
    PrincipalValue = 3
    # Identity of a coin that has no contract address on any chain JAL supports: a coin held by an exchange (an
    # exchange balance is fungible across chains and sits on none the user controls) or the native coin of a chain
    # JAL doesn't support (DOT, ALGO, ...). A price source is asked for it by this id.
    CoinGeckoId = 4
    # Marks a REBASING receipt token - one whose on-chain balance grows on its own, with no transfer and no event
    # behind it (an Aave aToken: balance = scaledBalance * the reserve's liquidityIndex, and the index rises every
    # block). A fetcher can only book the movements a chain announces, so the ledger of such a token is structurally
    # short of its real balance, and only an out-of-band balance read can say by how much.
    # It is set BY HAND and never inferred from a ticker: an 'aEth...' prefix is a naming convention, not a property,
    # and a wrongly flagged asset would have an invented quantity added to it. The one exception asks the protocol
    # itself: a new token the Aave v3 Pool names as its aToken is marked at import (see _is_new_aave_token()). Share tokens (Fluid's fTokens,
    # stkAAVE) must NOT carry it - their quantity is fixed and it is the price that accrues, which the quote source
    # already reports correctly. Stored as 0/1.
    Rebasing = 5
    # Number of decimal places a token's on-chain integer amount carries (an ERC-20 'decimals()'). It is NOT needed to
    # import a transfer - every history endpoint reports the decimals alongside the amount - but a BALANCE query
    # answers with a bare integer and nothing else, so without this a balance cannot be turned into a quantity at all.
    #
    # Recorded on the ASSET rather than on each listing. Decimals belong to a contract in principle, so a token
    # deployed on two chains could in principle disagree with itself; in practice it does not, and it was checked
    # rather than assumed - every multi-chain asset in the author's database (USDT, USDC, GHO, FLUID) reports the
    # same value on every chain it is deployed on. Should a token ever be met that does disagree, this has to move to
    # 'asset_symbol'.
    #
    # It is filled in on demand, by the first balance read that needs it, and never by hand.
    Decimals = 6
    # The protocol or venue whose receipt token this is, named as a human calls it ('Aave v3', 'Fluid',
    # 'Aave Safety Module') - the same vocabulary AccountData.StakeProtocol uses for a staking container.
    # A wrapping reads its own row from it: whichever side carries the key is the protocol supplied to or
    # withdrawn from, so nothing has to be stored per operation and nothing has to be backfilled.
    # It is set BY HAND, like Rebasing (and with the same exception) and for the same reason: an 'aEth.../f.../stk...'
    # prefix is a naming convention, not a property, and the contract the operation went through is not kept.
    Protocol = 7
    # The fiat currency a stablecoin is pegged to, stored as its assets.id; set by hand, like Rebasing.
    # A swap with a pegged asset on either side is a sale by default, any other a conversion (see SwapTreatment).
    PeggedTo = 8
    # The download of quotes leaves the asset out: its source has no new ones (delisted, for example). Stored as 0/1.
    NoQuotes = 9

    def __init__(self):
        super().__init__()
        self._names = {
            self.ExpiryDate: self.tr("expiry"),
            self.PrincipalValue: self.tr("principal"),
            self.CoinGeckoId: self.tr("CoinGecko id"),
            self.Rebasing: self.tr("rebasing"),
            self.Decimals: self.tr("decimals"),
            self.Protocol: self.tr("protocol"),
            self.PeggedTo: self.tr("pegged to"),
            self.NoQuotes: self.tr("don't load quotes")
        }
        self._types = {
            self.ExpiryDate: "date",
            self.PrincipalValue: "float",
            self.CoinGeckoId: "str",
            self.Rebasing: "bool",
            self.Decimals: "int",
            self.Protocol: "str",
            self.PeggedTo: "currency",
            self.NoQuotes: "bool"
        }

    def get_type(self, type_id, default='') -> str:
        try:
            return self._types[type_id]
        except KeyError:
            return default


# Types of per-account attributes stored in the 'account_data' table
class AccountData(PredefinedList, QObject):
    Number = 1         # Human-readable account number (bank/broker reference)
    Credit = 2         # Credit limit for the account
    Country = 3        # Country of the account, stored as countries.id
    Precision = 4      # Number of decimal digits used by the account (default is 2)
    Address = 5        # On-chain address of a wallet account, in the canonical form of its blockchain. For a Bitcoin
                       # wallet it may also hold the account-level EXTENDED PUBLIC KEY of an HD wallet, which stands
                       # for all of the wallet's addresses at once - see net/chain_fetchers/hd_wallet.py
    Chain = 6          # Blockchain of a wallet account, stored as one of AssetLocation.BLOCKCHAINS
    SyncCursor = 7     # Position of the last completed blockchain fetch, its format is defined by the fetcher
    DepositEnd = 8     # Maturity date of a term deposit box (timestamp)
    DepositRate = 9    # Nominal interest rate of a term deposit box, per cent per annum
    StakeAccounts = 10  # Staking state of a wallet: {stake account address: amount staked}, as JSON. An EVM wallet
                        # keys it by "<container>:<token>" - see EVMFetcher._split_deposit_interest()
    StakeProtocol = 11  # Protocol/venue that holds the asset of a staking box, named as a human calls it. It is the
                        # same name the protocol registry (net/chain_fetchers/protocols.py) writes into the
                        # description of a custody transfer, which is what ties a box to the legs it settles.
    Tag = 12           # Tag assigned to the account, stored as tags.id.
    OpenDate = 13      # Date the account was opened (timestamp). Optional.
    CloseDate = 14     # Date the account was closed (timestamp). Optional.
    CardDigits = 15    # Last 4 digits of the payment cards of the account, as receipts print them: '1234 5678'
    ImportId = 16      # The statement product imported into the account, stored as one of ImportIdentity
    BalanceCheck = 17  # What the last fetch found to differ from the blockchain, see net/wallet_balances.py. As JSON:
                       # {"timestamp": time of the check, "assets": [[ticker, amount in JAL, amount on the chain], ..]}

    # Attributes that the application maintains itself and that must never be typed in by hand: they are kept
    # out of the attribute selector and their rows are not editable in the account details grid. A wrong sync
    # cursor doesn't look like an error - it silently skips the transactions that are not fetched because of it,
    # and a wrong staking state silently mis-splits a withdrawal between returned principal and earned yield.
    _INTERNAL = [SyncCursor, StakeAccounts, BalanceCheck]

    def __init__(self):
        super().__init__()
        self._names = {
            self.Number: self.tr("Account #"),
            self.Credit: self.tr("Credit limit"),
            self.Country: self.tr("Country"),
            self.Precision: self.tr("Precision"),
            self.Address: self.tr("Address"),
            self.Chain: self.tr("Blockchain"),
            self.SyncCursor: self.tr("Sync cursor"),
            self.DepositEnd: self.tr("Deposit end date"),
            self.DepositRate: self.tr("Interest rate, %"),
            self.StakeAccounts: self.tr("Staking state"),
            self.StakeProtocol: self.tr("Staking protocol"),
            self.Tag: self.tr("Tag"),
            self.OpenDate: self.tr("Opened on"),
            self.CloseDate: self.tr("Closed on"),
            self.CardDigits: self.tr("Card (last 4 digits)"),
            self.ImportId: self.tr("Import ID"),
            self.BalanceCheck: self.tr("Differs from the blockchain")
        }
        self._types = {
            self.Number: "str",
            self.Credit: "float",
            self.Country: "country",
            self.Precision: "int",
            self.Address: "str",
            self.Chain: "chain",
            self.SyncCursor: "str",
            self.DepositEnd: "date",
            self.DepositRate: "float",
            self.StakeAccounts: "str",
            self.StakeProtocol: "str",
            self.Tag: "tag",
            self.OpenDate: "date",
            self.CloseDate: "date",
            self.CardDigits: "str",
            self.ImportId: "import_id",
            self.BalanceCheck: "str"
        }

    def get_type(self, type_id, default='') -> str:
        try:
            return self._types[type_id]
        except KeyError:
            return default

    # The same list cut down to 'types', for an editor that may offer only these
    def limited(self, types) -> "AccountData":
        cut = AccountData()
        cut._names = {k: v for k, v in self._names.items() if k in types}
        return cut


# Value of a yes/no attribute, as it is stored
class YesNo(PredefinedList, QObject):
    No = 0
    Yes = 1

    def __init__(self):
        super().__init__()
        self._names = {
            self.No: self.tr("No"),
            self.Yes: self.tr("Yes")
        }


# Statement products whose file names no account: the account they go into carries one of these as AccountData.ImportId
class ImportIdentity(PredefinedList, QObject):
    RevolutCurrent = 1
    RevolutDeposit = 2
    Trading212 = 3

    def __init__(self):
        super().__init__()
        self._names = {
            self.RevolutCurrent: self.tr("Revolut current account"),
            self.RevolutDeposit: self.tr("Revolut savings pocket"),
            self.Trading212: self.tr("Trading 212")
        }


class AssetLocation(PredefinedList, QObject):
    UNDEFINED = 0
    CASH_WALLET = 100
    BANK_ACCOUNT = 101
    NYSE_EXCHANGE = 201
    NASDAQ_EXCHANGE = 202
    LSE_EXCHANGE = 203
    FRA_EXCHANGE = 204
    MILAN_EXCHANGE = 205
    WSE_EXCHANGE = 206
    TMX_EXCHANGE = 207
    MOEX_EXCHANGE = 208
    EURONEXT_EXCHANGE = 209
    CEX = 210  # A crypto exchange that has no location of its own (see CEXES)
    HEL_EXCHANGE = 211
    XETRA_EXCHANGE = 212
    ETH_BLOCKCHAIN = 301
    ARB_BLOCKCHAIN = 302
    BTC_BLOCKCHAIN = 303
    SOL_BLOCKCHAIN = 304
    TRX_BLOCKCHAIN = 305
    HL_BLOCKCHAIN = 306
    # Avalanche C-chain only: the X- and P-chains have a different model altogether and no EVM address, so a wallet
    # account of this location always means the C-chain.
    AVAX_BLOCKCHAIN = 307
    NEAR_BLOCKCHAIN = 308
    ADA_BLOCKCHAIN = 309
    DOT_BLOCKCHAIN = 310
    CEX_BINANCE = 401
    CEX_KUCOIN = 402
    CEX_BITGET = 403
    SMA_VICTORIA = 999

    # Locations that are blockchains. It is the single definition of that set: the 'Chain' attribute of a wallet
    # account and the crypto quote downloader are both restricted to it, so a new chain is added in one place.
    BLOCKCHAINS = [ETH_BLOCKCHAIN, ARB_BLOCKCHAIN, BTC_BLOCKCHAIN, SOL_BLOCKCHAIN, TRX_BLOCKCHAIN, HL_BLOCKCHAIN,
                   AVAX_BLOCKCHAIN, NEAR_BLOCKCHAIN, ADA_BLOCKCHAIN, DOT_BLOCKCHAIN]

    # Centralized crypto exchanges. A coin held on one is a claim on the custodian and sits on no chain.
    CEXES = [CEX, CEX_BINANCE, CEX_KUCOIN, CEX_BITGET]
    # Locations where a crypto asset has a listing of its own (see JalAsset.add_symbol)
    CRYPTO_LOCATIONS = BLOCKCHAINS + CEXES
    # ISO 4217 code of the currency each crypto venue's price source quotes in - what a listing there is kept in
    QUOTE_CURRENCIES = {x: '840' for x in CRYPTO_LOCATIONS}

    # Glyph of each blockchain, as the name of the file that carries it in jal/img (with CHAIN_PREFIX in front of
    # it - see JalIcon.module_icon). The fetcher of each chain names the same file, but a chain is drawn wherever an
    # account states one and not only where it can be fetched, so the map lives here beside BLOCKCHAINS: the db and
    # widget layers must not import the net layer to draw a picture.
    _CHAIN_ICONS = {
        ETH_BLOCKCHAIN: 'ethereum.png',
        ARB_BLOCKCHAIN: 'arbitrum.png',
        BTC_BLOCKCHAIN: 'bitcoin.png',
        SOL_BLOCKCHAIN: 'solana.png',
        TRX_BLOCKCHAIN: 'tron.png',
        HL_BLOCKCHAIN: 'hyperliquid.png',
        AVAX_BLOCKCHAIN: 'avalanche.png',
        NEAR_BLOCKCHAIN: 'near.png',
        ADA_BLOCKCHAIN: 'cardano.png',
        DOT_BLOCKCHAIN: 'polkadot.png'
    }

    # Name of the image file that marks the given blockchain, or '' if the location isn't a blockchain
    @classmethod
    def icon_of(cls, location_id: int) -> str:
        return cls._CHAIN_ICONS.get(location_id, '')

    # Logo of each exchange: the file its statement importer wears in the menu (with AUX_PREFIX in front of it)
    _CEX_ICONS = {
        CEX_BINANCE: 'binance.png',
        CEX_KUCOIN: 'kucoin.png',
        CEX_BITGET: 'bitget.png'
    }

    # Name of the image file that marks the given exchange, or '' if the location has none
    @classmethod
    def cex_icon_of(cls, location_id: int) -> str:
        return cls._CEX_ICONS.get(location_id, '')

    # Identifier that holds a token's contract (or mint) address on each chain. The address is the only trustworthy
    # key for a token - tickers and names are chosen by whoever deployed the contract - so it identifies a token
    # everywhere: quote downloads, statement import and the chain fetchers. A chain whose tokens JAL doesn't deal
    # with is absent: Bitcoin has none at all, and NEAR/Cardano/Polkadot are fetched for their coin only.
    _ADDRESS_IDS = {
        ETH_BLOCKCHAIN: SymbolId.ETH_ADDRESS,
        ARB_BLOCKCHAIN: SymbolId.ARB_ADDRESS,
        SOL_BLOCKCHAIN: SymbolId.SOL_ADDRESS,
        TRX_BLOCKCHAIN: SymbolId.TRX_ADDRESS,
        HL_BLOCKCHAIN: SymbolId.HL_ADDRESS,
        AVAX_BLOCKCHAIN: SymbolId.AVAX_ADDRESS
    }

    # Returns the SymbolId that stores a contract address on the given chain, or None if the chain has no tokens
    @classmethod
    def address_id_of(cls, location_id: int):
        return cls._ADDRESS_IDS.get(location_id)

    # Ticker of the coin that is native to each chain - the coin that pays for gas there and has no contract of its
    # own. Mind Arbitrum: its native coin is bridged ETH and NOT the ARB token (which is a contract like any other).
    # This is the single definition of that fact, because it is what tells a listing with no contract address apart
    # from the native coin: an address-less listing is far more often a token whose address JAL doesn't have, and
    # assuming otherwise makes a whole portfolio of coins wear the price and the logo of the chain they sit on.
    _NATIVE_TICKERS = {
        ETH_BLOCKCHAIN: 'ETH',
        ARB_BLOCKCHAIN: 'ETH',
        BTC_BLOCKCHAIN: 'BTC',
        SOL_BLOCKCHAIN: 'SOL',
        TRX_BLOCKCHAIN: 'TRX',
        HL_BLOCKCHAIN: 'HYPE',
        AVAX_BLOCKCHAIN: 'AVAX',
        NEAR_BLOCKCHAIN: 'NEAR',
        ADA_BLOCKCHAIN: 'ADA',
        DOT_BLOCKCHAIN: 'DOT'
    }

    # Ticker of the coin native to the given blockchain location, or '' if the location isn't a blockchain
    @classmethod
    def native_ticker_of(cls, location_id: int) -> str:
        return cls._NATIVE_TICKERS.get(location_id, '')

    # True if the given ticker is the native coin of the given blockchain location
    @classmethod
    def is_native_coin(cls, location_id: int, ticker: str) -> bool:
        native = cls.native_ticker_of(location_id)
        return bool(native) and ticker.upper() == native

    def __init__(self):
        super().__init__()
        self._names = {
            self.UNDEFINED: self.tr("Unknown"),
            self.CASH_WALLET: self.tr("Cash"),
            self.BANK_ACCOUNT: self.tr("Bank account"),
            self.NYSE_EXCHANGE: self.tr("NYSE"),
            self.NASDAQ_EXCHANGE: self.tr("Nasdaq"),
            self.LSE_EXCHANGE: self.tr("LSE"),
            self.EURONEXT_EXCHANGE: self.tr("Euronext"),
            self.FRA_EXCHANGE: self.tr("Frankfurt Borse"),
            self.MILAN_EXCHANGE: self.tr("Borsa Italiana"),
            self.WSE_EXCHANGE: self.tr("Warsaw Stock Exchange"),
            self.TMX_EXCHANGE: self.tr("TMX TSX"),
            self.MOEX_EXCHANGE: self.tr("MOEX"),
            self.CEX: self.tr("Crypto exchange"),
            self.HEL_EXCHANGE: self.tr("Nasdaq Helsinki"),
            self.XETRA_EXCHANGE: self.tr("XETRA"),
            self.ETH_BLOCKCHAIN: self.tr("Ethereum"),
            self.ARB_BLOCKCHAIN: self.tr("Arbitrum"),
            self.BTC_BLOCKCHAIN: self.tr("Bitcoin"),
            self.SOL_BLOCKCHAIN: self.tr("Solana"),
            self.TRX_BLOCKCHAIN: self.tr("Tron"),
            self.HL_BLOCKCHAIN: self.tr("Hyperliquid"),
            self.AVAX_BLOCKCHAIN: self.tr("Avalanche"),
            self.NEAR_BLOCKCHAIN: self.tr("NEAR"),
            self.ADA_BLOCKCHAIN: self.tr("Cardano"),
            self.DOT_BLOCKCHAIN: self.tr("Polkadot"),
            self.CEX_BINANCE: self.tr("Binance"),
            self.CEX_KUCOIN: self.tr("KuCoin"),
            self.CEX_BITGET: self.tr("Bitget"),
            self.SMA_VICTORIA: self.tr("Victoria Seguros")
        }


# Role that a downloaded token list plays - stored in 'token_list_cache.kind' so that a membership check is
# a property of the cached row and never has to be inferred from the list it came from.
class TokenListKind(PredefinedList, QObject):
    Allow = 1
    Block = 2

    def __init__(self):
        super().__init__()
        self._names = {
            self.Allow: self.tr("Allow-list"),
            self.Block: self.tr("Block-list")
        }


# Known sources of token allow-/block- lists.
class TokenList(PredefinedList, QObject):
    JUPITER_VERIFIED = 1
    UNISWAP_DEFAULT = 2
    COINGECKO_LIST = 3
    DAPPRADAR_BLACKLIST = 4
    MEW_TOKENS = 5
    COINGECKO_TRON_LIST = 6
    COINGECKO_AVAX_LIST = 7

    def __init__(self):
        super().__init__()
        self._names = {
            self.JUPITER_VERIFIED: self.tr("Jupiter verified tokens"),
            self.UNISWAP_DEFAULT: self.tr("Uniswap default list"),
            self.COINGECKO_LIST: self.tr("CoinGecko token list"),
            self.DAPPRADAR_BLACKLIST: self.tr("DappRadar tokens blacklist"),
            self.MEW_TOKENS: self.tr("MyEtherWallet token list"),
            self.COINGECKO_TRON_LIST: self.tr("CoinGecko Tron token list"),
            self.COINGECKO_AVAX_LIST: self.tr("CoinGecko Avalanche token list")
        }


# Result of the unknown/spam token policy (see jal.data_import.token_filter)
class TokenVerdict:
    Import = 1
    Blacklist = 2


# What a per-element icon belongs to - the 'entity' column of the 'icons' table (see jal.db.icon).
# These values are written into the delete triggers of jal_init.sql, so a value is fixed once used and never reused.
class CorporateActionType:   # values of asset_actions.type
    Merger = 1
    SpinOff = 2
    SymbolChange = 3
    Split = 4
    Delisting = 5
    WriteOff = 6     # the holder loses the position, e.g. to an account closed by force


class IconOwner:
    Account = 1
    Symbol = 2       # one listing of an asset, i.e. a row of 'asset_symbol' and not the asset itself
    Tag = 3


# Who wrote an icon row. What the user stored is authoritative: a download never overwrites a row that says
# 'User' here, not even to replace it with a better image - see JalIcons.store().
class IconSource:
    Downloaded = 1
    User = 2


class AssetTypeComboBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent=parent)
        PredefinedAsset().load2combo(self)

    def get_key(self):
        return self.currentData()

    def set_key(self, value):
        self.setCurrentIndex(self.findData(value))

    key = Property(int, get_key, set_key, user=True)


class AccountTypeComboBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent=parent)
        PredefinedAccountType().load2combo(self)

    def get_key(self):
        return self.currentData()

    def set_key(self, value):
        index = self.findData(value)
        if index < 0 and value is not None:
            # The account being shown is of a type that is never OFFERED - a deposit or a staking box, which the
            # application creates itself. It still has to be shown as what it is: a combo that cannot display its
            # own value reads as "no type chosen" and would write that back over the box's type.
            self.addItem(PredefinedAccountType().get_name(value), userData=value)
            index = self.findData(value)
        self.setCurrentIndex(index)

    key = Property(int, get_key, set_key, user=True)


class AccountStatusComboBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent=parent)
        AccountStatus().load2combo(self)

    def get_key(self):
        return self.currentData()

    def set_key(self, value):
        index = self.findData(value)
        if index < 0 and value is not None:
            # A status the list doesn't know - the value stored is older than the current set of them. It is shown
            # as what it is rather than silently written back as the first item of the combo.
            self.addItem(AccountStatus().get_name(value, default=str(value)), userData=value)
            index = self.findData(value)
        self.setCurrentIndex(index)

    key = Property(int, get_key, set_key, user=True)
