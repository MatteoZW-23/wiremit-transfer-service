# Wiremit Transfer Service

A small FastAPI service for recording USD transfers to saved recipients. The focus is backend and data integrity because the fee, recipient ownership and transfer status need to remain consistent between the HTTP API and PostgreSQL.

## Start locally

With Docker Desktop running, open PowerShell in the project directory.

```powershell
docker compose up --build -d --wait
docker compose ps
Invoke-RestMethod http://localhost:8000/health
```

Open the [transfer dashboard](http://localhost:8000/) or the [interactive API docs](http://localhost:8000/docs). On a fresh volume, PostgreSQL runs `schema.sql` to load fictional records and `customer-phones.sql` to assign their sample phone numbers. `docker compose down` stops the service and retains its data. To rehearse against a fresh database, see the walkthrough below.

Compose uses local defaults. Copy `.env.example` to `.env` to customize credentials or ports before first startup. Use URL-safe local credentials with this setup. The service reads `DATABASE_URL` from its environment.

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

## Customer phone lookup

On **New transfer** and **Activity**, pick the country and enter the customer's phone using the example under the field. The dropdown includes Zimbabwe (+263), the United Kingdom (+44), and the United States (+1), one fictional customer per country. National numbers and matching international numbers both work. On **New transfer**, choose **Find recipients** to list saved recipients for the selected customer. The dropdown shows names and sends the selected numeric `recipientId` to the API. **Add recipient** saves a new name for the selected customer and selects it for the next transfer. The dashboard resolves the normalized number to the internal numeric `customerId`, which is still what the five assessment endpoints use.

If the Docker database already existed when phone lookup was added, apply the migration once:

```powershell
Get-Content -Raw customer-phones.sql | docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

## API endpoints

- `GET /health` returns 200 when PostgreSQL answers and 503 when the database is unavailable.
- `POST /transfers` accepts `customerId`, `recipientId` and `amount`. It returns the stored PENDING transfer with 201 or a validation message with 400.
- `GET /transfers/{id}` returns 200 or 404 for an unknown transfer.
- `PATCH /transfers/{id}/cancel` returns the CANCELLED transfer with 200, 409 for a transfer outside PENDING, or 404 for an unknown transfer.
- `GET /customers/{id}/transfers` returns 200 with the newest results first, optionally filtered by `?status=PENDING` or another valid status. Unknown customers return 404. Unsupported status values return 422.

Amounts range from 10.00 to 1000.00 inclusive and allow at most two decimal places. Send and read monetary values as decimal strings to preserve cents. The fee is the larger of 3% of the amount and 2.00, rounded to cents using half-up rounding. History ties are ordered by descending transfer ID. The monthly report uses UTC and counts all statuses as transfer activity. It includes customers with zero activity.

## Backend walkthrough

Read these in order for the engineering discussion:

1. **Request and fee** in `app/main.py`. Follow `POST /transfers` from `TransferInput` to `calculate_charges`. Both the dashboard preview and transfer creation call the same `Decimal` function. Demonstrate the $2.00 minimum with $10.00 and half-up rounding with $100.50.
2. **Database rules** in `schema.sql`. The composite foreign key ties a recipient to its owning customer. A direct SQL test proves the database rejects a recipient from a different customer, an inconsistent total, an invalid status, and an out-of-range amount.
3. **Status changes** in `app/main.py`. `complete_pending_transfer` performs one conditional update. If cancellation and another outcome race, PostgreSQL allows one update. The losing request receives HTTP 409, and the test reads the stored winner back.
4. **Reports** in `queries.sql`. The left join keeps customers with zero monthly activity. `NOT EXISTS` finds customers with no transfer records at all. The dashboard runs all three statements against one read-only snapshot.

The regression tests are in `tests/test_service.py`. The dashboard is in `app/dashboard.html`, and `app/documents.py` formats PDFs from data returned by PostgreSQL.

## Ten-minute walkthrough

Use PowerShell 7. To rehearse from scratch alongside the running dashboard, start a separate Compose project on alternate ports. The generated project name gives each rehearsal a fresh database.

```powershell
$demoProject = "wiremit-demo-$(Get-Date -Format yyyyMMddHHmmss)"
$env:API_PORT = '18095'
$env:POSTGRES_PORT = '55439'
docker compose -p $demoProject up --build -d --wait
$base = 'http://localhost:18095'
Invoke-RestMethod "$base/health"
```

The dashboard is at `$base/` and the five assessment endpoints are documented at `$base/docs`.

1. **Create and validate.** On **New transfer**, choose **Valid example → Calculate charges**. Show $100.50 + $3.02 = $103.52, then submit and point out HTTP 201 and PENDING. Submit **Wrong recipient** to show HTTP 400.
2. **View and cancel.** Open **Activity**, retrieve the saved record, cancel it, and filter by **Cancelled** to show the record remains in history. If asked about the other statuses, use the simulation controls on two separate pending transfers. The controls record simulated outcomes without moving funds.
3. **Run the reports.** On **SQL reports**, run all three queries and explain why the third customer still appears in the monthly totals. PDF downloads are available for the transfer record and the three reports.

The same core walkthrough is available from PowerShell:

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

Expect a $3.02 fee and a $103.52 total for the valid request, HTTP 400 for the wrong recipient, and CANCELLED after the patch. In the reports, point out the two older pending transfers, the customers ranked by monthly totals, and Customer C with no transfers.

After the walkthrough, run `docker compose -p $demoProject down` and `Remove-Item Env:API_PORT, Env:POSTGRES_PORT` in the same shell.

## Next steps

Add authentication and customer-level authorization before exposing the service. Add a request idempotency key before integrating with a payment processor so retries can safely return the original transfer. This service records transfer state and uses fictional records.
