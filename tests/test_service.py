import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app.main import app, calculate_fee

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        ("10.00", "2.00"),
        ("50.00", "2.00"),
        ("66.67", "2.00"),
        ("100.00", "3.00"),
        ("1000.00", "30.00"),
        ("100.50", "3.02"),
    ],
)
def test_fee(amount, expected):
    result = calculate_fee(Decimal(amount))
    assert result == Decimal(expected)
    assert result.as_tuple().exponent == -2


@pytest.fixture
def client(monkeypatch):
    url = os.environ["TEST_DATABASE_URL"]
    schema = "test_" + uuid4().hex
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            isolated_url = make_conninfo(url, options=f"-c search_path={schema}")
            with psycopg.connect(isolated_url, autocommit=True) as db:
                for filename in ("schema.sql", "customer-phones.sql"):
                    db.execute((ROOT / filename).read_text(encoding="utf-8"))
            monkeypatch.setenv("DATABASE_URL", isolated_url)
            with TestClient(app) as http:
                yield http
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_health_explicit_database_error(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "invalid")
    with TestClient(app) as client:
        assert client.get("/health").status_code == 503


def test_invalid_bodies_return_400_before_database_access(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "invalid")
    with TestClient(app) as client:
        missing_fields = client.post("/transfers", json={"amount": "10.00"})
        malformed_json = client.post(
            "/transfers", content="{", headers={"Content-Type": "application/json"}
        )
    assert missing_fields.status_code == malformed_json.status_code == 400
    assert any("customerId" in message for message in missing_fields.json()["detail"])
    assert any("JSON" in message for message in malformed_json.json()["detail"])


def test_create_read_and_cancel(client):
    response = client.post("/transfers", json={"customerId": 1, "recipientId": 1, "amount": "100.50"})
    assert response.status_code == 201
    transfer = response.json()
    assert (transfer["amount"], transfer["fee"], transfer["total"]) == ("100.50", "3.02", "103.52")
    assert transfer["status"] == "PENDING"
    url = f"/transfers/{transfer['id']}"
    assert client.get(url).json() == transfer
    assert client.patch(f"{url}/cancel").json()["status"] == "CANCELLED"
    assert client.patch(f"{url}/cancel").status_code == 409


@pytest.mark.parametrize(
    "changes",
    [{"amount": "9.99"}, {"amount": "1000.01"}, {"amount": "12.345"},
     {"amount": "NaN"}, {"recipientId": 3}, {"customerId": 99}, {"customerId": True}],
)
def test_invalid_transfer(client, changes):
    body = {"customerId": 1, "recipientId": 1, "amount": "10.00"} | changes
    response = client.post("/transfers", json=body)
    assert response.status_code == 400
    assert response.json()["detail"]


def test_concurrent_cancellation(client):
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda _: client.patch("/transfers/1/cancel"), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 409]


def test_missing_and_non_pending_transfers(client):
    assert client.get("/transfers/99").status_code == 404
    assert client.patch("/transfers/99/cancel").status_code == 404
    assert client.patch("/transfers/4/cancel").status_code == 409


def test_customer_history(client):
    response = client.get("/customers/1/transfers")
    assert response.status_code == 200
    assert [transfer["id"] for transfer in response.json()] == [4, 5, 2, 1, 8, 9]
    response = client.get("/customers/1/transfers", params={"status": "PENDING"})
    assert [transfer["id"] for transfer in response.json()] == [2, 1]
    assert client.get("/customers/3/transfers").json() == []
    assert client.get("/customers/99/transfers").status_code == 404
    assert client.get("/customers/1/transfers?status=UNKNOWN").status_code == 422


def test_live_sql_reports(client):
    response = client.get("/demo/reports")
    assert response.status_code == 200
    overdue, monthly, inactive = response.json()
    assert [row["id"] for row in overdue] == [3, 1]
    assert [row["id"] for row in monthly] == [1, 2, 3]
    assert monthly[-1]["total_fees"] == "0.00"
    assert inactive == [{"id": 3, "name": "Customer C"}]


@pytest.mark.parametrize(
    ("amount", "fee", "total"),
    [("10", "2.00", "12.00"), ("100.50", "3.02", "103.52"), ("1000.00", "30.00", "1030.00")],
)
def test_charge_preview(amount, fee, total):
    with TestClient(app) as client:
        response = client.get("/demo/charges", params={"amount": amount})
    assert response.status_code == 200
    assert response.json() == {
        "amount": format(Decimal(amount), ".2f"), "fee": fee, "total": total,
    }


@pytest.mark.parametrize("amount", ["9.99", "1000.01", "12.345", "NaN"])
def test_charge_preview_rejects_invalid_amounts(amount):
    with TestClient(app) as client:
        assert client.get("/demo/charges", params={"amount": amount}).status_code == 422


@pytest.mark.parametrize("status", ["PAID", "FAILED"])
def test_simulated_outcome_is_saved_and_final(client, status):
    created = client.post(
        "/transfers", json={"customerId": 1, "recipientId": 1, "amount": "100.50"},
    )
    transfer = created.json()
    assert transfer["status"] == "PENDING"
    transfer_id = transfer["id"]
    path = f"/demo/transfers/{transfer_id}/outcome"
    assert client.patch(f"{path}/PENDING").status_code == 422
    response = client.patch(f"{path}/{status}")
    assert response.status_code == 200
    assert response.json() == transfer | {"status": status}
    assert client.get(f"/transfers/{transfer_id}").json() == response.json()
    assert client.get("/customers/1/transfers", params={"status": status}).json()[0]["id"] == transfer_id
    assert client.patch(f"{path}/{status}").status_code == 409
    assert client.patch(f"/transfers/{transfer_id}/cancel").status_code == 409


