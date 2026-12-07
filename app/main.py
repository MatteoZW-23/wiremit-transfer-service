import os
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path as FilePath
from typing import Annotated, Literal

import psycopg
from fastapi import FastAPI, HTTPException, Path, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from app.accounts import DB, connect_database, require_customer_access, router
from pydantic import BaseModel, Field

TransferStatus = Literal["PENDING", "PAID", "FAILED", "CANCELLED"]
MAX_ID = 2_147_483_647
BodyID = Annotated[int, Field(strict=True, gt=0, le=MAX_ID)]
PathID = Annotated[int, Path(gt=0, le=MAX_ID)]


def calculate_fee(amount: Decimal) -> Decimal:
    """Return the USD fee for a validated transfer amount."""
    fee = max(amount * Decimal("0.03"), Decimal("2.00"))
    return fee.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


TransferAmount = Annotated[Decimal, Field(ge=10, le=1000, decimal_places=2)]


class TransferInput(BaseModel):
    customerId: BodyID
    recipientId: BodyID
    amount: TransferAmount


class Transfer(BaseModel):
    id: int
    customer_id: int = Field(serialization_alias="customerId")
    recipient_id: int = Field(serialization_alias="recipientId")
    amount: Decimal
    fee: Decimal
    total: Decimal
    status: TransferStatus
    created_at: datetime = Field(serialization_alias="createdAt")


app = FastAPI(title="Wiremit Transfer Service")
app.include_router(router)
DASHBOARD_DIRECTORY = FilePath(__file__).resolve().parent


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(DASHBOARD_DIRECTORY / "dashboard.html")

@app.get("/portal", include_in_schema=False)
def portal():
    return FileResponse(DASHBOARD_DIRECTORY / "portal.html")


@app.get("/quote")
def quote(amount: TransferAmount):
    fee = calculate_fee(amount)
    return {"amount": str(amount), "fee": str(fee), "total": str(amount + fee)}

@app.get("/demo/reports", include_in_schema=False)
def demo_reports(db: DB):
    # Run the checked-in queries against one read-only snapshot.
    db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    db.execute("SET LOCAL wiremit.demo_reports = 'on'")
    report_sql = (DASHBOARD_DIRECTORY.parent / "queries.sql").read_text(encoding="utf-8")
    cursor = db.execute(report_sql)
    reports = []
    while True:
        if cursor.description is not None:
            reports.append(cursor.fetchall())
        if not cursor.nextset():
            break
    return jsonable_encoder(reports, custom_encoder={Decimal: str})


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    is_transfer = request.method == "POST" and request.url.path == "/transfers"
    if is_transfer or request.url.path.startswith("/account/"):
        messages = [
            f"{'.'.join(map(str, error['loc']))}: {error['msg']}"
            for error in exc.errors()
        ]
        return JSONResponse(status_code=400 if is_transfer else 422, content={"detail": messages})
    return await request_validation_exception_handler(request, exc)


@app.get("/health", responses={503: {"description": "Database unavailable"}})
def health():
    try:
        with connect_database() as connection:
            connection.execute("SELECT 1")
    except (KeyError, psycopg.Error):
        raise HTTPException(503, "Database unavailable") from None
    return {"status": "ok"}


@app.post("/transfers", response_model=Transfer, status_code=201,
          responses={400: {"description": "Invalid transfer"}})
def create_transfer(body: TransferInput, request: Request):
    fee = calculate_fee(body.amount)
    with connect_database() as db:
        require_customer_access(db, request, body.customerId)
        # Select the owned recipient and insert the transfer in the same statement.
        transfer = db.execute(
            """
            INSERT INTO transfers (customer_id, recipient_id, amount, fee, total)
            SELECT customer_id, id, %s, %s, %s
            FROM recipients
            WHERE customer_id = %s AND id = %s
            RETURNING *
            """,
            (body.amount, fee, body.amount + fee, body.customerId, body.recipientId),
        ).fetchone()
        if transfer is None:
            customer = db.execute(
                "SELECT 1 FROM customers WHERE id = %s", (body.customerId,)
            ).fetchone()
            if customer is None:
                raise HTTPException(400, "Customer does not exist")
            raise HTTPException(400, "Recipient does not belong to the customer")
    return transfer


@app.get("/transfers/{id}", response_model=Transfer,
         responses={404: {"description": "Transfer not found"}})
def get_transfer(id: PathID, request: Request, db: DB):
    transfer = db.execute("SELECT * FROM transfers WHERE id = %s", (id,)).fetchone()
    if transfer is None:
        raise HTTPException(404, "Transfer not found")
    require_customer_access(db, request, transfer["customer_id"])
    return transfer


@app.patch("/transfers/{id}/cancel", response_model=Transfer,
           responses={404: {"description": "Transfer not found"},
                      409: {"description": "Transfer is not pending"}})
def cancel_transfer(id: PathID, request: Request, db: DB):
    owner = db.execute("SELECT customer_id FROM transfers WHERE id = %s", (id,)).fetchone()
    if owner is None:
        raise HTTPException(404, "Transfer not found")
    require_customer_access(db, request, owner["customer_id"])
    transfer = db.execute(
        "UPDATE transfers SET status = 'CANCELLED' WHERE id = %s AND status = 'PENDING' RETURNING *",
        (id,),
    ).fetchone()
    if transfer is not None:
        return transfer
    raise HTTPException(409, "Only pending transfers can be cancelled")


@app.get("/customers/{id}/transfers", response_model=list[Transfer],
         responses={404: {"description": "Customer not found"}})
def customer_history(id: PathID, request: Request, db: DB, status: TransferStatus | None = None):
    require_customer_access(db, request, id)
    if db.execute("SELECT 1 FROM customers WHERE id = %s", (id,)).fetchone() is None:
        raise HTTPException(404, "Customer not found")
    return db.execute(
        """
        SELECT * FROM transfers
        WHERE customer_id = %s AND (%s::text IS NULL OR status = %s)
        ORDER BY created_at DESC, id DESC
        """,
        (id, status, status),
    ).fetchall()
