BEGIN TRANSACTION;
--------------------------------------------------------------------------------
-- IMPORT IDENTITY: STATEMENT ACCOUNTS MOVE FROM THE PREFERENCES ONTO THE ACCOUNTS (account_data datatype 16)
--------------------------------------------------------------------------------
INSERT INTO account_data (account_id, datatype, value)
SELECT a.id, 16, '1' FROM settings s JOIN accounts a ON a.id=CAST(s.value AS INTEGER) WHERE s.name='RevolutCurrentAccount';
INSERT INTO account_data (account_id, datatype, value)
SELECT a.id, 16, '2' FROM settings s JOIN accounts a ON a.id=CAST(s.value AS INTEGER) WHERE s.name='RevolutDepositAccount';
INSERT INTO account_data (account_id, datatype, value)
SELECT a.id, 16, '3' FROM settings s JOIN accounts a ON a.id=CAST(s.value AS INTEGER) WHERE s.name='Trading212Account';
DELETE FROM settings WHERE name IN ('RevolutCurrentAccount', 'RevolutDepositAccount', 'Trading212Account');
--------------------------------------------------------------------------------
-- Set new DB schema version
UPDATE settings SET value=91 WHERE name='SchemaVersion';
COMMIT;
VACUUM;
