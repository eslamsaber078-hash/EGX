"""Phase 2.3 — Early Opportunity Detection Engine.

Covers the mandated test areas: causality (no future data), deterministic
recomputation, feature influence on scores, eligibility exclusions, no
listing of unsettled/provisional sessions, ranking order, horizon separation,
NO OPPORTUNITY, snapshot linkage, no duplicate rows, unchanged existing API
and an untouched signal strategy table.
"""
from __future__ import annotations

import copy
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import func, select

from app.analysis.early_opportunity import (
    HORIZONS,
    compute_opportunity_features,
    min_bars_for,
)
from app.analysis.indicators import compute_indicators
from app.analysis.opportunity_scoring import (
    HORIZON_PROFILES,
    STRONG,
    score_opportunity,
)
from app.models.entities import (
    CAL_MARKET_SUSPENSION,
    CAL_OFFICIAL_HOLIDAY,
    CAL_UNKNOWN,
    CANDLE_FINAL,
    CANDLE_PROVISIONAL,
    FeatureSnapshot,
    OpportunityScore,
    PriceDaily,
    SNAPSHOT_QUALITY_INVALID,
    SNAPSHOT_QUALITY_OK,
    Signal,
    Stock,
)
from app.services import opportunities as opps
from app.services.trading_calendar import cairo_today

CORE_COLS = (
    "ema20", "ema50", "sma50", "rsi14", "macd", "macd_hist", "bb_mid",
    "atr14", "avg_volume20", "high_60", "low_60",
)


@pytest.fixture()
def db():
    from app.database.session import SessionLocal, init_db

    init_db()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _frame(n: int = 140, *, drift: float = 0.0015, seed: int = 42) -> pd.DataFrame:
    dates = pd.bdate_range(start=date(2025, 1, 1), periods=n)
    rng = np.random.default_rng(seed)
    close = np.empty(n)
    close[0] = 10.0
    for i in range(1, n):
        close[i] = close[i - 1] * (1 + drift + rng.normal(0, 0.004))
    open_ = np.roll(close, 1)
    open_[0] = close[0]
    high = np.maximum(open_, close) * 1.007
    low = np.minimum(open_, close) * 0.993
    volume = np.clip(1_000_000 * (1 + rng.normal(0, 0.1, n)), 1, None).astype(int)
    return pd.DataFrame(
        {
            "date": [d.date() for d in dates],
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        }
    )


def _payload(horizon: int = 5, n: int = 140) -> dict:
    df = _frame(n)
    today = df["date"].iloc[-1] + pd.Timedelta(days=1)
    return compute_opportunity_features(df, horizon=horizon, today=today)


def _scored(payload: dict, **kwargs):
    params = {
        "horizon": payload["horizon"],
        "calendar_status": CAL_UNKNOWN,
        "snapshot_quality": SNAPSHOT_QUALITY_OK,
        "snapshot_available": True,
    }
    params.update(kwargs)
    return score_opportunity(payload, **params)


def _codes(scored: dict) -> set[str]:
    return {r["code"] for r in scored["exclusion_reasons"]}


def _make_stock(db, symbol: str) -> Stock:
    stock = Stock(
        symbol=symbol,
        name=f"Test {symbol}",
        name_ar=f"اختبار {symbol}",
        sector="Testing",
        sector_ar="اختبار",
        is_demo=False,
        is_active=True,
    )
    db.add(stock)
    db.commit()
    db.refresh(stock)
    return stock


def _store_frame(db, stock: Stock, df: pd.DataFrame, status: str = CANDLE_FINAL) -> date:
    stamp = datetime.now(timezone.utc)
    for r in df.to_dict("records"):
        db.add(
            PriceDaily(
                stock_id=stock.id,
                date=r["date"],
                open=float(r["open"]),
                high=float(r["high"]),
                low=float(r["low"]),
                close=float(r["close"]),
                volume=int(r["volume"]),
                source="TEST",
                is_demo=False,
                status=status,
                received_at=stamp,
                finalized_at=stamp if status == CANDLE_FINAL else None,
            )
        )
    db.commit()
    return df["date"].iloc[-1]


# ---------------------------------------------------------------------------
# Causality and horizon separation
# ---------------------------------------------------------------------------
def test_indicators_at_session_ignore_later_rows():
    df = _frame(170)
    full = compute_indicators(df)
    cut = 130
    prefix = compute_indicators(df.iloc[: cut + 1])
    for col in CORE_COLS:
        assert prefix.iloc[-1][col] == pytest.approx(full.iloc[cut][col], rel=1e-9, abs=1e-9)


