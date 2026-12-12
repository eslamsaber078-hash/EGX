"""Phase 2.4 — Prospective Forward Evaluation tests."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.analysis.opportunity_scoring import HORIZON_PROFILES, STRATEGY_VERSION
from app.models.entities import (
    CANDLE_FINAL,
    CANDLE_PROVISIONAL,
    FORWARD_COMPLETED,
    FORWARD_INVALID,
    FORWARD_PENDING,
    FORWARD_QUALITY_GAPPED_WINDOW,
    FORWARD_QUALITY_OK,
    FORWARD_QUALITY_SUSPECT_WINDOW,
    OpportunityForward,
    OpportunityScore,
    PriceDaily,
    Stock,
)
from app.services import forward_evaluation as fe
from app.services import pipeline


@pytest.fixture()
def db():
    from app.database.session import SessionLocal, init_db

    init_db()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _make_stock(db, symbol: str) -> Stock:
    existing = db.scalar(select(Stock).where(Stock.symbol == symbol))
    if existing is not None:
        return existing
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


def _add_bar(
    db,
    stock: Stock,
    day: date,
    close: float,
    *,
    open_: float | None = None,
    high: float | None = None,
    low: float | None = None,
    volume: int = 100_000,
    status: str = CANDLE_FINAL,
) -> PriceDaily:
    o = close if open_ is None else open_
    h = max(o, close) * 1.01 if high is None else high
    l = min(o, close) * 0.99 if low is None else low
    bar = PriceDaily(
        stock_id=stock.id,
        date=day,
        open=o,
        high=h,
        low=l,
        close=close,
        volume=volume,
        source="TEST",
        is_demo=False,
        status=status,
        received_at=datetime.now(timezone.utc),
        finalized_at=datetime.now(timezone.utc) if status == CANDLE_FINAL else None,
    )
    db.add(bar)
    db.commit()
    db.refresh(bar)
    return bar


def _add_score(
    db,
    stock: Stock,
    session_date: date,
    *,
    horizon: int = 5,
    score: float = 72.0,
    eligible: bool = True,
    listed: bool = True,
) -> OpportunityScore:
    row = OpportunityScore(
        stock_id=stock.id,
        symbol=stock.symbol,
        session_date=session_date,
        horizon=horizon,
        strategy_version=STRATEGY_VERSION,
        scoring_version="v1",
        feature_version="v1",
        eligible=eligible,
        listed=listed,
        exclusion_reasons=[],
        opportunity_score=score,
        signal_strength="STRONG" if score >= 70 else "MODERATE",
        data_quality_status="OK",
        calendar_status="UNKNOWN",
        features={},
        contributing_factors=[],
        warning_factors=[],
        invalidation_conditions=[],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _assert_no_probability_fields(node) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            low = str(key).lower()
            assert "probab" not in low, f"Unexpected probability field: {key}"
            assert "expected_return" not in low, f"Unexpected expected_return field: {key}"
            _assert_no_probability_fields(value)
    elif isinstance(node, list):
        for item in node:
            _assert_no_probability_fields(item)


def test_idempotent_tracking_and_frozen_score_metadata(db):
    eval_day = date(2024, 1, 2)
    s1 = _make_stock(db, "P24A")
    s2 = _make_stock(db, "P24B")
    sc1 = _add_score(db, s1, eval_day, horizon=5, score=78.5, eligible=True, listed=True)
    sc2 = _add_score(db, s2, eval_day, horizon=5, score=66.0, eligible=True, listed=True)

    first = fe.ensure_tracking(db, evaluation_date=eval_day)
    assert first["created"] == 2

    second = fe.ensure_tracking(db, evaluation_date=eval_day)
    assert second["created"] == 0
    assert second["candidates"] == 0

    f1 = db.scalar(select(OpportunityForward).where(OpportunityForward.opportunity_score_id == sc1.id))
    f2 = db.scalar(select(OpportunityForward).where(OpportunityForward.opportunity_score_id == sc2.id))
    assert f1 is not None and f2 is not None
    assert f1.rank == 1 and f2.rank == 2
    assert f1.outcome_status == FORWARD_PENDING
    assert f1.scoring_version == "v1"
    assert f1.strategy_version == STRATEGY_VERSION

    # Even if OpportunityScore is mutated later, frozen forward metadata stays unchanged.
    sc1.opportunity_score = 40.0
    sc1.listed = False
    db.commit()
    fe.ensure_tracking(db, evaluation_date=eval_day)
    db.refresh(f1)
    assert f1.opportunity_score == 78.5
    assert f1.listed is True
    assert f1.rank == 1


def test_session_counting_final_only_mae_mfe_and_immutability(db):
    eval_day = date(2024, 2, 1)
    stock = _make_stock(db, "P24C")
    _add_bar(db, stock, eval_day, 100.0)
    sc = _add_score(db, stock, eval_day, horizon=5, score=74.0)
    fe.ensure_tracking(db, evaluation_date=eval_day)
    fwd = db.scalar(select(OpportunityForward).where(OpportunityForward.opportunity_score_id == sc.id))

    # Add 3 FINAL sessions + 1 PROVISIONAL session (must be invisible to forward evaluation)
    d1 = date(2024, 2, 4)
    d2 = date(2024, 2, 5)
    d3 = date(2024, 2, 6)
    d4 = date(2024, 2, 7)
    d5 = date(2024, 2, 8)
    d6 = date(2024, 2, 11)
    _add_bar(db, stock, d1, 100.0)  # entry (session 1)
    _add_bar(db, stock, d2, 95.0)   # -5% MAE
    _add_bar(db, stock, d3, 112.0)  # +12% MFE
    _add_bar(db, stock, d4, 105.0, status=CANDLE_PROVISIONAL)

    res_wait = fe.evaluate_pending(db, sessions=[eval_day, d1, d2, d3])
    assert res_wait["waiting"] >= 1
    db.refresh(fwd)
    assert fwd.outcome_status == FORWARD_PENDING
    assert fwd.sessions_elapsed == 3
    assert fwd.entry_price is None

    # Now finalize d4, add d5 (exit = session 5), and extra d6 (after horizon)
    bar_d4 = db.scalar(select(PriceDaily).where(PriceDaily.stock_id == stock.id, PriceDaily.date == d4))
    bar_d4.status = CANDLE_FINAL
    bar_d4.finalized_at = datetime.now(timezone.utc)
    db.commit()
    _add_bar(db, stock, d5, 110.0)
    _add_bar(db, stock, d6, 150.0)

    res_done = fe.evaluate_pending(db, sessions=[eval_day, d1, d2, d3, d4, d5, d6])
    assert res_done["completed"] >= 1
    db.refresh(fwd)
    assert fwd.outcome_status == FORWARD_COMPLETED
    assert fwd.sessions_elapsed == 5  # Strictly capped to evaluation window, not 6
    assert fwd.entry_date == d1
    assert fwd.entry_price == pytest.approx(100.0)
    assert fwd.exit_date == d5
    assert fwd.exit_price == pytest.approx(110.0)
    assert fwd.forward_return_pct == pytest.approx(10.0)
    assert fwd.max_adverse_pct == pytest.approx(-5.0)
    assert fwd.max_favorable_pct == pytest.approx(12.0)
    assert fwd.data_quality == FORWARD_QUALITY_OK
    assert fwd.locked_at is not None

    # Mutating underlying price afterwards and re-running must NEVER alter terminal row
    locked_before = fwd.locked_at
    bar_d5 = db.scalar(select(PriceDaily).where(PriceDaily.stock_id == stock.id, PriceDaily.date == d5))
    bar_d5.close = 50.0
    db.commit()
    fe.evaluate_pending(db, sessions=[eval_day, d1, d2, d3, d4, d5, d6])
    db.refresh(fwd)
    assert fwd.exit_price == pytest.approx(110.0)
    assert fwd.forward_return_pct == pytest.approx(10.0)
    assert fwd.locked_at == locked_before


def test_missing_entry_and_exit_bars_mark_invalid_and_lock(db):
    eval_day = date(2024, 3, 3)
    s_miss_entry = _make_stock(db, "P24ME")
    s_miss_exit = _make_stock(db, "P24MX")
    sc_entry = _add_score(db, s_miss_entry, eval_day, horizon=5, score=70.0)
    sc_exit = _add_score(db, s_miss_exit, eval_day, horizon=5, score=70.0)
    fe.ensure_tracking(db, evaluation_date=eval_day)

    sessions = [eval_day + timedelta(days=i) for i in range(1, 6)]
    # Missing entry on s_miss_entry (only session 5 exists)
    _add_bar(db, s_miss_entry, sessions[-1], 50.0)
    # Missing exit on s_miss_exit (only session 1 exists)
    _add_bar(db, s_miss_exit, sessions[0], 50.0)

    res = fe.evaluate_pending(db, sessions=[eval_day, *sessions])
    assert res["invalid"] >= 2

    f_entry = db.scalar(select(OpportunityForward).where(OpportunityForward.opportunity_score_id == sc_entry.id))
    f_exit = db.scalar(select(OpportunityForward).where(OpportunityForward.opportunity_score_id == sc_exit.id))
    assert f_entry.outcome_status == FORWARD_INVALID and f_entry.locked_at is not None
    assert "الدخول" in f_entry.reason_ar
    assert f_exit.outcome_status == FORWARD_INVALID and f_exit.locked_at is not None
    assert "الخروج" in f_exit.reason_ar

    # Adding the missing bar later must NOT revive or change INVALID terminal rows
    _add_bar(db, s_miss_entry, sessions[0], 45.0)
    fe.evaluate_pending(db, sessions=[eval_day, *sessions])
    db.refresh(f_entry)
    assert f_entry.outcome_status == FORWARD_INVALID
    assert f_entry.entry_price is None


def test_suspect_candles_and_gapped_windows(db):
    eval_day = date(2024, 4, 1)
    sessions = [date(2024, 4, i) for i in range(2, 7)]  # 5 sessions

    # 1) Suspect entry bar -> INVALID
    s_susp_entry = _make_stock(db, "P24SE")
    sc_se = _add_score(db, s_susp_entry, eval_day, horizon=5, score=70.0)
    _add_bar(db, s_susp_entry, sessions[0], 10.0, open_=10.0, high=25.0, low=10.0)  # span > 100% -> suspect
    _add_bar(db, s_susp_entry, sessions[-1], 11.0)

    # 2) Suspect interior bar -> COMPLETED with FINAL_SUSPECT_WINDOW and null MAE/MFE
    s_susp_mid = _make_stock(db, "P24SM")
    sc_sm = _add_score(db, s_susp_mid, eval_day, horizon=5, score=71.0)
    _add_bar(db, s_susp_mid, sessions[0], 10.0)
    _add_bar(db, s_susp_mid, sessions[1], 11.0)
    _add_bar(db, s_susp_mid, sessions[2], 12.0, open_=12.0, high=30.0, low=12.0)  # suspect interior
    _add_bar(db, s_susp_mid, sessions[3], 11.5)
    _add_bar(db, s_susp_mid, sessions[4], 12.0)

    # 3) Gapped interior window (missing sessions[2]) -> COMPLETED with FINAL_GAPPED_WINDOW and null MAE/MFE
    s_gap = _make_stock(db, "P24GW")
    sc_gw = _add_score(db, s_gap, eval_day, horizon=5, score=72.0)
    for idx in (0, 1, 3, 4):
        _add_bar(db, s_gap, sessions[idx], 20.0 + idx)

    fe.ensure_tracking(db, evaluation_date=eval_day)
    fe.evaluate_pending(db, sessions=[eval_day, *sessions])

    f_se = db.scalar(select(OpportunityForward).where(OpportunityForward.opportunity_score_id == sc_se.id))
    f_sm = db.scalar(select(OpportunityForward).where(OpportunityForward.opportunity_score_id == sc_sm.id))
    f_gw = db.scalar(select(OpportunityForward).where(OpportunityForward.opportunity_score_id == sc_gw.id))

    assert f_se.outcome_status == FORWARD_INVALID
    assert "مشتبهة" in f_se.reason_ar

    assert f_sm.outcome_status == FORWARD_COMPLETED
    assert f_sm.data_quality == FORWARD_QUALITY_SUSPECT_WINDOW
    assert f_sm.forward_return_pct == pytest.approx(20.0)
    assert f_sm.max_adverse_pct is None and f_sm.max_favorable_pct is None

    assert f_gw.outcome_status == FORWARD_COMPLETED
    assert f_gw.data_quality == FORWARD_QUALITY_GAPPED_WINDOW
    assert f_gw.forward_return_pct == pytest.approx((24.0 / 20.0 - 1.0) * 100.0, rel=1e-4)
    assert f_gw.max_adverse_pct is None and f_gw.max_favorable_pct is None


def test_ranking_filters_and_report_coverage(db):
    eval_day = date(2024, 5, 2)
    s_listed = _make_stock(db, "P24L1")
    s_below = _make_stock(db, "P24BL")
    s_inelig = _make_stock(db, "P24IN")

    _add_score(db, s_listed, eval_day, horizon=5, score=75.0, eligible=True, listed=True)
    _add_score(db, s_below, eval_day, horizon=5, score=55.0, eligible=True, listed=False)
    _add_score(db, s_inelig, eval_day, horizon=5, score=82.0, eligible=False, listed=False)
    fe.ensure_tracking(db, evaluation_date=eval_day)

    sessions = [date(2024, 5, i) for i in range(3, 8)]
    for st in (s_listed, s_below, s_inelig):
        _add_bar(db, st, sessions[0], 10.0)
        for d in sessions[1:-1]:
            _add_bar(db, st, d, 10.5)
        _add_bar(db, st, sessions[-1], 11.0)
    fe.evaluate_pending(db, sessions=[eval_day, *sessions])

    ranking = fe.ranking_payload(db, 5, evaluation_date=eval_day)
    assert ranking["horizon_label_ar"] == HORIZON_PROFILES[5]["label_ar"]
    assert ranking["count"] == 1
    assert [i["symbol"] for i in ranking["items"]] == ["P24L1"]
    assert all(i["eligible"] and i["listed"] and i["rank"] is not None for i in ranking["items"])

    report = fe.forward_report(db, 5)
    assert report["horizon_label_ar"] == HORIZON_PROFILES[5]["label_ar"]
    # Research report retains below-min eligible records in comparisons and buckets
    comp_map = {c["key"]: c for c in report["comparisons"]}
    assert comp_map["below_min"]["sample_size"] >= 1
    assert comp_map["eligible"]["sample_size"] >= 2
    _assert_no_probability_fields(report)
    _assert_no_probability_fields(ranking)


def test_spearman_threshold_and_tie_handling():
    small = [
        OpportunityForward(opportunity_score=float(50 + i), forward_return_pct=float(i))
        for i in range(fe.MIN_CORRELATION_SAMPLE - 1)
    ]
    withheld = fe.spearman(small)
    assert withheld["available"] is False
    assert withheld["sample_size"] == fe.MIN_CORRELATION_SAMPLE - 1

    # Exactly 30 samples with ties in both scores and returns -> positive rank correlation
    tied = []
    for i in range(fe.MIN_CORRELATION_SAMPLE):
        score_val = float(50 + (i // 3) * 4)
        ret_val = float((i // 3) * 1.5)
        tied.append(OpportunityForward(opportunity_score=score_val, forward_return_pct=ret_val))
    res = fe.spearman(tied)
    assert res["available"] is True
    assert res["sample_size"] == fe.MIN_CORRELATION_SAMPLE
    assert res["rho"] == pytest.approx(1.0, abs=1e-4)


def test_pipeline_failure_isolation_and_no_score_mutation(db, monkeypatch):
    # Ensure baseline demo data + Phase 2.3 scores exist
    pipeline.sync_market_data(db)
    before_scores = {
        (r.stock_id, r.session_date, r.horizon, r.strategy_version): r.opportunity_score
        for r in db.scalars(select(OpportunityScore)).all()
    }

    def boom(_db):
        raise RuntimeError("simulated forward evaluation crash")

    monkeypatch.setattr(pipeline, "run_forward_evaluation", boom)
    monkeypatch.setattr(pipeline, "sync_market_data", lambda _db: {"skipped": True})
    monkeypatch.setattr(pipeline, "generate_signals", lambda _db: {"created": 0})
    monkeypatch.setattr(pipeline, "evaluate_due_outcomes", lambda _db: {"checked": 0})
    monkeypatch.setattr(pipeline, "evaluate_opportunities", lambda _db: {"available": True})

    out = pipeline.refresh_all(db)
    assert out["ok"] is True
    assert out["forward_evaluation"]["available"] is False
    assert "simulated forward evaluation crash" in out["forward_evaluation"]["error"]

    after_scores = {
        (r.stock_id, r.session_date, r.horizon, r.strategy_version): r.opportunity_score
        for r in db.scalars(select(OpportunityScore)).all()
    }
    assert after_scores == before_scores


def test_forward_api_contracts_and_auth(seeded_client):
    # Ensure forward evaluation ran against seeded data
    r_refresh = seeded_client.post("/api/admin/refresh")
    assert r_refresh.status_code == 200, r_refresh.text
    body_refresh = r_refresh.json()
    assert "forward_evaluation" in body_refresh["result"]
    assert body_refresh["result"]["forward_evaluation"]["available"] is True

    # Read endpoints follow existing public-read policy (no key required)
    r_status = seeded_client.get("/api/opportunities/forward/status", headers={"X-API-Key": ""})
    assert r_status.status_code == 200
    status_json = r_status.json()
    assert status_json["mode"] == "PROSPECTIVE"
    assert status_json["historical_exploratory"]["available"] is False
    _assert_no_probability_fields(status_json)

    r_report = seeded_client.get("/api/opportunities/forward/report", params={"horizon": 5})
    assert r_report.status_code == 200
    report_json = r_report.json()
    assert report_json["horizon"] == 5
    assert report_json["horizon_label_ar"] == HORIZON_PROFILES[5]["label_ar"]
    assert report_json["benchmark"]["available"] is False
    _assert_no_probability_fields(report_json)

    r_rank = seeded_client.get("/api/opportunities/forward/ranking", params={"horizon": 10})
    assert r_rank.status_code == 200
    rank_json = r_rank.json()
    assert rank_json["horizon"] == 10
    assert rank_json["horizon_label_ar"] == HORIZON_PROFILES[10]["label_ar"]
    assert all(item["listed"] and item["eligible"] for item in rank_json["items"])
    _assert_no_probability_fields(rank_json)

    # Symbol endpoint does not conflict with /api/opportunities/{symbol}
    r_sym = seeded_client.get("/api/opportunities/forward/COMI")
    assert r_sym.status_code == 200
    assert r_sym.json()["symbol"] == "COMI"
    _assert_no_probability_fields(r_sym.json())

    # Validation errors & missing symbols
    assert seeded_client.get("/api/opportunities/forward/report", params={"horizon": 7}).status_code == 400
    assert seeded_client.get("/api/opportunities/forward/ranking", params={"horizon": 99}).status_code == 400
    assert seeded_client.get("/api/opportunities/forward/NOSUCHSYMBOL").status_code == 404