def test_demo_receipt_download(client):
    created = client.post(
        "/transfers", json={"customerId": 1, "recipientId": 1, "amount": "100.50"},
    ).json()
    transfer_id = created["id"]
    assert client.patch(f"/demo/transfers/{transfer_id}/outcome/FAILED").status_code == 200
    response = client.get(f"/demo/transfers/{transfer_id}/receipt")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == (
        f'attachment; filename="wiremit-receipt-{transfer_id}.pdf"'
    )
    assert response.content.startswith(b"%PDF-")
    for value in (b"FAILED", b"USD 100.50", b"USD 3.02", b"USD 103.52"):
        assert value in response.content
    assert client.get("/demo/transfers/999/receipt").status_code == 404


def test_live_sql_report_download(client):
    response = client.get("/demo/reports/pdf")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == 'attachment; filename="wiremit-sql-reports.pdf"'
    assert response.content.startswith(b"%PDF-")
    for value in (
        b"Pending for over one hour", b"Monthly transfer totals",
        b"Customers with no transfers", b"Customer C",
    ):
        assert value in response.content


@pytest.mark.parametrize(
    ("row", "violation"),
    [
        ((1, 3, "100.00", "3.00", "103.00", "PENDING"), psycopg.errors.ForeignKeyViolation),
        ((1, 1, "100.00", "3.00", "100.00", "PENDING"), psycopg.errors.CheckViolation),
        ((1, 1, "100.00", "3.00", "103.00", "UNKNOWN"), psycopg.errors.CheckViolation),
        ((1, 1, "9.99", "2.00", "11.99", "PENDING"), psycopg.errors.CheckViolation),
    ],
)
def test_transfer_constraints_hold_without_api_validation(client, row, violation):
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as db:
        with pytest.raises(violation):
            db.execute(
                """
                INSERT INTO transfers (customer_id, recipient_id, amount, fee, total, status)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                row,
            )
        assert db.execute("SELECT count(*) FROM transfers").fetchone() == (10,)


def test_cancelling_and_finishing_the_same_transfer_have_one_winner(client):
    paths = ("/transfers/1/cancel", "/demo/transfers/1/outcome/PAID")
    start = Barrier(2, timeout=5)

    def apply(path):
        start.wait()
        return client.patch(path)

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(apply, paths))

    assert sorted(response.status_code for response in responses) == [200, 409]
    winner = next(response.json() for response in responses if response.status_code == 200)
    assert client.get("/transfers/1").json() == winner


@pytest.mark.parametrize(
    ("country", "phone", "customer_id"),
    [
        ("ZW", "0000000001", 1),
        ("GB", "07700 900123", 2),
        ("GB", "+44 7700 900123", 2),
        ("US", "(202) 555-0101", 3),
    ],
)
def test_demo_customer_phone_lookup(client, country, phone, customer_id):
    response = client.post("/demo/customers/lookup", json={"country": country, "phone": phone})
    assert response.status_code == 200
    customer = response.json()
    assert customer["id"] == customer_id
    expected_recipients = {1: [1, 2], 2: [3], 3: [4]}
    assert [recipient["id"] for recipient in customer["recipients"]] == expected_recipients[customer_id]
    assert all(recipient["name"] for recipient in customer["recipients"])


def test_phone_lookup_rejects_wrong_country_and_unknown_numbers(client):
    lookup_path = "/demo/customers/lookup"
    assert client.post(lookup_path, json={"country": "US", "phone": "+44 7700 900123"}).status_code == 400
    assert client.post(lookup_path, json={"country": "US", "phone": "2025550199"}).status_code == 404


def test_assessment_api_documents_the_five_required_endpoints_and_validation_status():
    with TestClient(app) as client:
        paths = client.get("/openapi.json").json()["paths"]
    assert set(paths) == {
        "/health", "/transfers", "/transfers/{id}", "/transfers/{id}/cancel",
        "/customers/{id}/transfers",
    }
    responses = paths["/transfers"]["post"]["responses"]
    assert {"201", "400"} <= responses.keys()
    assert "422" not in responses


def test_monthly_report_excludes_previous_and_next_month(client):
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        db.execute(
            """
            UPDATE transfers
            SET created_at = date_trunc('month', CURRENT_TIMESTAMP, 'UTC')
                + CASE
                    WHEN id IN (4, 6) THEN INTERVAL '0 seconds'
                    WHEN id = 2 THEN INTERVAL '1 month'
                    ELSE INTERVAL '-1 second'
                  END
            """
        )

    response = client.get("/demo/reports")
    assert response.status_code == 200
    _, monthly, inactive = response.json()
    assert [(row["id"], row["total_amount"], row["total_fees"]) for row in monthly] == [
        (1, "200.00", "6.00"),
        (2, "10.00", "2.00"),
        (3, "0.00", "0.00"),
    ]
    assert inactive == [{"id": 3, "name": "Customer C"}]


def test_new_recipient_can_receive_only_from_its_customer(client):
    path = "/demo/customers/1/recipients"
    response = client.post(path, json={"name": "  New Recipient  "})
    assert response.status_code == 201
    recipient = response.json()
    assert recipient["name"] == "New Recipient"
    assert client.post(path, json={"name": "   "}).status_code == 422
    assert client.post("/demo/customers/999/recipients", json={"name": "New Recipient"}).status_code == 404

    lookup = client.post(
        "/demo/customers/lookup", json={"country": "ZW", "phone": "0000000001"},
    )
    assert recipient in lookup.json()["recipients"]
    transfer = {"customerId": 1, "recipientId": recipient["id"], "amount": "50.00"}
    assert client.post("/transfers", json=transfer | {"customerId": 2}).status_code == 400
    created = client.post("/transfers", json=transfer)
    assert created.status_code == 201
    assert created.json()["recipientId"] == recipient["id"]