def test_opportunity_features_are_causal_under_perturbed_future():
    df = _frame(150)
    cut = 120
    base = compute_opportunity_features(df.iloc[: cut + 1], horizon=10, today=df["date"].iloc[-1] + pd.Timedelta(days=1))
    future = df.copy()
    future.loc[future.index[cut + 1 :], ["open", "high", "low", "close"]] *= 9.0
    future.loc[future.index[cut + 1 :], "volume"] *= 13
    again = compute_opportunity_features(
        future.iloc[: cut + 1], horizon=10, today=df["date"].iloc[-1] + pd.Timedelta(days=1)
    )
    assert base["features"] == again["features"]
    assert base["feature_quality"] == again["feature_quality"]


def test_horizons_are_independent():
    df = _frame(160)
    today = df["date"].iloc[-1] + pd.Timedelta(days=1)
    p5 = compute_opportunity_features(df, horizon=5, today=today)
    p20 = compute_opportunity_features(df, horizon=20, today=today)
    assert p5["horizon"] == 5 and p20["horizon"] == 20
    assert p5["features"]["return_h_pct"] != p20["features"]["return_h_pct"]
    assert min_bars_for(5) == 60 and min_bars_for(20) == 60
    with pytest.raises(Exception):
        compute_opportunity_features(df.iloc[:50], horizon=20, today=today)


def test_relative_strength_is_unavailable_without_index_history():
    payload = _payload()
    assert payload["features"]["relative_strength_h_pct"] is None
    info = payload["unavailable"]["relative_strength_h_pct"]
    assert info["available"] is False
    assert "EGX30" in info["reason_ar"]


# ---------------------------------------------------------------------------
# Scoring behaviour
# ---------------------------------------------------------------------------
def test_scores_are_bounded_and_never_probabilities():
    scored = _scored(_payload())
    for name, value in scored["scores"].items():
        assert value is None or 0.0 <= value <= 100.0, name

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                assert "probab" not in str(key).lower()
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(scored)


def test_bullish_payload_beats_bearish_payload():
    payload = _payload()
    bull = copy.deepcopy(payload)
    bull["features"].update(
        {
            "rsi14": 64.0, "rsi_slope_3": 1.6, "macd_hist_change_5": 0.2,
            "macd_hist_turns_up_10": 2, "return_h_pct": 6.5,
            "momentum_acceleration_pct": 3.0, "volume_ratio": 2.0,
            "turnover_change_pct": 80.0, "up_volume_share_20": 0.7,
            "ema_stack_bullish": True, "golden_cross_recent": True,
            "trend_quality_20": 0.85, "sma50_slope": 0.03, "higher_lows": True,
            "early_breakout": True, "atr_pct": 2.0, "atr_pct_ratio_60": 0.9,
            "stale_days": 1, "distance_to_invalidation_atr": 1.5,
        }
    )
    bear = copy.deepcopy(payload)
    bear["features"].update(
        {
            "rsi14": 35.0, "rsi_slope_3": -1.5, "macd_hist_change_5": -0.2,
            "macd_hist_turns_up_10": 0, "return_h_pct": -6.0,
            "momentum_acceleration_pct": -3.0, "volume_ratio": 0.7,
            "turnover_change_pct": -40.0, "up_volume_share_20": 0.35,
            "ema_stack_bullish": False, "golden_cross_recent": False,
            "trend_quality_20": 0.2, "sma50_slope": -0.03, "higher_lows": False,
            "early_breakout": False, "atr_pct": 7.0, "atr_pct_ratio_60": 1.8,
            "stale_days": 4, "distance_to_invalidation_atr": 0.3,
        }
    )
    s_bull = _scored(bull)
    s_bear = _scored(bear)
    assert s_bull["scores"]["opportunity"] > s_bear["scores"]["opportunity"]
    assert s_bull["scores"]["momentum"] > s_bear["scores"]["momentum"]
    assert s_bull["scores"]["risk"] != s_bear["scores"]["risk"]


