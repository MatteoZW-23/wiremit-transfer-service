import os
from concurrent.futures import ThreadPoolExecutor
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
                for filename in ("schema.sql", "accounts.sql"):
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
    assert inactive == [{"id": 3, "name": "Demo Customer C"}]


def test_account_transfer_workflow(client):
    credentials = {"email": "demo@example.test", "password": "demo-passphrase"}
    created = client.post("/account/register", json={"name": "Portal Demo", **credentials})
    assert created.status_code == 201
    assert "HttpOnly" in created.headers["set-cookie"]
    customer_id = created.json()["id"]
    assert client.get("/account/me").json()["id"] == customer_id
    assert client.get("/account/recipients").json() == []
    recipient = client.post("/account/recipients", json={"name": "Saved Recipient"})
    assert recipient.status_code == 201
    transfer_input = {
        "customerId": customer_id, "recipientId": recipient.json()["id"], "amount": "100.50",
    }
    quote = client.get("/quote", params={"amount": "100.50"}).json()
    assert quote == {"amount": "100.50", "fee": "3.02", "total": "103.52"}
    assert client.get("/quote", params={"amount": "1000.01"}).status_code == 422
    transfer = client.post("/transfers", json=transfer_input)
    assert transfer.status_code == 201
    assert transfer.json()["total"] == quote["total"]
    transfer_path = f"/transfers/{transfer.json()['id']}"
    history_path = f"/customers/{customer_id}/transfers"
    assert client.get(history_path).json() == [transfer.json()]
    assert "Portal Demo" not in client.get("/demo/reports").text

    token = client.cookies.get("wiremit_session")
    assert client.post("/account/logout").status_code == 204
    assert client.get("/account/me").status_code == 401
    assert client.get("/account/me", cookies={"wiremit_session": token}).status_code == 401
    assert client.get(transfer_path).status_code == 401
    assert client.patch(f"{transfer_path}/cancel").status_code == 401
    assert client.get(history_path).status_code == 401

    other = {"email": "other@example.test", "password": "other-passphrase"}
    assert client.post("/account/register", json={"name": "Other Demo", **other}).status_code == 201
    assert client.get(history_path).status_code == 403
    assert client.get(transfer_path).status_code == 403
    assert client.patch(f"{transfer_path}/cancel").status_code == 403
    assert client.post("/transfers", json=transfer_input).status_code == 403
    assert client.get("/account/recipients").json() == []
    assert client.post("/account/login", json=credentials | {"password": "wrong-password"}).status_code == 401
    assert client.post("/account/login", json=credentials).status_code == 200
    assert client.patch(f"{transfer_path}/cancel").json()["status"] == "CANCELLED"
    assert client.patch(f"{transfer_path}/cancel").status_code == 409


def test_registration_rejects_duplicates_and_redacts_invalid_password(client):
    payload = {"name": "Demo", "email": "demo@example.test", "password": "demo-passphrase"}
    assert client.post("/account/register", json=payload).status_code == 201
    assert client.post("/account/register", json=payload | {"email": "DEMO@example.test"}).status_code == 409
    invalid = client.post("/account/register", json=payload | {"password": "x-only"})
    assert invalid.status_code == 422
    assert "x-only" not in invalid.text
