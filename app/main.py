import os
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO
from pathlib import Path as FilePath
from typing import Annotated, Literal
from xml.sax.saxutils import escape

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Path, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from psycopg.rows import dict_row
from pydantic import BaseModel, Field
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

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
    overdue, monthly, inactive = query_reports(db)
    output = BytesIO()
    document = SimpleDocTemplate(
        output, pagesize=A4, leftMargin=43, rightMargin=43, topMargin=40, bottomMargin=40,
        title="Wiremit SQL reports", pageCompression=0,
    )
    styles = getSampleStyleSheet()
    styles["Title"].textColor = colors.HexColor("#102B34")
    styles["Heading2"].textColor = colors.HexColor("#143F31")

    report_sections = [
        (
            "Pending for over one hour",
            ["Reference", "Customer", "Recipient", "Amount (USD)", "Created (UTC)"],
            [
                [
                    f"#{row['id']}", row["customer"], row["recipient"], f"{row['amount']:,.2f}",
                    row["created_at"].astimezone(timezone.utc).strftime("%d %b %Y, %H:%M"),
                ]
                for row in overdue
            ],
            [65, 106, 106, 92, 125],
        ),
        (
            "Monthly transfer totals",
            ["Customer", "Total amount (USD)", "Total fees (USD)"],
            [[row["name"], f"{row['total_amount']:,.2f}", f"{row['total_fees']:,.2f}"] for row in monthly],
            [224, 135, 135],
        ),
        (
            "Customers with no transfers",
            ["Customer ID", "Customer"],
            [[str(row["id"]), row["name"]] for row in inactive],
            [110, 384],
        ),
    ]

    timestamp = datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
    content = [
        Paragraph("Wiremit", styles["Heading2"]),
        Paragraph("SQL reports", styles["Title"]),
        Paragraph(f"Demo database snapshot generated {timestamp}.", styles["Normal"]),
        Spacer(1, 14),
    ]
    for title, headings, rows, widths in report_sections:
        content.append(Paragraph(title, styles["Heading2"]))
        if rows:
            body = [[Paragraph(escape(value), styles["Normal"]) for value in row] for row in rows]
            table = Table([headings, *body], colWidths=widths, repeatRows=1, hAlign="LEFT")
            table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E5F0EA")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 9),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#D9E5E4")),
            ]))
            content.append(table)
        else:
            content.append(Paragraph("No matching records.", styles["Normal"]))
        content.append(Spacer(1, 16))
    document.build(content)
    return pdf_download(output, "wiremit-sql-reports.pdf")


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


@app.post("/transfers", response_model=Transfer, status_code=201,
          responses={400: {"description": "Invalid transfer"}})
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
    transfer = get_transfer(id, db)
    output = BytesIO()
    pdf = canvas.Canvas(output, pagesize=(440, 540), pageCompression=0)
    pdf.setTitle(f"Wiremit demo receipt #{id}")

    pdf.setFillColor("#102B34")
    pdf.rect(0, 416, 440, 124, fill=1, stroke=0)
    pdf.setFillColor("#BDEBD4")
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawString(32, 496, "WIREMIT")
    pdf.setFillColor("#FFFFFF")
    pdf.setFont("Helvetica-Bold", 28)
    pdf.drawString(32, 457, "Transfer receipt")
    pdf.setFont("Helvetica", 10)
    pdf.drawString(32, 435, f"DEMO RECORD  /  TRANSFER #{id}")

    created = transfer["created_at"].astimezone(timezone.utc)
    rows = [
        ("Status at download", transfer["status"]),
        ("Created (UTC)", created.strftime("%d %b %Y, %H:%M:%S")),
        ("Customer", f"#{transfer['customer_id']}"),
        ("Recipient", f"#{transfer['recipient_id']}"),
        ("Transfer amount", f"USD {transfer['amount']:,.2f}"),
        ("Transfer fee", f"USD {transfer['fee']:,.2f}"),
    ]
    for index, (label, value) in enumerate(rows):
        y = 384 - 34 * index
        pdf.setFillColor("#45605B")
        pdf.setFont("Helvetica", 11)
        pdf.drawString(32, y, label)
        pdf.setFillColor("#142836")
        pdf.setFont("Helvetica-Bold", 11)
        pdf.drawRightString(408, y, value)
        pdf.setStrokeColor("#E2EBE6")
        pdf.line(32, y - 13, 408, y - 13)

    pdf.setFillColor("#E5F0EA")
    pdf.roundRect(32, 144, 376, 46, 8, fill=1, stroke=0)
    pdf.setFillColor("#143F31")
    pdf.setFont("Helvetica-Bold", 14)
    pdf.drawString(46, 162, "Transfer total")
    pdf.drawRightString(394, 162, f"USD {transfer['total']:,.2f}")

    pdf.setFillColor("#45605B")
    pdf.setFont("Helvetica", 10)
    pdf.drawString(32, 82, "Demo only. This receipt is not proof of payment.")
    pdf.drawString(32, 66, "No funds were moved.")
    pdf.save()

    return pdf_download(output, f"wiremit-receipt-{id}.pdf")


def pdf_download(output: BytesIO, filename: str) -> Response:
    return Response(
        output.getvalue(),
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
    return complete_pending_transfer(db, id, outcome, "Only pending transfers can be given a demo outcome")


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
