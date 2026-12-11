BEGIN TRANSACTION;
--------------------------------------------------------------------------------
-- CANONICAL SPELLING OF EVERY STORED AMOUNT
--------------------------------------------------------------------------------
-- The rewrite itself is in the companion jal_delta_92.py
INSERT OR REPLACE INTO settings(name, value) VALUES('RunUpdateScript', 92);
--------------------------------------------------------------------------------
-- Set new DB schema version
UPDATE settings SET value=92 WHERE name='SchemaVersion';
INSERT OR REPLACE INTO settings(name, value) VALUES ('RebuildDB', 1);
COMMIT;
