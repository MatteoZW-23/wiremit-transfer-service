BEGIN;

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
