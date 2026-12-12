def test_advisor_payload_shape(seeded_client):
    r = seeded_client.get("/api/advisor", params={"capital": 100000, "risk_pct": 1})
    assert r.status_code == 200
    body = r.json()

    assert body["capital"] == 100000
    assert body["risk_pct"] == 1
    assert body["generated_at"]
    assert "market" in body
    assert "data_status" in body
    assert body["methodology_ar"]
    assert body["disclaimer_ar"]

    buy = body["best_buy"]
    if buy is not None:
        # Every recommendation must explain itself and cite its inputs.
        assert buy["action"] == "BUY"
        assert buy["reasons"]
        assert buy["sources"]
        kinds = {s["kind"] for s in buy["sources"]}
        assert "prices" in kinds
        assert "strategy" in kinds

        plan = buy["plans"]
        assert plan["shares"] > 0
        assert plan["risk_budget_egp"] == 1000
        # Risk-based sizing: the loss at the stop must stay inside the budget.
        assert plan["max_loss_egp"] <= plan["risk_budget_egp"] + 1
        # Position cap: no more than 20% of capital (plus fee rounding room).
        assert plan["cost_egp"] <= 100000 * 0.2 + 50

    assert isinstance(body["alternatives"], list)
    assert isinstance(body["positions_advice"], list)
    for advice in body["positions_advice"]:
        assert isinstance(advice["severity"], int)
        assert advice["action_ar"]


def test_advisor_scales_plan_with_capital(seeded_client):
    small = seeded_client.get("/api/advisor", params={"capital": 20000, "risk_pct": 1}).json()
    large = seeded_client.get("/api/advisor", params={"capital": 200000, "risk_pct": 1}).json()
    if small["best_buy"] is None or large["best_buy"] is None:
        return
    small_risk = small["best_buy"]["plans"]["max_loss_egp"]
    large_risk = large["best_buy"]["plans"]["max_loss_egp"]
    assert large_risk >= small_risk


def test_advisor_validates_query_bounds(seeded_client):
    assert seeded_client.get("/api/advisor", params={"capital": 10}).status_code == 422
    assert seeded_client.get("/api/advisor", params={"risk_pct": 50}).status_code == 422
