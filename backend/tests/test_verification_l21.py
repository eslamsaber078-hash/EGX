"""Phase L2.1 verification-correctness tests + final safety corrections.

These cover session-aligned previous-close comparison, derived previous-close
parity, missing/invalid inputs, staleness, verified-only session alignment,
adjustment-basis mismatch, unavailable secondary provider, PROVISIONAL
exclusion, index-date guarding, consumption-time revalidation, research vs
execution separation and full ``Retry-After`` handling.

Write-path tests use an isolated in-memory SQLite database so they never touch
the shared test database.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models.entities import (
    ADJ_ADJUSTED,
    ADJ_LEGACY_ADJUSTED,
    ADJ_RAW,
    CAL_OFFICIAL_SESSION,
    CAL_UNKNOWN,
    CANDLE_FINAL,
    CANDLE_PROVISIONAL,
    Base,
    IndexDaily,
    PriceDaily,
    Stock,
    TradingCalendar,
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
    consumption_state,
    derive_previous_close,
    evaluate_verification,
    resolve_index_write_date,
)

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
PRIMARY_DAY = date(2026, 12, 10)  # Thursday
SECONDARY_DAY = date(2026, 12, 13)  # Sunday
SESSIONS = frozenset({PRIMARY_DAY, SECONDARY_DAY})


def _verify(**overrides):
    base = dict(
        primary_date=PRIMARY_DAY,
        primary_status=CANDLE_FINAL,
        primary_close=105.0,
        primary_raw_close=105.0,
        primary_adj_factor=1.0,
        primary_adjustment_status=ADJ_RAW,
        secondary_previous_close=105.0,
        secondary_session_date=SECONDARY_DAY,
        secondary_update_time=NOW - timedelta(minutes=5),
        observed_at=NOW,
        verified_sessions=SESSIONS,
    )
    base.update(overrides)
    return evaluate_verification(**base)


# 1. Previous-session close must be compared to the current-session quote's
#    derived previous close - never today's live quote against yesterday's FINAL.
def test_prev_close_reference_verifies_when_session_is_verified():
    # Secondary live close 110 with change_abs 5 -> derived previous close 105.
    prev = derive_previous_close(110.0, 5.0)
    assert prev == 105.0
    result = _verify(secondary_previous_close=prev)
    assert result["state"] == VERIFIED
    assert result["reference_verified"] is True
    assert result["session_alignment_verified"] is True
    assert result["session_alignment_basis"] == "VERIFIED_SESSION_CALENDAR"
    assert result["deviation_pct"] == 0.0

    # The naive "today's close vs yesterday's FINAL" comparison would be a
    # ~4.76% false mismatch; the aligned comparison above avoids it entirely.
    naive = abs(110.0 / 105.0 - 1.0) * 100
    assert naive > 4.0


def test_today_quote_is_not_compared_against_same_session_final():
    # A quote stamped with the primary's own session date is unaligned.
    result = _verify(secondary_session_date=PRIMARY_DAY)
    assert result["state"] == SESSION_UNALIGNED
    assert result["reference_verified"] is False


# 1b. A small calendar gap is NOT evidence of session alignment.
def test_small_calendar_gap_without_verified_sessions_is_unaligned():
    result = _verify(secondary_session_date=date(2026, 12, 15), verified_sessions=())
    assert result["state"] == SESSION_UNALIGNED
    assert result["reason"] == "session_calendar_unverified"
    assert result["session_alignment_verified"] is False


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
    assert result["reference_verified"] is False


# 4. Invalid / non-finite prices never verify.
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1.0, 0.0])
def test_non_finite_or_non_positive_prices_are_invalid(bad):
    # A close must be finite and positive to derive a previous close.
    assert derive_previous_close(bad, 5.0) is None
    # A previous close that is non-finite or non-positive is rejected.
    result = _verify(secondary_previous_close=bad)
    assert result["state"] == INVALID_DATA
    assert result["reference_verified"] is False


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
    assert result["reference_verified"] is False
    assert result["update_age_minutes"] >= 360.0


def test_implausibly_future_update_time_is_invalid():
    result = _verify(secondary_update_time=NOW + timedelta(hours=1))
    assert result["state"] == INVALID_DATA
    assert result["reason"] == "update_time_in_future"


# 6. Unknown session alignment is never silently treated as verified.
def test_unknown_session_alignment_blocks():
    assert _verify(secondary_session_date=None)["state"] == SESSION_UNALIGNED
    assert _verify(primary_date=None)["state"] == SESSION_UNALIGNED
    # A verified session that is not the *next* verified session is unaligned.
    result = _verify(
        secondary_session_date=date(2027, 1, 20),
        verified_sessions=SESSIONS | {date(2027, 1, 20)},
    )
    assert result["state"] == SESSION_UNALIGNED
    assert result["reason"] == "not_next_verified_session"


# 7. Adjustment-basis mismatch => BASIS_UNKNOWN, never a random comparison.
def test_adjustment_basis_mismatch_is_flagged():
    result = _verify(
        primary_raw_close=None,
        primary_adj_factor=0.82,
        primary_adjustment_status=ADJ_ADJUSTED,
    )
    assert result["state"] == BASIS_UNKNOWN
    assert result["reference_verified"] is False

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


# --- Consumption-time revalidation (correction #5) --------------------------


def _stored_report(
    *,
    at: datetime = NOW,
    primary: date = PRIMARY_DAY,
    secondary: date = SECONDARY_DAY,
    alignment: bool = True,
) -> dict:
    return {
        "available": True,
        "at": at.isoformat(),
        "provider": "tradingview",
        "symbols": {
            "COMI": {
                "state": VERIFIED,
                "ok": True,
                "reason": "match",
                "session_alignment_verified": alignment,
                "primary_date": primary.isoformat(),
                "secondary_session_date": secondary.isoformat(),
            }
        },
    }


def test_consumption_revalidates_fresh_report():
    result = consumption_state(
        _stored_report(),
        "COMI",
        reference_date=PRIMARY_DAY,
        today=SECONDARY_DAY,
        now=NOW,
    )
    assert result["state"] == VERIFIED
    assert result["session_aligned"] is True


def test_consumption_rejects_stale_stored_report():
    report = _stored_report(at=NOW - timedelta(hours=2))
    result = consumption_state(
        report, "COMI", reference_date=PRIMARY_DAY, today=SECONDARY_DAY, now=NOW
    )
    assert result["state"] == STALE
    assert result["reference_verified"] is False


def test_consumption_rejects_changed_primary_date():
    result = consumption_state(
        _stored_report(),
        "COMI",
        reference_date=date(2026, 12, 9),
        today=SECONDARY_DAY,
        now=NOW,
    )
    assert result["state"] == SESSION_UNALIGNED
    assert result["reason"] == "stored_primary_date_changed"


def test_consumption_rejects_stale_secondary_session():
    result = consumption_state(
        _stored_report(),
        "COMI",
        reference_date=PRIMARY_DAY,
        today=date(2026, 12, 14),
        now=NOW,
    )
    assert result["state"] == SESSION_UNALIGNED
    assert result["reason"] == "stored_secondary_session_not_current"


def test_consumption_rejects_missing_alignment_proof():
    result = consumption_state(
        _stored_report(alignment=False),
        "COMI",
        reference_date=PRIMARY_DAY,
        today=SECONDARY_DAY,
        now=NOW,
    )
    assert result["state"] == SESSION_UNALIGNED
    assert result["reason"] == "session_alignment_not_verified"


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


def _calendar(db, day, status=CAL_OFFICIAL_SESSION):
    db.add(TradingCalendar(date=day, status=status))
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
    _calendar(db_session, today - timedelta(days=1))
    _calendar(db_session, today)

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
    assert entry["session_alignment_verified"] is True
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


# 9b. A missing source session ``time`` is never replaced by ``update_time``.
def test_missing_session_time_is_not_replaced_by_update_time(db_session, monkeypatch):
    stock = _stock(db_session)
    today = cairo_today()
    _price(db_session, stock, day=today - timedelta(days=1), close=100.0, status=CANDLE_FINAL)
    _calendar(db_session, today - timedelta(days=1))
    _calendar(db_session, today)

    now_epoch = datetime.now(timezone.utc).timestamp()
    monkeypatch.setattr(
        tv_feed,
        "fetch_stock_snapshot",
        lambda _symbols: {
            "COMI": {
                "close": 101.0,
                "change_abs": 1.0,
                "previous_close": 100.0,
                "time": None,
                "update_time": now_epoch,
                "update_mode": "delayed_streaming_900",
                "current_session": "REGULAR",
                "exchange": "EGX",
            }
        },
    )
    monkeypatch.setattr(tv_feed, "fetch_indices", lambda: {})

    stats = {"fundamentals": 0}
    _secondary_feed(db_session, [stock], stats)

    entry = get_stored_symbol(db_session, "COMI")
    assert entry["state"] == SESSION_UNALIGNED
    assert entry["reason"] == "unknown_session_alignment"
    assert entry["secondary_session_date"] is None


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


# 11. Research signal is preserved while execution is blocked (correction #8).
def test_research_signal_preserved_while_execution_blocked():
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
        reference_date=SECONDARY_DAY,
        verification_state=UNAVAILABLE,
        execution_grade=False,
    )
    assert state["state"] == ACTIVE
    assert state["research_actionable"] is True
    assert state["execution_eligible"] is False
    assert state["actionable"] is False

    payload = {"action": "BUY", "entry_low": 1.0, "entry_high": 1.1, "risks": []}
    _apply_execution_gate(payload, UNAVAILABLE, False, ["unknown_volume_basis"])
    # No artificial HOLD: the research action and levels are kept intact.
    assert payload["action"] == "BUY"
    assert payload["entry_low"] == 1.0
    assert payload["execution_eligible"] is False
    assert payload["reference_verified"] is False
    assert payload["verification_state"] == UNAVAILABLE
    assert "صلاحية التنفيذ" in payload["risks"][0]


# 11b. A VERIFIED previous close alone never authorises execution (correction #7).
def test_verified_reference_without_execution_grade_is_blocked():
    from app.services.freshness import signal_state
    from app.services.pipeline import _apply_execution_gate

    sig = SimpleNamespace(
        action="SELL",
        status="NEW",
        data_freshness="حديث",
        created_at=NOW,
    )
    state = signal_state(
        sig,
        reference_date=SECONDARY_DAY,
        verification_state=VERIFIED,
        execution_grade=False,
    )
    assert state["reference_verified"] is True
    assert state["execution_grade"] is False
    assert state["research_actionable"] is True
    assert state["execution_eligible"] is False
    assert state["actionable"] is False

    payload = {"action": "SELL", "entry_low": 2.0, "entry_high": 2.1, "risks": []}
    _apply_execution_gate(payload, VERIFIED, False, ["calendar_not_official_session"])
    assert payload["action"] == "SELL"
    assert payload["execution_eligible"] is False
    assert payload["reference_verified"] is True


def test_execution_grade_requires_full_provenance():
    from app.services.execution import candle_execution_grade

    good = {
        "status": CANDLE_FINAL,
        "close": 10.0,
        "raw_close": 10.0,
        "adj_factor": 1.0,
        "adjustment_status": ADJ_RAW,
        "volume_basis": "SHARES",
        "volume": 1000,
        "calendar_status": CAL_OFFICIAL_SESSION,
    }
    assert candle_execution_grade(good)["execution_grade"] is True

    unknown_volume = {**good, "volume_basis": "UNKNOWN"}
    grade = candle_execution_grade(unknown_volume)
    assert grade["execution_grade"] is False
    assert "unknown_volume_basis" in grade["execution_block_reasons"]

    unknown_calendar = {**good, "calendar_status": CAL_UNKNOWN}
    grade = candle_execution_grade(unknown_calendar)
    assert grade["execution_grade"] is False
    assert "calendar_not_official_session" in grade["execution_block_reasons"]

    provisional = {**good, "status": CANDLE_PROVISIONAL}
    assert candle_execution_grade(provisional)["execution_grade"] is False

    legacy = {**good, "raw_close": None, "adj_factor": None, "adjustment_status": ADJ_LEGACY_ADJUSTED}
    grade = candle_execution_grade(legacy)
    assert grade["execution_grade"] is False
    assert "legacy_adjusted_no_raw_prices_or_adj_factor" in grade["execution_block_reasons"]


# 11c. Missing verification state fails closed everywhere (correction #3).
def test_missing_verification_state_fails_closed_in_freshness_and_serializer():
    from app.services.freshness import signal_state
    from app.services.serializers import signal_to_dict

    sig = SimpleNamespace(
        id=1,
        action="BUY",
        status="NEW",
        data_freshness="حديث",
        created_at=NOW,
        total_score=70.0,
        technical_score=60.0,
        fundamental_score=65.0,
        news_score=50.0,
        price=10.0,
        reasons=[],
        risks=[],
        entry_low=9.9,
        entry_high=10.1,
        stop_loss=9.5,
        target1=10.5,
        target2=11.0,
        risk_reward=2.0,
        trend="up",
        is_demo=False,
    )
    stock = SimpleNamespace(
        symbol="COMI",
        name="Commercial International Bank",
        name_ar="البنك التجاري الدولي",
        sector="Banks",
        sector_ar="بنوك",
    )
    state = signal_state(sig, reference_date=SECONDARY_DAY)
    assert state["research_actionable"] is True
    assert state["verification_state"] == UNAVAILABLE
    assert state["execution_grade"] is False
    assert state["execution_eligible"] is False
    assert state["actionable"] is False

    payload = signal_to_dict(sig, stock, reference_date=SECONDARY_DAY)
    assert payload["action"] == "BUY"
    assert payload["execution_eligible"] is False
    assert payload["actionable"] is False
    assert payload["verification_state"] == UNAVAILABLE


# 11d. Legacy ok=True records are not promoted to VERIFIED (correction #4).
def test_legacy_ok_true_is_not_verified():
    from app.services.serializers import verification_status

    legacy = {"available": True, "symbols": {"COMI": {"ok": True}}}
    consumed = consumption_state(
        legacy, "COMI", reference_date=PRIMARY_DAY, today=SECONDARY_DAY, now=NOW
    )
    assert consumed["state"] == UNAVAILABLE
    assert consumed["reason"] == "legacy_verdict_without_current_evidence"
    assert consumed["reference_verified"] is False
    assert verification_status(legacy, "COMI") is None


# 12. Full Retry-After handling with a retry budget (correction #6).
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


def test_retry_after_parses_seconds_and_http_date():
    assert tv_feed._parse_retry_after("12") == 12.0
    assert tv_feed._parse_retry_after("-5") is None
    assert tv_feed._parse_retry_after("not-a-number") is None

    fixed = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    assert tv_feed._parse_retry_after("Sun, 13 Dec 2026 12:00:30 GMT", now=fixed) == 30.0
    # An HTTP-date in the past means "retry now".
    assert tv_feed._parse_retry_after("Sun, 13 Dec 2026 11:59:00 GMT", now=fixed) == 0.0


def test_http_429_long_retry_after_defers_instead_of_retrying(monkeypatch):
    calls = []
    sleeps = []

    def fake_post(*_args, **_kwargs):
        calls.append(1)
        return _FakeResponse(429, headers={"Retry-After": "60"})

    monkeypatch.setattr(tv_feed.httpx, "post", fake_post)
    monkeypatch.setattr(tv_feed.time, "sleep", lambda seconds: sleeps.append(seconds))

    with pytest.raises(tv_feed.RateLimitDeferred) as exc:
        tv_feed._scan(["EGX:COMI"], ["close"])
    assert exc.value.retry_after == 60.0
    # No premature retry: one request, zero sleeps.
    assert len(calls) == 1
    assert sleeps == []


def test_http_429_retries_with_exact_retry_after(monkeypatch):
    calls = []
    sleeps = []

    def fake_post(*_args, **_kwargs):
        calls.append(1)
        if len(calls) == 1:
            return _FakeResponse(429, headers={"Retry-After": "3"})
        return _FakeResponse(200, payload={"data": [{"s": "EGX:COMI", "d": [1.0]}]})

    monkeypatch.setattr(tv_feed.httpx, "post", fake_post)
    monkeypatch.setattr(tv_feed.time, "sleep", lambda seconds: sleeps.append(seconds))

    rows = tv_feed._scan(["EGX:COMI"], ["close"])
    assert len(calls) == 2
    assert rows[0]["ticker"] == "EGX:COMI"
    assert sleeps == [3.0]


def test_http_429_retries_are_bounded(monkeypatch):
    calls = []
    sleeps = []

    def always_429(*_args, **_kwargs):
        calls.append(1)
        return _FakeResponse(429, headers={"Retry-After": "1"})

    monkeypatch.setattr(tv_feed.httpx, "post", always_429)
    monkeypatch.setattr(tv_feed.time, "sleep", lambda seconds: sleeps.append(seconds))

    with pytest.raises(tv_feed.RateLimitDeferred) as exc:
        tv_feed._scan(["EGX:COMI"], ["close"])
    assert exc.value.reason == "retries_exhausted"

    # Initial attempt + MAX_RETRIES retries, then a hard stop (no bypass).
    assert len(calls) == tv_feed.MAX_RETRIES + 1
    assert len(sleeps) == tv_feed.MAX_RETRIES