def test_single_feature_changes_its_sub_score():
    payload = _payload()
    quiet = copy.deepcopy(payload)
    quiet["features"]["volume_ratio"] = 0.8
    loud = copy.deepcopy(payload)
    loud["features"]["volume_ratio"] = 2.5
    assert _scored(loud)["scores"]["volume"] > _scored(quiet)["scores"]["volume"]

    calm = copy.deepcopy(payload)
    calm["features"].update({"suspect_bars_recent15": 2})
    assert _scored(calm)["scores"]["risk"] < _scored(payload)["scores"]["risk"]


# ---------------------------------------------------------------------------
# Eligibility
# ---------------------------------------------------------------------------
def test_eligibility_gates_have_explicit_codes():
    base = _payload()
    assert _scored(base)["eligible"] is True

    thin = copy.deepcopy(base)
    thin["features"]["avg_turnover_20"] = 1_000_000.0
    assert "low_liquidity" in _codes(_scored(thin))

    stale = copy.deepcopy(base)
    stale["features"]["stale_days"] = 30
    assert "stale_data" in _codes(_scored(stale))

    suspect = copy.deepcopy(base)
    suspect["features"]["suspect_bars_recent15"] = 3
    assert "suspect_exposure" in _codes(_scored(suspect))

    jump = copy.deepcopy(base)
    jump["features"]["suspect_jumps_recent20"] = 1
    assert "suspect_close_jump" in _codes(_scored(jump))

    irregular = copy.deepcopy(base)
    irregular["features"]["zero_volume_days_20"] = 3
    assert "irregular_trading" in _codes(_scored(irregular))

    missing = copy.deepcopy(base)
    missing["features"]["rsi14"] = None
    assert "missing_core_feature" in _codes(_scored(missing))


def test_calendar_and_quality_gates():
    base = _payload()
    holiday = _scored(base, calendar_status=CAL_OFFICIAL_HOLIDAY)
    assert "calendar_not_session" in _codes(holiday)
    suspension = _scored(base, calendar_status=CAL_MARKET_SUSPENSION)
    assert "calendar_not_session" in _codes(suspension)
    invalid = _scored(base, snapshot_quality=SNAPSHOT_QUALITY_INVALID)
    assert "invalid_quality" in _codes(invalid)


def test_unknown_session_is_allowed_but_flagged():
    scored = _scored(_payload(), calendar_status=CAL_UNKNOWN)
    assert scored["eligible"] is True
    warning_codes = {w["code"] for w in scored["warning_factors"]}
    assert "calendar_not_official" in warning_codes


def test_below_min_score_is_not_listed():
    payload = _payload()
    bearish = copy.deepcopy(payload)
    bearish["features"].update(
        {
            "rsi14": 45.0, "rsi_slope_3": -0.5, "momentum_acceleration_pct": -1.0,
            "return_h_pct": -1.0, "volume_ratio": 0.9,
            "trend_quality_20": 0.4, "atr_pct": 5.0,
        }
    )
    scored = _scored(bearish)
    if scored["eligible"]:
        assert scored["scores"]["opportunity"] < HORIZON_PROFILES[5]["min_list_score"]
        assert scored["listed"] is False


# ---------------------------------------------------------------------------
# Persistence, determinism and ranking
# ---------------------------------------------------------------------------
def test_evaluate_stock_persists_unique_deterministic_rows(db):
    stock = _make_stock(db, "T23A")
    df = _frame(140)
    session = _store_frame(db, stock, df)
    before_signals = db.scalar(select(func.count(Signal.id)))

    first = opps.evaluate_stock(
        db, stock, session_date=session, calendar_status=CAL_UNKNOWN,
        index_df=None, today=session, persist=True,
    )
    rows = db.scalars(select(OpportunityScore).where(OpportunityScore.stock_id == stock.id)).all()
    assert len(rows) == len(HORIZONS)
    assert {r.horizon for r in rows} == set(HORIZONS)
    assert all(r.eligible for r in rows)
    assert all(r.snapshot_id is not None for r in rows)
    assert all(r.data_quality_status in (SNAPSHOT_QUALITY_OK, "DEGRADED") for r in rows)
    for row in rows:
        snap = db.get(FeatureSnapshot, row.snapshot_id)
        assert snap is not None and snap.session_date == session

    snapshot = {
        (r.stock_id, r.horizon): (r.opportunity_score, r.momentum_score, r.listed, r.eligible)
        for r in rows
    }
    second = opps.evaluate_stock(
        db, stock, session_date=session, calendar_status=CAL_UNKNOWN,
        index_df=None, today=session, persist=True,
    )
    rows2 = db.scalars(select(OpportunityScore).where(OpportunityScore.stock_id == stock.id)).all()
    assert len(rows2) == len(HORIZONS)
    assert {
        (r.stock_id, r.horizon): (r.opportunity_score, r.momentum_score, r.listed, r.eligible)
        for r in rows2
    } == snapshot
    assert first[5]["scores"] == second[5]["scores"]
    assert db.scalar(select(func.count(Signal.id))) == before_signals


