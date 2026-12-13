import pandas as pd

from app.models.entities import Stock
from app.signals.engine import build_signal

CONFIG = {
    "weight_technical": 0.5,
    "weight_fundamental": 0.3,
    "weight_news": 0.2,
    "buy_threshold": 62.0,
    "sell_threshold": 40.0,
    "conviction_stretch": 1.9,
    "min_avg_turnover": 1_000_000.0,
    "max_stale_days": 10,
    "cooldown_hours": 24,
}


def make_stock() -> Stock:
    return Stock(symbol="TEST", name="Test", name_ar="اختبار", sector="Banks", sector_ar="بنوك", is_demo=True)


def prices_from_close(close_values: list[float], end=None) -> pd.DataFrame:
    dates = pd.bdate_range(end=end or pd.Timestamp.today().normalize(), periods=len(close_values))
    return pd.DataFrame(
        {
            "date": [d.date() for d in dates],
            "open": close_values,
            "high": [c * 1.01 for c in close_values],
            "low": [c * 0.99 for c in close_values],
            "close": close_values,
            "volume": [2_000_000] * len(close_values),
        }
    )


def test_build_buy_signal_has_valid_trade_plan():
    closes = [100 * (1.004**i) for i in range(300)]
    sig = build_signal(make_stock(), prices_from_close(closes), None, None, [], CONFIG)
    assert sig is not None
    assert sig["action"] == "BUY"
    assert sig["fundamental_score"] is None
    assert sig["total_score"] > sig["technical_score"]
    assert sig["entry_low"] < sig["entry_high"] < sig["target1"] < sig["target2"]
    assert sig["stop_loss"] < sig["entry_low"]
    assert sig["risk_reward"] and sig["risk_reward"] > 0
    assert sig["reasons"]


def test_stale_data_is_rejected():
    closes = [100 * (1.002**i) for i in range(300)]
    end = pd.Timestamp.today().normalize() - pd.Timedelta(days=30)
    sig = build_signal(make_stock(), prices_from_close(closes, end=end), None, None, [], CONFIG)
    assert sig is None


def test_insufficient_history_is_rejected():
    closes = [100.0] * 30
    sig = build_signal(make_stock(), prices_from_close(closes), None, None, [], CONFIG)
    assert sig is None


def test_unverified_close_blocks_execution_but_keeps_research_signal():
    from app.services.pipeline import _apply_execution_gate, _verification_problem

    payload = {
        "action": "BUY",
        "entry_low": 1.0,
        "entry_high": 1.1,
        "stop_loss": 0.9,
        "target1": 1.2,
        "target2": 1.3,
        "risk_reward": 2.0,
        "risks": ["سطر سابق"],
    }
    verification = {
        "available": True,
        "symbols": {"TEST": {"state": "MISMATCH", "ok": False, "reason": "mismatch", "deviation_pct": 1.2}},
    }
    problem = _verification_problem(verification, "TEST")
    assert problem is not None
    assert problem["state"] == "MISMATCH"
    _apply_execution_gate(payload, problem["state"], False)
    # The research action and its plan are preserved, not rewritten to HOLD.
    assert payload["action"] == "BUY"
    assert payload["entry_low"] == 1.0 and payload["risk_reward"] == 2.0
    assert payload["execution_eligible"] is False
    assert "صلاحية التنفيذ" in payload["risks"][0]


def test_verified_allows_execution_and_unavailable_fails_closed():
    from datetime import date, datetime, timezone

    from app.services.pipeline import _verification_problem
    from app.services.trading_calendar import cairo_today

    today = cairo_today()
    report = {
        "available": True,
        "at": datetime.now(timezone.utc).isoformat(),
        "symbols": {
            "TEST": {
                "state": "VERIFIED",
                "ok": True,
                "session_alignment_verified": True,
                "primary_date": "2026-12-10",
                "secondary_session_date": today.isoformat(),
            }
        },
    }
    assert _verification_problem(report, "TEST", reference_date=date(2026, 12, 10)) is None
    # Fail closed when the secondary provider is unavailable.
    problem = _verification_problem({"available": False, "symbols": {}}, "TEST")
    assert problem is not None and problem["state"] == "UNAVAILABLE"
    # A symbol with no verdict also fails closed.
    problem = _verification_problem({"available": True, "symbols": {}}, "TEST")
    assert problem is not None and problem["state"] == "UNAVAILABLE"
    # Legacy ok=True without current evidence is never treated as verified.
    problem = _verification_problem(
        {"available": True, "symbols": {"TEST": {"state": "VERIFIED", "ok": True}}}, "TEST"
    )
    assert problem is not None and problem["state"] == "UNAVAILABLE"
