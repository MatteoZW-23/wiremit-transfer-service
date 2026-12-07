BEGIN;

CREATE TABLE customers (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL
);

CREATE TABLE recipients (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES customers (id),
    name text NOT NULL,
    UNIQUE (customer_id, id)
);

CREATE TABLE transfers (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES customers (id),
    recipient_id integer NOT NULL,
    amount numeric(6, 2) NOT NULL CHECK (amount BETWEEN 10 AND 1000),
    fee numeric(6, 2) NOT NULL CHECK (fee >= 2),
    total numeric(6, 2) NOT NULL CHECK (total = amount + fee),
    status text NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'PAID', 'FAILED', 'CANCELLED')),
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (customer_id, recipient_id) REFERENCES recipients (customer_id, id)
);

CREATE INDEX transfers_customer_history ON transfers (customer_id, created_at DESC, id DESC);
CREATE INDEX transfers_pending_age ON transfers (created_at) WHERE status = 'PENDING';


-- Fictional demo data
-- For a newly initialized database. Identity values start at 1.
INSERT INTO customers (name) VALUES ('Demo Customer A'), ('Demo Customer B'), ('Demo Customer C');
INSERT INTO recipients (customer_id, name) VALUES
    (1, 'Demo Recipient A'), (1, 'Demo Recipient B'),
    (2, 'Demo Recipient C'), (3, 'Demo Recipient D');

INSERT INTO transfers (customer_id, recipient_id, amount, fee, total, status, created_at)
SELECT customer_id, recipient_id, amount, fee, amount + fee, status, created_at
FROM (VALUES
    (1, 1, 100.00, 3.00, 'PENDING', CURRENT_TIMESTAMP - INTERVAL '2 hours'),
    (1, 2,  50.00, 2.00, 'PENDING', CURRENT_TIMESTAMP - INTERVAL '15 minutes'),
    (2, 3,  75.00, 2.25, 'PENDING', CURRENT_TIMESTAMP - INTERVAL '4 hours'),
    (1, 1, 200.00, 6.00, 'PAID', CURRENT_TIMESTAMP),
    (1, 2,  66.67, 2.00, 'PAID', CURRENT_TIMESTAMP - INTERVAL '5 minutes'),
    (2, 3,  10.00, 2.00, 'PAID', CURRENT_TIMESTAMP),
    (2, 3, 150.00, 4.50, 'FAILED', CURRENT_TIMESTAMP - INTERVAL '1 day'),
    (1, 1,  25.00, 2.00, 'CANCELLED', CURRENT_TIMESTAMP - INTERVAL '3 days'),
    (1, 2, 300.00, 9.00, 'PAID', CURRENT_TIMESTAMP - INTERVAL '1 month'),
    (2, 3, 500.00, 15.00, 'PAID', CURRENT_TIMESTAMP - INTERVAL '2 months')
) AS sample (customer_id, recipient_id, amount, fee, status, created_at);

COMMIT;
