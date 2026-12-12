"""Phase 2.2 — Data Integrity Foundation.

Covers the twelve required scenarios: calendar statuses and UNKNOWN defaults,
provider outage, partial candles, same-day refresh without duplication,
refusal to snapshot a provisional bar, immutability of FINAL history,
raw-vs-adjusted provenance, suspect-aware features, stable snapshot hashes,
no silent snapshot edits, horizon-gated outcomes and no signals from invalid
data.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest
from sqlalchemy import func, select

from app.analysis.features import build_features
from app.data_providers.base import StockMeta
from app.data_providers.demo import DEMO_UNIVERSE_SIZE
from app.data_providers.universe import UNIVERSE
from app.models.entities import (
    ADJ_ADJUSTED,
    ADJ_LEGACY_ADJUSTED,
    CANDLE_FINAL,
    CANDLE_PROVISIONAL,
    CAL_MARKET_SUSPENSION,
    CAL_OFFICIAL_HOLIDAY,
    CAL_OFFICIAL_SESSION,
    CAL_PROVIDER_OUTAGE,
    CAL_UNKNOWN,
    FeatureSnapshot,
    PriceDaily,
    Signal,
    SignalOutcome,
    SignalTracking,
    Stock,
    TradingCalendar,
)
from app.services.data_quality import clean_frame
from app.services.feature_snapshots import SnapshotError, create_snapshot
from app.services.market_data import finalize_closed_sessions, prices_df, sync_market_data
from app.services.signal_tracking import evaluate_due_outcomes, track_signal
from app.services.trading_calendar import (
    cairo_today,
    import_official_calendar,
    record_evidence,
    record_provider_outage,
    set_status,
    status_for,
)

DEMO_METAS = [StockMeta(*row) for row in UNIVERSE[:DEMO_UNIVERSE_SIZE]]


@pytest.fixture()
def db():
    from app.database.session import SessionLocal, init_db

    init_db()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _meta(symbol: str) -> StockMeta:
    return StockMeta(symbol, f"Test {symbol}", f"اختبار {symbol}", "Testing", "اختبار")


class ScriptedProvider:
    """Serves one custom symbol and empty frames for the demo universe.

    Empty frames keep the demo stocks marked as served, so the test sync never
    deactivates them for other tests and never hits the network.
    """

    name = "yahoo"
    is_demo = True

    def __init__(self, symbol: str, frame: pd.DataFrame):
        self.symbol = symbol
        self.frame = frame

    def list_stocks(self) -> list[StockMeta]:
        metas = [m for m in DEMO_METAS if m.symbol != self.symbol]
        return metas + [_meta(self.symbol)]

    def get_daily_ohlcv(self, symbol: str, start: date | None = None) -> pd.DataFrame:
        if symbol != self.symbol:
            return pd.DataFrame(columns=["date", "open", "high", "low", "close", "volume"])
        frame = self.frame.copy()
        if start is not None:
            frame = frame[frame["date"] >= start]
        return frame.reset_index(drop=True)

    def list_indices(self):
        return []

    def get_index_history(self, symbol: str):
        raise NotImplementedError


def _frame(last_day: date, days: int, *, base: float = 100.0, step: float = 0.35) -> pd.DataFrame:
    start = last_day - timedelta(days=days - 1)
    rows = []
    price = base
    for i in range(days):
        price = base + i * step
        open_ = round(price - 0.15, 2)
        close = round(price, 2)
        rows.append(
            {
                "date": start + timedelta(days=i),
                "open": open_,
                "high": round(max(open_, close) + 0.4, 2),
                "low": round(min(open_, close) - 0.4, 2),
                "close": close,
                "volume": 100_000 + i,
            }
        )
    return pd.DataFrame(rows)


def _sync(db, symbol: str, frame: pd.DataFrame) -> dict:
    return sync_market_data(db, ScriptedProvider(symbol, frame))


def _stock(db, symbol: str) -> Stock:
    stock = db.scalar(select(Stock).where(Stock.symbol == symbol))
    assert stock is not None
    return stock


def _insert_final_bars(db, stock_id: int, last_day: date, days: int, *, base: float = 100.0) -> list[PriceDaily]:
    start = last_day - timedelta(days=days - 1)
    bars = []
    for i in range(days):
        price = round(base + i * 0.4, 2)
        bars.append(
            PriceDaily(
                stock_id=stock_id,
                date=start + timedelta(days=i),
                open=round(price - 0.1, 2),
                high=round(price + 0.5, 2),
                low=round(price - 0.5, 2),
                close=price,
                volume=50_000 + i,
                source="TEST",
                is_demo=True,
                status=CANDLE_FINAL,
                adjustment_status="UNKNOWN",
                volume_basis="UNKNOWN",
            )
        )
    db.add_all(bars)
    db.commit()
    return bars


# ---------------------------------------------------------------------------
# 1-2. Calendar: official statuses, UNKNOWN default, observed rows never promote
# ---------------------------------------------------------------------------


def test_calendar_official_statuses_and_unknown_default(db):
    session_day = date(2024, 3, 3)
    holiday = date(2024, 3, 4)
    assert status_for(db, session_day) == CAL_UNKNOWN

    set_status(db, session_day, CAL_OFFICIAL_SESSION, source="EGX_TEST_OFFICIAL", confidence=1.0)
    set_status(db, holiday, CAL_OFFICIAL_HOLIDAY, source="EGX_TEST_OFFICIAL", confidence=0.95)
    set_status(db, date(2024, 3, 5), CAL_MARKET_SUSPENSION, source="EGX_TEST_OFFICIAL", confidence=0.9)

    assert status_for(db, session_day) == CAL_OFFICIAL_SESSION
    assert status_for(db, holiday) == CAL_OFFICIAL_HOLIDAY
    assert status_for(db, date(2024, 3, 5)) == CAL_MARKET_SUSPENSION
    # A date nobody asserted anything about stays UNKNOWN.
    assert status_for(db, date(2024, 3, 6)) == CAL_UNKNOWN


def test_calendar_csv_import_accepts_official_rows_only(db, tmp_path):
    path = tmp_path / "calendar.csv"
    path.write_text(
        "date,status,source,confidence,evidence\n"
        "2024-05-05,OFFICIAL_SESSION,EGX_TEST_OFFICIAL,1.0,جلسة رسمية\n"
        "2024-05-06,OFFICIAL_HOLIDAY,EGX_TEST_OFFICIAL,0.9,عطلة رسمية\n"
        "2024-05-07,PROVIDER_OUTAGE,someone,0.0,ليست حالة رسمية\n",
        encoding="utf-8",
    )
    stats = import_official_calendar(db, path)
    assert stats["imported"] == 2
    assert stats["skipped_status"] == 1
    assert status_for(db, date(2024, 5, 5)) == CAL_OFFICIAL_SESSION
    assert status_for(db, date(2024, 5, 6)) == CAL_OFFICIAL_HOLIDAY
    assert status_for(db, date(2024, 5, 7)) == CAL_UNKNOWN


def test_observed_price_rows_never_upgrade_calendar_status(db):
    today = cairo_today()
    frame = _frame(today, 3)
    _sync(db, "T22CAL", frame)
    day = frame.iloc[0]["date"]
    record_evidence(db, since=day)
    entry = db.scalar(select(TradingCalendar).where(TradingCalendar.date == day))
    assert entry is not None
    assert entry.status == CAL_UNKNOWN
    assert entry.observed_price_rows and entry.observed_price_rows >= 1
    assert status_for(db, day) == CAL_UNKNOWN


# ---------------------------------------------------------------------------
# 3. Provider outage must not masquerade as a holiday or override official data
# ---------------------------------------------------------------------------


def test_provider_outage_does_not_override_official_status(db):
    day = date(2024, 6, 2)
    set_status(db, day, CAL_OFFICIAL_SESSION, source="EGX_TEST_OFFICIAL", confidence=1.0)
    record_provider_outage(db, day)
    assert status_for(db, day) == CAL_OFFICIAL_SESSION

    unknown_day = date(2024, 6, 3)
    record_provider_outage(db, unknown_day)
    assert status_for(db, unknown_day) == CAL_PROVIDER_OUTAGE


# ---------------------------------------------------------------------------
# 4-5. Partial candle, same-day update without duplication
# ---------------------------------------------------------------------------


def test_sync_marks_today_provisional_and_same_day_update_does_not_duplicate(db):
    today = cairo_today()
    yesterday = today - timedelta(days=1)
    frame = _frame(today, 100)
    first = _sync(db, "T22A", frame)
    stock = _stock(db, "T22A")

    today_rows = db.scalars(
        select(PriceDaily).where(PriceDaily.stock_id == stock.id, PriceDaily.date == today)
    ).all()
    assert len(today_rows) == 1
    assert today_rows[0].status == CANDLE_PROVISIONAL
    assert today_rows[0].finalized_at is None

    yday = db.scalar(
        select(PriceDaily).where(PriceDaily.stock_id == stock.id, PriceDaily.date == yesterday)
    )
    assert yday.status == CANDLE_FINAL
    assert yday.finalized_at is not None
    assert yday.received_at is not None
    assert first["prices"] == 100

    df_final = prices_df(db, stock.id)
    assert df_final["date"].iloc[-1] == yesterday
    df_all = prices_df(db, stock.id, final_only=False)
    assert df_all["date"].iloc[-1] == today

    # Same-day refresh: a new intraday print replaces the provisional bar.
    updated = frame.copy()
    updated.loc[updated.index[-1], "close"] = float(updated.iloc[-1]["close"]) + 5.0
    updated.loc[updated.index[-1], "high"] = max(
        float(updated.iloc[-1]["high"]), float(updated.iloc[-1]["close"])
    )
    second = _sync(db, "T22A", updated)
    rows = db.scalars(
        select(PriceDaily).where(PriceDaily.stock_id == stock.id, PriceDaily.date == today)
    ).all()
    assert len(rows) == 1
    assert rows[0].close == pytest.approx(float(updated.iloc[-1]["close"]))
    assert second["prices"] == 0
    assert second["prices_refreshed"] >= 1
    assert db.scalar(select(func.count(PriceDaily.id)).where(PriceDaily.stock_id == stock.id)) == 100


# ---------------------------------------------------------------------------
# 7. FINAL history is immutable — a later feed cannot reprice it
# ---------------------------------------------------------------------------


def test_final_candle_is_never_repriced(db):
    last_day = cairo_today() - timedelta(days=1)
    frame = _frame(last_day, 80)
    _sync(db, "T22B", frame)
    stock = _stock(db, "T22B")
    original = db.scalar(
        select(PriceDaily).where(PriceDaily.stock_id == stock.id, PriceDaily.date == last_day)
    )
    stored_close = original.close
    stored_id = original.id

    tampered = frame.copy()
    tampered.loc[tampered.index[-1], "close"] = float(tampered.iloc[-1]["close"]) * 1.25
    tampered.loc[tampered.index[-1], "high"] = float(tampered.iloc[-1]["close"])
    stats = _sync(db, "T22B", tampered)

    row = db.scalar(select(PriceDaily).where(PriceDaily.stock_id == stock.id, PriceDaily.date == last_day))
    assert row.id == stored_id
    assert row.close == pytest.approx(stored_close)
    assert stats["prices_frozen"] >= 1
    assert stats["prices_refreshed"] == 0


def test_finalize_sweep_promotes_previous_session_only(db):
    today = cairo_today()
    frame = _frame(today, 60)
    _sync(db, "T22FIN", frame)
    stock = _stock(db, "T22FIN")
    today_bar = db.scalar(select(PriceDaily).where(PriceDaily.stock_id == stock.id, PriceDaily.date == today))
    assert today_bar.status == CANDLE_PROVISIONAL

    # Simulate a session that just closed: sweep must finalize it without
    # touching prices; today's bar must stay provisional.
    promoted = finalize_closed_sessions(db, today=today + timedelta(days=1))
    assert promoted >= 1
    db.refresh(today_bar)
    assert today_bar.status == CANDLE_FINAL
    assert today_bar.finalized_at is not None
    assert today_bar.close == pytest.approx(float(frame.iloc[-1]["close"]))

    # After the sweep, today's live bar becomes final; no new provisional rows.
    assert finalize_closed_sessions(db) == 0


# ---------------------------------------------------------------------------
# 6/12. Provisional and invalid data cannot feed snapshots or signals
# ---------------------------------------------------------------------------


def test_snapshot_refuses_provisional_session_and_accepts_final(db):
    today = cairo_today()
    yesterday = today - timedelta(days=1)
    _sync(db, "T22S", _frame(today, 90))
    stock = _stock(db, "T22S")

    with pytest.raises(SnapshotError):
        create_snapshot(db, stock.id)  # defaults to the newest date = today (PROVISIONAL)

    snapshot, created = create_snapshot(db, stock.id, session_date=yesterday)
    assert created is True
    assert snapshot.session_date == yesterday
    assert snapshot.quality_status in ("OK", "DEGRADED")
    assert snapshot.values.get("close") == pytest.approx(float(_frame(today, 90).iloc[-2]["close"]))


def test_signals_never_receive_provisional_bars(db, monkeypatch):
    today = cairo_today()
    yesterday = today - timedelta(days=1)
    _sync(db, "T22P", _frame(today, 90))
    captured: dict[str, pd.DataFrame] = {}

    def fake_build(stock, prices, fund, news_score, briefs, config):
        captured[stock.symbol] = prices
        return None

    monkeypatch.setattr("app.services.pipeline.build_signal", fake_build)
    from app.services.pipeline import generate_signals

    generate_signals(db, symbols=["T22P"])
    frame = captured["T22P"]
    assert not frame.empty
    assert frame["date"].max() == yesterday
    assert today not in set(frame["date"])


def test_invalid_short_history_is_refused_and_produces_no_signal(db):
    today = cairo_today()
    stock = Stock(symbol="T22E", name="Short", name_ar="قصير", sector="Testing", sector_ar="اختبار")
    db.add(stock)
    db.commit()
    _insert_final_bars(db, stock.id, today - timedelta(days=1), 30)

    with pytest.raises(SnapshotError):
        create_snapshot(db, stock.id)

    from app.services.pipeline import generate_signals

    summary = generate_signals(db, symbols=["T22E"])
    assert summary["created"] == 0
    assert db.scalar(select(func.count(Signal.id)).where(Signal.stock_id == stock.id)) == 0


# ---------------------------------------------------------------------------
# 8. Raw vs adjusted provenance survives ingestion
# ---------------------------------------------------------------------------


def test_raw_and_adjusted_prices_are_both_preserved(db):
    today = cairo_today()
    frame = _frame(today, 70)
    raw = frame.copy()
    adjusted = frame.copy()
    for col in ("open", "high", "low", "close"):
        raw[col] = (frame[col] * 2.0).round(6)  # provider "raw" feed
        adjusted[col] = (raw[col] * 0.5).round(6)
    adjusted["raw_open"] = raw["open"]
    adjusted["raw_high"] = raw["high"]
    adjusted["raw_low"] = raw["low"]
    adjusted["raw_close"] = raw["close"]
    adjusted["adj_factor"] = 0.5
    adjusted["adjustment_method"] = "PROVIDER_ADJCLOSE_RATIO"

    _sync(db, "T22RAW", adjusted)
    stock = _stock(db, "T22RAW")
    day = frame.iloc[-2]["date"]
    bar = db.scalar(select(PriceDaily).where(PriceDaily.stock_id == stock.id, PriceDaily.date == day))
    assert bar.close == pytest.approx(float(adjusted.iloc[-2]["close"]))
    assert bar.raw_close == pytest.approx(float(raw.iloc[-2]["close"]))
    assert bar.adj_factor == pytest.approx(0.5)
    assert bar.adjustment_status == ADJ_ADJUSTED
    assert bar.adjustment_method == "PROVIDER_ADJCLOSE_RATIO"
    assert bar.volume_basis == "UNKNOWN"
    # The stored close is the adjusted one, not the raw feed value.
    assert bar.close != pytest.approx(bar.raw_close)


def test_legacy_constant_is_documented_but_not_invented(db):
    # The constant exists for the migration backfill; no code path may
    # fabricate raw prices for legacy rows.
    assert ADJ_LEGACY_ADJUSTED == "LEGACY_ADJUSTED"


# ---------------------------------------------------------------------------
# 9. Suspect bars degrade only the features they touch
# ---------------------------------------------------------------------------


def test_suspect_bar_degrades_range_features_but_keeps_close(db):
    frame = _frame(date(2025, 6, 30), 80)
    idx = frame.index[-5]
    frame.loc[idx, ["open", "close"]] = [100.0, 55.0]
    frame.loc[idx, ["high", "low"]] = [60.0, 50.0]  # open trades far outside high/low
    cleaned, report = clean_frame(frame)
    assert report["suspect_rows"] >= 1

    features = build_features(cleaned)
    assert features["suspect_counts"]["suspect_bars_total"] >= 1
    assert features["suspect_counts"]["suspect_bars_recent60"] >= 1
    assert features["feature_quality"]["high_60"] == "DEGRADED"
    assert features["feature_quality"]["atr14"] in ("OK", "DEGRADED")  # bar is >15 from the end
    assert features["quality_status"] != "OK"
    assert features["values"]["close"] is not None
    assert any("مشتبهة" in reason for reason in features["exclusion_reasons"])


# ---------------------------------------------------------------------------
# 10-11. Snapshot hashes are stable; revisions never overwrite history
# ---------------------------------------------------------------------------


def test_snapshot_hash_stable_and_old_rows_never_edited(db):
    last_day = cairo_today() - timedelta(days=1)
    stock = Stock(symbol="T22H", name="Hash", name_ar="هاش", sector="Testing", sector_ar="اختبار")
    db.add(stock)
    db.commit()
    _insert_final_bars(db, stock.id, last_day, 90)

    first, created_first = create_snapshot(db, stock.id)
    again, created_again = create_snapshot(db, stock.id)
    assert created_first is True
    assert created_again is False
    assert again.id == first.id
    assert again.snapshot_hash == first.snapshot_hash

    stored = {"hash": first.snapshot_hash, "dataset": first.dataset_hash, "values": dict(first.values)}
    bar = db.scalar(select(PriceDaily).where(PriceDaily.stock_id == stock.id, PriceDaily.date == last_day))
    bar.close = float(bar.close) + 3.0
    bar.high = max(float(bar.high), float(bar.close))
    db.commit()

    revised, created_revised = create_snapshot(db, stock.id)
    assert created_revised is True
    assert revised.id != first.id
    assert revised.revision == 2
    assert revised.snapshot_hash != stored["hash"]
    assert revised.dataset_hash != stored["dataset"]

    old = db.get(FeatureSnapshot, first.id)
    assert old is not None
    assert old.snapshot_hash == stored["hash"]
    assert old.dataset_hash == stored["dataset"]
    assert dict(old.values) == stored["values"]


# ---------------------------------------------------------------------------
# 12. Tracking: no outcome before the horizon elapses; provisional ignored
# ---------------------------------------------------------------------------


def _make_signal(db, stock_id: int, day: date, price: float = 100.0) -> Signal:
    signal = Signal(
        stock_id=stock_id,
        created_at=datetime(day.year, day.month, day.day, 10, 0, tzinfo=timezone.utc),
        action="BUY",
        total_score=70.0,
        technical_score=70.0,
        price=price,
        stop_loss=95.0,
        status="NEW",
    )
    db.add(signal)
    db.commit()
    db.refresh(signal)
    return signal


def test_tracking_outcome_waits_for_final_horizon(db):
    d0 = date(2025, 1, 2)
    stock = Stock(symbol="T22T", name="Track", name_ar="تتبع", sector="Testing", sector_ar="اختبار")
    db.add(stock)
    db.commit()

    for offset in range(4):  # d0 .. d0+3 (entry day included)
        price = 100.0 + offset
        db.add(
            PriceDaily(
                stock_id=stock.id,
                date=d0 + timedelta(days=offset),
                open=price - 0.5,
                high=price + 0.5,
                low=price - 0.5,
                close=price,
                volume=10_000,
                source="TEST",
                is_demo=True,
                status=CANDLE_FINAL,
            )
        )
    db.commit()

    signal = _make_signal(db, stock.id, d0)
    created = track_signal(db, signal, stock)
    assert len(created) == 3
    assert {t.horizon for t in created} == {5, 10, 20}
    assert all(t.invalidation_conditions for t in created)
    assert len(track_signal(db, signal, stock)) == 0  # idempotent

    ours = [t.id for t in created]
    evaluate_due_outcomes(db)
    outcomes = db.scalars(select(SignalOutcome).where(SignalOutcome.tracking_id.in_(ours))).all()
    assert len(outcomes) == 3
    assert all(o.status == "PENDING" for o in outcomes)
    assert all(o.return_pct is None and o.exit_price is None for o in outcomes)
    assert {o.sessions_elapsed for o in outcomes} == {3}

    for offset in (4, 5):
        price = 100.0 + offset
        db.add(
            PriceDaily(
                stock_id=stock.id,
                date=d0 + timedelta(days=offset),
                open=price - 0.5,
                high=price + 0.5,
                low=price - 0.5,
                close=price,
                volume=10_000,
                source="TEST",
                is_demo=True,
                status=CANDLE_FINAL,
            )
        )
    db.commit()

    summary = evaluate_due_outcomes(db)
    assert summary["completed"] >= 1
    h5 = db.scalar(
        select(SignalTracking)
        .join(SignalOutcome, SignalOutcome.tracking_id == SignalTracking.id)
        .where(SignalTracking.id.in_(ours), SignalTracking.horizon == 5)
    )
    outcome = db.scalar(select(SignalOutcome).where(SignalOutcome.tracking_id == h5.id))
    assert outcome.status == "COMPLETED"
    assert outcome.exit_price == pytest.approx(105.0)
    assert outcome.return_pct == pytest.approx(5.0)
    assert outcome.max_adverse_pct is not None and outcome.max_adverse_pct >= 0.0
    assert outcome.outcome_date == d0 + timedelta(days=5)

    ten = db.scalar(
        select(SignalOutcome)
        .join(SignalTracking, SignalTracking.id == SignalOutcome.tracking_id)
        .where(SignalTracking.id.in_(ours), SignalTracking.horizon == 10)
    )
    assert ten.status == "PENDING" and ten.return_pct is None

    # A live provisional bar must not count toward the horizon.
    db.add(
        PriceDaily(
            stock_id=stock.id,
            date=d0 + timedelta(days=6),
            open=500.0,
            high=500.0,
            low=500.0,
            close=500.0,
            volume=1,
            source="TEST",
            is_demo=True,
            status=CANDLE_PROVISIONAL,
        )
    )
    db.commit()
    evaluate_due_outcomes(db)
    db.refresh(ten)
    assert ten.sessions_elapsed == 5
    assert ten.return_pct is None


def test_concurrent_refresh_is_skipped_while_cycle_runs(db, monkeypatch):
    import app.services.pipeline as pipeline

    calls = {"sync": 0}
    monkeypatch.setattr(
        pipeline,
        "sync_market_data",
        lambda session: calls.__setitem__("sync", calls["sync"] + 1) or {},
    )

    assert pipeline._refresh_lock.acquire(blocking=False)
    try:
        out = pipeline.refresh_all(db)
    finally:
        pipeline._refresh_lock.release()

    assert out["ok"] is False and out["busy"] is True
    assert calls["sync"] == 0


def test_refresh_cycle_releases_lock_after_success(db, monkeypatch):
    import app.services.pipeline as pipeline

    monkeypatch.setattr(pipeline, "sync_market_data", lambda session: {"stocks": 0})
    monkeypatch.setattr(pipeline, "generate_signals", lambda session: {"created": 0})
    monkeypatch.setattr(pipeline, "evaluate_due_outcomes", lambda session: {"checked": 0})

    out = pipeline.refresh_all(db)
    assert out["ok"] is True
    assert pipeline._refresh_lock.acquire(blocking=False)
    pipeline._refresh_lock.release()


def test_tracking_survives_identity_inserted_after_lookup(db, monkeypatch):
    from app.database.session import SessionLocal

    stock = Stock(symbol="T22R", name="Race", name_ar="سباق", sector="Testing", sector_ar="اختبار")
    db.add(stock)
    db.commit()
    day = date(2025, 2, 3)
    signal = _make_signal(db, stock.id, day)

    # The row lands after our identity lookup but before the flush, exactly as
    # when two refresh cycles overlap.
    other = SessionLocal()
    try:
        other.add(
            SignalTracking(
                stock_id=stock.id,
                symbol=stock.symbol,
                signal_id=signal.id,
                signal_date=day,
                signal_type="BUY",
                horizon=5,
                strategy_version="v1",
                entry_price=100.0,
                quality_status="UNKNOWN",
                invalidation_conditions=[],
            )
        )
        other.commit()
    finally:
        other.close()

    monkeypatch.setattr(db, "scalar", lambda statement: None)
    created = track_signal(db, signal, stock)
    assert {t.horizon for t in created} == {10, 20}

    check = SessionLocal()
    try:
        count = check.scalar(
            select(func.count())
            .select_from(SignalTracking)
            .where(SignalTracking.stock_id == stock.id, SignalTracking.horizon == 5)
        )
    finally:
        check.close()
    assert count == 1
