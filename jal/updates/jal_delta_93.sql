BEGIN TRANSACTION;
--------------------------------------------------------------------------------
-- RUB is kept at BANK_ACCOUNT as other currencies are, otherwise CBR rates aren't downloaded
-- (delta 60 left it without a location as it had no quote source before)
UPDATE OR IGNORE asset_symbol SET location_id=101
WHERE symbol='RUB' AND location_id=0 AND asset_id IN (SELECT id FROM assets WHERE type_id=1);
--------------------------------------------------------------------------------
-- Set new DB schema version
UPDATE settings SET value=93 WHERE name='SchemaVersion';
COMMIT;
