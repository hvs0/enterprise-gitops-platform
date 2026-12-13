import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    # Force SQLite in tests so they never touch a real DATABASE_URL.
    monkeypatch.setattr(db, "DATABASE_URL", None)
    monkeypatch.setattr(db, "DATABASE_PATH", str(tmp_path / "test.db"))
    with TestClient(app) as c:
        yield c


def test_health_reports_database_reachable(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_metrics_endpoint_counts_requests(client):
    client.get("/healthz")
    client.post("/orders", json={"item": "metric", "quantity": 1})
    body = client.get("/metrics").text
    assert "orders_http_requests_total" in body
    assert 'route="/healthz"' in body
    assert 'route="/orders"' in body
    assert "orders_http_request_duration_seconds_bucket" in body


def test_create_and_fetch_order(client):
    created = client.post("/orders", json={"item": "widget", "quantity": 3})
    assert created.status_code == 201
    body = created.json()
    assert body["item"] == "widget" and body["quantity"] == 3 and body["status"] == "pending"

    fetched = client.get(f"/orders/{body['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == body


def test_list_orders_returns_all_created(client):
    client.post("/orders", json={"item": "a", "quantity": 1})
    client.post("/orders", json={"item": "b", "quantity": 2})
    items = [o["item"] for o in client.get("/orders").json()]
    assert items == ["a", "b"]


def test_missing_order_returns_404(client):
    assert client.get("/orders/9999").status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {"item": "", "quantity": 1},
        {"item": "x", "quantity": 0},
        {"item": "x", "quantity": 1001},
        {"quantity": 1},
    ],
)
def test_invalid_orders_rejected(client, payload):
    assert client.post("/orders", json=payload).status_code == 422
