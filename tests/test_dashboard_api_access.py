"""Access control for dashboard-api: origin secret, API key, fail-closed, rate limit.

The Kubernetes API call is stubbed, so these tests need no cluster.
"""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "dashboard-api"))

from app import main as dashboard  # noqa: E402

KEY = "test-api-key-not-a-secret"
ORIGIN = "test-origin-secret-not-a-secret"
GOOD = {"x-api-key": KEY, "x-origin-verify": ORIGIN}


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv("DASHBOARD_API_KEY", KEY)
    monkeypatch.setenv("ORIGIN_VERIFY_SECRET", ORIGIN)
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "60")
    monkeypatch.setattr(dashboard, "_limiter", dashboard._SlidingWindowLimiter())
    monkeypatch.setattr(dashboard, "_kube_get", lambda path: {"items": []})


@pytest.fixture
def client():
    return TestClient(dashboard.app)


def test_health_is_open_for_probes(client):
    assert client.get("/api/health").status_code == 200


@pytest.mark.parametrize("path", ["/api/nodes", "/api/namespaces", "/api/workloads"])
def test_missing_origin_header_is_rejected(client, path):
    resp = client.get(path, headers={"x-api-key": KEY})
    assert resp.status_code == 403


def test_wrong_origin_header_is_rejected(client):
    resp = client.get("/api/nodes", headers={"x-api-key": KEY, "x-origin-verify": "wrong"})
    assert resp.status_code == 403


def test_missing_api_key_is_rejected(client):
    resp = client.get("/api/nodes", headers={"x-origin-verify": ORIGIN})
    assert resp.status_code == 401


def test_wrong_api_key_is_rejected(client):
    resp = client.get("/api/nodes", headers={"x-api-key": "wrong", "x-origin-verify": ORIGIN})
    assert resp.status_code == 401


def test_valid_credentials_are_accepted(client):
    assert client.get("/api/nodes", headers=GOOD).status_code == 200


def test_non_get_methods_are_not_served(client):
    assert client.post("/api/nodes", headers=GOOD).status_code == 405


@pytest.mark.parametrize("missing", ["DASHBOARD_API_KEY", "ORIGIN_VERIFY_SECRET"])
def test_fails_closed_when_secret_is_unset(client, monkeypatch, missing):
    monkeypatch.delenv(missing)
    # Empty headers must not match an empty expected value.
    resp = client.get("/api/nodes", headers={"x-api-key": "", "x-origin-verify": ""})
    assert resp.status_code == 503


def test_rate_limit_returns_429_after_quota(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "3")
    statuses = [client.get("/api/nodes", headers=GOOD).status_code for _ in range(4)]
    assert statuses == [200, 200, 200, 429]
    last = client.get("/api/nodes", headers=GOOD)
    assert last.status_code == 429
    assert int(last.headers["retry-after"]) >= 1


def test_rate_limit_is_per_client(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "1")
    other = {"x-api-key": "second-client-key", "x-origin-verify": ORIGIN}
    monkeypatch.setenv("DASHBOARD_API_KEY", KEY)
    assert client.get("/api/nodes", headers=GOOD).status_code == 200
    assert client.get("/api/nodes", headers=GOOD).status_code == 429
    # A second client with its own key is not limited by the first client's usage.
    monkeypatch.setenv("DASHBOARD_API_KEY", "second-client-key")
    assert client.get("/api/nodes", headers=other).status_code == 200


def test_key_is_not_echoed_in_responses(client):
    resp = client.get("/api/nodes", headers={"x-api-key": "wrong", "x-origin-verify": ORIGIN})
    assert KEY not in resp.text and ORIGIN not in resp.text


@pytest.mark.parametrize("value", ["0", "-1", "many"])
def test_invalid_rate_limit_config_fails_closed(client, monkeypatch, value):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", value)
    assert client.get("/api/nodes", headers=GOOD).status_code == 503


def test_missing_service_account_token_reports_not_connected(client, monkeypatch, tmp_path):
    monkeypatch.undo()  # drop the stub so the real _kube_get runs
    monkeypatch.setenv("DASHBOARD_API_KEY", KEY)
    monkeypatch.setenv("ORIGIN_VERIFY_SECRET", ORIGIN)
    monkeypatch.setattr(dashboard, "_limiter", dashboard._SlidingWindowLimiter())
    monkeypatch.setattr(dashboard, "SA_DIR", tmp_path)  # no token file here
    resp = client.get("/api/nodes", headers=GOOD)
    assert resp.status_code == 503


def test_unreachable_kubernetes_api_returns_502(client, monkeypatch, tmp_path):
    import httpx

    (tmp_path / "token").write_text("not-a-real-token")
    monkeypatch.undo()  # drop the stub so the real _kube_get runs
    monkeypatch.setenv("DASHBOARD_API_KEY", KEY)
    monkeypatch.setenv("ORIGIN_VERIFY_SECRET", ORIGIN)
    monkeypatch.setattr(dashboard, "_limiter", dashboard._SlidingWindowLimiter())
    monkeypatch.setattr(dashboard, "SA_DIR", tmp_path)

    class Unreachable:
        def get(self, *args, **kwargs):
            raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(dashboard, "_kube_client", lambda: Unreachable())
    resp = client.get("/api/nodes", headers=GOOD)
    assert resp.status_code == 502
    assert "ConnectError" in resp.json()["detail"]
