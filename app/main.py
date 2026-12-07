import os
from datetime import datetime
from decimal import Decimal
from pathlib import Path as FilePath
from typing import Annotated, Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Path, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from app.fees import calculate_fee

TransferStatus = Literal["PENDING", "PAID", "FAILED", "CANCELLED"]
MAX_ID = 2_147_483_647
BodyID = Annotated[int, Field(strict=True, gt=0, le=MAX_ID)]
PathID = Annotated[int, Path(gt=0, le=MAX_ID)]


class TransferInput(BaseModel):
    customerId: BodyID
    recipientId: BodyID
    amount: Decimal = Field(ge=10, le=1000, decimal_places=2)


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
DASHBOARD_DIRECTORY = FilePath(__file__).resolve().parent
DASHBOARD_ASSETS = {
    "dashboard.css": "text/css",
    "dashboard.js": "text/javascript",
}


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(DASHBOARD_DIRECTORY / "dashboard.html")


@app.get("/dashboard-assets/{filename}", include_in_schema=False)
def dashboard_asset(filename: str):
    media_type = DASHBOARD_ASSETS.get(filename)
    if media_type is None:
        raise HTTPException(404, "Asset not found")
    return FileResponse(DASHBOARD_DIRECTORY / filename, media_type=media_type)


def database():
    # The connection context commits on success and rolls back on exception.
    with psycopg.connect(
        os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=3
    ) as connection:
        yield connection


DB = Annotated[psycopg.Connection, Depends(database, scope="function")]


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if request.method == "POST" and request.url.path == "/transfers":
        messages = [
            f"{'.'.join(map(str, error['loc']))}: {error['msg']}"
            for error in exc.errors()
        ]
        return JSONResponse(status_code=400, content={"detail": messages})
    return await request_validation_exception_handler(request, exc)


@app.get("/health", responses={503: {"description": "Database unavailable"}})
def health():
    try:
        with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=3) as connection:
            connection.execute("SELECT 1")
    except (KeyError, psycopg.Error):
        raise HTTPException(503, "Database unavailable") from None
    return {"status": "ok"}


@app.post("/transfers", response_model=Transfer, status_code=201,
          responses={400: {"description": "Invalid transfer"}})
def create_transfer(body: TransferInput, db: DB):
    fee = calculate_fee(body.amount)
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
        if db.execute("SELECT 1 FROM customers WHERE id = %s", (body.customerId,)).fetchone() is None:
            raise HTTPException(400, "Customer does not exist")
        raise HTTPException(400, "Recipient does not belong to the customer")
    return transfer


@app.get("/transfers/{id}", response_model=Transfer,
         responses={404: {"description": "Transfer not found"}})
def get_transfer(id: PathID, db: DB):
    transfer = db.execute("SELECT * FROM transfers WHERE id = %s", (id,)).fetchone()
    if transfer is None:
        raise HTTPException(404, "Transfer not found")
    return transfer


@app.patch("/transfers/{id}/cancel", response_model=Transfer,
           responses={404: {"description": "Transfer not found"},
                      409: {"description": "Transfer is not pending"}})
def cancel_transfer(id: PathID, db: DB):
    transfer = db.execute(
        "UPDATE transfers SET status = 'CANCELLED' WHERE id = %s AND status = 'PENDING' RETURNING *",
        (id,),
    ).fetchone()
    if transfer is not None:
        return transfer
    if db.execute("SELECT 1 FROM transfers WHERE id = %s", (id,)).fetchone() is None:
        raise HTTPException(404, "Transfer not found")
    raise HTTPException(409, "Only pending transfers can be cancelled")


@app.get("/customers/{id}/transfers", response_model=list[Transfer],
         responses={404: {"description": "Customer not found"}})
def customer_history(id: PathID, db: DB, status: TransferStatus | None = None):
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
