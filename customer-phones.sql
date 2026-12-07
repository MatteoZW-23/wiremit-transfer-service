BEGIN;

ALTER TABLE customers ADD COLUMN IF NOT EXISTS phone_e164 text
    UNIQUE CHECK (phone_e164 ~ '^[+][1-9][0-9]{1,14}$');

-- These fictional numbers identify only the three seeded demo customers.
UPDATE customers
SET phone_e164 = CASE id
    WHEN 1 THEN '+263000000001'
    WHEN 2 THEN '+447700900123'
    WHEN 3 THEN '+12025550101'
END
WHERE id IN (1, 2, 3) AND phone_e164 IS NULL;

COMMIT;