def test_ranking_is_sorted_by_score(db):
    day = date(1999, 1, 4)
    for symbol, score, listed in (("RKA", 72.0, True), ("RKB", 81.5, True), ("RKC", 55.0, False)):
        stock = _make_stock(db, symbol)
        db.add(
            OpportunityScore(
                stock_id=stock.id, symbol=symbol, session_date=day, horizon=5,
                eligible=True, listed=listed, opportunity_score=score,
                exclusion_reasons=[], features={}, contributing_factors=[],
                warning_factors=[], invalidation_conditions=[],
                signal_strength="MODERATE", data_quality_status="OK",
                calendar_status="UNKNOWN",
            )
        )
    db.commit()
    payload = opps.history_payload(db, day, 5)
    assert payload["available"] is True
    assert [i["symbol"] for i in payload["items"]] == ["RKB", "RKA"]
    assert payload["count"] == 2


def test_no_opportunity_payload(db, monkeypatch):
    day = date(1999, 1, 5)
    stock = _make_stock(db, "RKD")
    db.add(
        OpportunityScore(
            stock_id=stock.id, symbol="RKD", session_date=day, horizon=5,
            eligible=True, listed=False, opportunity_score=58.0,
            exclusion_reasons=[], features={}, contributing_factors=[],
            warning_factors=[], invalidation_conditions=[],
            signal_strength="WEAK", data_quality_status="OK",
            calendar_status="UNKNOWN",
        )
    )
    db.commit()
    monkeypatch.setattr(opps, "latest_final_session", lambda session: day)
    payload = opps.current_payload(db, 5)
    assert payload["no_opportunity"] is True
    assert payload["items"] == []
    assert "مؤهل" in payload["no_opportunity_reason_ar"]


def test_history_without_rows_reports_no_opportunity(db):
    payload = opps.history_payload(db, date(1998, 12, 31), 10)
    assert payload["available"] is False
    assert payload["no_opportunity"] is True


def test_unsettled_session_is_never_evaluated(db):
    out = opps.evaluate_all(db, session_date=cairo_today(), horizons=(5,), persist=False)
    assert out["available"] is False
    assert "reason_ar" in out


def test_provisional_bars_are_invisible_to_prices_df(db):
    stock = _make_stock(db, "T23P")
    df = _frame(90)
    session = _store_frame(db, stock, df, status=CANDLE_PROVISIONAL)
    from app.services.market_data import prices_df

    assert prices_df(db, stock.id, final_only=True).empty
    assert not prices_df(db, stock.id, final_only=False).empty
    assert session == df["date"].iloc[-1]


# ---------------------------------------------------------------------------
# API contract
# ---------------------------------------------------------------------------
def test_api_endpoints_and_auth(client):
    assert client.get("/api/health").status_code == 200

    bad = client.get("/api/opportunities", params={"horizon": 7})
    assert bad.status_code == 400

    ok = client.get("/api/opportunities", params={"horizon": 5})
    assert ok.status_code == 200
    body = ok.json()
    assert body["horizon"] == 5
    assert "no_opportunity" in body

    hist = client.get("/api/opportunities/history", params={"date": "1998-12-31", "horizon": 5})
    assert hist.status_code == 200
    assert hist.json()["available"] is False

    missing = client.get("/api/opportunities/NOSUCHSYMBOL")
    assert missing.status_code == 404


def test_api_read_access_matches_existing_policy(client):
    # Opportunities are a read surface, so they follow the same policy as
    # GET /api/stocks: no key required for reads, writes still require one.
    assert client.get("/api/stocks", headers={"X-API-Key": ""}).status_code == 200
    assert client.get("/api/opportunities", headers={"X-API-Key": ""}).status_code == 200
    assert client.post("/api/admin/refresh", headers={"X-API-Key": ""}).status_code == 401
