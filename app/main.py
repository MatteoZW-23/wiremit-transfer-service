import os
import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path as FilePath
from typing import Annotated, Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Path, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from psycopg.rows import dict_row
from pydantic import BaseModel, Field, StringConstraints

from app.documents import render_receipt, render_reports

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


class CustomerLookup(BaseModel):
    country: Literal["ZW", "GB", "US"]
    phone: Annotated[str, Field(min_length=1, max_length=32)]


class RecipientInput(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class TransferInputError(BaseModel):
    detail: str | list[str]


class Charges(BaseModel):
    amount: Decimal
    fee: Decimal
    total: Decimal


def calculate_charges(amount: Decimal) -> Charges:
    amount = amount.quantize(Decimal("0.01"))
    fee = calculate_fee(amount)
    return Charges(amount=amount, fee=fee, total=amount + fee)


class Transfer(Charges):
    id: int
    customer_id: int = Field(serialization_alias="customerId")
    recipient_id: int = Field(serialization_alias="recipientId")
    status: TransferStatus
    created_at: datetime = Field(serialization_alias="createdAt")


app = FastAPI(title="Wiremit Transfer Service")
DASHBOARD_DIRECTORY = FilePath(__file__).resolve().parent


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(DASHBOARD_DIRECTORY / "dashboard.html")

def connect_database():
    return psycopg.connect(
        os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=3
    )


def database():
    # The connection context commits on success and rolls back on exception.
    with connect_database() as connection:
        yield connection

DB = Annotated[psycopg.Connection, Depends(database, scope="function")]


@app.post("/demo/customers/lookup", include_in_schema=False)
def lookup_customer(body: CustomerLookup, db: DB):
    country_code, national_length = {"ZW": ("263", 9), "GB": ("44", 10), "US": ("1", 10)}[body.country]
    phone = re.sub(r"[\s().-]", "", body.phone)
    prefix = "+" + country_code
    if phone.startswith("+"):
        if not phone.startswith(prefix):
            raise HTTPException(400, "The phone number does not match the selected country")
        national_number = phone[len(prefix):]
    else:
        national_number = phone.removeprefix("0") if body.country in {"ZW", "GB"} else phone
    if not re.fullmatch(rf"[0-9]{{{national_length}}}", national_number):
        raise HTTPException(400, "Enter a phone number for the selected country")
    customer = db.execute(
        "SELECT id, name FROM customers WHERE phone_e164 = %s",
        (prefix + national_number,),
    ).fetchone()
    if customer is None:
        raise HTTPException(404, "No customer matches this phone number")
    recipients = db.execute(
        "SELECT id, name FROM recipients WHERE customer_id = %s ORDER BY name, id",
        (customer["id"],),
    ).fetchall()
    return {**customer, "recipients": recipients}


@app.post("/demo/customers/{id}/recipients", status_code=201, include_in_schema=False)
def add_recipient(id: PathID, body: RecipientInput, db: DB):
    recipient = db.execute(
        """
        INSERT INTO recipients (customer_id, name)
        SELECT id, %s FROM customers WHERE id = %s
        RETURNING id, name
        """,
        (body.name, id),
    ).fetchone()
    if recipient is None:
        raise HTTPException(404, "Customer not found")
    return recipient


@app.get("/demo/charges", response_model=Charges, include_in_schema=False)
def preview_charges(amount: TransferAmount):
    return calculate_charges(amount)


def query_reports(db: psycopg.Connection):
    # Run the checked-in queries against one read-only snapshot.
    db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    report_sql = (DASHBOARD_DIRECTORY.parent / "queries.sql").read_text(encoding="utf-8")
    cursor = db.execute(report_sql)
    reports = []
    while True:
        if cursor.description is not None:
            reports.append(cursor.fetchall())
        if not cursor.nextset():
            break
    return reports


@app.get("/demo/reports", include_in_schema=False)
def demo_reports(db: DB):
    return jsonable_encoder(query_reports(db), custom_encoder={Decimal: str})


@app.get("/demo/reports/pdf", include_in_schema=False)
def download_reports(db: DB):
    return pdf_download(render_reports(query_reports(db)), "wiremit-sql-reports.pdf")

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
        with connect_database() as connection:
            connection.execute("SELECT 1")
    except (KeyError, psycopg.Error):
        raise HTTPException(503, "Database unavailable") from None
    return {"status": "ok"}


@app.post(
    "/transfers",
    response_model=Transfer,
    status_code=201,
    responses={
        400: {"model": TransferInputError, "description": "Invalid transfer"},
        "default": {"description": "Unexpected error"},
    },
)
def create_transfer(body: TransferInput):
    charges = calculate_charges(body.amount)
    with connect_database() as db:
        # Select the owned recipient and insert the transfer in the same statement.
        transfer = db.execute(
            """
            INSERT INTO transfers (customer_id, recipient_id, amount, fee, total)
            SELECT customer_id, id, %s, %s, %s
            FROM recipients
            WHERE customer_id = %s AND id = %s
            RETURNING *
            """,
            (charges.amount, charges.fee, charges.total, body.customerId, body.recipientId),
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
def get_transfer(id: PathID, db: DB):
    transfer = db.execute("SELECT * FROM transfers WHERE id = %s", (id,)).fetchone()
    if transfer is None:
        raise HTTPException(404, "Transfer not found")
    return transfer


@app.get("/demo/transfers/{id}/receipt", include_in_schema=False)
def download_receipt(id: PathID, db: DB):
    return pdf_download(render_receipt(get_transfer(id, db)), f"wiremit-receipt-{id}.pdf")

def pdf_download(contents: bytes, filename: str) -> Response:
    return Response(
        contents,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@app.patch("/transfers/{id}/cancel", response_model=Transfer,
           responses={404: {"description": "Transfer not found"},
                      409: {"description": "Transfer is not pending"}})
def cancel_transfer(id: PathID, db: DB):
    return complete_pending_transfer(db, id, "CANCELLED", "Only pending transfers can be cancelled")


@app.patch("/demo/transfers/{id}/outcome/{outcome}", response_model=Transfer, include_in_schema=False)
def simulate_outcome(id: PathID, outcome: Literal["PAID", "FAILED"], db: DB):
    return complete_pending_transfer(db, id, outcome, "Only pending transfers can receive a simulated outcome")


def complete_pending_transfer(
    db: psycopg.Connection, transfer_id: int,
    status: Literal["PAID", "FAILED", "CANCELLED"], conflict: str,
):
    transfer = db.execute(
        "UPDATE transfers SET status = %s WHERE id = %s AND status = 'PENDING' RETURNING *",
        (status, transfer_id),
    ).fetchone()
    if transfer is not None:
        return transfer
    if db.execute("SELECT 1 FROM transfers WHERE id = %s", (transfer_id,)).fetchone() is None:
        raise HTTPException(404, "Transfer not found")
    raise HTTPException(409, conflict)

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
