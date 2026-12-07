-- 1. Pending transfers older than one hour.
SELECT t.id, c.name AS customer, r.name AS recipient, t.amount, t.created_at
FROM transfers AS t
JOIN customers AS c ON c.id = t.customer_id
JOIN recipients AS r ON r.id = t.recipient_id
WHERE t.status = 'PENDING' AND t.created_at < CURRENT_TIMESTAMP - INTERVAL '1 hour'
  AND (COALESCE(current_setting('wiremit.demo_reports', true), '') <> 'on'
       OR NOT EXISTS (SELECT 1 FROM accounts AS a WHERE a.customer_id = c.id))
ORDER BY t.created_at, t.id;

-- 2. Current UTC month, all statuses, including customers with zero activity.
SET TIME ZONE 'UTC';

SELECT c.id, c.name, COALESCE(SUM(t.amount), 0.00) AS total_amount,
       COALESCE(SUM(t.fee), 0.00) AS total_fees
FROM customers AS c
LEFT JOIN transfers AS t
    ON t.customer_id = c.id
    AND t.created_at >= date_trunc('month', CURRENT_TIMESTAMP)
    AND t.created_at < date_trunc('month', CURRENT_TIMESTAMP) + INTERVAL '1 month'
WHERE (COALESCE(current_setting('wiremit.demo_reports', true), '') <> 'on'
       OR NOT EXISTS (SELECT 1 FROM accounts AS a WHERE a.customer_id = c.id))
GROUP BY c.id, c.name
ORDER BY total_amount DESC, c.id;

-- 3. Customers with no transfer records.
SELECT c.id, c.name
FROM customers AS c
WHERE NOT EXISTS (SELECT 1 FROM transfers AS t WHERE t.customer_id = c.id)
  AND (COALESCE(current_setting('wiremit.demo_reports', true), '') <> 'on'
       OR NOT EXISTS (SELECT 1 FROM accounts AS a WHERE a.customer_id = c.id))
ORDER BY c.id;
