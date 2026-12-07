# Wiremit Transfer Service

A small FastAPI service for recording USD transfers to saved recipients. The focus is backend and data integrity because the fee, recipient ownership and transfer status need to remain consistent between the HTTP API and PostgreSQL.

## Start locally

With Docker Desktop running, open PowerShell in the project directory.

```powershell
docker compose up --build -d --wait
docker compose ps
Invoke-RestMethod http://localhost:8000/health
```

Open the [transfer dashboard](http://localhost:8000/) or the [interactive API docs](http://localhost:8000/docs). PostgreSQL runs `schema.sql` to create the tables and load fictional sample data when its named volume is first created. `docker compose down` stops the service and retains its data. To rehearse against a fresh database, see the demo below.

Compose uses local demo defaults. Copy `.env.example` to `.env` to customize credentials or ports before first startup. Use URL-safe demo credentials with this setup. The service reads `DATABASE_URL` from its environment.

## Customer workspace

Open [Customer workspace](http://localhost:8000/portal) to register with sample details, save a recipient, calculate the fee, and create, filter, or cancel a demo transfer. Sign out and back in to see the saved activity. Both quotes and transfers call the same Decimal fee function. The workspace creates transfer records as PENDING without moving funds.

PostgreSQL loads `accounts.sql` automatically on a fresh volume. To update a database created before the workspace was added, run the additive migration once in PowerShell and rebuild the API:

```powershell
Get-Content -Raw accounts.sql | docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
docker compose up --build -d --wait
```

`app/accounts.py` handles password hashing, sessions and recipient ownership. Session tokens are stored as hashes and expire after eight hours. Registered accounts require their own session to access their transfers. The original assessment dashboard and unauthenticated seed-data demo remain available. Its browser reports omit registered accounts. The terminal SQL reports cover the whole local database.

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

## Ten-minute demo

Use PowerShell 7. To rehearse from scratch alongside the running dashboard, start a separate Compose project on alternate ports. The generated project name gives each rehearsal a fresh database.

```powershell
$demoProject = "wiremit-demo-$(Get-Date -Format yyyyMMddHHmmss)"
$env:API_PORT = '18095'
$env:POSTGRES_PORT = '55439'
docker compose -p $demoProject up --build -d --wait
$base = 'http://localhost:18095'
Invoke-RestMethod "$base/health"
```

The dashboard and Swagger are available at `$base/` and `$base/docs`. In the dashboard, choose **Valid example**, then **Create transfer**. Show the fee and total, use **View** to retrieve the stored transfer, then confirm **Cancel**. Use **Wrong recipient** and submit to show HTTP 400. Choose **Run SQL reports** to show the three live reports. The demo runs the same `queries.sql` file as the terminal command, in one read-only snapshot. The full PowerShell walkthrough is also available below.

```powershell
$body = @{customerId=1; recipientId=1; amount='100.50'} | ConvertTo-Json
$transfer = Invoke-RestMethod "$base/transfers" -Method Post -ContentType 'application/json' -Body $body
$transfer
Invoke-RestMethod "$base/transfers/$($transfer.id)"
$invalid = @{customerId=1; recipientId=3; amount='10.00'} | ConvertTo-Json
Invoke-WebRequest "$base/transfers" -Method Post -ContentType 'application/json' -Body $invalid -SkipHttpErrorCheck | Select-Object StatusCode, Content
Invoke-RestMethod "$base/transfers/$($transfer.id)/cancel" -Method Patch
Invoke-RestMethod "$base/customers/1/transfers?status=CANCELLED"
Get-Content -Raw queries.sql | docker compose -p $demoProject exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

Expect a $3.02 fee and a $103.52 total for the valid request, HTTP 400 for the wrong recipient, and CANCELLED after the patch. In the reports, point out the two older pending transfers, the customers ranked by monthly totals, and Demo Customer C with no transfers.

After the demo, run `docker compose -p $demoProject down` and `Remove-Item Env:API_PORT, Env:POSTGRES_PORT` in the same shell.

1. Follow the POST route in `app/main.py` from the validated input through `calculate_fee` and the parameterized insert to the response model.
2. Find the composite foreign key in `schema.sql`. Explain why checking the two IDs separately would allow a transfer to somebody else's recipient.
3. Locate the status predicate in the cancellation statement and the concurrent cancellation test. Explain how the update applies once, and why the second request returns 409.
4. Read the three results from `queries.sql`. Explain why the date predicate for monthly totals belongs in the left join and why the final query uses `NOT EXISTS`.

## Next steps

Before a real deployment, require authentication for every route that handles customer data and add rate limits and email verification. Add a request idempotency key before integrating with a payment processor so retries can safely return the original transfer. This service records transfer state and uses fictional demo records.
