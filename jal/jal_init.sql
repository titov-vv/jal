PRAGMA foreign_keys = off;
BEGIN TRANSACTION;
------------------------------------------------------------------------------------------------------------------------
-- accounts - describes accounts that hold money and/or assets
DROP TABLE IF EXISTS accounts;
CREATE TABLE accounts (
    id              INTEGER   PRIMARY KEY UNIQUE NOT NULL,
    name            TEXT (64) NOT NULL UNIQUE,                                                                       -- human-readable name of the account
    currency_id     INTEGER   REFERENCES assets (id) ON DELETE RESTRICT ON UPDATE CASCADE NOT NULL,                  -- accounting currency for the account
    status          INTEGER   DEFAULT (20) NOT NULL ON CONFLICT REPLACE,                                             -- how much attention the account is due (see AccountStatus): 20 = active, 10 = background, 0 = closed
    investing       INTEGER   DEFAULT (0) NOT NULL,                                                                  -- 1 if account can hold investment assets, 0 otherwise
    reconciled_on   INTEGER   DEFAULT (0) NOT NULL ON CONFLICT REPLACE,                                              -- timestamp of last confirmed operation
    organization_id INTEGER   REFERENCES agents (id) ON DELETE SET DEFAULT ON UPDATE CASCADE NOT NULL DEFAULT (1),   -- Bank/Broker that handles account
    account_type    INTEGER   DEFAULT (2) NOT NULL                                                                   -- account type (see PredefinedAccountType); replaces the former 'tag_id'
);
-- Flexible per-account attributes (number/credit/country/precision etc)
DROP TABLE IF EXISTS account_data;
CREATE TABLE account_data (
    id         INTEGER PRIMARY KEY UNIQUE NOT NULL,
    account_id INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE,
    datatype   INTEGER NOT NULL,
    value      TEXT    NOT NULL
);
DROP INDEX IF EXISTS account_data_uniqueness;
CREATE UNIQUE INDEX account_data_uniqueness ON account_data (account_id, datatype);
------------------------------------------------------------------------------------------------------------------------
-- Table: operations - the identity of an operation, and nothing else.
-- Each of the eight operation tables holds the SHAPE of one kind of operation; this table holds the fact that an
-- operation exists and which of them describes it. It is what any reference to an operation can be a foreign key
-- to: before it, '(otype, oid)' was an operation's address everywhere and a key nowhere, so a child of ANY
-- operation could have no integrity at all.
-- SOURCE data: permanent, never deleted and rebuilt, which is exactly what lets other source rows point at it.
DROP TABLE IF EXISTS operations;
CREATE TABLE operations (
    id        INTEGER PRIMARY KEY NOT NULL,  -- The global operation id; it is the 'oid' of the row in the type table
    otype     INTEGER NOT NULL,              -- Which table holds the rest of the operation
    timestamp INTEGER NOT NULL DEFAULT (0)   -- NOT the operation's date for display: it is the EARLIEST moment the
                                             -- operation touches the ledger, so for the three kinds that have two
                                             -- legs it is the earlier leg. A child of an operation invalidates the
                                             -- ledger from here, and that is the only reason the value is copied out
                                             -- of the type table: without it every such child would have to know all
                                             -- eight of them by name, which is what this root exists to stop.
                                             -- Kept in step by the after-insert and after-update trigger of each type
                                             -- table. It defaults to 0 - invalidate everything - because that is the
                                             -- safe direction to fail in; a NULL would make 'timestamp >= NULL' never
                                             -- true and invalidate NOTHING.
);
CREATE INDEX operations_by_type ON operations (otype);

-- Table: ledger_sequence - the order the ledger is processed in, one row per PART of an operation.
-- The part is the unit of the sequence and not the operation: a transfer contributes three parts at two timestamps
-- on three accounts, and its deposit leg can fall months after its withdrawal, between other operations.
-- DERIVED data, and the opposite of 'operations' above: it is wiped and repopulated wholesale on every refresh, so
-- nothing source-side may ever reference it. A table that is deleted and rebuilt cannot be a foreign-key target for
-- source data; a table that is a foreign-key target must never be deleted and rebuilt.
DROP TABLE IF EXISTS ledger_sequence;
CREATE TABLE ledger_sequence (
    seq_no       INTEGER PRIMARY KEY,        -- The processing order itself, assigned at refresh (it is the rowid,
                                             -- so reading in order costs no sort)
    operation_id INTEGER NOT NULL REFERENCES operations (id) ON DELETE CASCADE,
    opart        INTEGER NOT NULL,           -- Which part of the operation this row is
    timestamp    INTEGER NOT NULL,           -- THIS part's moment, which is not always the operation's own
    account_id   INTEGER REFERENCES accounts (id),
    UNIQUE (operation_id, opart)
);
CREATE INDEX ledger_sequence_acct ON ledger_sequence (account_id, seq_no);

-- Table: fees - what an operation was charged for happening, one row per charge.
-- A fee is a PROPERTY of the operation that bears it and carries no description of its own: every fee has a parent,
-- and saying what happened is the parent's job. What it does carry is who bore it, in what it was paid and what sort
-- of charge it was - none of which the single fee column of an operation table could express.
-- SOURCE data, keyed on the operations root: the cascade there reaches these rows by every path an operation can
-- leave by, not only its own deletion - an account, an asset listing or an agent takes its operations with it.
DROP TABLE IF EXISTS fees;
CREATE TABLE fees (
    id           INTEGER PRIMARY KEY,
    operation_id INTEGER NOT NULL REFERENCES operations (id) ON DELETE CASCADE,     -- The operation bearing the fee
    idx          INTEGER NOT NULL DEFAULT (0),   -- Stability and not the order the user sees: it keeps two fees of
                                                 -- one operation in the same relative order across a rebuild, and
                                                 -- gives each of them a sequence part of its own. Assigned by
                                                 -- whoever writes the row and never edited afterwards.
    account_id   INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE,   -- Who bore it: not
                                                 -- always a leg of the operation, as a transfer charged on a third
                                                 -- account shows
    symbol_id    INTEGER REFERENCES asset_symbol (id) ON DELETE CASCADE ON UPDATE CASCADE,  -- NULL = account currency
    amount       TEXT    NOT NULL,               -- A quantity when 'symbol_id' names an asset, a sum of money when
                                                 -- it doesn't - the same split the fee columns live with today
    kind         INTEGER NOT NULL DEFAULT (0)    -- What sort of charge it is: FeeKind in jal/db/operations.py
);
CREATE INDEX fees_by_operation ON fees (operation_id);

-- The user's decision on how one operation is treated by one jurisdiction's tax report (JalTaxOverride).
-- Read by the reports only, never by the ledger.
DROP TABLE IF EXISTS tax_overrides;
CREATE TABLE tax_overrides (
    id           INTEGER PRIMARY KEY UNIQUE NOT NULL,
    operation_id INTEGER NOT NULL REFERENCES operations (id) ON DELETE CASCADE,
    jurisdiction TEXT    NOT NULL,               -- ISO code of the jurisdiction ('pt', 'ru')
    kind         INTEGER NOT NULL,               -- TaxOverride kind in jal/db/tax_override.py
    value        TEXT    NOT NULL DEFAULT (''),  -- The decision, if the kind needs one
    note         TEXT    NOT NULL                -- The user's reason, printed in the report
);
DROP INDEX IF EXISTS tax_overrides_uniqueness;
CREATE UNIQUE INDEX tax_overrides_uniqueness ON tax_overrides (operation_id, jurisdiction, kind);

-- The portfolio (a tag) of the lots an operation opens; report input only, the ledger never reads it
DROP TABLE IF EXISTS operation_portfolios;
CREATE TABLE operation_portfolios (
    operation_id INTEGER PRIMARY KEY NOT NULL REFERENCES operations (id) ON DELETE CASCADE,
    tag_id       INTEGER NOT NULL REFERENCES tags (id) ON DELETE CASCADE ON UPDATE CASCADE
);

