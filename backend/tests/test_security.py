from app.core.security import is_protected


def test_protected_surface_rules():
    assert is_protected("POST", "/api/watchlist/COMI")
    assert is_protected("PUT", "/api/settings/config")
    assert is_protected("GET", "/api/settings/config")
    assert is_protected("GET", "/api/portfolio")
    assert is_protected("POST", "/api/portfolio/trade")
    assert is_protected("POST", "/api/admin/refresh")
    assert not is_protected("GET", "/api/health")
    assert not is_protected("GET", "/api/dashboard")
    assert not is_protected("GET", "/api/stocks")


def test_missing_key_rejected_on_write(client):
    r = client.post("/api/portfolio/reset", headers={"X-API-Key": ""})
    assert r.status_code == 401
    assert "test-secret-key" not in r.text


def test_wrong_key_rejected(client):
    r = client.post("/api/portfolio/reset", headers={"X-API-Key": "wrong-key"})
    assert r.status_code == 401


def test_protected_reads_require_key(client):
    r = client.get("/api/portfolio", headers={"X-API-Key": ""})
    assert r.status_code == 401
    r = client.get("/api/settings/config", headers={"X-API-Key": ""})
    assert r.status_code == 401


def test_admin_refresh_requires_key(client):
    r = client.post("/api/admin/refresh", headers={"X-API-Key": ""})
    assert r.status_code == 401
    r_bad = client.post("/api/admin/refresh", headers={"X-API-Key": "wrong-key"})
    assert r_bad.status_code == 401


def test_admin_refresh_succeeds_with_valid_key(client, monkeypatch):
    from app.api import routes_core

    monkeypatch.setattr(
        routes_core,
        "_refresh_job",
        lambda: {"result": {"ok": True}, "dashboard": {"counts": {}}},
    )
    r = client.post("/api/admin/refresh")
    assert r.status_code == 200
    assert r.json()["result"]["ok"] is True


def test_public_reads_open(client):
    assert client.get("/api/health", headers={"X-API-Key": ""}).status_code == 200
    assert client.get("/api/meta", headers={"X-API-Key": ""}).status_code == 200


def test_authorized_write_allowed(seeded_client):
    r = seeded_client.post(
        "/api/portfolio/trade",
        json={"symbol": "COMI", "side": "BUY", "quantity": 1, "price": 10.0},
    )
    assert r.status_code == 200, r.text
    seeded_client.post("/api/portfolio/reset")


def test_settings_repr_never_contains_token():
    from app.core.config import get_settings

    assert "test-secret-key" not in repr(get_settings())


def test_cors_restricted_to_trusted_origins(client):
    ok = client.get("/api/health", headers={"Origin": "http://127.0.0.1:8080"})
    assert ok.headers.get("access-control-allow-origin") == "http://127.0.0.1:8080"
    bad = client.get("/api/health", headers={"Origin": "http://evil.example.com"})
    assert "access-control-allow-origin" not in bad.headers
