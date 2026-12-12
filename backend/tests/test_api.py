def test_health_and_meta(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["database"] == "up"

    r = client.get("/api/meta")
    body = r.json()
    assert body["demo_mode"] is True
    assert body["config"]["weight_technical"] > 0
    assert "disclaimer_ar" in body


def test_dashboard_after_seed(seeded_client):
    r = seeded_client.get("/api/dashboard")
    assert r.status_code == 200
    body = r.json()
    assert body["counts"]["monitored"] > 0
    assert len(body["indices"]) >= 1
    assert body["best_opportunities"]
    assert body["meta"]["is_demo_data"] is True


def test_screener_and_detail(seeded_client):
    r = seeded_client.get("/api/stocks", params={"page_size": 5})
    body = r.json()
    assert body["total"] > 0
    symbol = body["items"][0]["symbol"]

    r = seeded_client.get(f"/api/stocks/{symbol}")
    detail = r.json()
    assert detail["symbol"] == symbol
    assert len(detail["chart"]["dates"]) > 100
    assert detail["technical"]["components"]
    assert detail["latest_signal"]["action"] in ("BUY", "SELL", "HOLD")


def test_watchlist_roundtrip(seeded_client):
    r = seeded_client.post("/api/watchlist/FWRY")
    assert r.status_code == 200 and r.json()["in_watchlist"] is True
    r = seeded_client.get("/api/watchlist")
    assert any(i["symbol"] == "FWRY" for i in r.json()["items"])
    r = seeded_client.delete("/api/watchlist/FWRY")
    assert r.json()["in_watchlist"] is False


def test_portfolio_trade_flow(seeded_client):
    seeded_client.post("/api/portfolio/reset")
    r = seeded_client.post(
        "/api/portfolio/trade",
        json={"symbol": "COMI", "side": "BUY", "quantity": 10, "price": 100.0},
    )
    assert r.status_code == 200, r.text
    portfolio = r.json()["portfolio"]
    assert any(p["symbol"] == "COMI" for p in portfolio["positions"])

    r = seeded_client.post(
        "/api/portfolio/trade",
        json={"symbol": "COMI", "side": "SELL", "quantity": 5, "price": 110.0},
    )
    assert r.status_code == 200, r.text
    assert r.json()["portfolio"]["realized_pnl"] > 0

    r = seeded_client.post(
        "/api/portfolio/trade",
        json={"symbol": "COMI", "side": "SELL", "quantity": 999, "price": 110.0},
    )
    assert r.status_code == 400
    seeded_client.post("/api/portfolio/reset")


def test_settings_and_alerts(seeded_client):
    r = seeded_client.put("/api/settings/config", json={"buy_threshold": 66})
    assert r.status_code == 200
    assert r.json()["config"]["buy_threshold"] == 66

    r = seeded_client.put("/api/alerts/settings", json={"watchlist_only": True, "signal_types": ["BUY"]})
    assert r.status_code == 200
    assert r.json()["watchlist_only"] is True

    r = seeded_client.get("/api/notifications")
    assert r.status_code == 200
    assert "items" in r.json()