------------------------------------------------------------------------------------------------------------------------
-- tables to store information about Income/Spending transactions
-- action_details keeps details about each transaction
DROP TABLE IF EXISTS action_details;
CREATE TABLE action_details (
    id          INTEGER    PRIMARY KEY NOT NULL UNIQUE,
    pid         INTEGER    REFERENCES actions (oid) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,    -- id of transaction from 'actions' table where this part belongs too
    category_id INTEGER    REFERENCES categories (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,  -- category assigned to the given part
    tag_id      INTEGER    REFERENCES tags (id) ON DELETE SET NULL ON UPDATE CASCADE,                -- tag, if it is assigned to the given part
    amount      TEXT       NOT NULL,                                                                 -- amount in account currency (decimal value)
    amount_alt  TEXT       DEFAULT ('0') NOT NULL,                                                   -- amount in alternative currency if it is set for transaction in 'actions' table
    note        TEXT                                                                                 -- free-text description of this part
);
-- actions - describes common information about transaction
DROP TABLE IF EXISTS actions;
CREATE TABLE actions (
    oid             INTEGER PRIMARY KEY UNIQUE NOT NULL,
    otype           INTEGER NOT NULL DEFAULT (1),
    timestamp       INTEGER NOT NULL,
    account_id      INTEGER REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,
    peer_id         INTEGER REFERENCES agents (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,   -- agent that is related with this transaction
    alt_currency_id INTEGER REFERENCES assets (id) ON DELETE SET NULL ON UPDATE CASCADE,           -- if transaction actually happened in another currency
    note            TEXT,
    number          TEXT    NOT NULL DEFAULT ('')                                                  -- fiscal document id of an imported shop receipt
);
------------------------------------------------------------------------------------------------------------------------
-- Table: assets
DROP TABLE IF EXISTS assets;
CREATE TABLE assets (
    id         INTEGER    PRIMARY KEY UNIQUE NOT NULL,
    type_id    INTEGER    NOT NULL,
    full_name  TEXT (128) NOT NULL,
    country_id INTEGER    REFERENCES countries (id) ON DELETE SET DEFAULT ON UPDATE CASCADE NOT NULL DEFAULT (0)
);

-- Table to keep various asset identifiers
CREATE TABLE IF NOT EXISTS symbol_ids (
    id        INTEGER PRIMARY KEY UNIQUE NOT NULL,
    symbol_id INTEGER REFERENCES asset_symbol (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,
    id_type   INTEGER NOT NULL,
    id_value  TEXT NOT NULL
);
CREATE UNIQUE INDEX uniq_symbol_ids ON symbol_ids (symbol_id, id_type);

-- Table to keep asset symbols
DROP TABLE IF EXISTS asset_symbol;
CREATE TABLE asset_symbol (
    id          INTEGER PRIMARY KEY UNIQUE NOT NULL,
    asset_id    INTEGER REFERENCES assets (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,
    symbol      TEXT NOT NULL,
    currency_id INTEGER REFERENCES assets (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,
    location_id INTEGER NOT NULL DEFAULT (0),
    active      INTEGER NOT NULL DEFAULT (1)
);
-- Index to prevent duplicates. The location is part of the key so that one asset may carry the same ticker on
-- more than one venue at once - a token that exists on several blockchains (e.g. USDT on Ethereum and on Tron)
-- is a single asset with a per-chain listing, each keyed by its own contract address.
DROP INDEX IF EXISTS uniq_symbols;
CREATE UNIQUE INDEX uniq_symbols ON asset_symbol (asset_id, symbol COLLATE NOCASE, currency_id, location_id) WHERE active=1;

-- Table to keep extra asset data
DROP TABLE IF EXISTS asset_data;
CREATE TABLE asset_data (
    id       INTEGER PRIMARY KEY UNIQUE NOT NULL,
    asset_id INTEGER NOT NULL REFERENCES assets (id) ON DELETE CASCADE ON UPDATE CASCADE,
    datatype INTEGER NOT NULL,
    value    TEXT    NOT NULL
);

-- Table to keep history of where the user lived and what currency they reported in.
-- One row per change, in force from 'since_timestamp' until the next row. The three facts share a table
-- because one event changes them all - a move of country changes the tax jurisdiction, the wall clock and
-- usually the reporting currency too. 'country_id' = 0 or an empty 'timezone' means the row doesn't state
-- that fact and the last row that did still holds.
DROP TABLE IF EXISTS residence;
CREATE TABLE residence (
    id              INTEGER PRIMARY KEY UNIQUE NOT NULL,
    since_timestamp INTEGER NOT NULL UNIQUE,
    currency_id     INTEGER NOT NULL REFERENCES assets (id) ON DELETE CASCADE ON UPDATE CASCADE,
    country_id      INTEGER NOT NULL DEFAULT (0) REFERENCES countries (id) ON DELETE SET DEFAULT ON UPDATE CASCADE,
    timezone        TEXT    NOT NULL DEFAULT ('')
);

DROP INDEX IF EXISTS asset_data_uniqueness;
CREATE UNIQUE INDEX asset_data_uniqueness ON asset_data ( asset_id, datatype);

-- Table: agents
DROP TABLE IF EXISTS agents;
CREATE TABLE agents (
    id       INTEGER    PRIMARY KEY UNIQUE NOT NULL,
    pid      INTEGER    NOT NULL DEFAULT (0) REFERENCES agents (id) ON DELETE CASCADE ON UPDATE CASCADE,
    name     TEXT (64)  UNIQUE NOT NULL,
    location TEXT (128) NOT NULL DEFAULT ('')
);

DROP INDEX IF EXISTS agents_by_name_idx;
CREATE INDEX agents_by_name_idx ON agents (name);

-- Table: categories
DROP TABLE IF EXISTS categories;
CREATE TABLE categories (
    id      INTEGER   PRIMARY KEY UNIQUE NOT NULL,
    pid     INTEGER   NOT NULL DEFAULT (0) REFERENCES categories (id) ON DELETE CASCADE ON UPDATE CASCADE,
    name    TEXT (64) UNIQUE NOT NULL
);

-- Create new table with list of countries
DROP TABLE IF EXISTS countries;
CREATE TABLE countries (
    id           INTEGER      PRIMARY KEY UNIQUE NOT NULL,
    code         CHAR (3)     UNIQUE NOT NULL,
    iso_code     CHAR (4)     UNIQUE NOT NULL
);

CREATE TABLE country_names (
    id          INTEGER PRIMARY KEY UNIQUE NOT NULL,
    country_id  INTEGER REFERENCES countries (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,
    language_id INTEGER REFERENCES languages (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,
    name        TEXT    NOT NULL
);
CREATE UNIQUE INDEX country_name_by_language ON country_names (country_id, language_id);

-- Table: asset_payments
DROP TABLE IF EXISTS asset_payments;
CREATE TABLE asset_payments (
    oid        INTEGER PRIMARY KEY UNIQUE NOT NULL,   -- Unique operation id
    otype      INTEGER NOT NULL DEFAULT (2),          -- Operation type (2 = asset payment)
    timestamp  INTEGER NOT NULL,                      -- Timestamp when payment really happened
    timestamp_day_only INTEGER NOT NULL DEFAULT (0),  -- 1 when the source stated the DAY this payment belongs to and no time within it. 'timestamp' keeps the digits the source wrote
    ex_date    INTEGER NOT NULL DEFAULT (0),          -- Timestamp (date) of ex-date for dividends
    number     TEXT    NOT NULL DEFAULT (''),         -- Number of the operation in broker/exchange systems
    type       INTEGER NOT NULL,                      -- Sub-type of operation (see AssetPayment class)
    account_id INTEGER REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,      -- where operation is accounted
    symbol_id  INTEGER REFERENCES asset_symbol (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,  -- for which asset
    amount     TEXT    NOT NULL DEFAULT ('0'),        -- Sum of money that was paid, in the account's own currency
    tax        TEXT    NOT NULL DEFAULT ('0'),        -- Amount of tax that was witheld from the payment
    note       TEXT                                   -- Free text comment
);

-- Table: asset_incomes
-- The asset itself arriving at no cost to the account that receives it - shares granted as a dividend or a vesting,
-- coins earned by staking, dust nobody asked for. 'amount' is a QUANTITY of 'symbol_id' and never a sum of money,
-- which is what separates this from 'asset_payments'; 'tax' is money all the same, where a broker withheld one.
DROP TABLE IF EXISTS asset_incomes;
CREATE TABLE asset_incomes (
    oid        INTEGER PRIMARY KEY UNIQUE NOT NULL,   -- Unique operation id
    otype      INTEGER NOT NULL DEFAULT (9),          -- Operation type (9 = asset income)
    timestamp  INTEGER NOT NULL,                      -- Timestamp when the asset arrived
    timestamp_day_only INTEGER NOT NULL DEFAULT (0),  -- 1 when the source stated the DAY and no time within it
    ex_date    INTEGER NOT NULL DEFAULT (0),          -- Timestamp (date) of ex-date for a stock dividend
    number     TEXT    NOT NULL DEFAULT (''),         -- Number of the operation in broker/exchange systems
    type       INTEGER NOT NULL,                      -- Sub-type of operation (see AssetIncome class)
    account_id INTEGER REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,      -- where it arrived
    symbol_id  INTEGER REFERENCES asset_symbol (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,  -- what arrived
    amount     TEXT    NOT NULL DEFAULT ('0'),        -- How much of the asset was received
    tax        TEXT    NOT NULL DEFAULT ('0'),        -- Amount of tax that was witheld, in the account's currency
    price      TEXT    NOT NULL DEFAULT (''),         -- Per-unit value the grant was made at, as the source stated it. Empty means not stated - never a zero, which would be a real and wrong price
    note       TEXT                                   -- Free text comment
);

-- Table: chain_actions
-- An on-chain event that moved no value: an approval, a reverted transaction, a command to a position, a call that
-- asked for nothing, and the rent locked by a token account. What it cost is a row of 'fees'; this table holds only
-- what happened. See the ChainAction class for why the gas is not the operation.
DROP TABLE IF EXISTS chain_actions;
CREATE TABLE chain_actions (
    oid        INTEGER PRIMARY KEY UNIQUE NOT NULL,   -- Unique operation id
    otype      INTEGER NOT NULL DEFAULT (10),         -- Operation type (10 = chain action)
    timestamp  INTEGER NOT NULL,                      -- Timestamp of the transaction the event happened in
    timestamp_day_only INTEGER NOT NULL DEFAULT (0),  -- 1 when the source stated the DAY and no time within it
    number     TEXT    NOT NULL DEFAULT (''),         -- Hash of that transaction
    type       INTEGER NOT NULL,                      -- What happened (see ChainAction class)
    account_id INTEGER REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,   -- where it happened
    symbol_id  INTEGER REFERENCES asset_symbol (id) ON DELETE CASCADE ON UPDATE CASCADE,        -- what it was ABOUT
                                                     -- (the token approved), NOT the coin spent. NULL when JAL
                                                     -- doesn't know that asset - the address then stays in the note
                                                     -- and no asset record is created for it
    note       TEXT                                   -- Free text comment
);

-- Table: opening_balances
-- What was already owned when the records began: a sum of money, or one lot of an asset with its cost. It is neither
-- an income nor a spending, so its other side is a ledger book of its own (see BookAccount.Opening).
DROP TABLE IF EXISTS opening_balances;
CREATE TABLE opening_balances (
    oid        INTEGER PRIMARY KEY UNIQUE NOT NULL,   -- Unique operation id
    otype      INTEGER NOT NULL DEFAULT (11),         -- Operation type (11 = opening balance)
    timestamp  INTEGER NOT NULL,                      -- The day the money was there, or the asset was acquired
    type       INTEGER NOT NULL,                      -- 1 - money, 2 - asset (see OpeningBalance class)
    account_id INTEGER REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,
    symbol_id  INTEGER REFERENCES asset_symbol (id) ON DELETE CASCADE ON UPDATE CASCADE,        -- NULL for money
    amount     TEXT    NOT NULL,                      -- Sum of money (negative for a debt) or quantity of the asset
    price      TEXT,                                  -- Cost of one unit in account currency, NULL for money
    note       TEXT,                                  -- Free text comment
    CHECK ((type = 1 AND symbol_id IS NULL AND price IS NULL) OR
           (type = 2 AND symbol_id IS NOT NULL AND price IS NOT NULL))
);

DROP TABLE IF EXISTS languages;
CREATE TABLE languages (
    id       INTEGER  PRIMARY KEY AUTOINCREMENT UNIQUE NOT NULL,
    language CHAR (2) UNIQUE NOT NULL
);

-- This is the main table that keeps all double-record accounting
DROP TABLE IF EXISTS ledger;
CREATE TABLE ledger (
    id           INTEGER PRIMARY KEY NOT NULL UNIQUE,  -- Unique row id for indexing
    timestamp    INTEGER NOT NULL,   -- Timestamp of this operation
    otype        INTEGER NOT NULL,   -- Operation type that recorded transaction
    oid          INTEGER NOT NULL,   -- Operation ID that recorded transaction
    opart        INTEGER NOT NULL,   -- Identifies a part of operation that is responsible for this exact line
    book_account INTEGER NOT NULL,
    asset_id     INTEGER REFERENCES assets (id) ON DELETE SET NULL ON UPDATE SET NULL,
    account_id   INTEGER NOT NULL REFERENCES accounts (id) ON DELETE NO ACTION ON UPDATE NO ACTION,
    amount       TEXT,
    value        TEXT,
    amount_acc   TEXT,
    value_acc    TEXT,
    peer_id      INTEGER REFERENCES agents (id) ON DELETE NO ACTION ON UPDATE NO ACTION,     -- peer that is related with transaction. No FK enforcement as table is cleaned by agents_after_delete trigger
    category_id  INTEGER REFERENCES categories (id) ON DELETE NO ACTION ON UPDATE NO ACTION, -- category that is related with transaction. No FK enforcement as table is cleaned by categories_after_delete trigger
    tag_id       INTEGER REFERENCES tags (id) ON DELETE NO ACTION ON UPDATE NO ACTION        -- tag that is related with transaction. No FK enforcement as table is cleaned by tags_after_delete trigger
);
DROP INDEX IF EXISTS ledger_by_operation;
CREATE INDEX ledger_by_operation ON ledger (otype, oid, opart, book_account);
DROP INDEX IF EXISTS ledger_by_time;
CREATE INDEX ledger_by_time ON ledger (timestamp, asset_id, account_id);
-- Serves the point-in-time balance queries of JalAccount: the equality columns come first and the 'timestamp'
-- inequality last, so the balance sheet seeks per account instead of scanning the whole table at every start-up
DROP INDEX IF EXISTS ledger_by_account_asset;
CREATE INDEX ledger_by_account_asset ON ledger (account_id, asset_id, book_account, timestamp);
DROP INDEX IF EXISTS ledger_by_peer;
CREATE INDEX ledger_by_peer ON ledger (peer_id);

-- Table: ledger_totals to keep last accumulated amount value for each transaction
DROP TABLE IF EXISTS ledger_totals;
CREATE TABLE ledger_totals (
    id           INTEGER PRIMARY KEY UNIQUE NOT NULL,
    otype        INTEGER NOT NULL,  -- Operation type that recorded transaction
    oid          INTEGER NOT NULL,  -- Operation ID that recorded transaction
    timestamp    INTEGER NOT NULL,
    book_account INTEGER NOT NULL,
    asset_id     INTEGER NOT NULL,
    account_id   INTEGER NOT NULL,
    amount_acc   TEXT    NOT NULL,
    value_acc    TEXT    NOT NULL
);
DROP INDEX IF EXISTS ledger_totals_by_timestamp;
CREATE INDEX ledger_totals_by_timestamp ON ledger_totals (timestamp);
DROP INDEX IF EXISTS ledger_totals_by_operation_book;
CREATE INDEX ledger_totals_by_operation_book ON ledger_totals (otype, oid, book_account);

-- Table: receipt_items - what the user made of the items a shop prints on its receipts
DROP TABLE IF EXISTS receipt_items;
CREATE TABLE receipt_items (
    id          INTEGER PRIMARY KEY UNIQUE NOT NULL,
    peer_id     INTEGER REFERENCES agents (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,      -- the shop
    printed     TEXT    NOT NULL,                                                                 -- item text as the receipt prints it
    name        TEXT    NOT NULL DEFAULT (''),                                                    -- name given by the user, empty if the printed one was kept
    category_id INTEGER REFERENCES categories (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,
    tag_id      INTEGER REFERENCES tags (id) ON DELETE SET NULL ON UPDATE CASCADE,
    UNIQUE (peer_id, printed)
);

-- Table: map_peer
DROP TABLE IF EXISTS map_peer;
CREATE TABLE map_peer (
    id        INTEGER        PRIMARY KEY UNIQUE NOT NULL,
    value     VARCHAR (1024) NOT NULL,
    mapped_to INTEGER        REFERENCES agents (id) ON DELETE SET DEFAULT ON UPDATE CASCADE NOT NULL DEFAULT (0)
);


-- Table: open_trades
DROP TABLE IF EXISTS trades_opened;
CREATE TABLE trades_opened (
    id            INTEGER PRIMARY KEY UNIQUE NOT NULL,
    timestamp     INTEGER NOT NULL,    -- Timestamp when this position change happened (which time corresponds to record creation in the table)
    otype         INTEGER NOT NULL,    -- Operation type that created transaction initially
    oid           INTEGER NOT NULL,    -- Operation ID that created transaction initially
    m_otype       INTEGER NOT NULL,    -- Operation type that inserted this record into the table (may differ from original one if position was modified by another operation)
    m_oid         INTEGER NOT NULL,    -- Operation ID that inserted this record into the table (may differ from original one if position was modified by another operation)
    account_id    INTEGER REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,
    asset_id      INTEGER NOT NULL REFERENCES assets (id) ON DELETE CASCADE ON UPDATE CASCADE,
    price         TEXT    NOT NULL,    -- Accounting price of current position (may be different from original operation)
    remaining_qty TEXT    NOT NULL,    -- Quantity of asset that still remains held. It is what the lot EFFECTIVELY holds:
                                       -- an operation that changes the quantity of a position it carries over allocates
                                       -- the new quantity over the lots, so they always add up to the position exactly.
    c_price       TEXT    NOT NULL DEFAULT ('1'),  -- Coefficient that was used to adjust price of initial operation (price = c_price * original_price)
    c_fx          TEXT    NOT NULL DEFAULT ('1'),  -- Rate of every transfer between currencies the lot went through; apart from c_price
    c_qty         TEXT    NOT NULL DEFAULT ('1'),   -- Relates 'remaining_qty' to the quantity of the operation that opened the
                                       -- lot (qty = c_qty * original_qty). REPORTING ONLY - no quantity is scaled by it.
    slice_id      INTEGER,            -- Stable identity of the held slice/lot: assigned when a slice is opened or carried
                                      -- over and preserved through every later state change; open_trades_list() groups by it.
                                      -- A NULL on insert means "new slice" and is auto-filled with the row's own id by a trigger.
    acquired      INTEGER NOT NULL DEFAULT (0)   -- Acquisition date of the lot, which FIFO and the holding period follow
);

DROP INDEX IF EXISTS open_trades_by_time;
CREATE INDEX open_trades_by_time ON trades_opened (timestamp, id);
DROP INDEX IF EXISTS open_trades_by_position;
CREATE INDEX open_trades_by_position ON trades_opened (account_id, asset_id, timestamp);

-- A row inserted without an explicit slice_id starts a new slice and gets its own row id as the slice identity.
-- Rows that carry an existing slice_id (a slice's state re-written after partial consumption) keep it, so
-- open_trades_list() can tell one slice's successive states apart from two independent slices of the same operation.
DROP TRIGGER IF EXISTS trades_opened_set_slice;
CREATE TRIGGER trades_opened_set_slice AFTER INSERT ON trades_opened
    WHEN NEW.slice_id IS NULL
BEGIN
    UPDATE trades_opened SET slice_id = NEW.id WHERE id = NEW.id;
END;

-- Table: quotes
DROP TABLE IF EXISTS quotes;
CREATE TABLE quotes (
    id          INTEGER PRIMARY KEY UNIQUE NOT NULL,
    timestamp   INTEGER NOT NULL,
    asset_id    INTEGER REFERENCES assets (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,
    currency_id INTEGER REFERENCES assets (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,
    quote       TEXT    NOT NULL DEFAULT ('0')
);
CREATE UNIQUE INDEX unique_quotations ON quotes (asset_id, currency_id, timestamp);

-- Table: chain_balances - the balance an on-chain account REALLY holds of an asset, as the chain itself reports it.
--
-- It is VALUATION DATA, not operations, and it is deliberately kept out of the ledger. Two things make a chain
-- balance drift away from the sum of the movements JAL imported, and neither of them is an economic event a fetcher
-- could have missed:
--   * a REBASING receipt token (an Aave aToken, see AssetData.Rebasing) grows through a protocol index that rises
--     every block, emitting nothing at all;
--   * a STAKING BOX accrues yield inside the container - Solana credits epoch rewards straight into the stake
--     account, Hyperliquid auto-compounds them into the delegation - again with no transaction to import.
-- In both cases the accrued quantity is an UNREALIZED gain, and JAL's convention for unrealized value is valuation
-- data (a quote), not an operation: nobody books an operation when a stock ticks up. That the accrual arrives as
-- quantity rather than as price is an implementation accident of the protocol, not a financial event. It is
-- recognized as income only when it is REALIZED, at withdrawal, where the fetchers already split principal from
-- yield.
--
-- Appended to, never updated: one row per (account, asset) per refresh, and the latest row drives the display, so
-- the series is a per-position yield history for free. The unique key is (account, asset, timestamp) exactly as
-- 'quotes' has, so two refreshes within one second replace rather than duplicate.
--
-- Rows exist only for what can actually grow - a flagged asset or a box of a venue known to accrue silently - so the
-- table never fills up with the zero deltas of ordinary tokens. 'amount' is decimal-as-text, like ledger.amount and
-- quotes.quote, because SQLite has no decimal type and money must never pass through a float.
DROP TABLE IF EXISTS chain_balances;
CREATE TABLE chain_balances (
    id         INTEGER PRIMARY KEY UNIQUE NOT NULL,
    timestamp  INTEGER NOT NULL,                     -- when the balance was read from the chain
    account_id INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE,
    asset_id   INTEGER NOT NULL REFERENCES assets (id) ON DELETE CASCADE ON UPDATE CASCADE,
    amount     TEXT    NOT NULL                      -- balance the chain reports, in human units
);
DROP INDEX IF EXISTS chain_balances_uniqueness;
CREATE UNIQUE INDEX chain_balances_uniqueness ON chain_balances (account_id, asset_id, timestamp);

-- Table: receivables - what a distributor OWES an account and has not paid yet: a reward that has been earned,
-- is backed by a published proof, and is waiting to be claimed.
--
-- It is valuation data exactly as 'chain_balances' is, and for the same reason - unrealized value is a quote and
-- never an operation. What it is NOT is a chain balance, and the difference is why it needs a table of its own:
--   * a chain balance is a quantity OF THE ASSET A POSITION HOLDS, and it is displayed as the amount by which it
--     exceeds the books. A receivable is denominated in an asset the account holds NONE of, so there is no ledger
--     quantity to subtract and the whole stored figure is the answer;
--   * a chain balance is keyed (account, asset), which is enough because one account holds one balance of one token.
--     A receivable also needs its SOURCE: several distributors pay the same token to the same wallet, and folding
--     them into one row would show one source's reward under the total's name.
-- Appended to, never updated, like 'chain_balances' and 'quotes': one row per (account, asset, source) per refresh,
-- the latest row drives the display, and the series is a per-claim history for free.
DROP TABLE IF EXISTS receivables;
CREATE TABLE receivables (
    id         INTEGER PRIMARY KEY UNIQUE NOT NULL,
    timestamp  INTEGER NOT NULL,                     -- when the claim was read
    account_id INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE,
    asset_id   INTEGER NOT NULL REFERENCES assets (id) ON DELETE CASCADE ON UPDATE CASCADE,
    source     TEXT    NOT NULL,                     -- normalized address of the distributor that owes it
    amount     TEXT    NOT NULL,                     -- claimable now - a published proof backs it
    pending    TEXT    NOT NULL DEFAULT ('0')        -- accruing inside the current epoch, no proof yet
);
DROP INDEX IF EXISTS receivables_uniqueness;
CREATE UNIQUE INDEX receivables_uniqueness ON receivables (account_id, asset_id, source, timestamp);

-- Unknown/spam token policy: blacklisted tokens are never imported and never become assets/symbols,
-- so scam names/tickers stay out of the asset tables entirely
DROP TABLE IF EXISTS token_blacklist;
CREATE TABLE token_blacklist (
    id          INTEGER PRIMARY KEY UNIQUE NOT NULL,
    location_id INTEGER NOT NULL,                    -- blockchain, see AssetLocation.*_BLOCKCHAIN
    address     TEXT    NOT NULL,                    -- contract/mint address, normalized
    name_hint   TEXT    NOT NULL DEFAULT (''),       -- ticker/name seen on-chain, informational only
    added_ts    INTEGER NOT NULL DEFAULT (0),
    auto        INTEGER NOT NULL DEFAULT (1)         -- 1 = auto-quarantined, 0 = added by user
);
DROP INDEX IF EXISTS token_blacklist_uniqueness;
CREATE UNIQUE INDEX token_blacklist_uniqueness ON token_blacklist (location_id, address);

-- Local cache of downloaded allow-/block- token lists (see TokenList / TokenListKind)
DROP TABLE IF EXISTS token_list_cache;
CREATE TABLE token_list_cache (
    id          INTEGER PRIMARY KEY UNIQUE NOT NULL,
    list_id     INTEGER NOT NULL,                    -- source list, see TokenList
    kind        INTEGER NOT NULL,                    -- TokenListKind: 1 = allow, 2 = block
    location_id INTEGER NOT NULL,
    address     TEXT    NOT NULL,                    -- normalized
    symbol      TEXT    NOT NULL DEFAULT (''),
    name        TEXT    NOT NULL DEFAULT ('')
);
DROP INDEX IF EXISTS token_list_cache_uniqueness;
CREATE UNIQUE INDEX token_list_cache_uniqueness ON token_list_cache (list_id, location_id, address);
-- Membership is always asked as "is this address on ANY allow/block list for this chain"
DROP INDEX IF EXISTS token_list_cache_lookup;
CREATE INDEX token_list_cache_lookup ON token_list_cache (kind, location_id, address);

-- Timestamp of the last successful fetch per (list, chain) - drives the refresh interval
DROP TABLE IF EXISTS token_list_updates;
CREATE TABLE token_list_updates (
    id          INTEGER PRIMARY KEY UNIQUE NOT NULL,
    list_id     INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    updated_ts  INTEGER NOT NULL DEFAULT (0)
);
DROP INDEX IF EXISTS token_list_updates_uniqueness;
CREATE UNIQUE INDEX token_list_updates_uniqueness ON token_list_updates (list_id, location_id);

-- Table to store application settings
DROP TABLE IF EXISTS settings;
CREATE TABLE settings (
    name  TEXT (128) NOT NULL UNIQUE PRIMARY KEY,  -- Key name to access the value
    value TEXT       NOT NULL                      -- Value stored for a given key
);

DROP TABLE IF EXISTS tags;
CREATE TABLE tags (
    id         INTEGER   PRIMARY KEY UNIQUE NOT NULL,
    pid        INTEGER   NOT NULL DEFAULT (0) REFERENCES tags (id) ON DELETE CASCADE ON UPDATE CASCADE,
    tag        TEXT (64) NOT NULL UNIQUE
);

-- Per-element pictures: one row per element that has an icon, keyed by the kind of the element and its id.
-- Deliberately not a column of the owning table - accounts and listings are loaded with SELECT * into long-lived
-- caches and an image has no business travelling with them, and a table that wants icons later needs no schema
-- change here, only a value of IconOwner and a delete trigger of its own.
DROP TABLE IF EXISTS icons;
CREATE TABLE icons (
    id      INTEGER PRIMARY KEY UNIQUE NOT NULL,
    entity  INTEGER NOT NULL,   -- kind of the owning element (see IconOwner)
    item_id INTEGER NOT NULL,   -- id of the owning row inside that kind's table
    image   BLOB    NOT NULL,   -- PNG image; zero length means "this element deliberately has no icon"
    source  INTEGER NOT NULL    -- who wrote this row - a download or the user (see IconSource)
);
DROP INDEX IF EXISTS icons_uniqueness;
CREATE UNIQUE INDEX icons_uniqueness ON icons (entity, item_id);

-- Table to store about corporate actions that transform one asset into another
DROP TABLE IF EXISTS asset_actions;
CREATE TABLE asset_actions (
    oid        INTEGER     PRIMARY KEY UNIQUE NOT NULL,          -- Unique operation id
    otype      INTEGER     NOT NULL DEFAULT (5),                 -- Operation type (5 = corporate action)
    timestamp  INTEGER     NOT NULL,                             -- Timestamp when action happened
    timestamp_day_only INTEGER NOT NULL DEFAULT (0),             -- 1 when 'timestamp' states the DAY the action took effect and no time within it
    number     TEXT        DEFAULT (''),                         -- Number of operation in broker/exchange systems
    account_id INTEGER     REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,      -- where the operation is accounted
    type       INTEGER     NOT NULL,                             -- Type of corporate action (see CorporateAction class)
    symbol_id  INTEGER     REFERENCES asset_symbol (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,  -- which asset experienced the change
    qty        TEXT        NOT NULL,                             -- Quantity of the asset affected by the action
    note       TEXT                                              -- Free text comment
);

-- Table to store information about assets that appear after corporate action
DROP TABLE IF EXISTS asset_action_results;
CREATE TABLE asset_action_results (
    id          INTEGER PRIMARY KEY UNIQUE NOT NULL,             -- PK
    action_id   INTEGER NOT NULL REFERENCES asset_actions (oid) ON DELETE CASCADE ON UPDATE CASCADE,  -- Reference to corporate action operation
    symbol_id   INTEGER REFERENCES asset_symbol (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,    -- which asset appears after the action
    qty         TEXT    NOT NULL,                                -- Quantity of the asset the appears after the action
    value_share TEXT    NOT NULL,                                -- Which share of total 100% this asset takes in the action results
    keep_date   INTEGER NOT NULL DEFAULT (0)                     -- 1: the lot keeps its original purchase date, 0: it takes the action's date
);

-- Table 'trade' records all buy/sell operations with assets
DROP TABLE IF EXISTS trades;
CREATE TABLE trades (
    oid        INTEGER  PRIMARY KEY UNIQUE NOT NULL,  -- Unique operation id
    otype      INTEGER  NOT NULL DEFAULT (3),         -- Operation type (3 = trade)
    timestamp  INTEGER  NOT NULL,                     -- Timestamp when trade happened
    settlement INTEGER  NOT NULL DEFAULT (0),         -- Timestamp of settlement if known (otherwise 0)
    number     TEXT     NOT NULL DEFAULT (''),        -- Number of trade in broker/exchange systems
    account_id INTEGER  REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,      -- where the trade is accounted
    symbol_id  INTEGER  REFERENCES asset_symbol (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,  -- which asset was bought/sold
    qty        TEXT     NOT NULL DEFAULT ('0'),       -- Quantity of asset (>0 - Buy, <0 - Sell)
    price      TEXT     NOT NULL DEFAULT ('0'),       -- Price of the trade
    note       TEXT     NOT NULL DEFAULT ('')         -- Free text comment
);

-- Table for swap operations (on-chain exchange of one asset for another; realizes profit/loss on the disposed
-- asset and opens the acquired asset as a new lot at market value - NOT a cost-basis-preserving SymbolChange)
-- A CROSS-CHAIN swap (an asset-changing exchange through a bridge/aggregator) acquires its asset on another
-- account (chain) and in another transaction, so the acquiring leg has its own account, timestamp and hash:
--   * in_account_id/in_timestamp/in_tx_hash NULL -> an ordinary same-chain swap, everything happens at once
--   * in_account_id set                          -> the acquired asset opens on that account at 'in_timestamp'
-- Unlike a bridge, a swap is never stored as a single pending leg: until the acquired asset is known the sending
-- leg waits as a pending half-bridge, and matching it to an arriving asset of a DIFFERENT kind creates this
-- operation (see jal/db/bridge_matcher.py).
DROP TABLE IF EXISTS swaps;
CREATE TABLE swaps (
    oid           INTEGER     PRIMARY KEY UNIQUE NOT NULL,     -- Unique operation id
    otype         INTEGER     NOT NULL DEFAULT (7),            -- Operation type (7 = swap)
    timestamp     INTEGER     NOT NULL,                        -- When the disposed asset left (the swap itself, same-chain)
    account_id    INTEGER     NOT NULL REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE,  -- Source account
    tx_hash       TEXT        NOT NULL DEFAULT (''),           -- Hash of the blockchain transaction
    out_symbol_id INTEGER     NOT NULL REFERENCES asset_symbol (id) ON DELETE CASCADE ON UPDATE CASCADE,  -- Disposed asset
    out_qty       TEXT        NOT NULL,
    in_timestamp  INTEGER,                                     -- When the acquired asset arrived (NULL = same as 'timestamp')
    in_account_id INTEGER     REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE,   -- Destination account (NULL = same as 'account_id')
    in_symbol_id  INTEGER     NOT NULL REFERENCES asset_symbol (id) ON DELETE CASCADE ON UPDATE CASCADE,  -- Acquired asset
    in_qty        TEXT        NOT NULL,
    in_tx_hash    TEXT        NOT NULL DEFAULT (''),           -- Hash of the receiving transaction (destination chain)
    note          TEXT,                                        -- Free text comment
    treatment     INTEGER     NOT NULL DEFAULT (0)             -- SwapTreatment: 0 auto (from AssetData.PeggedTo), 1 sale, 2 conversion
);

-- Table: bridges (a cross-chain move of ONE asset between two accounts - same asset, different per-chain listing)
-- A bridge is seen on-chain as two independent transactions (a send on the source chain and a receive on the
-- destination chain) which JAL imports in separate runs. Only the SENDING one is recognizable as part of a bridge
-- (it is the wallet's own transaction into a known bridge/aggregator); an arriving asset is indistinguishable from
-- any other receipt, so it is imported as a plain transfer and adopted into the bridge later by the user. A bridge
-- row therefore always holds its sending leg, and only the receiving one is nullable:
--   * in_* NULL -> a "pending half-bridge": the send is known, its counterpart is still awaited (the value sits in
--                  the Transfers book meanwhile) and jal/db/bridge_matcher.py completes it from a transfer
--   * in_* set  -> a complete bridge
DROP TABLE IF EXISTS bridges;
CREATE TABLE bridges (
    oid            INTEGER    PRIMARY KEY UNIQUE NOT NULL,     -- Unique operation id
    otype          INTEGER    NOT NULL DEFAULT (8),            -- Operation type (8 = bridge)
    out_timestamp  INTEGER    NOT NULL,                        -- When sent
    out_account_id INTEGER    NOT NULL REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE,
    out_symbol_id  INTEGER    NOT NULL REFERENCES asset_symbol (id) ON DELETE CASCADE ON UPDATE CASCADE,
    out_qty        TEXT       NOT NULL,
    out_tx_hash    TEXT       NOT NULL DEFAULT (''),           -- Hash of the sending transaction (source chain)
    in_timestamp   INTEGER,                                    -- When received (NULL until the receive leg is known)
    in_account_id  INTEGER    REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE,
    in_symbol_id   INTEGER    REFERENCES asset_symbol (id) ON DELETE CASCADE ON UPDATE CASCADE,  -- Same asset as out_symbol_id (enforced by application)
    in_qty         TEXT,                                       -- May be less than out_qty (in-kind bridge fee)
    in_tx_hash     TEXT       NOT NULL DEFAULT (''),           -- Hash of the receiving transaction (destination chain)
    note           TEXT                                        -- Free text comment
);

-- Table for closed deals storage
DROP TABLE IF EXISTS trades_closed;
CREATE TABLE trades_closed (
    id              INTEGER PRIMARY KEY UNIQUE NOT NULL,
    account_id      INTEGER REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,
    asset_id        INTEGER REFERENCES assets (id) ON DELETE CASCADE ON UPDATE CASCADE NOT NULL,
    open_otype      INTEGER NOT NULL,   -- Operation type that already initiated the trade
    open_oid        INTEGER NOT NULL,   -- Operation ID that already initiated the trade
    open_timestamp  INTEGER NOT NULL,
    open_price      TEXT    NOT NULL,
    open_qty        TEXT    NOT NULL,   -- Part of open operation that was used in this trade
    close_otype     INTEGER NOT NULL,   -- Operation type that finalized the trade
    close_oid       INTEGER NOT NULL,   -- Operation ID that finalized the trade
    close_timestamp INTEGER NOT NULL,
    close_price     TEXT    NOT NULL,
    close_qty       TEXT    NOT NULL,   -- Part of close operation that was used in this trade
    c_price         TEXT    NOT NULL DEFAULT ('1'),  -- Historical adjustment coefficient of open price
    c_qty           TEXT    NOT NULL DEFAULT ('1'),  -- Historical adjustment coefficient of open quantity
    c_fx            TEXT    NOT NULL DEFAULT ('1')   -- Rate of every transfer between currencies the lot went through
);


-- Table: transfers (a movement of money or of an asset between two accounts)
-- A transfer may be known by ONE LEG ONLY - "money on the way". A statement or a chain fetcher sees the side it was
-- taken from, while the account on the other side may be unknown at that moment: it may live on a chain that is not
-- fetched until next month, or reach the user through an exchange whose statement comes later. Such a transfer is
-- stored with the unknown side left NULL rather than guessed at import time, and is settled when the counterpart is
-- met; until then its value sits in the Transfers book, which is what makes an unsettled leg a visible balance
-- instead of a silent wrong answer:
--   * deposit_account NULL    -> sent, not arrived yet
--   * withdrawal_account NULL -> arrived from a source that is still unknown (equally legal - a CEX withdrawal or a
--                                bridge arrival lands long before the account it came from is imported)
-- At least one of the two is always set (a CHECK constraint - a transfer with neither end describes no movement at
-- all). The timestamp and the amount of an unknown side mirror the known one until the transfer is settled - the leg
-- they describe isn't processed while it is NULL, as Transfer.sequence_parts() leaves it out.
-- 'counterparty_address' is what the unknown end actually IS: an on-chain movement always names the address it paid
-- or was paid by, and that address is a fact of the transaction rather than a guess about it. Held as a column it
-- settles the leg the moment an account with that address exists, with no transaction hash having to coincide and
-- without the wallet on the other side ever being fetched. NULL when both ends are known, or when the side that was
-- imported couldn't tell which address the movement was with. It describes the movement and books nothing, so the
-- update trigger below deliberately doesn't watch it - what the ledger reads is the account the settlement fills in.
DROP TABLE IF EXISTS transfers;
CREATE TABLE transfers (
    oid                  INTEGER     PRIMARY KEY UNIQUE NOT NULL,     -- Unique operation id
    otype                INTEGER     NOT NULL DEFAULT (4),            -- Operation type (4 = transfer)
    withdrawal_timestamp INTEGER     NOT NULL,                        -- When initiated
    withdrawal_account   INTEGER     REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE,           -- From where transfer is (NULL until the source is known)
    withdrawal           TEXT        NOT NULL,                        -- Amount sent
    deposit_timestamp    INTEGER     NOT NULL,                        -- When received
    deposit_account      INTEGER     REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE,           -- To where transfer is (NULL until the destination is known)
    deposit              TEXT        NOT NULL,                        -- Amount received
    number               TEXT        NOT NULL DEFAULT (''),           -- Number of operation in bank/broker systems
    counterparty_address TEXT,                                        -- Address of the end that has no account (NULL if both are known)
    symbol_id            INTEGER     REFERENCES asset_symbol (id) ON DELETE CASCADE ON UPDATE CASCADE,       -- If it is an asset transfer
    note                 TEXT,                                        -- Free text comment
    CHECK (NOT withdrawal_account IS NULL OR NOT deposit_account IS NULL)   -- one end may be unknown, never both
);


-- Table: conversions - a same-account exchange of one asset into another that PRESERVES COST BASIS and recognizes
-- no income: wrapping (ETH -> WETH), supplying to and withdrawing from a lending protocol (USDG -> aEthUSDG) and
-- liquid staking. The wallet keeps the same economic position, only in the shape of a receipt token, so - unlike a
-- Swap - nothing is disposed of at market value. The quantity may well change (a rebasing receipt token folds the
-- yield accrued since the last interaction into it) while the basis does not, so that yield rides along as an
-- unrealized gain and realizes only when the underlying is finally sold.
DROP TABLE IF EXISTS conversions;
CREATE TABLE conversions (
    oid           INTEGER     PRIMARY KEY UNIQUE NOT NULL,     -- Unique operation id
    otype         INTEGER     NOT NULL DEFAULT (6),            -- Operation type (6 = conversion)
    timestamp     INTEGER     NOT NULL,
    account_id    INTEGER     NOT NULL REFERENCES accounts (id) ON DELETE CASCADE ON UPDATE CASCADE,
    tx_hash       TEXT        NOT NULL DEFAULT (''),           -- Hash of the blockchain transaction
    out_symbol_id INTEGER     NOT NULL REFERENCES asset_symbol (id) ON DELETE CASCADE ON UPDATE CASCADE,  -- Converted asset
    out_qty       TEXT        NOT NULL,
    in_symbol_id  INTEGER     NOT NULL REFERENCES asset_symbol (id) ON DELETE CASCADE ON UPDATE CASCADE,  -- Asset received instead
    in_qty        TEXT        NOT NULL,
    note          TEXT                                         -- Free text comment
);


-- View that shows only currencies from assets
DROP VIEW IF EXISTS currencies;
CREATE VIEW currencies AS
SELECT a.id, s.symbol
    FROM assets AS a
    LEFT JOIN asset_symbol AS s ON s.asset_id = a.id AND s.active = 1
    WHERE a.type_id = 1;


-- View: frontier
DROP VIEW IF EXISTS frontier;
CREATE VIEW frontier AS SELECT MAX(ledger.timestamp) AS ledger_frontier FROM ledger;


-- Countries with translated names
DROP VIEW IF EXISTS countries_ext;
CREATE VIEW countries_ext AS
    SELECT c.id, c.code, c.iso_code, n.name
    FROM countries AS c
    LEFT JOIN country_names AS n ON n.country_id = c.id AND n.language_id = (SELECT value FROM settings WHERE name='Language');

--------------------------------------------------------------------------------
-- TRIGGERS
-- Ledger cleanup after modification
DROP TRIGGER IF EXISTS action_details_after_delete;
CREATE TRIGGER action_details_after_delete AFTER DELETE ON action_details FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= (SELECT timestamp FROM actions WHERE oid = OLD.pid);
END;
-- Actions cleanup if all details were deleted
DROP TRIGGER IF EXISTS action_details_parent_clean;
CREATE TRIGGER action_details_parent_clean
AFTER DELETE ON action_details WHEN (SELECT COUNT(id) FROM action_details WHERE pid = OLD.pid) = 0
BEGIN
    DELETE FROM actions WHERE oid = OLD.pid;
END;
-- Ledger cleanup after modification
DROP TRIGGER IF EXISTS action_details_after_insert;
CREATE TRIGGER action_details_after_insert AFTER INSERT ON action_details FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= (SELECT timestamp FROM actions WHERE oid = NEW.pid);
END;
-- Ledger cleanup after modification
DROP TRIGGER IF EXISTS action_details_after_update;
CREATE TRIGGER action_details_after_update AFTER UPDATE ON action_details FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= (SELECT timestamp FROM actions WHERE oid = OLD.pid );
END;
-- Ledger cleanup after modification and deletion of detailed records
DROP TRIGGER IF EXISTS actions_after_delete;
CREATE TRIGGER actions_after_delete AFTER DELETE ON actions FOR EACH ROW
BEGIN
    DELETE FROM action_details WHERE pid = OLD.oid;
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp;
    DELETE FROM operations WHERE id = OLD.oid;
END;
-- Ledger cleanup after modification
DROP TRIGGER IF EXISTS actions_after_insert;
CREATE TRIGGER actions_after_insert AFTER INSERT ON actions FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- Ledger cleanup after modification
DROP TRIGGER IF EXISTS actions_after_update;
CREATE TRIGGER actions_after_update AFTER UPDATE OF timestamp, account_id, peer_id ON actions FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS asset_payments_after_delete;
CREATE TRIGGER asset_payments_after_delete AFTER DELETE ON asset_payments FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp;
    DELETE FROM operations WHERE id = OLD.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS asset_payments_after_insert;
CREATE TRIGGER asset_payments_after_insert AFTER INSERT ON asset_payments FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS asset_payments_after_update;
CREATE TRIGGER asset_payments_after_update AFTER UPDATE OF timestamp, type, account_id, symbol_id, amount, tax ON asset_payments FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS asset_incomes_after_delete;
CREATE TRIGGER asset_incomes_after_delete AFTER DELETE ON asset_incomes FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp;
    DELETE FROM operations WHERE id = OLD.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS asset_incomes_after_insert;
CREATE TRIGGER asset_incomes_after_insert AFTER INSERT ON asset_incomes FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS asset_incomes_after_update;
CREATE TRIGGER asset_incomes_after_update AFTER UPDATE OF timestamp, type, account_id, symbol_id, amount, tax, price ON asset_incomes FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS chain_actions_after_delete;
CREATE TRIGGER chain_actions_after_delete AFTER DELETE ON chain_actions FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp;
    DELETE FROM operations WHERE id = OLD.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS chain_actions_after_insert;
CREATE TRIGGER chain_actions_after_insert AFTER INSERT ON chain_actions FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS chain_actions_after_update;
CREATE TRIGGER chain_actions_after_update AFTER UPDATE OF timestamp, type, account_id, symbol_id ON chain_actions FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS opening_balances_after_delete;
CREATE TRIGGER opening_balances_after_delete AFTER DELETE ON opening_balances FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp;
    DELETE FROM operations WHERE id = OLD.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS opening_balances_after_insert;
CREATE TRIGGER opening_balances_after_insert AFTER INSERT ON opening_balances FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS opening_balances_after_update;
CREATE TRIGGER opening_balances_after_update AFTER UPDATE OF timestamp, type, account_id, symbol_id, amount, price ON opening_balances FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS trades_after_delete;
CREATE TRIGGER trades_after_delete AFTER DELETE ON trades FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp;
    DELETE FROM operations WHERE id = OLD.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS trades_after_insert;
CREATE TRIGGER trades_after_insert AFTER INSERT ON trades FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS trades_after_update;
CREATE TRIGGER trades_after_update AFTER UPDATE OF timestamp, account_id, symbol_id, qty, price ON trades FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS swaps_after_delete;
CREATE TRIGGER swaps_after_delete AFTER DELETE ON swaps FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp;
    DELETE FROM operations WHERE id = OLD.oid;
END;
DROP TRIGGER IF EXISTS swaps_after_insert;
CREATE TRIGGER swaps_after_insert AFTER INSERT ON swaps FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(MIN(NEW.timestamp, COALESCE(NEW.in_timestamp, NEW.timestamp)), 0) WHERE id = NEW.oid;
END;
-- A cross-chain swap receives later than it sends, so wiping the ledger from 'timestamp' (the sending leg) forward
-- always covers the receiving leg as well - there is no need to look at 'in_timestamp' here.
DROP TRIGGER IF EXISTS swaps_after_update;
CREATE TRIGGER swaps_after_update AFTER UPDATE OF timestamp, account_id, out_symbol_id, out_qty, in_timestamp, in_account_id, in_symbol_id, in_qty, treatment ON swaps FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(MIN(NEW.timestamp, COALESCE(NEW.in_timestamp, NEW.timestamp)), 0) WHERE id = NEW.oid;
END;
-- A peg edit re-resolves every auto swap of that asset (8 = AssetData.PeggedTo)
DROP TRIGGER IF EXISTS asset_data_peg_after_insert;
CREATE TRIGGER asset_data_peg_after_insert AFTER INSERT ON asset_data FOR EACH ROW WHEN NEW.datatype = 8
BEGIN
    DELETE FROM ledger WHERE timestamp >= (SELECT MIN(w.timestamp) FROM swaps AS w JOIN asset_symbol AS s ON s.id IN (w.out_symbol_id, w.in_symbol_id) WHERE s.asset_id = NEW.asset_id);
    DELETE FROM trades_opened WHERE timestamp >= (SELECT MIN(w.timestamp) FROM swaps AS w JOIN asset_symbol AS s ON s.id IN (w.out_symbol_id, w.in_symbol_id) WHERE s.asset_id = NEW.asset_id);
END;
DROP TRIGGER IF EXISTS asset_data_peg_after_update;
CREATE TRIGGER asset_data_peg_after_update AFTER UPDATE ON asset_data FOR EACH ROW WHEN OLD.datatype = 8 OR NEW.datatype = 8
BEGIN
    DELETE FROM ledger WHERE timestamp >= (SELECT MIN(w.timestamp) FROM swaps AS w JOIN asset_symbol AS s ON s.id IN (w.out_symbol_id, w.in_symbol_id) WHERE s.asset_id IN (OLD.asset_id, NEW.asset_id));
    DELETE FROM trades_opened WHERE timestamp >= (SELECT MIN(w.timestamp) FROM swaps AS w JOIN asset_symbol AS s ON s.id IN (w.out_symbol_id, w.in_symbol_id) WHERE s.asset_id IN (OLD.asset_id, NEW.asset_id));
END;
DROP TRIGGER IF EXISTS asset_data_peg_after_delete;
CREATE TRIGGER asset_data_peg_after_delete AFTER DELETE ON asset_data FOR EACH ROW WHEN OLD.datatype = 8
BEGIN
    DELETE FROM ledger WHERE timestamp >= (SELECT MIN(w.timestamp) FROM swaps AS w JOIN asset_symbol AS s ON s.id IN (w.out_symbol_id, w.in_symbol_id) WHERE s.asset_id = OLD.asset_id);
    DELETE FROM trades_opened WHERE timestamp >= (SELECT MIN(w.timestamp) FROM swaps AS w JOIN asset_symbol AS s ON s.id IN (w.out_symbol_id, w.in_symbol_id) WHERE s.asset_id = OLD.asset_id);
END;
-- The receiving leg of a pending half-bridge is NULL; `>= NULL` is NULL (never true), so the OR simply ignores it
-- and the sending leg (always present, always the earlier one) governs the wipe. Matching fills the receiving leg,
-- fires the update trigger and rebuilds from the send.
DROP TRIGGER IF EXISTS bridges_after_delete;
CREATE TRIGGER bridges_after_delete AFTER DELETE ON bridges FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.out_timestamp OR timestamp >= OLD.in_timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.out_timestamp OR timestamp >= OLD.in_timestamp;
    DELETE FROM operations WHERE id = OLD.oid;
END;
DROP TRIGGER IF EXISTS bridges_after_insert;
CREATE TRIGGER bridges_after_insert AFTER INSERT ON bridges FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= NEW.out_timestamp OR timestamp >= NEW.in_timestamp;
    DELETE FROM trades_opened WHERE timestamp >= NEW.out_timestamp OR timestamp >= NEW.in_timestamp;
    UPDATE operations SET timestamp = COALESCE(MIN(COALESCE(NEW.out_timestamp, NEW.in_timestamp),
                                                   COALESCE(NEW.in_timestamp, NEW.out_timestamp)), 0)
        WHERE id = NEW.oid;
END;
DROP TRIGGER IF EXISTS bridges_after_update;
CREATE TRIGGER bridges_after_update AFTER UPDATE OF out_timestamp, in_timestamp, out_account_id, in_account_id, out_symbol_id, in_symbol_id, out_qty, in_qty ON bridges FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.out_timestamp OR timestamp >= OLD.in_timestamp OR timestamp >= NEW.out_timestamp OR timestamp >= NEW.in_timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.out_timestamp OR timestamp >= OLD.in_timestamp OR timestamp >= NEW.out_timestamp OR timestamp >= NEW.in_timestamp;
    UPDATE operations SET timestamp = COALESCE(MIN(COALESCE(NEW.out_timestamp, NEW.in_timestamp),
                                                   COALESCE(NEW.in_timestamp, NEW.out_timestamp)), 0)
        WHERE id = NEW.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS asset_action_after_delete;
CREATE TRIGGER asset_action_after_delete AFTER DELETE ON asset_actions FOR EACH ROW
BEGIN
    DELETE FROM asset_action_results WHERE action_id = OLD.oid;
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp;
    DELETE FROM operations WHERE id = OLD.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS asset_action_after_insert;
CREATE TRIGGER asset_action_after_insert AFTER INSERT ON asset_actions FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS asset_action_after_update;
CREATE TRIGGER asset_action_after_update AFTER UPDATE OF timestamp, account_id, type, symbol_id, qty ON asset_actions FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp  OR timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- Ledger cleanup after modification
DROP TRIGGER IF EXISTS asset_result_after_delete;
CREATE TRIGGER asset_result_after_delete AFTER DELETE ON asset_action_results FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= (SELECT timestamp FROM asset_actions WHERE oid = OLD.action_id);
END;
-- Ledger cleanup after modification
DROP TRIGGER IF EXISTS asset_result_after_insert;
CREATE TRIGGER asset_result_after_insert AFTER INSERT ON asset_action_results FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= (SELECT timestamp FROM asset_actions WHERE oid = NEW.action_id);
END;
-- Ledger cleanup after modification
DROP TRIGGER IF EXISTS asset_result_after_update;
CREATE TRIGGER asset_result_after_update AFTER UPDATE OF symbol_id, qty, value_share ON asset_action_results FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= (SELECT timestamp FROM asset_actions WHERE oid = OLD.action_id);
END;
-- Ledger cleanup after modification
DROP TRIGGER IF EXISTS transfers_after_delete;
CREATE TRIGGER transfers_after_delete AFTER DELETE ON transfers FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.withdrawal_timestamp OR timestamp >= OLD.deposit_timestamp;
    DELETE FROM operations WHERE id = OLD.oid;
END;
-- Ledger cleanup after modification
DROP TRIGGER IF EXISTS transfers_after_insert;
CREATE TRIGGER transfers_after_insert AFTER INSERT ON transfers FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= NEW.withdrawal_timestamp OR timestamp >= NEW.deposit_timestamp;
    UPDATE operations SET timestamp = COALESCE(MIN(COALESCE(NEW.withdrawal_timestamp, NEW.deposit_timestamp),
                                                   COALESCE(NEW.deposit_timestamp, NEW.withdrawal_timestamp)), 0)
        WHERE id = NEW.oid;
END;
-- Ledger cleanup after modification
DROP TRIGGER IF EXISTS transfers_after_update;
CREATE TRIGGER transfers_after_update AFTER UPDATE OF withdrawal_timestamp, deposit_timestamp, withdrawal_account, deposit_account, withdrawal, deposit, symbol_id ON transfers FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.withdrawal_timestamp OR timestamp >= OLD.deposit_timestamp OR
                timestamp >= NEW.withdrawal_timestamp OR timestamp >= NEW.deposit_timestamp;
    UPDATE operations SET timestamp = COALESCE(MIN(COALESCE(NEW.withdrawal_timestamp, NEW.deposit_timestamp),
                                                   COALESCE(NEW.deposit_timestamp, NEW.withdrawal_timestamp)), 0)
        WHERE id = NEW.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS conversions_after_delete;
CREATE TRIGGER conversions_after_delete AFTER DELETE ON conversions FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp;
    DELETE FROM operations WHERE id = OLD.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS conversions_after_insert;
CREATE TRIGGER conversions_after_insert AFTER INSERT ON conversions FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- Ledger and trades cleanup after modification
DROP TRIGGER IF EXISTS conversions_after_update;
CREATE TRIGGER conversions_after_update AFTER UPDATE OF timestamp, account_id, out_symbol_id, out_qty, in_symbol_id, in_qty ON conversions FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- A fee edits the ledger as much as the operation it belongs to does, so the three triggers below invalidate it the
-- way the parent's own triggers do. Without them a fee could be added, changed or removed and the ledger would keep
-- the balance it had.
DROP TRIGGER IF EXISTS fees_after_insert;
CREATE TRIGGER fees_after_insert AFTER INSERT ON fees FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= (SELECT timestamp FROM operations WHERE id = NEW.operation_id);
    DELETE FROM trades_opened WHERE timestamp >= (SELECT timestamp FROM operations WHERE id = NEW.operation_id);
END;
DROP TRIGGER IF EXISTS fees_after_update;
CREATE TRIGGER fees_after_update AFTER UPDATE ON fees FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= (SELECT timestamp FROM operations WHERE id = OLD.operation_id);
    DELETE FROM trades_opened WHERE timestamp >= (SELECT timestamp FROM operations WHERE id = OLD.operation_id);
END;
DROP TRIGGER IF EXISTS fees_after_delete;
CREATE TRIGGER fees_after_delete AFTER DELETE ON fees FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= (SELECT timestamp FROM operations WHERE id = OLD.operation_id);
    DELETE FROM trades_opened WHERE timestamp >= (SELECT timestamp FROM operations WHERE id = OLD.operation_id);
END;
-- Trigger ledger update and peers cleanup after peer(agent) deletion
DROP TRIGGER IF EXISTS agents_after_delete;
CREATE TRIGGER agents_after_delete AFTER DELETE ON agents FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= (SELECT MIN(timestamp) FROM ledger WHERE peer_id=OLD.id);
END;
-- Trigger ledger update and category cleanup after category deletion
DROP TRIGGER IF EXISTS categories_after_delete;
CREATE TRIGGER categories_after_delete AFTER DELETE ON categories FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= (SELECT MIN(timestamp) FROM ledger WHERE category_id=OLD.id);
END;
-- Trigger ledger update and tag cleanup after tag deletion
DROP TRIGGER IF EXISTS tags_after_delete;
CREATE TRIGGER tags_after_delete AFTER DELETE ON tags FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= (SELECT MIN(timestamp) FROM ledger WHERE tag_id=OLD.id);
    DELETE FROM account_data WHERE datatype=12 AND value=OLD.id;
END;
-- An icon points at its owner by (entity, item_id), which no foreign key can express - so each table that has
-- icons drops them itself. The 'entity' values are IconOwner.Account/Symbol/Tag.
DROP TRIGGER IF EXISTS accounts_after_delete_icon;
CREATE TRIGGER accounts_after_delete_icon AFTER DELETE ON accounts FOR EACH ROW
BEGIN
    DELETE FROM icons WHERE entity=1 AND item_id=OLD.id;
END;
DROP TRIGGER IF EXISTS asset_symbol_after_delete_icon;
CREATE TRIGGER asset_symbol_after_delete_icon AFTER DELETE ON asset_symbol FOR EACH ROW
BEGIN
    DELETE FROM icons WHERE entity=2 AND item_id=OLD.id;
END;
DROP TRIGGER IF EXISTS tags_after_delete_icon;
CREATE TRIGGER tags_after_delete_icon AFTER DELETE ON tags FOR EACH ROW
BEGIN
    DELETE FROM icons WHERE entity=3 AND item_id=OLD.id;
END;
------------------------------------------------------------------------------------------------------------------------
-- Initialize default values for settings
INSERT INTO settings(name, value) VALUES('SchemaVersion', 94);
INSERT INTO settings(name, value) VALUES('Language', 1);
INSERT INTO settings(name, value) VALUES('RuTaxClientSecret', 'IyvrAbKt9h/8p6a7QPh8gpkXYQ4=');
INSERT INTO settings(name, value) VALUES('RuTaxSessionId', '');
INSERT INTO settings(name, value) VALUES('RuTaxRefreshToken', '');
INSERT INTO settings(name, value) VALUES('RebuildDB', 0);
INSERT INTO settings(name, value) VALUES('WindowGeometry', '');
INSERT INTO settings(name, value) VALUES('WindowState', '');
INSERT INTO settings(name, value) VALUES('MessageOnce', '');
INSERT INTO settings(name, value) VALUES('RecentFolder_Statement', '.');
INSERT INTO settings(name, value) VALUES('RecentFolder_Report', '.');
INSERT INTO settings(name, value) VALUES('CleanDB', 0);
INSERT INTO settings(name, value) VALUES('DlgGeometry_Accounts', '');
INSERT INTO settings(name, value) VALUES('DlgViewState_Accounts', '');
INSERT INTO settings(name, value) VALUES('DlgGeometry_Assets', '');
INSERT INTO settings(name, value) VALUES('DlgViewState_Assets', '');
INSERT INTO settings(name, value) VALUES('DlgGeometry_Peers', '');
INSERT INTO settings(name, value) VALUES('DlgViewState_Peers', '');
INSERT INTO settings(name, value) VALUES('DlgGeometry_Categories', '');
INSERT INTO settings(name, value) VALUES('DlgViewState_Categories', '');
INSERT INTO settings(name, value) VALUES('DlgGeometry_Tags', '');
INSERT INTO settings(name, value) VALUES('DlgViewState_Tags', '');
INSERT INTO settings(name, value) VALUES('DlgGeometry_Quotes', '');
INSERT INTO settings(name, value) VALUES('DlgViewState_Quotes', '');
INSERT INTO settings(name, value) VALUES('DlgGeometry_Residence', '');
INSERT INTO settings(name, value) VALUES('DlgViewState_Residence', '');
INSERT INTO settings(name, value) VALUES('DlgGeometry_Token blacklist', '');
INSERT INTO settings(name, value) VALUES('DlgViewState_Token blacklist', '');
INSERT INTO settings(name, value) VALUES('BalancesMinAccountStatus', 10);
INSERT INTO settings(name, value) VALUES('UseAccountCreditLimit', 1);

-- Initialize available languages
INSERT INTO languages (id, language) VALUES (1, 'en');
INSERT INTO languages (id, language) VALUES (2, 'ru');

-- Initialize predefined peer agents
INSERT INTO agents (id, pid, name) VALUES (0, 0, '');
INSERT INTO agents (id, pid, name) VALUES (1, 0, 'None');

-- Initialize predefined categories
INSERT INTO categories (id, pid, name) VALUES (0, 0, '');
INSERT INTO categories (id, pid, name) VALUES (1, 0, 'Income');
INSERT INTO categories (id, pid, name) VALUES (2, 0, 'Spending');
INSERT INTO categories (id, pid, name) VALUES (3, 0, 'Profits');
INSERT INTO categories (id, pid, name) VALUES (5, 2, 'Fees');
INSERT INTO categories (id, pid, name) VALUES (6, 2, 'Taxes');
INSERT INTO categories (id, pid, name) VALUES (7, 3, 'Dividends');
INSERT INTO categories (id, pid, name) VALUES (8, 3, 'Interest');
INSERT INTO categories (id, pid, name) VALUES (9, 3, 'Results of investments');
INSERT INTO categories (id, pid, name) VALUES (10, 2, 'Discounts');
INSERT INTO categories (id, pid, name) VALUES (11, 2, 'Losses');

-- Initialize predefined tags
INSERT INTO tags (id, pid, tag) VALUES (0, 0, '');
INSERT INTO tags (id, pid, tag) VALUES (1, 0, 'Account type');
INSERT INTO tags (id, pid, tag) VALUES (2, 1, 'Cash');
INSERT INTO tags (id, pid, tag) VALUES (3, 1, 'Bank account');
INSERT INTO tags (id, pid, tag) VALUES (4, 1, 'Card');
INSERT INTO tags (id, pid, tag) VALUES (5, 1, 'Broker account');

-- Initialize common currencies
INSERT INTO assets (id, type_id, full_name) VALUES (1, 1, 'Российский Рубль');
INSERT INTO symbol_ids (id, symbol_id, id_type, id_value) VALUES (1, 1, 6, '643');
INSERT INTO asset_symbol (id, asset_id, symbol, currency_id, active, location_id) VALUES (1, 1, 'RUB', 1, 1, 101);
INSERT INTO assets (id, type_id, full_name) VALUES (2, 1, 'Доллар США');
INSERT INTO symbol_ids (id, symbol_id, id_type, id_value) VALUES (2, 2, 6, '840');
INSERT INTO asset_symbol (id, asset_id, symbol, currency_id, active, location_id) VALUES (2, 2, 'USD', 2, 1, 101);
INSERT INTO assets (id, type_id, full_name) VALUES (3, 1, 'Евро');
INSERT INTO symbol_ids (id, symbol_id, id_type, id_value) VALUES (3, 3, 6, '978');
INSERT INTO asset_symbol (id, asset_id, symbol, currency_id, active, location_id) VALUES (3, 3, 'EUR', 3, 1, 101);

-- Initialize countries
INSERT INTO countries (id, code, iso_code) VALUES (0, 'xx', '000');
INSERT INTO countries (id, code, iso_code) VALUES (1, 'ru', '643');
INSERT INTO countries (id, code, iso_code) VALUES (2, 'us', '840');
INSERT INTO countries (id, code, iso_code) VALUES (3, 'ie', '372');
INSERT INTO countries (id, code, iso_code) VALUES (4, 'ch', '756');
INSERT INTO countries (id, code, iso_code) VALUES (5, 'fr', '250');
INSERT INTO countries (id, code, iso_code) VALUES (6, 'ca', '124');
INSERT INTO countries (id, code, iso_code) VALUES (7, 'se', '752');
INSERT INTO countries (id, code, iso_code) VALUES (8, 'it', '380');
INSERT INTO countries (id, code, iso_code) VALUES (9, 'es', '724');
INSERT INTO countries (id, code, iso_code) VALUES (10, 'au', '036');
INSERT INTO countries (id, code, iso_code) VALUES (11, 'at', '040');
INSERT INTO countries (id, code, iso_code) VALUES (12, 'be', '056');
INSERT INTO countries (id, code, iso_code) VALUES (13, 'gb', '826');
INSERT INTO countries (id, code, iso_code) VALUES (14, 'de', '276');
INSERT INTO countries (id, code, iso_code) VALUES (15, 'cn', '156');
INSERT INTO countries (id, code, iso_code) VALUES (16, 'nl', '528');
INSERT INTO countries (id, code, iso_code) VALUES (17, 'gr', '300');
INSERT INTO countries (id, code, iso_code) VALUES (18, 'bm', '060');
INSERT INTO countries (id, code, iso_code) VALUES (19, 'fi', '246');
INSERT INTO countries (id, code, iso_code) VALUES (20, 'br', '076');
INSERT INTO countries (id, code, iso_code) VALUES (21, 'je', '832');
INSERT INTO countries (id, code, iso_code) VALUES (22, 'af', '004');
INSERT INTO countries (id, code, iso_code) VALUES (23, 'ax', '248');
INSERT INTO countries (id, code, iso_code) VALUES (24, 'al', '008');
INSERT INTO countries (id, code, iso_code) VALUES (25, 'dz', '012');
INSERT INTO countries (id, code, iso_code) VALUES (26, 'as', '016');
INSERT INTO countries (id, code, iso_code) VALUES (27, 'ad', '020');
INSERT INTO countries (id, code, iso_code) VALUES (28, 'ao', '024');
INSERT INTO countries (id, code, iso_code) VALUES (29, 'ai', '660');
INSERT INTO countries (id, code, iso_code) VALUES (30, 'aq', '010');
INSERT INTO countries (id, code, iso_code) VALUES (31, 'ag', '028');
INSERT INTO countries (id, code, iso_code) VALUES (32, 'ar', '032');
INSERT INTO countries (id, code, iso_code) VALUES (33, 'am', '051');
INSERT INTO countries (id, code, iso_code) VALUES (34, 'aw', '533');
INSERT INTO countries (id, code, iso_code) VALUES (35, 'az', '031');
INSERT INTO countries (id, code, iso_code) VALUES (36, 'bs', '044');
INSERT INTO countries (id, code, iso_code) VALUES (37, 'bh', '048');
INSERT INTO countries (id, code, iso_code) VALUES (38, 'bd', '050');
INSERT INTO countries (id, code, iso_code) VALUES (39, 'bb', '052');
INSERT INTO countries (id, code, iso_code) VALUES (40, 'by', '112');
INSERT INTO countries (id, code, iso_code) VALUES (41, 'bz', '084');
INSERT INTO countries (id, code, iso_code) VALUES (42, 'bj', '204');
INSERT INTO countries (id, code, iso_code) VALUES (43, 'bt', '064');
INSERT INTO countries (id, code, iso_code) VALUES (44, 'bo', '068');
INSERT INTO countries (id, code, iso_code) VALUES (45, 'ba', '070');
INSERT INTO countries (id, code, iso_code) VALUES (46, 'bw', '072');
INSERT INTO countries (id, code, iso_code) VALUES (47, 'bv', '074');
INSERT INTO countries (id, code, iso_code) VALUES (48, 'vg', '092');
INSERT INTO countries (id, code, iso_code) VALUES (49, 'io', '086');
INSERT INTO countries (id, code, iso_code) VALUES (50, 'bn', '096');
INSERT INTO countries (id, code, iso_code) VALUES (51, 'bg', '100');
INSERT INTO countries (id, code, iso_code) VALUES (52, 'bf', '854');
INSERT INTO countries (id, code, iso_code) VALUES (53, 'bi', '108');
INSERT INTO countries (id, code, iso_code) VALUES (54, 'kh', '116');
INSERT INTO countries (id, code, iso_code) VALUES (55, 'cm', '120');
INSERT INTO countries (id, code, iso_code) VALUES (56, 'cv', '132');
INSERT INTO countries (id, code, iso_code) VALUES (57, 'ky', '136');
INSERT INTO countries (id, code, iso_code) VALUES (58, 'cf', '140');
INSERT INTO countries (id, code, iso_code) VALUES (59, 'td', '148');
INSERT INTO countries (id, code, iso_code) VALUES (60, 'cl', '152');
INSERT INTO countries (id, code, iso_code) VALUES (61, 'hk', '344');
INSERT INTO countries (id, code, iso_code) VALUES (62, 'mo', '446');
INSERT INTO countries (id, code, iso_code) VALUES (63, 'cx', '162');
INSERT INTO countries (id, code, iso_code) VALUES (64, 'cc', '166');
INSERT INTO countries (id, code, iso_code) VALUES (65, 'co', '170');
INSERT INTO countries (id, code, iso_code) VALUES (66, 'km', '174');
INSERT INTO countries (id, code, iso_code) VALUES (67, 'cg', '178');
INSERT INTO countries (id, code, iso_code) VALUES (68, 'cd', '180');
INSERT INTO countries (id, code, iso_code) VALUES (69, 'ck', '184');
INSERT INTO countries (id, code, iso_code) VALUES (70, 'cr', '188');
INSERT INTO countries (id, code, iso_code) VALUES (71, 'ci', '384');
INSERT INTO countries (id, code, iso_code) VALUES (72, 'hr', '191');
INSERT INTO countries (id, code, iso_code) VALUES (73, 'cu', '192');
INSERT INTO countries (id, code, iso_code) VALUES (74, 'cy', '196');
INSERT INTO countries (id, code, iso_code) VALUES (75, 'cz', '203');
INSERT INTO countries (id, code, iso_code) VALUES (76, 'dk', '208');
INSERT INTO countries (id, code, iso_code) VALUES (77, 'dj', '262');
INSERT INTO countries (id, code, iso_code) VALUES (78, 'dm', '212');
INSERT INTO countries (id, code, iso_code) VALUES (79, 'do', '214');
INSERT INTO countries (id, code, iso_code) VALUES (80, 'ec', '218');
INSERT INTO countries (id, code, iso_code) VALUES (81, 'eg', '818');
INSERT INTO countries (id, code, iso_code) VALUES (82, 'sv', '222');
INSERT INTO countries (id, code, iso_code) VALUES (83, 'gq', '226');
INSERT INTO countries (id, code, iso_code) VALUES (84, 'er', '232');
INSERT INTO countries (id, code, iso_code) VALUES (85, 'ee', '233');
INSERT INTO countries (id, code, iso_code) VALUES (86, 'et', '231');
INSERT INTO countries (id, code, iso_code) VALUES (87, 'fk', '238');
INSERT INTO countries (id, code, iso_code) VALUES (88, 'fo', '234');
INSERT INTO countries (id, code, iso_code) VALUES (89, 'fj', '242');
INSERT INTO countries (id, code, iso_code) VALUES (90, 'gf', '254');
INSERT INTO countries (id, code, iso_code) VALUES (91, 'pf', '258');
INSERT INTO countries (id, code, iso_code) VALUES (92, 'tf', '260');
INSERT INTO countries (id, code, iso_code) VALUES (93, 'ga', '266');
INSERT INTO countries (id, code, iso_code) VALUES (94, 'gm', '270');
INSERT INTO countries (id, code, iso_code) VALUES (95, 'ge', '268');
INSERT INTO countries (id, code, iso_code) VALUES (96, 'gh', '288');
INSERT INTO countries (id, code, iso_code) VALUES (97, 'gi', '292');
INSERT INTO countries (id, code, iso_code) VALUES (98, 'gl', '304');
INSERT INTO countries (id, code, iso_code) VALUES (99, 'gd', '308');
INSERT INTO countries (id, code, iso_code) VALUES (100, 'gp', '312');
INSERT INTO countries (id, code, iso_code) VALUES (101, 'gu', '316');
INSERT INTO countries (id, code, iso_code) VALUES (102, 'gt', '320');
INSERT INTO countries (id, code, iso_code) VALUES (103, 'gg', '831');
INSERT INTO countries (id, code, iso_code) VALUES (104, 'gn', '324');
INSERT INTO countries (id, code, iso_code) VALUES (105, 'gw', '624');
INSERT INTO countries (id, code, iso_code) VALUES (106, 'gy', '328');
INSERT INTO countries (id, code, iso_code) VALUES (107, 'ht', '332');
INSERT INTO countries (id, code, iso_code) VALUES (108, 'hm', '334');
INSERT INTO countries (id, code, iso_code) VALUES (109, 'va', '336');
INSERT INTO countries (id, code, iso_code) VALUES (110, 'hn', '340');
INSERT INTO countries (id, code, iso_code) VALUES (111, 'hu', '348');
INSERT INTO countries (id, code, iso_code) VALUES (112, 'is', '352');
INSERT INTO countries (id, code, iso_code) VALUES (113, 'in', '356');
INSERT INTO countries (id, code, iso_code) VALUES (114, 'id', '360');
INSERT INTO countries (id, code, iso_code) VALUES (115, 'ir', '364');
INSERT INTO countries (id, code, iso_code) VALUES (116, 'iq', '368');
INSERT INTO countries (id, code, iso_code) VALUES (117, 'im', '833');
INSERT INTO countries (id, code, iso_code) VALUES (118, 'il', '376');
INSERT INTO countries (id, code, iso_code) VALUES (119, 'jm', '388');
INSERT INTO countries (id, code, iso_code) VALUES (120, 'jp', '392');
INSERT INTO countries (id, code, iso_code) VALUES (121, 'jo', '400');
INSERT INTO countries (id, code, iso_code) VALUES (122, 'kz', '398');
INSERT INTO countries (id, code, iso_code) VALUES (123, 'ke', '404');
INSERT INTO countries (id, code, iso_code) VALUES (124, 'ki', '296');
INSERT INTO countries (id, code, iso_code) VALUES (125, 'kp', '408');
INSERT INTO countries (id, code, iso_code) VALUES (126, 'kr', '410');
INSERT INTO countries (id, code, iso_code) VALUES (127, 'kw', '414');
INSERT INTO countries (id, code, iso_code) VALUES (128, 'kg', '417');
INSERT INTO countries (id, code, iso_code) VALUES (129, 'la', '418');
INSERT INTO countries (id, code, iso_code) VALUES (130, 'lv', '428');
INSERT INTO countries (id, code, iso_code) VALUES (131, 'lb', '422');
INSERT INTO countries (id, code, iso_code) VALUES (132, 'ls', '426');
INSERT INTO countries (id, code, iso_code) VALUES (133, 'lr', '430');
INSERT INTO countries (id, code, iso_code) VALUES (134, 'ly', '434');
INSERT INTO countries (id, code, iso_code) VALUES (135, 'li', '438');
INSERT INTO countries (id, code, iso_code) VALUES (136, 'lt', '440');
INSERT INTO countries (id, code, iso_code) VALUES (137, 'lu', '442');
INSERT INTO countries (id, code, iso_code) VALUES (138, 'mk', '807');
INSERT INTO countries (id, code, iso_code) VALUES (139, 'mg', '450');
INSERT INTO countries (id, code, iso_code) VALUES (140, 'mw', '454');
INSERT INTO countries (id, code, iso_code) VALUES (141, 'my', '458');
INSERT INTO countries (id, code, iso_code) VALUES (142, 'mv', '462');
INSERT INTO countries (id, code, iso_code) VALUES (143, 'ml', '466');
INSERT INTO countries (id, code, iso_code) VALUES (144, 'mt', '470');
INSERT INTO countries (id, code, iso_code) VALUES (145, 'mh', '584');
INSERT INTO countries (id, code, iso_code) VALUES (146, 'mq', '474');
INSERT INTO countries (id, code, iso_code) VALUES (147, 'mr', '478');
INSERT INTO countries (id, code, iso_code) VALUES (148, 'mu', '480');
INSERT INTO countries (id, code, iso_code) VALUES (149, 'yt', '175');
INSERT INTO countries (id, code, iso_code) VALUES (150, 'mx', '484');
INSERT INTO countries (id, code, iso_code) VALUES (151, 'fm', '583');
INSERT INTO countries (id, code, iso_code) VALUES (152, 'md', '498');
INSERT INTO countries (id, code, iso_code) VALUES (153, 'mc', '492');
INSERT INTO countries (id, code, iso_code) VALUES (154, 'mn', '496');
INSERT INTO countries (id, code, iso_code) VALUES (155, 'me', '499');
INSERT INTO countries (id, code, iso_code) VALUES (156, 'ms', '500');
INSERT INTO countries (id, code, iso_code) VALUES (157, 'ma', '504');
INSERT INTO countries (id, code, iso_code) VALUES (158, 'mz', '508');
INSERT INTO countries (id, code, iso_code) VALUES (159, 'mm', '104');
INSERT INTO countries (id, code, iso_code) VALUES (160, 'na', '516');
INSERT INTO countries (id, code, iso_code) VALUES (161, 'nr', '520');
INSERT INTO countries (id, code, iso_code) VALUES (162, 'np', '524');
INSERT INTO countries (id, code, iso_code) VALUES (163, 'an', '530');
INSERT INTO countries (id, code, iso_code) VALUES (164, 'nc', '540');
INSERT INTO countries (id, code, iso_code) VALUES (165, 'nz', '554');
INSERT INTO countries (id, code, iso_code) VALUES (166, 'ni', '558');
INSERT INTO countries (id, code, iso_code) VALUES (167, 'ne', '562');
INSERT INTO countries (id, code, iso_code) VALUES (168, 'ng', '566');
INSERT INTO countries (id, code, iso_code) VALUES (169, 'nu', '570');
INSERT INTO countries (id, code, iso_code) VALUES (170, 'nf', '574');
INSERT INTO countries (id, code, iso_code) VALUES (171, 'mp', '580');
INSERT INTO countries (id, code, iso_code) VALUES (172, 'no', '578');
INSERT INTO countries (id, code, iso_code) VALUES (173, 'om', '512');
INSERT INTO countries (id, code, iso_code) VALUES (174, 'pk', '586');
INSERT INTO countries (id, code, iso_code) VALUES (175, 'pw', '585');
INSERT INTO countries (id, code, iso_code) VALUES (176, 'ps', '275');
INSERT INTO countries (id, code, iso_code) VALUES (177, 'pa', '591');
INSERT INTO countries (id, code, iso_code) VALUES (178, 'pg', '598');
INSERT INTO countries (id, code, iso_code) VALUES (179, 'py', '600');
INSERT INTO countries (id, code, iso_code) VALUES (180, 'pe', '604');
INSERT INTO countries (id, code, iso_code) VALUES (181, 'ph', '608');
INSERT INTO countries (id, code, iso_code) VALUES (182, 'pn', '612');
INSERT INTO countries (id, code, iso_code) VALUES (183, 'pl', '616');
INSERT INTO countries (id, code, iso_code) VALUES (184, 'pt', '620');
INSERT INTO countries (id, code, iso_code) VALUES (185, 'pr', '630');
INSERT INTO countries (id, code, iso_code) VALUES (186, 'qa', '634');
INSERT INTO countries (id, code, iso_code) VALUES (187, 're', '638');
INSERT INTO countries (id, code, iso_code) VALUES (188, 'ro', '642');
INSERT INTO countries (id, code, iso_code) VALUES (189, 'rw', '646');
INSERT INTO countries (id, code, iso_code) VALUES (190, 'bl', '652');
INSERT INTO countries (id, code, iso_code) VALUES (191, 'sh', '654');
INSERT INTO countries (id, code, iso_code) VALUES (192, 'kn', '659');
INSERT INTO countries (id, code, iso_code) VALUES (193, 'lc', '662');
INSERT INTO countries (id, code, iso_code) VALUES (194, 'mf', '663');
INSERT INTO countries (id, code, iso_code) VALUES (195, 'pm', '666');
INSERT INTO countries (id, code, iso_code) VALUES (196, 'vc', '670');
INSERT INTO countries (id, code, iso_code) VALUES (197, 'ws', '882');
INSERT INTO countries (id, code, iso_code) VALUES (198, 'sm', '674');
INSERT INTO countries (id, code, iso_code) VALUES (199, 'st', '678');
INSERT INTO countries (id, code, iso_code) VALUES (200, 'sa', '682');
INSERT INTO countries (id, code, iso_code) VALUES (201, 'sn', '686');
INSERT INTO countries (id, code, iso_code) VALUES (202, 'rs', '688');
INSERT INTO countries (id, code, iso_code) VALUES (203, 'sc', '690');
INSERT INTO countries (id, code, iso_code) VALUES (204, 'sl', '694');
INSERT INTO countries (id, code, iso_code) VALUES (205, 'sg', '702');
INSERT INTO countries (id, code, iso_code) VALUES (206, 'sk', '703');
INSERT INTO countries (id, code, iso_code) VALUES (207, 'si', '705');
INSERT INTO countries (id, code, iso_code) VALUES (208, 'sb', '090');
INSERT INTO countries (id, code, iso_code) VALUES (209, 'so', '706');
INSERT INTO countries (id, code, iso_code) VALUES (210, 'za', '710');
INSERT INTO countries (id, code, iso_code) VALUES (211, 'gs', '239');
INSERT INTO countries (id, code, iso_code) VALUES (212, 'ss', '728');
INSERT INTO countries (id, code, iso_code) VALUES (213, 'lk', '144');
INSERT INTO countries (id, code, iso_code) VALUES (214, 'sd', '736');
INSERT INTO countries (id, code, iso_code) VALUES (215, 'sr', '740');
INSERT INTO countries (id, code, iso_code) VALUES (216, 'sj', '744');
INSERT INTO countries (id, code, iso_code) VALUES (217, 'sz', '748');
INSERT INTO countries (id, code, iso_code) VALUES (218, 'sy', '760');
INSERT INTO countries (id, code, iso_code) VALUES (219, 'tw', '158');
INSERT INTO countries (id, code, iso_code) VALUES (220, 'tj', '762');
INSERT INTO countries (id, code, iso_code) VALUES (221, 'tz', '834');
INSERT INTO countries (id, code, iso_code) VALUES (222, 'th', '764');
INSERT INTO countries (id, code, iso_code) VALUES (223, 'tl', '626');
INSERT INTO countries (id, code, iso_code) VALUES (224, 'tg', '768');
INSERT INTO countries (id, code, iso_code) VALUES (225, 'tk', '772');
INSERT INTO countries (id, code, iso_code) VALUES (226, 'to', '776');
INSERT INTO countries (id, code, iso_code) VALUES (227, 'tt', '780');
INSERT INTO countries (id, code, iso_code) VALUES (228, 'tn', '788');
INSERT INTO countries (id, code, iso_code) VALUES (229, 'tr', '792');
INSERT INTO countries (id, code, iso_code) VALUES (230, 'tm', '795');
INSERT INTO countries (id, code, iso_code) VALUES (231, 'tc', '796');
INSERT INTO countries (id, code, iso_code) VALUES (232, 'tv', '798');
INSERT INTO countries (id, code, iso_code) VALUES (233, 'ug', '800');
INSERT INTO countries (id, code, iso_code) VALUES (234, 'ua', '804');
INSERT INTO countries (id, code, iso_code) VALUES (235, 'ae', '784');
INSERT INTO countries (id, code, iso_code) VALUES (236, 'um', '581');
INSERT INTO countries (id, code, iso_code) VALUES (237, 'uy', '858');
INSERT INTO countries (id, code, iso_code) VALUES (238, 'uz', '860');
INSERT INTO countries (id, code, iso_code) VALUES (239, 'vu', '548');
INSERT INTO countries (id, code, iso_code) VALUES (240, 've', '862');
INSERT INTO countries (id, code, iso_code) VALUES (241, 'vn', '704');
INSERT INTO countries (id, code, iso_code) VALUES (242, 'vi', '850');
INSERT INTO countries (id, code, iso_code) VALUES (243, 'wf', '876');
INSERT INTO countries (id, code, iso_code) VALUES (244, 'eh', '732');
INSERT INTO countries (id, code, iso_code) VALUES (245, 'ye', '887');
INSERT INTO countries (id, code, iso_code) VALUES (246, 'zm', '894');
INSERT INTO countries (id, code, iso_code) VALUES (247, 'zw', '716');
-- ENGLISH --
INSERT INTO country_names (country_id, language_id, name) VALUES (0, 1, 'N/A');
INSERT INTO country_names (country_id, language_id, name) VALUES (1, 1, 'Russia');
INSERT INTO country_names (country_id, language_id, name) VALUES (2, 1, 'United States');
INSERT INTO country_names (country_id, language_id, name) VALUES (3, 1, 'Ireland');
INSERT INTO country_names (country_id, language_id, name) VALUES (4, 1, 'Switzerland');
INSERT INTO country_names (country_id, language_id, name) VALUES (5, 1, 'France');
INSERT INTO country_names (country_id, language_id, name) VALUES (6, 1, 'Canada');
INSERT INTO country_names (country_id, language_id, name) VALUES (7, 1, 'Sweden');
INSERT INTO country_names (country_id, language_id, name) VALUES (8, 1, 'Italy');
INSERT INTO country_names (country_id, language_id, name) VALUES (9, 1, 'Spain');
INSERT INTO country_names (country_id, language_id, name) VALUES (10, 1, 'Australia');
INSERT INTO country_names (country_id, language_id, name) VALUES (11, 1, 'Austria');
INSERT INTO country_names (country_id, language_id, name) VALUES (12, 1, 'Belgium');
INSERT INTO country_names (country_id, language_id, name) VALUES (13, 1, 'United Kingdom');
INSERT INTO country_names (country_id, language_id, name) VALUES (14, 1, 'Germany');
INSERT INTO country_names (country_id, language_id, name) VALUES (15, 1, 'China');
INSERT INTO country_names (country_id, language_id, name) VALUES (16, 1, 'Netherlands');
INSERT INTO country_names (country_id, language_id, name) VALUES (17, 1, 'Greece');
INSERT INTO country_names (country_id, language_id, name) VALUES (18, 1, 'Bermuda');
INSERT INTO country_names (country_id, language_id, name) VALUES (19, 1, 'Finland');
INSERT INTO country_names (country_id, language_id, name) VALUES (20, 1, 'Brazil');
INSERT INTO country_names (country_id, language_id, name) VALUES (21, 1, 'Jersey');
INSERT INTO country_names (country_id, language_id, name) VALUES (22, 1, 'Afghanistan');
INSERT INTO country_names (country_id, language_id, name) VALUES (23, 1, 'Aland Islands');
INSERT INTO country_names (country_id, language_id, name) VALUES (24, 1, 'Albania');
INSERT INTO country_names (country_id, language_id, name) VALUES (25, 1, 'Algeria');
INSERT INTO country_names (country_id, language_id, name) VALUES (26, 1, 'American Samoa');
INSERT INTO country_names (country_id, language_id, name) VALUES (27, 1, 'Andorra');
INSERT INTO country_names (country_id, language_id, name) VALUES (28, 1, 'Angola');
INSERT INTO country_names (country_id, language_id, name) VALUES (29, 1, 'Anguilla');
INSERT INTO country_names (country_id, language_id, name) VALUES (30, 1, 'Antarctica');
INSERT INTO country_names (country_id, language_id, name) VALUES (31, 1, 'Antigua and Barbuda');
INSERT INTO country_names (country_id, language_id, name) VALUES (32, 1, 'Argentina');
INSERT INTO country_names (country_id, language_id, name) VALUES (33, 1, 'Armenia');
INSERT INTO country_names (country_id, language_id, name) VALUES (34, 1, 'Aruba');
INSERT INTO country_names (country_id, language_id, name) VALUES (35, 1, 'Azerbaijan');
INSERT INTO country_names (country_id, language_id, name) VALUES (36, 1, 'Bahamas');
INSERT INTO country_names (country_id, language_id, name) VALUES (37, 1, 'Bahrain');
INSERT INTO country_names (country_id, language_id, name) VALUES (38, 1, 'Bangladesh');
INSERT INTO country_names (country_id, language_id, name) VALUES (39, 1, 'Barbados');
INSERT INTO country_names (country_id, language_id, name) VALUES (40, 1, 'Belarus');
INSERT INTO country_names (country_id, language_id, name) VALUES (41, 1, 'Belize');
INSERT INTO country_names (country_id, language_id, name) VALUES (42, 1, 'Benin');
INSERT INTO country_names (country_id, language_id, name) VALUES (43, 1, 'Bhutan');
INSERT INTO country_names (country_id, language_id, name) VALUES (44, 1, 'Bolivia');
INSERT INTO country_names (country_id, language_id, name) VALUES (45, 1, 'Bosnia and Herzegovina');
INSERT INTO country_names (country_id, language_id, name) VALUES (46, 1, 'Botswana');
INSERT INTO country_names (country_id, language_id, name) VALUES (47, 1, 'Bouvet Island');
INSERT INTO country_names (country_id, language_id, name) VALUES (48, 1, 'British Virgin Islands');
INSERT INTO country_names (country_id, language_id, name) VALUES (49, 1, 'British Indian Ocean Territory');
INSERT INTO country_names (country_id, language_id, name) VALUES (50, 1, 'Brunei Darussalam');
INSERT INTO country_names (country_id, language_id, name) VALUES (51, 1, 'Bulgaria');
INSERT INTO country_names (country_id, language_id, name) VALUES (52, 1, 'Burkina Faso');
INSERT INTO country_names (country_id, language_id, name) VALUES (53, 1, 'Burundi');
INSERT INTO country_names (country_id, language_id, name) VALUES (54, 1, 'Cambodia');
INSERT INTO country_names (country_id, language_id, name) VALUES (55, 1, 'Cameroon');
INSERT INTO country_names (country_id, language_id, name) VALUES (56, 1, 'Cape Verde');
INSERT INTO country_names (country_id, language_id, name) VALUES (57, 1, 'Cayman Islands');
INSERT INTO country_names (country_id, language_id, name) VALUES (58, 1, 'Central African Republic');
INSERT INTO country_names (country_id, language_id, name) VALUES (59, 1, 'Chad');
INSERT INTO country_names (country_id, language_id, name) VALUES (60, 1, 'Chile');
INSERT INTO country_names (country_id, language_id, name) VALUES (61, 1, 'Hong Kong, SAR China');
INSERT INTO country_names (country_id, language_id, name) VALUES (62, 1, 'Macao, SAR China');
INSERT INTO country_names (country_id, language_id, name) VALUES (63, 1, 'Christmas Island');
INSERT INTO country_names (country_id, language_id, name) VALUES (64, 1, 'Cocos (Keeling) Islands');
INSERT INTO country_names (country_id, language_id, name) VALUES (65, 1, 'Colombia');
INSERT INTO country_names (country_id, language_id, name) VALUES (66, 1, 'Comoros');
INSERT INTO country_names (country_id, language_id, name) VALUES (67, 1, 'Congo (Brazzaville)');
INSERT INTO country_names (country_id, language_id, name) VALUES (68, 1, 'Congo, (Kinshasa)');
INSERT INTO country_names (country_id, language_id, name) VALUES (69, 1, 'Cook Islands');
INSERT INTO country_names (country_id, language_id, name) VALUES (70, 1, 'Costa Rica');
INSERT INTO country_names (country_id, language_id, name) VALUES (71, 1, 'Côte d’Ivoire');
INSERT INTO country_names (country_id, language_id, name) VALUES (72, 1, 'Croatia');
INSERT INTO country_names (country_id, language_id, name) VALUES (73, 1, 'Cuba');
INSERT INTO country_names (country_id, language_id, name) VALUES (74, 1, 'Cyprus');
INSERT INTO country_names (country_id, language_id, name) VALUES (75, 1, 'Czech Republic');
INSERT INTO country_names (country_id, language_id, name) VALUES (76, 1, 'Denmark');
INSERT INTO country_names (country_id, language_id, name) VALUES (77, 1, 'Djibouti');
INSERT INTO country_names (country_id, language_id, name) VALUES (78, 1, 'Dominica');
INSERT INTO country_names (country_id, language_id, name) VALUES (79, 1, 'Dominican Republic');
INSERT INTO country_names (country_id, language_id, name) VALUES (80, 1, 'Ecuador');
INSERT INTO country_names (country_id, language_id, name) VALUES (81, 1, 'Egypt');
INSERT INTO country_names (country_id, language_id, name) VALUES (82, 1, 'El Salvador');
INSERT INTO country_names (country_id, language_id, name) VALUES (83, 1, 'Equatorial Guinea');
INSERT INTO country_names (country_id, language_id, name) VALUES (84, 1, 'Eritrea');
INSERT INTO country_names (country_id, language_id, name) VALUES (85, 1, 'Estonia');
INSERT INTO country_names (country_id, language_id, name) VALUES (86, 1, 'Ethiopia');
INSERT INTO country_names (country_id, language_id, name) VALUES (87, 1, 'Falkland Islands (Malvinas)');
INSERT INTO country_names (country_id, language_id, name) VALUES (88, 1, 'Faroe Islands');
INSERT INTO country_names (country_id, language_id, name) VALUES (89, 1, 'Fiji');
INSERT INTO country_names (country_id, language_id, name) VALUES (90, 1, 'French Guiana');
INSERT INTO country_names (country_id, language_id, name) VALUES (91, 1, 'French Polynesia');
INSERT INTO country_names (country_id, language_id, name) VALUES (92, 1, 'French Southern Territories');
INSERT INTO country_names (country_id, language_id, name) VALUES (93, 1, 'Gabon');
INSERT INTO country_names (country_id, language_id, name) VALUES (94, 1, 'Gambia');
INSERT INTO country_names (country_id, language_id, name) VALUES (95, 1, 'Georgia');
INSERT INTO country_names (country_id, language_id, name) VALUES (96, 1, 'Ghana');
INSERT INTO country_names (country_id, language_id, name) VALUES (97, 1, 'Gibraltar');
INSERT INTO country_names (country_id, language_id, name) VALUES (98, 1, 'Greenland');
INSERT INTO country_names (country_id, language_id, name) VALUES (99, 1, 'Grenada');
INSERT INTO country_names (country_id, language_id, name) VALUES (100, 1, 'Guadeloupe');
INSERT INTO country_names (country_id, language_id, name) VALUES (101, 1, 'Guam');
INSERT INTO country_names (country_id, language_id, name) VALUES (102, 1, 'Guatemala');
INSERT INTO country_names (country_id, language_id, name) VALUES (103, 1, 'Guernsey');
INSERT INTO country_names (country_id, language_id, name) VALUES (104, 1, 'Guinea');
INSERT INTO country_names (country_id, language_id, name) VALUES (105, 1, 'Guinea-Bissau');
INSERT INTO country_names (country_id, language_id, name) VALUES (106, 1, 'Guyana');
INSERT INTO country_names (country_id, language_id, name) VALUES (107, 1, 'Haiti');
INSERT INTO country_names (country_id, language_id, name) VALUES (108, 1, 'Heard and Mcdonald Islands');
INSERT INTO country_names (country_id, language_id, name) VALUES (109, 1, 'Holy See (Vatican City State)');
INSERT INTO country_names (country_id, language_id, name) VALUES (110, 1, 'Honduras');
INSERT INTO country_names (country_id, language_id, name) VALUES (111, 1, 'Hungary');
INSERT INTO country_names (country_id, language_id, name) VALUES (112, 1, 'Iceland');
INSERT INTO country_names (country_id, language_id, name) VALUES (113, 1, 'India');
INSERT INTO country_names (country_id, language_id, name) VALUES (114, 1, 'Indonesia');
INSERT INTO country_names (country_id, language_id, name) VALUES (115, 1, 'Iran, Islamic Republic of');
INSERT INTO country_names (country_id, language_id, name) VALUES (116, 1, 'Iraq');
INSERT INTO country_names (country_id, language_id, name) VALUES (117, 1, 'Isle of Man');
INSERT INTO country_names (country_id, language_id, name) VALUES (118, 1, 'Israel');
INSERT INTO country_names (country_id, language_id, name) VALUES (119, 1, 'Jamaica');
INSERT INTO country_names (country_id, language_id, name) VALUES (120, 1, 'Japan');
INSERT INTO country_names (country_id, language_id, name) VALUES (121, 1, 'Jordan');
INSERT INTO country_names (country_id, language_id, name) VALUES (122, 1, 'Kazakhstan');
INSERT INTO country_names (country_id, language_id, name) VALUES (123, 1, 'Kenya');
INSERT INTO country_names (country_id, language_id, name) VALUES (124, 1, 'Kiribati');
INSERT INTO country_names (country_id, language_id, name) VALUES (125, 1, 'Korea (North)');
INSERT INTO country_names (country_id, language_id, name) VALUES (126, 1, 'Korea (South)');
INSERT INTO country_names (country_id, language_id, name) VALUES (127, 1, 'Kuwait');
INSERT INTO country_names (country_id, language_id, name) VALUES (128, 1, 'Kyrgyzstan');
INSERT INTO country_names (country_id, language_id, name) VALUES (129, 1, 'Lao PDR');
INSERT INTO country_names (country_id, language_id, name) VALUES (130, 1, 'Latvia');
INSERT INTO country_names (country_id, language_id, name) VALUES (131, 1, 'Lebanon');
INSERT INTO country_names (country_id, language_id, name) VALUES (132, 1, 'Lesotho');
INSERT INTO country_names (country_id, language_id, name) VALUES (133, 1, 'Liberia');
INSERT INTO country_names (country_id, language_id, name) VALUES (134, 1, 'Libya');
INSERT INTO country_names (country_id, language_id, name) VALUES (135, 1, 'Liechtenstein');
INSERT INTO country_names (country_id, language_id, name) VALUES (136, 1, 'Lithuania');
INSERT INTO country_names (country_id, language_id, name) VALUES (137, 1, 'Luxembourg');
INSERT INTO country_names (country_id, language_id, name) VALUES (138, 1, 'Macedonia, Republic of');
INSERT INTO country_names (country_id, language_id, name) VALUES (139, 1, 'Madagascar');
INSERT INTO country_names (country_id, language_id, name) VALUES (140, 1, 'Malawi');
INSERT INTO country_names (country_id, language_id, name) VALUES (141, 1, 'Malaysia');
INSERT INTO country_names (country_id, language_id, name) VALUES (142, 1, 'Maldives');
INSERT INTO country_names (country_id, language_id, name) VALUES (143, 1, 'Mali');
INSERT INTO country_names (country_id, language_id, name) VALUES (144, 1, 'Malta');
INSERT INTO country_names (country_id, language_id, name) VALUES (145, 1, 'Marshall Islands');
INSERT INTO country_names (country_id, language_id, name) VALUES (146, 1, 'Martinique');
INSERT INTO country_names (country_id, language_id, name) VALUES (147, 1, 'Mauritania');
INSERT INTO country_names (country_id, language_id, name) VALUES (148, 1, 'Mauritius');
INSERT INTO country_names (country_id, language_id, name) VALUES (149, 1, 'Mayotte');
INSERT INTO country_names (country_id, language_id, name) VALUES (150, 1, 'Mexico');
INSERT INTO country_names (country_id, language_id, name) VALUES (151, 1, 'Micronesia, Federated States of');
INSERT INTO country_names (country_id, language_id, name) VALUES (152, 1, 'Moldova');
INSERT INTO country_names (country_id, language_id, name) VALUES (153, 1, 'Monaco');
INSERT INTO country_names (country_id, language_id, name) VALUES (154, 1, 'Mongolia');
INSERT INTO country_names (country_id, language_id, name) VALUES (155, 1, 'Montenegro');
INSERT INTO country_names (country_id, language_id, name) VALUES (156, 1, 'Montserrat');
INSERT INTO country_names (country_id, language_id, name) VALUES (157, 1, 'Morocco');
INSERT INTO country_names (country_id, language_id, name) VALUES (158, 1, 'Mozambique');
INSERT INTO country_names (country_id, language_id, name) VALUES (159, 1, 'Myanmar');
INSERT INTO country_names (country_id, language_id, name) VALUES (160, 1, 'Namibia');
INSERT INTO country_names (country_id, language_id, name) VALUES (161, 1, 'Nauru');
INSERT INTO country_names (country_id, language_id, name) VALUES (162, 1, 'Nepal');
INSERT INTO country_names (country_id, language_id, name) VALUES (163, 1, 'Netherlands Antilles');
INSERT INTO country_names (country_id, language_id, name) VALUES (164, 1, 'New Caledonia');
INSERT INTO country_names (country_id, language_id, name) VALUES (165, 1, 'New Zealand');
INSERT INTO country_names (country_id, language_id, name) VALUES (166, 1, 'Nicaragua');
INSERT INTO country_names (country_id, language_id, name) VALUES (167, 1, 'Niger');
INSERT INTO country_names (country_id, language_id, name) VALUES (168, 1, 'Nigeria');
INSERT INTO country_names (country_id, language_id, name) VALUES (169, 1, 'Niue');
INSERT INTO country_names (country_id, language_id, name) VALUES (170, 1, 'Norfolk Island');
INSERT INTO country_names (country_id, language_id, name) VALUES (171, 1, 'Northern Mariana Islands');
INSERT INTO country_names (country_id, language_id, name) VALUES (172, 1, 'Norway');
INSERT INTO country_names (country_id, language_id, name) VALUES (173, 1, 'Oman');
INSERT INTO country_names (country_id, language_id, name) VALUES (174, 1, 'Pakistan');
INSERT INTO country_names (country_id, language_id, name) VALUES (175, 1, 'Palau');
INSERT INTO country_names (country_id, language_id, name) VALUES (176, 1, 'Palestinian Territory');
INSERT INTO country_names (country_id, language_id, name) VALUES (177, 1, 'Panama');
INSERT INTO country_names (country_id, language_id, name) VALUES (178, 1, 'Papua New Guinea');
INSERT INTO country_names (country_id, language_id, name) VALUES (179, 1, 'Paraguay');
INSERT INTO country_names (country_id, language_id, name) VALUES (180, 1, 'Peru');
INSERT INTO country_names (country_id, language_id, name) VALUES (181, 1, 'Philippines');
INSERT INTO country_names (country_id, language_id, name) VALUES (182, 1, 'Pitcairn');
INSERT INTO country_names (country_id, language_id, name) VALUES (183, 1, 'Poland');
INSERT INTO country_names (country_id, language_id, name) VALUES (184, 1, 'Portugal');
INSERT INTO country_names (country_id, language_id, name) VALUES (185, 1, 'Puerto Rico');
INSERT INTO country_names (country_id, language_id, name) VALUES (186, 1, 'Qatar');
INSERT INTO country_names (country_id, language_id, name) VALUES (187, 1, 'Réunion');
INSERT INTO country_names (country_id, language_id, name) VALUES (188, 1, 'Romania');
INSERT INTO country_names (country_id, language_id, name) VALUES (189, 1, 'Rwanda');
INSERT INTO country_names (country_id, language_id, name) VALUES (190, 1, 'Saint-Barthélemy');
INSERT INTO country_names (country_id, language_id, name) VALUES (191, 1, 'Saint Helena');
INSERT INTO country_names (country_id, language_id, name) VALUES (192, 1, 'Saint Kitts and Nevis');
INSERT INTO country_names (country_id, language_id, name) VALUES (193, 1, 'Saint Lucia');
INSERT INTO country_names (country_id, language_id, name) VALUES (194, 1, 'Saint-Martin (French part)');
INSERT INTO country_names (country_id, language_id, name) VALUES (195, 1, 'Saint Pierre and Miquelon');
INSERT INTO country_names (country_id, language_id, name) VALUES (196, 1, 'Saint Vincent and Grenadines');
INSERT INTO country_names (country_id, language_id, name) VALUES (197, 1, 'Samoa');
INSERT INTO country_names (country_id, language_id, name) VALUES (198, 1, 'San Marino');
INSERT INTO country_names (country_id, language_id, name) VALUES (199, 1, 'Sao Tome and Principe');
INSERT INTO country_names (country_id, language_id, name) VALUES (200, 1, 'Saudi Arabia');
INSERT INTO country_names (country_id, language_id, name) VALUES (201, 1, 'Senegal');
INSERT INTO country_names (country_id, language_id, name) VALUES (202, 1, 'Serbia');
INSERT INTO country_names (country_id, language_id, name) VALUES (203, 1, 'Seychelles');
INSERT INTO country_names (country_id, language_id, name) VALUES (204, 1, 'Sierra Leone');
INSERT INTO country_names (country_id, language_id, name) VALUES (205, 1, 'Singapore');
INSERT INTO country_names (country_id, language_id, name) VALUES (206, 1, 'Slovakia');
INSERT INTO country_names (country_id, language_id, name) VALUES (207, 1, 'Slovenia');
INSERT INTO country_names (country_id, language_id, name) VALUES (208, 1, 'Solomon Islands');
INSERT INTO country_names (country_id, language_id, name) VALUES (209, 1, 'Somalia');
INSERT INTO country_names (country_id, language_id, name) VALUES (210, 1, 'South Africa');
INSERT INTO country_names (country_id, language_id, name) VALUES (211, 1, 'South Georgia and the South Sandwich Islands');
INSERT INTO country_names (country_id, language_id, name) VALUES (212, 1, 'South Sudan');
INSERT INTO country_names (country_id, language_id, name) VALUES (213, 1, 'Sri Lanka');
INSERT INTO country_names (country_id, language_id, name) VALUES (214, 1, 'Sudan');
INSERT INTO country_names (country_id, language_id, name) VALUES (215, 1, 'Suriname');
INSERT INTO country_names (country_id, language_id, name) VALUES (216, 1, 'Svalbard and Jan Mayen Islands');
INSERT INTO country_names (country_id, language_id, name) VALUES (217, 1, 'Swaziland');
INSERT INTO country_names (country_id, language_id, name) VALUES (218, 1, 'Syrian Arab Republic (Syria)');
INSERT INTO country_names (country_id, language_id, name) VALUES (219, 1, 'Taiwan, Republic of China');
INSERT INTO country_names (country_id, language_id, name) VALUES (220, 1, 'Tajikistan');
INSERT INTO country_names (country_id, language_id, name) VALUES (221, 1, 'Tanzania, United Republic of');
INSERT INTO country_names (country_id, language_id, name) VALUES (222, 1, 'Thailand');
INSERT INTO country_names (country_id, language_id, name) VALUES (223, 1, 'Timor-Leste');
INSERT INTO country_names (country_id, language_id, name) VALUES (224, 1, 'Togo');
INSERT INTO country_names (country_id, language_id, name) VALUES (225, 1, 'Tokelau');
INSERT INTO country_names (country_id, language_id, name) VALUES (226, 1, 'Tonga');
INSERT INTO country_names (country_id, language_id, name) VALUES (227, 1, 'Trinidad and Tobago');
INSERT INTO country_names (country_id, language_id, name) VALUES (228, 1, 'Tunisia');
INSERT INTO country_names (country_id, language_id, name) VALUES (229, 1, 'Turkey');
INSERT INTO country_names (country_id, language_id, name) VALUES (230, 1, 'Turkmenistan');
INSERT INTO country_names (country_id, language_id, name) VALUES (231, 1, 'Turks and Caicos Islands');
INSERT INTO country_names (country_id, language_id, name) VALUES (232, 1, 'Tuvalu');
INSERT INTO country_names (country_id, language_id, name) VALUES (233, 1, 'Uganda');
INSERT INTO country_names (country_id, language_id, name) VALUES (234, 1, 'Ukraine');
INSERT INTO country_names (country_id, language_id, name) VALUES (235, 1, 'United Arab Emirates');
INSERT INTO country_names (country_id, language_id, name) VALUES (236, 1, 'US Minor Outlying Islands');
INSERT INTO country_names (country_id, language_id, name) VALUES (237, 1, 'Uruguay');
INSERT INTO country_names (country_id, language_id, name) VALUES (238, 1, 'Uzbekistan');
INSERT INTO country_names (country_id, language_id, name) VALUES (239, 1, 'Vanuatu');
INSERT INTO country_names (country_id, language_id, name) VALUES (240, 1, 'Venezuela (Bolivarian Republic)');
INSERT INTO country_names (country_id, language_id, name) VALUES (241, 1, 'Viet Nam');
INSERT INTO country_names (country_id, language_id, name) VALUES (242, 1, 'Virgin Islands, US');
INSERT INTO country_names (country_id, language_id, name) VALUES (243, 1, 'Wallis and Futuna Islands');
INSERT INTO country_names (country_id, language_id, name) VALUES (244, 1, 'Western Sahara');
INSERT INTO country_names (country_id, language_id, name) VALUES (245, 1, 'Yemen');
INSERT INTO country_names (country_id, language_id, name) VALUES (246, 1, 'Zambia');
INSERT INTO country_names (country_id, language_id, name) VALUES (247, 1, 'Zimbabwe');
-- RUSSIAN --
INSERT INTO country_names (country_id, language_id, name) VALUES (0, 2, 'н/д');
INSERT INTO country_names (country_id, language_id, name) VALUES (1, 2, 'Россия');
INSERT INTO country_names (country_id, language_id, name) VALUES (2, 2, 'США');
INSERT INTO country_names (country_id, language_id, name) VALUES (3, 2, 'Ирландия');
INSERT INTO country_names (country_id, language_id, name) VALUES (4, 2, 'Швейцария');
INSERT INTO country_names (country_id, language_id, name) VALUES (5, 2, 'Франция');
INSERT INTO country_names (country_id, language_id, name) VALUES (6, 2, 'Канада');
INSERT INTO country_names (country_id, language_id, name) VALUES (7, 2, 'Швеция');
INSERT INTO country_names (country_id, language_id, name) VALUES (8, 2, 'Италия');
INSERT INTO country_names (country_id, language_id, name) VALUES (9, 2, 'Испания');
INSERT INTO country_names (country_id, language_id, name) VALUES (10, 2, 'Австралия');
INSERT INTO country_names (country_id, language_id, name) VALUES (11, 2, 'Австрия');
INSERT INTO country_names (country_id, language_id, name) VALUES (12, 2, 'Бельгия');
INSERT INTO country_names (country_id, language_id, name) VALUES (13, 2, 'Великобритания');
INSERT INTO country_names (country_id, language_id, name) VALUES (14, 2, 'Германия');
INSERT INTO country_names (country_id, language_id, name) VALUES (15, 2, 'Китай');
INSERT INTO country_names (country_id, language_id, name) VALUES (16, 2, 'Нидерланды');
INSERT INTO country_names (country_id, language_id, name) VALUES (17, 2, 'Греция');
INSERT INTO country_names (country_id, language_id, name) VALUES (18, 2, 'Бермудские Острова');
INSERT INTO country_names (country_id, language_id, name) VALUES (19, 2, 'Финляндия');
INSERT INTO country_names (country_id, language_id, name) VALUES (20, 2, 'Бразилия');
INSERT INTO country_names (country_id, language_id, name) VALUES (21, 2, 'Джерси');
INSERT INTO country_names (country_id, language_id, name) VALUES (22, 2, 'Афганистан');
INSERT INTO country_names (country_id, language_id, name) VALUES (23, 2, 'Аландские острова');
INSERT INTO country_names (country_id, language_id, name) VALUES (24, 2, 'Албания');
INSERT INTO country_names (country_id, language_id, name) VALUES (25, 2, 'Алжир');
INSERT INTO country_names (country_id, language_id, name) VALUES (26, 2, 'Американское Самоа');
INSERT INTO country_names (country_id, language_id, name) VALUES (27, 2, 'Андорра');
INSERT INTO country_names (country_id, language_id, name) VALUES (28, 2, 'Ангола');
INSERT INTO country_names (country_id, language_id, name) VALUES (29, 2, 'Ангилья');
INSERT INTO country_names (country_id, language_id, name) VALUES (30, 2, 'Антарктика');
INSERT INTO country_names (country_id, language_id, name) VALUES (31, 2, 'Антигуа и Барбуда');
INSERT INTO country_names (country_id, language_id, name) VALUES (32, 2, 'Аргентина');
INSERT INTO country_names (country_id, language_id, name) VALUES (33, 2, 'Армения');
INSERT INTO country_names (country_id, language_id, name) VALUES (34, 2, 'Аруба');
INSERT INTO country_names (country_id, language_id, name) VALUES (35, 2, 'Азербайджан');
INSERT INTO country_names (country_id, language_id, name) VALUES (36, 2, 'Багамские Острова');
INSERT INTO country_names (country_id, language_id, name) VALUES (37, 2, 'Бахрейн');
INSERT INTO country_names (country_id, language_id, name) VALUES (38, 2, 'Бангладеш');
INSERT INTO country_names (country_id, language_id, name) VALUES (39, 2, 'Барбадос');
INSERT INTO country_names (country_id, language_id, name) VALUES (40, 2, 'Беларусь');
INSERT INTO country_names (country_id, language_id, name) VALUES (41, 2, 'Белиз');
INSERT INTO country_names (country_id, language_id, name) VALUES (42, 2, 'Бенин');
INSERT INTO country_names (country_id, language_id, name) VALUES (43, 2, 'Бутан');
INSERT INTO country_names (country_id, language_id, name) VALUES (44, 2, 'Боливия');
INSERT INTO country_names (country_id, language_id, name) VALUES (45, 2, 'Босния и Герцоговина');
INSERT INTO country_names (country_id, language_id, name) VALUES (46, 2, 'Ботсвана');
INSERT INTO country_names (country_id, language_id, name) VALUES (47, 2, 'Остров Буве');
INSERT INTO country_names (country_id, language_id, name) VALUES (48, 2, 'Виргинские Острова (Великобритания)');
INSERT INTO country_names (country_id, language_id, name) VALUES (49, 2, 'Британская Территория в Индийском Океане');
INSERT INTO country_names (country_id, language_id, name) VALUES (50, 2, 'Бруней');
INSERT INTO country_names (country_id, language_id, name) VALUES (51, 2, 'Болгария');
INSERT INTO country_names (country_id, language_id, name) VALUES (52, 2, 'Буркина-Фасо');
INSERT INTO country_names (country_id, language_id, name) VALUES (53, 2, 'Бурунди');
INSERT INTO country_names (country_id, language_id, name) VALUES (54, 2, 'Камбоджа');
INSERT INTO country_names (country_id, language_id, name) VALUES (55, 2, 'Камерун');
INSERT INTO country_names (country_id, language_id, name) VALUES (56, 2, 'Кабо-Верде');
INSERT INTO country_names (country_id, language_id, name) VALUES (57, 2, 'Острова Кайман');
INSERT INTO country_names (country_id, language_id, name) VALUES (58, 2, 'Центральноафриканская Республика');
INSERT INTO country_names (country_id, language_id, name) VALUES (59, 2, 'Чад');
INSERT INTO country_names (country_id, language_id, name) VALUES (60, 2, 'Чили');
INSERT INTO country_names (country_id, language_id, name) VALUES (61, 2, 'Гонконг');
INSERT INTO country_names (country_id, language_id, name) VALUES (62, 2, 'Макао');
INSERT INTO country_names (country_id, language_id, name) VALUES (63, 2, 'Остров Рождества');
INSERT INTO country_names (country_id, language_id, name) VALUES (64, 2, 'Кокосовые острова');
INSERT INTO country_names (country_id, language_id, name) VALUES (65, 2, 'Колумбия');
INSERT INTO country_names (country_id, language_id, name) VALUES (66, 2, 'Коморы');
INSERT INTO country_names (country_id, language_id, name) VALUES (67, 2, 'Республика Конго');
INSERT INTO country_names (country_id, language_id, name) VALUES (68, 2, 'Демократическая Республика Конго');
INSERT INTO country_names (country_id, language_id, name) VALUES (69, 2, 'Острова Кука');
INSERT INTO country_names (country_id, language_id, name) VALUES (70, 2, 'Коста-Рика');
INSERT INTO country_names (country_id, language_id, name) VALUES (71, 2, 'Кот-д’Ивуар');
INSERT INTO country_names (country_id, language_id, name) VALUES (72, 2, 'Хорватия');
INSERT INTO country_names (country_id, language_id, name) VALUES (73, 2, 'Куба');
INSERT INTO country_names (country_id, language_id, name) VALUES (74, 2, 'Кипр');
INSERT INTO country_names (country_id, language_id, name) VALUES (75, 2, 'Чехия');
INSERT INTO country_names (country_id, language_id, name) VALUES (76, 2, 'Дания');
INSERT INTO country_names (country_id, language_id, name) VALUES (77, 2, 'Джибути');
INSERT INTO country_names (country_id, language_id, name) VALUES (78, 2, 'Доминика');
INSERT INTO country_names (country_id, language_id, name) VALUES (79, 2, 'Доминиканская Республика');
INSERT INTO country_names (country_id, language_id, name) VALUES (80, 2, 'Эквадор');
INSERT INTO country_names (country_id, language_id, name) VALUES (81, 2, 'Египет');
INSERT INTO country_names (country_id, language_id, name) VALUES (82, 2, 'Сальвадор');
INSERT INTO country_names (country_id, language_id, name) VALUES (83, 2, 'Экваториальная Гвинея');
INSERT INTO country_names (country_id, language_id, name) VALUES (84, 2, 'Эритрея');
INSERT INTO country_names (country_id, language_id, name) VALUES (85, 2, 'Эстония');
INSERT INTO country_names (country_id, language_id, name) VALUES (86, 2, 'Эфиопия');
INSERT INTO country_names (country_id, language_id, name) VALUES (87, 2, 'Фолклендские острова');
INSERT INTO country_names (country_id, language_id, name) VALUES (88, 2, 'Фарерские острова');
INSERT INTO country_names (country_id, language_id, name) VALUES (89, 2, 'Фиджи');
INSERT INTO country_names (country_id, language_id, name) VALUES (90, 2, 'Французская Гвиана');
INSERT INTO country_names (country_id, language_id, name) VALUES (91, 2, 'Французская Полинезия');
INSERT INTO country_names (country_id, language_id, name) VALUES (92, 2, 'Французские южные территории');
INSERT INTO country_names (country_id, language_id, name) VALUES (93, 2, 'Габон');
INSERT INTO country_names (country_id, language_id, name) VALUES (94, 2, 'Гамбия');
INSERT INTO country_names (country_id, language_id, name) VALUES (95, 2, 'Грузия');
INSERT INTO country_names (country_id, language_id, name) VALUES (96, 2, 'Гана');
INSERT INTO country_names (country_id, language_id, name) VALUES (97, 2, 'Гибралтар ');
INSERT INTO country_names (country_id, language_id, name) VALUES (98, 2, 'Гренландия');
INSERT INTO country_names (country_id, language_id, name) VALUES (99, 2, 'Гренада');
INSERT INTO country_names (country_id, language_id, name) VALUES (100, 2, 'Гваделупа');
INSERT INTO country_names (country_id, language_id, name) VALUES (101, 2, 'Гуам');
INSERT INTO country_names (country_id, language_id, name) VALUES (102, 2, 'Гватемала');
INSERT INTO country_names (country_id, language_id, name) VALUES (103, 2, 'Гернси');
INSERT INTO country_names (country_id, language_id, name) VALUES (104, 2, 'Гвинея');
INSERT INTO country_names (country_id, language_id, name) VALUES (105, 2, 'Гвинея-Бисау');
INSERT INTO country_names (country_id, language_id, name) VALUES (106, 2, 'Гайана');
INSERT INTO country_names (country_id, language_id, name) VALUES (107, 2, 'Республика Гаити');
INSERT INTO country_names (country_id, language_id, name) VALUES (108, 2, 'Остров Херд и острова Макдональд');
INSERT INTO country_names (country_id, language_id, name) VALUES (109, 2, 'Ватикан');
INSERT INTO country_names (country_id, language_id, name) VALUES (110, 2, 'Гондурас');
INSERT INTO country_names (country_id, language_id, name) VALUES (111, 2, 'Венгрия');
INSERT INTO country_names (country_id, language_id, name) VALUES (112, 2, 'Исландия');
INSERT INTO country_names (country_id, language_id, name) VALUES (113, 2, 'Индия');
INSERT INTO country_names (country_id, language_id, name) VALUES (114, 2, 'Индонезия');
INSERT INTO country_names (country_id, language_id, name) VALUES (115, 2, 'Иран');
INSERT INTO country_names (country_id, language_id, name) VALUES (116, 2, 'Ирак');
INSERT INTO country_names (country_id, language_id, name) VALUES (117, 2, 'Остров Мэн');
INSERT INTO country_names (country_id, language_id, name) VALUES (118, 2, 'Израиль');
INSERT INTO country_names (country_id, language_id, name) VALUES (119, 2, 'Ямайка');
INSERT INTO country_names (country_id, language_id, name) VALUES (120, 2, 'Япония');
INSERT INTO country_names (country_id, language_id, name) VALUES (121, 2, 'Иордания');
INSERT INTO country_names (country_id, language_id, name) VALUES (122, 2, 'Казахстан');
INSERT INTO country_names (country_id, language_id, name) VALUES (123, 2, 'Кения');
INSERT INTO country_names (country_id, language_id, name) VALUES (124, 2, 'Кирибати');
INSERT INTO country_names (country_id, language_id, name) VALUES (125, 2, 'КНДР');
INSERT INTO country_names (country_id, language_id, name) VALUES (126, 2, 'Южная Корея');
INSERT INTO country_names (country_id, language_id, name) VALUES (127, 2, 'Кувейт');
INSERT INTO country_names (country_id, language_id, name) VALUES (128, 2, 'Киргизия');
INSERT INTO country_names (country_id, language_id, name) VALUES (129, 2, 'Лаос');
INSERT INTO country_names (country_id, language_id, name) VALUES (130, 2, 'Латвия');
INSERT INTO country_names (country_id, language_id, name) VALUES (131, 2, 'Ливан');
INSERT INTO country_names (country_id, language_id, name) VALUES (132, 2, 'Лесото');
INSERT INTO country_names (country_id, language_id, name) VALUES (133, 2, 'Либерия');
INSERT INTO country_names (country_id, language_id, name) VALUES (134, 2, 'Ливия');
INSERT INTO country_names (country_id, language_id, name) VALUES (135, 2, 'Лихтенштейн');
INSERT INTO country_names (country_id, language_id, name) VALUES (136, 2, 'Литва');
INSERT INTO country_names (country_id, language_id, name) VALUES (137, 2, 'Люксембург');
INSERT INTO country_names (country_id, language_id, name) VALUES (138, 2, 'Македония');
INSERT INTO country_names (country_id, language_id, name) VALUES (139, 2, 'Мадагаскар');
INSERT INTO country_names (country_id, language_id, name) VALUES (140, 2, 'Малави');
INSERT INTO country_names (country_id, language_id, name) VALUES (141, 2, 'Малайзия');
INSERT INTO country_names (country_id, language_id, name) VALUES (142, 2, 'Мальдивы');
INSERT INTO country_names (country_id, language_id, name) VALUES (143, 2, 'Мали');
INSERT INTO country_names (country_id, language_id, name) VALUES (144, 2, 'Мальта');
INSERT INTO country_names (country_id, language_id, name) VALUES (145, 2, 'Маршалловы Острова');
INSERT INTO country_names (country_id, language_id, name) VALUES (146, 2, 'Мартиника');
INSERT INTO country_names (country_id, language_id, name) VALUES (147, 2, 'Мавритания');
INSERT INTO country_names (country_id, language_id, name) VALUES (148, 2, 'Маврикий');
INSERT INTO country_names (country_id, language_id, name) VALUES (149, 2, 'Майотта');
INSERT INTO country_names (country_id, language_id, name) VALUES (150, 2, 'Мексика');
INSERT INTO country_names (country_id, language_id, name) VALUES (151, 2, 'Микронезия');
INSERT INTO country_names (country_id, language_id, name) VALUES (152, 2, 'Молдавия');
INSERT INTO country_names (country_id, language_id, name) VALUES (153, 2, 'Монако');
INSERT INTO country_names (country_id, language_id, name) VALUES (154, 2, 'Монголия');
INSERT INTO country_names (country_id, language_id, name) VALUES (155, 2, 'Черногория');
INSERT INTO country_names (country_id, language_id, name) VALUES (156, 2, 'Монтсеррат');
INSERT INTO country_names (country_id, language_id, name) VALUES (157, 2, 'Марокко');
INSERT INTO country_names (country_id, language_id, name) VALUES (158, 2, 'Мозамбик');
INSERT INTO country_names (country_id, language_id, name) VALUES (159, 2, 'Мьянма');
INSERT INTO country_names (country_id, language_id, name) VALUES (160, 2, 'Намибия');
INSERT INTO country_names (country_id, language_id, name) VALUES (161, 2, 'Науру');
INSERT INTO country_names (country_id, language_id, name) VALUES (162, 2, 'Непал');
INSERT INTO country_names (country_id, language_id, name) VALUES (163, 2, 'Нидерландские Антильские острова');
INSERT INTO country_names (country_id, language_id, name) VALUES (164, 2, 'Новая Каледония');
INSERT INTO country_names (country_id, language_id, name) VALUES (165, 2, 'Новая Зеландия');
INSERT INTO country_names (country_id, language_id, name) VALUES (166, 2, 'Никарагуа');
INSERT INTO country_names (country_id, language_id, name) VALUES (167, 2, 'Нигер');
INSERT INTO country_names (country_id, language_id, name) VALUES (168, 2, 'Нигерия');
INSERT INTO country_names (country_id, language_id, name) VALUES (169, 2, 'Ниуэ');
INSERT INTO country_names (country_id, language_id, name) VALUES (170, 2, 'Остров Норфолк');
INSERT INTO country_names (country_id, language_id, name) VALUES (171, 2, 'Северные Марианские Острова');
INSERT INTO country_names (country_id, language_id, name) VALUES (172, 2, 'Норвегия');
INSERT INTO country_names (country_id, language_id, name) VALUES (173, 2, 'Оман');
INSERT INTO country_names (country_id, language_id, name) VALUES (174, 2, 'Пакистан');
INSERT INTO country_names (country_id, language_id, name) VALUES (175, 2, 'Палау');
INSERT INTO country_names (country_id, language_id, name) VALUES (176, 2, 'Сектор Газа');
INSERT INTO country_names (country_id, language_id, name) VALUES (177, 2, 'Панама');
INSERT INTO country_names (country_id, language_id, name) VALUES (178, 2, 'Папуа - Новая Гвинея');
INSERT INTO country_names (country_id, language_id, name) VALUES (179, 2, 'Парагвай');
INSERT INTO country_names (country_id, language_id, name) VALUES (180, 2, 'Перу');
INSERT INTO country_names (country_id, language_id, name) VALUES (181, 2, 'Филиппины');
INSERT INTO country_names (country_id, language_id, name) VALUES (182, 2, 'Острова Питкэрн');
INSERT INTO country_names (country_id, language_id, name) VALUES (183, 2, 'Польша');
INSERT INTO country_names (country_id, language_id, name) VALUES (184, 2, 'Португалия');
INSERT INTO country_names (country_id, language_id, name) VALUES (185, 2, 'Пуэрто-Рико ');
INSERT INTO country_names (country_id, language_id, name) VALUES (186, 2, 'Катар');
INSERT INTO country_names (country_id, language_id, name) VALUES (187, 2, 'Реюньон');
INSERT INTO country_names (country_id, language_id, name) VALUES (188, 2, 'Румыния');
INSERT INTO country_names (country_id, language_id, name) VALUES (189, 2, 'Руанда');
INSERT INTO country_names (country_id, language_id, name) VALUES (190, 2, 'Сен-Бартелеми (Карибы)');
INSERT INTO country_names (country_id, language_id, name) VALUES (191, 2, 'Остров Святой Елены');
INSERT INTO country_names (country_id, language_id, name) VALUES (192, 2, 'Сент-Китс и Невис');
INSERT INTO country_names (country_id, language_id, name) VALUES (193, 2, 'Сент-Люсия');
INSERT INTO country_names (country_id, language_id, name) VALUES (194, 2, 'Сен-Мартен (владение Франции)');
INSERT INTO country_names (country_id, language_id, name) VALUES (195, 2, 'Сен-Пьер и Микелон');
INSERT INTO country_names (country_id, language_id, name) VALUES (196, 2, 'Сент-Винсент и Гренадины');
INSERT INTO country_names (country_id, language_id, name) VALUES (197, 2, 'Самоа');
INSERT INTO country_names (country_id, language_id, name) VALUES (198, 2, 'Сан-Марино');
INSERT INTO country_names (country_id, language_id, name) VALUES (199, 2, 'Сан-Томе и Принсипи');
INSERT INTO country_names (country_id, language_id, name) VALUES (200, 2, 'Саудовская Аравия');
INSERT INTO country_names (country_id, language_id, name) VALUES (201, 2, 'Сенегал');
INSERT INTO country_names (country_id, language_id, name) VALUES (202, 2, 'Сербия');
INSERT INTO country_names (country_id, language_id, name) VALUES (203, 2, 'Сейшельские Острова');
INSERT INTO country_names (country_id, language_id, name) VALUES (204, 2, 'Сьерра-Леоне ');
INSERT INTO country_names (country_id, language_id, name) VALUES (205, 2, 'Сингапур');
INSERT INTO country_names (country_id, language_id, name) VALUES (206, 2, 'Словакия');
INSERT INTO country_names (country_id, language_id, name) VALUES (207, 2, 'Словения');
INSERT INTO country_names (country_id, language_id, name) VALUES (208, 2, 'Соломоновы Острова');
INSERT INTO country_names (country_id, language_id, name) VALUES (209, 2, 'Сомали');
INSERT INTO country_names (country_id, language_id, name) VALUES (210, 2, 'Южно-Африканская Республика');
INSERT INTO country_names (country_id, language_id, name) VALUES (211, 2, 'Южная Георгия и Южные Сандвичевы Острова');
INSERT INTO country_names (country_id, language_id, name) VALUES (212, 2, 'Южный Судан');
INSERT INTO country_names (country_id, language_id, name) VALUES (213, 2, 'Шри-Ланка');
INSERT INTO country_names (country_id, language_id, name) VALUES (214, 2, 'Судан');
INSERT INTO country_names (country_id, language_id, name) VALUES (215, 2, 'Суринам');
INSERT INTO country_names (country_id, language_id, name) VALUES (216, 2, 'Заморские территории Норвегии');
INSERT INTO country_names (country_id, language_id, name) VALUES (217, 2, 'Эсватини');
INSERT INTO country_names (country_id, language_id, name) VALUES (218, 2, 'Сирия');
INSERT INTO country_names (country_id, language_id, name) VALUES (219, 2, 'Тайвань');
INSERT INTO country_names (country_id, language_id, name) VALUES (220, 2, 'Таджикистан');
INSERT INTO country_names (country_id, language_id, name) VALUES (221, 2, 'Танзания');
INSERT INTO country_names (country_id, language_id, name) VALUES (222, 2, 'Тайланд');
INSERT INTO country_names (country_id, language_id, name) VALUES (223, 2, 'Восточный Тимор');
INSERT INTO country_names (country_id, language_id, name) VALUES (224, 2, 'Того');
INSERT INTO country_names (country_id, language_id, name) VALUES (225, 2, 'Токелау');
INSERT INTO country_names (country_id, language_id, name) VALUES (226, 2, 'Тонга');
INSERT INTO country_names (country_id, language_id, name) VALUES (227, 2, 'Тринидад и Тобаго');
INSERT INTO country_names (country_id, language_id, name) VALUES (228, 2, 'Тунис');
INSERT INTO country_names (country_id, language_id, name) VALUES (229, 2, 'Турция');
INSERT INTO country_names (country_id, language_id, name) VALUES (230, 2, 'Туркменистан');
INSERT INTO country_names (country_id, language_id, name) VALUES (231, 2, 'Теркс и Кайкос');
INSERT INTO country_names (country_id, language_id, name) VALUES (232, 2, 'Тувалу');
INSERT INTO country_names (country_id, language_id, name) VALUES (233, 2, 'Уганда');
INSERT INTO country_names (country_id, language_id, name) VALUES (234, 2, 'Украина');
INSERT INTO country_names (country_id, language_id, name) VALUES (235, 2, 'Объединённые Арабские Эмираты');
INSERT INTO country_names (country_id, language_id, name) VALUES (236, 2, 'Внешние малые острова США');
INSERT INTO country_names (country_id, language_id, name) VALUES (237, 2, 'Уругвай');
INSERT INTO country_names (country_id, language_id, name) VALUES (238, 2, 'Узбекистан');
INSERT INTO country_names (country_id, language_id, name) VALUES (239, 2, 'Вануату');
INSERT INTO country_names (country_id, language_id, name) VALUES (240, 2, 'Венесуэла');
INSERT INTO country_names (country_id, language_id, name) VALUES (241, 2, 'Вьетнам');
INSERT INTO country_names (country_id, language_id, name) VALUES (242, 2, 'Американские Виргинские Острова');
INSERT INTO country_names (country_id, language_id, name) VALUES (243, 2, 'Уоллис и Футуна');
INSERT INTO country_names (country_id, language_id, name) VALUES (244, 2, 'Западная Сахара');
INSERT INTO country_names (country_id, language_id, name) VALUES (245, 2, 'Йемен');
INSERT INTO country_names (country_id, language_id, name) VALUES (246, 2, 'Замбия');
INSERT INTO country_names (country_id, language_id, name) VALUES (247, 2, 'Зимбабве');
--------------------------------------------------------------------------------

-- Initialize residence (also sets the currency reports are made in)
INSERT INTO residence(id, since_timestamp, currency_id) VALUES (1, 946684800, 1);

COMMIT TRANSACTION;
PRAGMA foreign_keys = on;
