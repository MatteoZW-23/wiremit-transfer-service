# Wiremit Transfer Service

A FastAPI and PostgreSQL service for recording USD transfers to saved recipients. The focus is backend correctness: amounts stay exact, recipients belong to the sender, and a transfer can leave `PENDING` only once.

## Start

Run from the project directory with Docker running.

```powershell
docker compose up --build -d --wait
Invoke-RestMethod http://localhost:8000/health
```

Open the [dashboard](http://localhost:8000/) for the walkthrough or [Swagger](http://localhost:8000/docs) to call the API directly. On a fresh volume, PostgreSQL loads three fictional customers, four recipients, and ten transfers. Copy `.env.example` to `.env` to change the local ports or database settings. The API reads `DATABASE_URL` from its environment.

## Ten-minute assessment walkthrough

To start from a clean database while keeping your usual local records, use a separate Compose project and alternate ports in PowerShell.

```powershell
$reviewProject = "wiremit-review-$(Get-Date -Format yyyyMMddHHmmss)"
$env:API_PORT = '18095'
$env:POSTGRES_PORT = '55439'
docker compose -p $reviewProject up --build -d --wait
Invoke-RestMethod http://localhost:18095/health
```

1. **Create and validate.** Open [New transfer](http://localhost:18095/#new-transfer), select **Zimbabwe (+263)**, and enter the fictional customer phone `0000000001`. Click **Find recipients**, choose **Recipient A**, and calculate charges for $100.50. Show the $3.02 fee and $103.52 total, then create the pending transfer. To demonstrate rejection, use [Swagger](http://localhost:18095/docs) to submit `{"customerId":1,"recipientId":3,"amount":"100.50"}` to `POST /transfers`. Expect HTTP `400` because recipient 3 belongs to customer 2.
2. **View and cancel.** In [Activity](http://localhost:18095/#activity), open the saved transfer, choose **Cancel**, and then filter by **Cancelled** to show the record is still there. Calling the cancellation route again for that reference returns `409`.
3. **Show the SQL.** In [SQL reports](http://localhost:18095/#reports), run the three reports and explain what each query returns. Use the command below to run the same file directly in PostgreSQL.
4. **Explain a decision and a next step.** Walk through the conditional update in `cancel_transfer`. It checks the current status in the update itself, so two requests cannot both complete the same pending transfer. For production, add authentication and customer-level authorization before exposing transfer data or actions.

```powershell
Get-Content -Raw queries.sql | docker compose -p $reviewProject exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
docker compose -p $reviewProject down
Remove-Item Env:API_PORT, Env:POSTGRES_PORT
```

## Five API endpoints

- `GET /health` returns `200` with `{"status":"ok"}`, or `503` if PostgreSQL cannot be reached.
- `POST /transfers` accepts `customerId`, `recipientId`, and `amount`. Returns `201` for a saved pending transfer or `400` for invalid input.
- `GET /transfers/{id}` returns the transfer or `404`.
- `PATCH /transfers/{id}/cancel` returns the cancelled transfer, `409` when the transfer is no longer pending, or `404` for an unknown ID.
- `GET /customers/{id}/transfers` lists transfers newest first and supports `?status=PENDING` or another valid status.

## Explain the backend

- **Validation and money** live in [app/main.py](app/main.py). Use decimal strings for USD amounts. The API accepts $10–$1,000 inclusive, with at most two decimal places. The fee is 3% or $2.00, whichever is greater, rounded half-up to cents. The preview and create route call the same calculation.
- **Ownership and state** live in [schema.sql](schema.sql) and `cancel_transfer`. The composite foreign key enforces that the selected recipient belongs to the sender. PostgreSQL checks that each total equals the amount plus the fee and that statuses come from the accepted set.
- **Reporting** lives in [queries.sql](queries.sql). The monthly totals use UTC, include all statuses and retain customers with zero current-month activity. `NOT EXISTS` finds customers with no transfers in any month. The dashboard runs the three reports on one read-only snapshot.

## Run the tests

With Python 3.13 and the default Compose database running, use PowerShell.

```powershell
docker compose up -d --wait db
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:TEST_DATABASE_URL = 'postgresql://wiremit:wiremit_demo@127.0.0.1:54329/wiremit'
.\.venv\Scripts\python.exe -m pytest -q
```

Adjust `TEST_DATABASE_URL` if you change the defaults. Tests cover the five required fee examples, REST responses, database constraints, competing status updates, and report boundaries. Integration tests use isolated PostgreSQL schemas. GitHub Actions runs the same suite on pushes and pull requests.

## Dashboard extras

The dashboard looks up a fictional sender by phone and country code. It resolves the phone number to the numeric `customerId`. **Add recipient** saves a new recipient under that customer before the transfer is created. Activity and SQL reports support PDF downloads. The service records transfer instructions and status. It does not process payments.

If you already had a local database before phone lookup was added, apply the phone migration once:

```powershell
Get-Content -Raw customer-phones.sql | docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```
