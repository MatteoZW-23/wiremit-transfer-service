from datetime import datetime, timezone
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def render_reports(reports: list[list[dict]]) -> bytes:
    overdue, monthly, inactive = reports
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
        Paragraph(f"Database snapshot generated {timestamp}.", styles["Normal"]),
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
    return output.getvalue()



def render_receipt(transfer: dict) -> bytes:
    transfer_id = transfer["id"]
    output = BytesIO()
    pdf = canvas.Canvas(output, pagesize=(440, 540), pageCompression=0)
    pdf.setTitle(f"Wiremit transfer receipt #{transfer_id}")

    pdf.setFillColor("#102B34")
    pdf.rect(0, 416, 440, 124, fill=1, stroke=0)
    pdf.setFillColor("#BDEBD4")
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawString(32, 496, "WIREMIT")
    pdf.setFillColor("#FFFFFF")
    pdf.setFont("Helvetica-Bold", 28)
    pdf.drawString(32, 457, "Transfer receipt")
    pdf.setFont("Helvetica", 10)
    pdf.drawString(32, 435, f"TRANSFER #{transfer_id}")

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
    pdf.drawString(32, 82, "Transfer record. Payment processing is outside this service.")
    pdf.drawString(32, 66, "Amounts reflect the recorded transfer instructions.")
    pdf.save()

    return output.getvalue()
