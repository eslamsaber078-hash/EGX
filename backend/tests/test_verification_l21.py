"""Phase L2.1 verification-correctness tests.

These cover the mandatory cases: session-aligned previous-close comparison,
derived previous-close parity, missing/invalid inputs, staleness, unknown
alignment, adjustment-basis mismatch, unavailable secondary provider,
PROVISIONAL exclusion, index-date guarding, research-vs-execution separation
and bounded HTTP 429 handling.

Write-path tests use an isolated in-memory SQLite database so they never touch
the shared test database.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models.entities import (
    ADJ_ADJUSTED,
    ADJ_RAW,
    CANDLE_FINAL,
    CANDLE_PROVISIONAL,
    Base,
    IndexDaily,
    PriceDaily,
    Stock,
)
from app.services import tv_feed
from app.services.market_data import _secondary_feed
from app.services.trading_calendar import cairo_today
from app.services.verification import (
    BASIS_UNKNOWN,
    INVALID_DATA,
    MISMATCH,
    SESSION_UNALIGNED,
    STALE,
    UNAVAILABLE,
    VERIFIED,
    derive_previous_close,
    evaluate_verification,
    resolve_index_write_date,
)

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def _verify(**overrides):
    base = dict(
        primary_date=date(2026, 12, 10),
        primary_status=CANDLE_FINAL,
        primary_close=105.0,
        primary_raw_close=105.0,
        primary_adj_factor=1.0,
        primary_adjustment_status=ADJ_RAW,
        secondary_previous_close=105.0,
        secondary_session_date=date(2026, 12, 13),
        secondary_update_time=NOW - timedelta(minutes=5),
        observed_at=NOW,
    )
    base.update(overrides)
    return evaluate_verification(**base)


# 1. Previous-session close must be compared to the current-session quote's
#    derived previous close - never today's live quote against yesterday's FINAL.
def test_prev_close_reference_verifies_when_session_is_ahead():
    # Secondary live close 110 with change_abs 5 -> derived previous close 105.
    prev = derive_previous_close(110.0, 5.0)
    assert prev == 105.0
    result = _verify(secondary_previous_close=prev, secondary_session_date=date(2026, 12, 13))
    assert result["state"] == VERIFIED
    assert result["execution_eligible"] is True
    assert result["deviation_pct"] == 0.0

    # The naive "today's close vs yesterday's FINAL" comparison would be a
    # ~4.76% false mismatch; the aligned comparison above avoids it entirely.
    naive = abs(110.0 / 105.0 - 1.0) * 100
    assert naive > 4.0


def test_today_quote_is_not_compared_against_same_session_final():
    # A quote stamped with the primary's own session date is unaligned.
    result = _verify(secondary_session_date=date(2026, 12, 10))
    assert result["state"] == SESSION_UNALIGNED
    assert result["execution_eligible"] is False


# 2. Derived previous-close parity with the primary FINAL close.
def test_derived_previous_close_parity_matches_final_close():
    primary_final = 50_725.2
    derived_prev = derive_previous_close(50_900.0, 174.8)
    assert derived_prev == pytest.approx(primary_final, rel=0, abs=1e-6)
    result = _verify(
        primary_close=primary_final,
        primary_raw_close=primary_final,
        secondary_previous_close=derived_prev,
    )
    assert result["state"] == VERIFIED


# 3. A missing change_abs yields no reference (no fabricated previous close).
def test_missing_change_abs_gives_no_previous_close():
    assert derive_previous_close(100.0, None) is None
    result = _verify(secondary_previous_close=None)
    assert result["state"] == UNAVAILABLE
    assert result["reason"] == "no_secondary_previous_close"
    assert result["execution_eligible"] is False


# 4. Invalid / non-finite prices never verify.
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1.0, 0.0])
def test_non_finite_or_non_positive_prices_are_invalid(bad):
    # A close must be finite and positive to derive a previous close.
    assert derive_previous_close(bad, 5.0) is None
    # A previous close that is non-finite or non-positive is rejected.
    result = _verify(secondary_previous_close=bad)
    assert result["state"] == INVALID_DATA
    assert result["execution_eligible"] is False


@pytest.mark.parametrize("bad_change", [float("nan"), float("inf"), None])
def test_invalid_change_abs_gives_no_previous_close(bad_change):
    assert derive_previous_close(100.0, bad_change) is None
    # A missing/invalid change_abs surfaces as UNAVAILABLE, not a bad compare.
    assert _verify(secondary_previous_close=None)["state"] == UNAVAILABLE


def test_non_finite_primary_close_is_invalid():
    result = _verify(primary_close=float("nan"), primary_raw_close=float("nan"))
    assert result["state"] == INVALID_DATA


# 5. A stale delivery timestamp blocks verification.
def test_stale_update_time_blocks_verification():
    result = _verify(secondary_update_time=NOW - timedelta(hours=6))
    assert result["state"] == STALE
    assert result["execution_eligible"] is False
    assert result["update_age_minutes"] >= 360.0


def test_implausibly_future_update_time_is_invalid():
    result = _verify(secondary_update_time=NOW + timedelta(hours=1))
    assert result["state"] == INVALID_DATA
    assert result["reason"] == "update_time_in_future"


# 6. Unknown session alignment is never silently treated as verified.
def test_unknown_session_alignment_blocks():
    assert _verify(secondary_session_date=None)["state"] == SESSION_UNALIGNED
    assert _verify(primary_date=None)["state"] == SESSION_UNALIGNED
    # A gap that is too large is also unaligned rather than "possibly verified".
    result = _verify(secondary_session_date=date(2027, 1, 20))
    assert result["state"] == SESSION_UNALIGNED
    assert result["reason"] == "session_gap_too_large"


# 7. Adjustment-basis mismatch => BASIS_UNKNOWN, never a random comparison.
def test_adjustment_basis_mismatch_is_flagged():
    result = _verify(
        primary_raw_close=None,
        primary_adj_factor=0.82,
        primary_adjustment_status=ADJ_ADJUSTED,
    )
    assert result["state"] == BASIS_UNKNOWN
    assert result["execution_eligible"] is False

    # adj_factor == 1.0 means adjusted equals raw, so a comparison is allowed.
    equivalent = _verify(
        primary_raw_close=None,
        primary_adj_factor=1.0,
        primary_adjustment_status=ADJ_ADJUSTED,
    )
    assert equivalent["state"] == VERIFIED
    assert equivalent["basis"] == "ADJUSTED_EQUIVALENT"


def test_explicit_mismatch_is_reported():
    result = _verify(secondary_previous_close=90.0)
    assert result["state"] == MISMATCH
    assert result["ok"] is False
    assert result["deviation_pct"] == pytest.approx(16.6667, abs=1e-3)


# --- Isolated write-path fixtures -------------------------------------------


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _stock(db, symbol="COMI") -> Stock:
    stock = Stock(
        symbol=symbol,
        name="Commercial International Bank",
        name_ar="البنك التجاري الدولي",
        sector="Banks",
        sector_ar="بنوك",
    )
    db.add(stock)
    db.commit()
    db.refresh(stock)
    return stock


def _price(db, stock, *, day, close, status):
    db.add(
        PriceDaily(
            stock_id=stock.id,
            date=day,
            open=close,
            high=close,
            low=close,
            close=close,
            volume=1000,
            status=status,
            raw_close=close,
            adj_factor=1.0,
            adjustment_status=ADJ_RAW,
        )
    )
    db.commit()


# 8. Secondary provider unavailable -> fail closed, not fail open.
def test_secondary_provider_unavailable_fails_closed(db_session, monkeypatch):
    stock = _stock(db_session)
    _price(db_session, stock, day=cairo_today() - timedelta(days=1), close=100.0, status=CANDLE_FINAL)

    def boom(_symbols):
        raise httpx.ConnectError("provider down")

    monkeypatch.setattr(tv_feed, "fetch_stock_snapshot", boom)
    stats = {"fundamentals": 0}
    _secondary_feed(db_session, [stock], stats)

    report = stats["verification"]
    assert report["available"] is False
    assert report["verified"] == 0

    from app.services.config_store import get_setting

    stored = get_setting(db_session, "tv_stock_verification", {})
    assert stored["available"] is False
    assert stored["symbols"]["COMI"]["state"] == UNAVAILABLE


# 9. PROVISIONAL primary candle is never used for verification.
def test_provisional_primary_is_excluded(db_session, monkeypatch):
    stock = _stock(db_session)
    today = cairo_today()
    _price(db_session, stock, day=today - timedelta(days=1), close=100.0, status=CANDLE_FINAL)
    _price(db_session, stock, day=today, close=999.0, status=CANDLE_PROVISIONAL)

    now_epoch = datetime.now(timezone.utc).timestamp()
    monkeypatch.setattr(
        tv_feed,
        "fetch_stock_snapshot",
        lambda _symbols: {
            "COMI": {
                "close": 101.0,
                "change_abs": 1.0,  # derived previous close = 100.0
                "previous_close": 100.0,
                "time": now_epoch,
                "update_time": now_epoch,
                "update_mode": "delayed_streaming_900",
                "current_session": "REGULAR",
                "exchange": "EGX",
                "currency": "EGP",
            }
        },
    )
    monkeypatch.setattr(tv_feed, "fetch_indices", lambda: {})

    stats = {"fundamentals": 0}
    _secondary_feed(db_session, [stock], stats)

    entry = get_stored_symbol(db_session, "COMI")
    assert entry["state"] == VERIFIED
    # The FINAL candle (yesterday) was compared, not today's PROVISIONAL bar.
    assert entry["primary_date"] == (today - timedelta(days=1)).isoformat()

    # The PROVISIONAL row is untouched: no overwrite of candles.
    provisional = db_session.scalar(
        select(PriceDaily).where(
            PriceDaily.stock_id == stock.id,
            PriceDaily.date == today,
        )
    )
    assert provisional.status == CANDLE_PROVISIONAL
    assert provisional.close == 999.0


def get_stored_symbol(db, symbol):
    from app.services.config_store import get_setting

    return get_setting(db, "tv_stock_verification", {})["symbols"][symbol]


# 10. A live current-session index must never be written under a past date.
def test_index_write_date_guard():
    today = date(2026, 12, 13)
    assert resolve_index_write_date(index_session_date=today, today=today) is None
    assert resolve_index_write_date(index_session_date=today + timedelta(days=1), today=today) is None
    assert resolve_index_write_date(index_session_date=today - timedelta(days=1), today=today) == (
        today - timedelta(days=1)
    )
    assert resolve_index_write_date(index_session_date=None, today=today) is None


def test_live_index_observation_is_not_persisted(db_session, monkeypatch):
    stock = _stock(db_session)
    now_epoch = datetime.now(timezone.utc).timestamp()
    monkeypatch.setattr(tv_feed, "fetch_stock_snapshot", lambda _symbols: {})
    monkeypatch.setattr(
        tv_feed,
        "fetch_indices",
        lambda: {
            "EGX30": {
                "close": 51_000.0,
                "change_pct": 0.5,
                "time": now_epoch,
                "update_time": now_epoch,
            }
        },
    )

    stats = {"fundamentals": 0, "indices": 0}
    _secondary_feed(db_session, [stock], stats)

    assert stats["indices"] == 0
    assert db_session.scalar(select(IndexDaily)) is None


# 11. Research signal is preserved while execution is blocked.
def test_research_signal_preserved_while_execution_blocked():
    from types import SimpleNamespace

    from app.services.freshness import ACTIVE, signal_state
    from app.services.pipeline import _apply_execution_gate

    sig = SimpleNamespace(
        action="BUY",
        status="NEW",
        data_freshness="حديث",
        created_at=NOW,
    )
    state = signal_state(
        sig,
        reference_date=date(2026, 12, 13),
        verification_state=UNAVAILABLE,
    )
    assert state["state"] == ACTIVE
    assert state["research_actionable"] is True
    assert state["execution_eligible"] is False
    assert state["actionable"] is False

    payload = {"action": "BUY", "entry_low": 1.0, "entry_high": 1.1, "risks": []}
    _apply_execution_gate(payload, UNAVAILABLE)
    # No artificial HOLD: the research action and levels are kept intact.
    assert payload["action"] == "BUY"
    assert payload["entry_low"] == 1.0
    assert payload["execution_eligible"] is False
    assert payload["verification_state"] == UNAVAILABLE
    assert "صلاحية التنفيذ" in payload["risks"][0]


# 12. Bounded HTTP 429 handling honours Retry-After without bypassing limits.
class _FakeResponse:
    def __init__(self, status, payload=None, headers=None):
        self.status_code = status
        self._payload = payload or {}
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=httpx.Request("POST", tv_feed.SCAN_URL),
                response=httpx.Response(self.status_code),
            )

    def json(self):
        return self._payload


def test_http_429_is_retried_with_bounded_retry_after(monkeypatch):
    calls = []
    sleeps = []

    def fake_post(*_args, **_kwargs):
        calls.append(1)
        if len(calls) == 1:
            return _FakeResponse(429, headers={"Retry-After": "60"})
        return _FakeResponse(200, payload={"data": [{"s": "EGX:COMI", "d": [1.0]}]})

    monkeypatch.setattr(tv_feed.httpx, "post", fake_post)
    monkeypatch.setattr(tv_feed.time, "sleep", lambda seconds: sleeps.append(seconds))

    rows = tv_feed._scan(["EGX:COMI"], ["close"])
    assert len(calls) == 2
    assert rows[0]["ticker"] == "EGX:COMI"
    # Retry-After 60 is capped to MAX_RETRY_DELAY, never obeyed unboundedly.
    assert sleeps == [tv_feed.MAX_RETRY_DELAY]


def test_http_429_retries_are_bounded(monkeypatch):
    calls = []
    sleeps = []

    def always_429(*_args, **_kwargs):
        calls.append(1)
        return _FakeResponse(429, headers={"Retry-After": "1"})

    monkeypatch.setattr(tv_feed.httpx, "post", always_429)
    monkeypatch.setattr(tv_feed.time, "sleep", lambda seconds: sleeps.append(seconds))

    with pytest.raises(httpx.HTTPStatusError):
        tv_feed._scan(["EGX:COMI"], ["close"])

    # Initial attempt + MAX_RETRIES retries, then a hard failure (no bypass).
    assert len(calls) == tv_feed.MAX_RETRIES + 1
    assert len(sleeps) == tv_feed.MAX_RETRIES
