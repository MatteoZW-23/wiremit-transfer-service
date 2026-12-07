# Wiremit Transfer Service

A small FastAPI service for recording USD transfers to saved recipients. The focus is backend and data integrity because the fee, recipient ownership and transfer status need to remain consistent between the HTTP API and PostgreSQL.

## Start locally

With Docker Desktop running, open PowerShell in the project directory.

```powershell
docker compose up --build -d --wait
docker compose ps
Invoke-RestMethod http://localhost:8000/health
```

Open the [transfer dashboard](http://localhost:8000/) or the [interactive API docs](http://localhost:8000/docs). PostgreSQL runs `schema.sql` to create the tables and load fictional sample data when its named volume is first created. `docker compose down` stops the service and retains its data. To rehearse with a clean database and keep the existing one, use a different Compose project after stopping the first one, for example `docker compose -p wiremit-demo up --build -d --wait`.

Compose uses local demo defaults. Copy `.env.example` to `.env` to customize credentials or ports before first startup. Use URL-safe demo credentials with this setup. The service reads `DATABASE_URL` from its environment.

## Run the tests

Start the Compose database, then use Python 3.13 in PowerShell:

```powershell
docker compose up -d --wait db
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:TEST_DATABASE_URL = 'postgresql://wiremit:wiremit_demo@127.0.0.1:54329/wiremit'
.\.venv\Scripts\python.exe -m pytest -q
```

Adjust the test URL if you changed the defaults. Each integration test creates its own PostgreSQL schema and drops it at teardown. GitHub Actions runs the same suite with a PostgreSQL service on pushes and pull requests. For fee tests alone, run `python -m pytest -q tests/test_service.py -k test_fee`.

## API endpoints

- `GET /health` returns 200 when PostgreSQL answers and 503 when the database is unavailable.
- `POST /transfers` accepts `customerId`, `recipientId` and `amount`. It returns the stored PENDING transfer with 201 or a validation message with 400.
- `GET /transfers/{id}` returns 200 or 404 for an unknown transfer.
- `PATCH /transfers/{id}/cancel` returns the CANCELLED transfer with 200, 409 for a transfer outside PENDING, or 404 for an unknown transfer.
- `GET /customers/{id}/transfers` returns 200 with the newest results first, optionally filtered by `?status=PENDING` or another valid status. Unknown customers return 404. Unsupported status values return 422.

Amounts range from 10.00 to 1000.00 inclusive and allow at most two decimal places. Send and read monetary values as decimal strings to preserve cents. The fee is the larger of 3% of the amount and 2.00, rounded to cents using half-up rounding. History ties are ordered by descending transfer ID. The monthly report uses UTC and counts all statuses as transfer activity. It includes customers with zero activity.

## Five files to explain

- `app/main.py` defines the fee, validation, database connections and API routes.
- `app/dashboard.html` contains the dashboard markup, styles and browser code.
- `schema.sql` defines the tables, constraints and fictional sample data.
- `queries.sql` contains the three reports.
- `tests/test_service.py` contains the fee and PostgreSQL API tests.

## Demo and code walkthrough

```powershell
$base = 'http://localhost:8000'
$body = @{customerId=1; recipientId=1; amount='100.50'} | ConvertTo-Json
$transfer = Invoke-RestMethod "$base/transfers" -Method Post -ContentType 'application/json' -Body $body
$transfer
Invoke-RestMethod "$base/transfers/$($transfer.id)"
$invalid = @{customerId=1; recipientId=3; amount='10.00'} | ConvertTo-Json
Invoke-WebRequest "$base/transfers" -Method Post -ContentType 'application/json' -Body $invalid -SkipHttpErrorCheck | Select-Object StatusCode, Content
Invoke-RestMethod "$base/transfers/$($transfer.id)/cancel" -Method Patch
Invoke-RestMethod "$base/customers/1/transfers?status=CANCELLED"
Get-Content -Raw queries.sql | docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

The invalid-request example uses PowerShell 7. In Swagger, enter the same body to inspect the 400 response.

1. Follow the POST route in `app/main.py` from the validated input through `calculate_fee` and the parameterized insert to the response model.
2. Find the composite foreign key in `schema.sql`. Explain why checking the two IDs separately would allow a transfer to somebody else's recipient.
3. Locate the status predicate in the cancellation statement and the concurrent cancellation test. Explain how the update applies once, and why the second request returns 409.
4. Read the three results from `queries.sql`. Explain why the date predicate for monthly totals belongs in the left join and why the final query uses `NOT EXISTS`.

## Next steps

Add authentication and customer-level authorization before exposing the service. Add a request idempotency key before integrating with a payment processor so retries can safely return the original transfer. This service records transfer state and uses fictional demo records.
