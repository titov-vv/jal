BEGIN TRANSACTION;
--------------------------------------------------------------------------------
-- Derived tables are rebuilt afterwards; emptied first, so that no trigger below has rows of them to delete
DELETE FROM trades_closed;
DELETE FROM trades_opened;
DELETE FROM ledger_totals;
DELETE FROM ledger;
DELETE FROM ledger_sequence;
--------------------------------------------------------------------------------
-- Table: opening_balances
-- What was already owned when the records began: a sum of money, or one lot of an asset with its cost. It is neither
-- an income nor a spending, so its other side is a ledger book of its own (see BookAccount.Opening).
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
-- Ledger and trades cleanup after modification
CREATE TRIGGER opening_balances_after_delete AFTER DELETE ON opening_balances FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp;
    DELETE FROM operations WHERE id = OLD.oid;
END;
-- Ledger and trades cleanup after modification
CREATE TRIGGER opening_balances_after_insert AFTER INSERT ON opening_balances FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
-- Ledger and trades cleanup after modification
CREATE TRIGGER opening_balances_after_update AFTER UPDATE OF timestamp, type, account_id, symbol_id, amount, price ON opening_balances FOR EACH ROW
BEGIN
    DELETE FROM ledger WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    DELETE FROM trades_opened WHERE timestamp >= OLD.timestamp OR timestamp >= NEW.timestamp;
    UPDATE operations SET timestamp = COALESCE(NEW.timestamp, 0) WHERE id = NEW.oid;
END;
--------------------------------------------------------------------------------
-- STARTING BALANCES: each line of that category becomes an opening balance of its own
CREATE TEMPORARY TABLE openings (n INTEGER PRIMARY KEY, detail_id INTEGER, timestamp INTEGER, account_id INTEGER, amount TEXT, note TEXT);
-- The new operation has no peer, so its name goes into the note, before the notes of the operation and of the line
INSERT INTO openings (detail_id, timestamp, account_id, amount, note)
SELECT d.id, a.timestamp, a.account_id, d.amount,
       TRIM(CASE WHEN a.peer_id > 1 THEN COALESCE(p.name, '') ELSE '' END
            || CASE WHEN COALESCE(a.note, '') <> '' THEN '; ' || a.note ELSE '' END
            || CASE WHEN COALESCE(d.note, '') <> '' THEN '; ' || d.note ELSE '' END, '; ')
  FROM action_details AS d JOIN actions AS a ON a.oid = d.pid LEFT JOIN agents AS p ON p.id = a.peer_id
 WHERE d.category_id = 4 ORDER BY a.timestamp, d.id;
-- The ids are shifted by the highest one in use, which the first insert would change
CREATE TEMPORARY TABLE opening_base AS SELECT COALESCE(MAX(id), 0) AS id FROM operations;
INSERT INTO operations (id, otype, timestamp) SELECT b.id + o.n, 11, o.timestamp FROM openings AS o, opening_base AS b;
INSERT INTO opening_balances (oid, otype, timestamp, type, account_id, symbol_id, amount, price, note)
SELECT b.id + o.n, 11, o.timestamp, 1, o.account_id, NULL, o.amount, NULL, NULLIF(o.note, '') FROM openings AS o, opening_base AS b;
-- An operation left without lines is removed by the trigger
DELETE FROM action_details WHERE id IN (SELECT detail_id FROM openings);
DROP TABLE openings;
DROP TABLE opening_base;
--------------------------------------------------------------------------------
-- The category is gone; what was placed under it, and what a receipt remembers, moves to Income
UPDATE categories SET pid = 1 WHERE pid = 4;
UPDATE receipt_items SET category_id = 1 WHERE category_id = 4;
DELETE FROM categories WHERE id = 4;
--------------------------------------------------------------------------------
INSERT OR REPLACE INTO settings(name, value) VALUES ('RebuildDB', 1);
--------------------------------------------------------------------------------
-- Set new DB schema version
UPDATE settings SET value=94 WHERE name='SchemaVersion';
COMMIT;
