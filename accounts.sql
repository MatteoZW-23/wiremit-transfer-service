BEGIN;

CREATE TABLE IF NOT EXISTS accounts (
    customer_id integer PRIMARY KEY REFERENCES customers (id),
    email text NOT NULL UNIQUE,
    password_hash text NOT NULL
);

CREATE TABLE IF NOT EXISTS account_sessions (
    token_hash text PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES accounts (customer_id),
    expires_at timestamptz NOT NULL DEFAULT (CURRENT_TIMESTAMP + INTERVAL '8 hours')
);

COMMIT;
