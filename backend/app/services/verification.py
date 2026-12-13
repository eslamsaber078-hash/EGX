"""Cross-source close verification with explicit, fail-closed states (L2.1).

The secondary feed (TradingView) only exposes a *previous-close* reference
(``close - change_abs``).  Verification therefore compares the primary
provider's last **completed FINAL** close against that reference, and only when
both are on the same **session** and the same **price basis**.

A live secondary quote is never compared against yesterday's PRIMARY FINAL
close: that is a timestamp/session mismatch, not a data defect.  Every outcome
is one of the explicit states below; only ``VERIFIED`` permits execution.

The functions here are pure so they can be unit-tested without a database or
network.  The write path lives in :mod:`app.services.market_data`.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from app.models.entities import ADJ_RAW

CAIRO = ZoneInfo("Africa/Cairo")

# --- Explicit verification states -------------------------------------------
VERIFIED = "VERIFIED"
MISMATCH = "MISMATCH"
UNAVAILABLE = "UNAVAILABLE"
SESSION_UNALIGNED = "SESSION_UNALIGNED"
STALE = "STALE"
INVALID_DATA = "INVALID_DATA"
BASIS_UNKNOWN = "BASIS_UNKNOWN"

ALL_STATES = (
    VERIFIED,
    MISMATCH,
    UNAVAILABLE,
    SESSION_UNALIGNED,
    STALE,
    INVALID_DATA,
    BASIS_UNKNOWN,
)

DEFAULT_TOLERANCE = 0.005  # 0.5 %
DEFAULT_MAX_UPDATE_AGE_MINUTES = 30.0
DEFAULT_MAX_REPORT_AGE_MINUTES = 30.0
# Kept only for backwards-compatible callers; a calendar gap no longer grants
# session alignment.  Alignment must be proven by a verified session calendar.
DEFAULT_MAX_SESSION_GAP_DAYS = 5

STATE_AR = {
    VERIFIED: "تم التحقق: إغلاق آخر جلسة مكتملة يطابق المرجع الثاني.",
    MISMATCH: "عدم تطابق: إغلاق آخر جلسة مكتملة يخالف المرجع الثاني بما يتجاوز الحد.",
    UNAVAILABLE: "التحقق غير متاح: لا يوجد مرجع ثانٍ صالح أو لا شمعة نهائية.",
    SESSION_UNALIGNED: "تعذّر محاذاة الجلسة بين المصدرين؛ لا تُجرى مقارنة.",
    STALE: "بيانات المصدر الثاني قديمة؛ لا يوجد تحقق موثوق.",
    INVALID_DATA: "بيانات غير صالحة أو غير منتهية؛ لا يُعتمد التحقق.",
    BASIS_UNKNOWN: "أساس التسعير (معدّل/خام) غير متوافق؛ لا تُجرى مقارنة.",
}


def _finite(value) -> bool:
    try:
        return value is not None and math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _finite_positive(value) -> bool:
    return _finite(value) and float(value) > 0.0


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _round(value, digits: int = 4):
    return None if not _finite(value) else round(float(value), digits)


def _iso_date(value) -> str | None:
    d = _to_date(value)
    return d.isoformat() if d else None


def _to_date(value) -> date | None:
    """Coerce a date/datetime/ISO string to a ``date`` (or None)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _parse_datetime(value) -> datetime | None:
    """Parse an ISO timestamp (settings are stored as ISO strings)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return _aware(value)
    try:
        text = str(value).strip().replace("Z", "+00:00")
        return _aware(datetime.fromisoformat(text))
    except (TypeError, ValueError):
        return None


def derive_previous_close(close, change_abs):
    """Return ``close - change_abs`` only when both values are valid & finite.

    The previous-session close is the only raw figure the secondary feed can
    supply safely.  A missing / non-finite / non-positive result yields
    ``None`` instead of a fabricated reference.
    """
    if not (_finite(close) and _finite(change_abs)):
        return None
    previous = float(close) - float(change_abs)
    if not math.isfinite(previous) or previous <= 0.0:
        return None
    return round(previous, 6)


def primary_price_basis(close, raw_close, adj_factor, adjustment_status):
    """Return ``(value, basis)`` for a raw-to-raw comparison.

    The secondary ``previous_close`` is an unadjusted traded price, so the
    primary value must also be unadjusted:

    * a stored ``raw_close`` is preferred (true raw basis);
    * an explicitly RAW row may use its ``close``;
    * an adjusted row is only compatible when ``adj_factor == 1`` (adjusted
      equals raw), otherwise the basis cannot be reconciled.

    Returns ``(None, BASIS_UNKNOWN)`` when no compatible value exists.
    """
    if _finite_positive(raw_close):
        return float(raw_close), "RAW"
    if (str(adjustment_status or "").upper() == ADJ_RAW) and _finite_positive(close):
        return float(close), "RAW"
    if _finite_positive(close) and _finite(adj_factor) and abs(float(adj_factor) - 1.0) <= 1e-9:
        return float(close), "ADJUSTED_EQUIVALENT"
    return None, BASIS_UNKNOWN


def _result(state: str, reason: str, base: dict) -> dict:
    if state == VERIFIED:
        ok: bool | None = True
    elif state == MISMATCH:
        ok = False
    else:
        ok = None
    out = {
        "state": state,
        "ok": ok,
        "reason": reason,
        "state_ar": STATE_AR.get(state, ""),
        # Reference-price verification only.  Execution eligibility is decided
        # separately (see app.services.execution) and never inferred here.
        "reference_verified": state == VERIFIED,
    }
    out.update(base)
    return out


def evaluate_verification(
    *,
    primary_date,
    primary_status,
    primary_close,
    primary_raw_close=None,
    primary_adj_factor=None,
    primary_adjustment_status=None,
    secondary_previous_close,
    secondary_session_date,
    secondary_update_time: datetime | None = None,
    observed_at: datetime | None = None,
    verified_sessions=None,
    tolerance: float = DEFAULT_TOLERANCE,
    max_update_age_minutes: float = DEFAULT_MAX_UPDATE_AGE_MINUTES,
    max_session_gap_days: int = DEFAULT_MAX_SESSION_GAP_DAYS,
) -> dict:
    """Classify a primary-vs-secondary close comparison.

    Precedence (first failing check wins): primary FINAL → secondary reference
    validity → price validity → adjustment basis → timestamp validity →
    staleness → **verified session alignment** → numeric comparison.

    ``verified_sessions`` must contain the EGX sessions that are *proven* (for
    example, dates whose calendar status is ``OFFICIAL_SESSION``).  A calendar
    gap alone never aligns two sessions: if either date is not verified, or the
    secondary session is not the next verified session after the primary, the
    outcome is ``SESSION_UNALIGNED``.
    """
    base = {
        "tolerance_pct": round(float(tolerance) * 100, 3),
        "primary_date": _iso_date(primary_date),
        "secondary_session_date": _iso_date(secondary_session_date),
        "primary_close": _round(primary_close),
        "secondary_previous_close": _round(secondary_previous_close),
        "session_alignment_verified": False,
    }

    # A provisional / missing primary candle can never be verified.
    if primary_status is None:
        return _result(UNAVAILABLE, "no_final_primary", base)
    if str(primary_status).upper() != "FINAL":
        return _result(INVALID_DATA, "primary_not_final", base)

    # Secondary previous-close reference (derived from close - change_abs).
    if secondary_previous_close is None:
        return _result(UNAVAILABLE, "no_secondary_previous_close", base)
    if not _finite_positive(secondary_previous_close):
        return _result(INVALID_DATA, "invalid_secondary_price", base)

    # Primary price validity and adjustment basis.
    if not _finite_positive(primary_close) and not _finite_positive(primary_raw_close):
        return _result(INVALID_DATA, "invalid_primary_price", base)
    value, basis = primary_price_basis(
        primary_close, primary_raw_close, primary_adj_factor, primary_adjustment_status
    )
    if value is None:
        return _result(BASIS_UNKNOWN, "basis_incompatible", base)
    base["basis"] = basis
    base["primary_comparison_value"] = _round(value)

    # Source timestamp validity and staleness.
    observed = _aware(observed_at)
    updated = _aware(secondary_update_time)
    if observed is None or updated is None:
        return _result(INVALID_DATA, "missing_update_time", base)
    age_minutes = (observed - updated).total_seconds() / 60.0
    if age_minutes < -5.0:  # update_time implausibly in the future
        return _result(INVALID_DATA, "update_time_in_future", base)
    age_minutes = max(0.0, age_minutes)
    base["update_age_minutes"] = round(age_minutes, 2)
    if age_minutes > float(max_update_age_minutes):
        return _result(STALE, "stale_update_time", base)

    # Session alignment requires a verified session calendar.  Never infer it
    # from a <=N-day calendar gap.
    p_date = _to_date(primary_date)
    s_date = _to_date(secondary_session_date)
    if p_date is None or s_date is None:
        return _result(SESSION_UNALIGNED, "unknown_session_alignment", base)
    base["session_gap_days"] = (s_date - p_date).days
    sessions = frozenset(
        d for d in (_to_date(item) for item in (verified_sessions or ())) if d is not None
    )
    if not sessions:
        return _result(SESSION_UNALIGNED, "session_calendar_unverified", base)
    if p_date not in sessions:
        return _result(SESSION_UNALIGNED, "primary_not_verified_session", base)
    if s_date not in sessions:
        return _result(SESSION_UNALIGNED, "secondary_not_verified_session", base)
    following = sorted(d for d in sessions if d > p_date)
    if not following or following[0] != s_date:
        return _result(SESSION_UNALIGNED, "not_next_verified_session", base)
    base["session_alignment_verified"] = True
    base["session_alignment_basis"] = "VERIFIED_SESSION_CALENDAR"

    # Only now compare the primary FINAL close to the secondary previous close.
    deviation = abs(value / float(secondary_previous_close) - 1.0)
    base["deviation_pct"] = round(deviation * 100, 4)
    if deviation <= float(tolerance):
        return _result(VERIFIED, "match", base)
    return _result(MISMATCH, "mismatch", base)


def verification_state_of(verification: dict | None, symbol: str) -> str:
    """Return the stored explicit state for one symbol.

    This is a *storage* helper only: it does not revalidate freshness or
    session alignment.  Read paths must use :func:`consumption_state`.

    Legacy records that only carry ``ok=True`` are **not** accepted as
    ``VERIFIED`` because they lack current evidence.  A legacy ``ok=False`` is
    conservatively kept as ``MISMATCH``.
    """
    if not verification or not verification.get("available"):
        return UNAVAILABLE
    entry = (verification.get("symbols") or {}).get(symbol)
    if not entry:
        return UNAVAILABLE
    state = entry.get("state")
    if state in ALL_STATES:
        return state
    if entry.get("ok") is False:
        return MISMATCH
    return UNAVAILABLE


def consumption_state(
    verification: dict | None,
    symbol: str,
    *,
    reference_date=None,
    today=None,
    now: datetime | None = None,
    max_report_age_minutes: float = DEFAULT_MAX_REPORT_AGE_MINUTES,
) -> dict:
    """Revalidate a stored verification report at consumption time.

    A stored ``VERIFIED`` is only trusted when all of the following still hold:

    * the report has a parseable timestamp and is not older than
      ``max_report_age_minutes`` (fail closed otherwise);
    * it carries explicit proof of verified session alignment
      (``session_alignment_verified`` from a verified calendar);
    * its primary date still equals the caller's latest FINAL reference date;
    * its secondary session is the current Cairo session.

    Legacy entries without an explicit state are never promoted to
    ``VERIFIED``.
    """
    base = {
        "symbol": symbol,
        "report_at": (verification or {}).get("at"),
        "report_age_minutes": None,
        "session_aligned": False,
        "session_alignment_verified": False,
    }
    if not verification or not verification.get("available"):
        return _result(UNAVAILABLE, "verification_unavailable", base)
    entry = (verification.get("symbols") or {}).get(symbol)
    if not entry:
        return _result(UNAVAILABLE, "no_symbol_entry", base)

    state = entry.get("state")
    if state not in ALL_STATES:
        if entry.get("ok") is False:
            return _result(MISMATCH, "legacy_mismatch", base)
        return _result(UNAVAILABLE, "legacy_verdict_without_current_evidence", base)
    if state != VERIFIED:
        return _result(state, entry.get("reason") or state.lower(), base)

    now_dt = _aware(now) or datetime.now(timezone.utc)
    reported = _parse_datetime(verification.get("at"))
    if reported is None:
        return _result(UNAVAILABLE, "report_timestamp_missing", base)
    age = (now_dt - reported).total_seconds() / 60.0
    base["report_age_minutes"] = round(age, 2)
    if age < -5.0:
        return _result(INVALID_DATA, "report_time_in_future", base)
    if age > float(max_report_age_minutes):
        return _result(STALE, "stored_report_stale", base)

    if entry.get("session_alignment_verified") is not True:
        return _result(SESSION_UNALIGNED, "session_alignment_not_verified", base)
    p_date = _to_date(entry.get("primary_date"))
    s_date = _to_date(entry.get("secondary_session_date"))
    if p_date is None or s_date is None:
        return _result(SESSION_UNALIGNED, "session_dates_missing", base)
    ref = _to_date(reference_date)
    if ref is not None and p_date != ref:
        return _result(SESSION_UNALIGNED, "stored_primary_date_changed", base)
    today_d = _to_date(today) or datetime.now(CAIRO).date()
    if s_date != today_d:
        return _result(SESSION_UNALIGNED, "stored_secondary_session_not_current", base)
    if s_date <= p_date:
        return _result(SESSION_UNALIGNED, "secondary_not_after_primary", base)
    base["session_aligned"] = True
    return _result(VERIFIED, "match_revalidated", base)


def resolve_index_write_date(*, index_session_date, today) -> date | None:
    """Return the date an index close may be written under, or ``None``.

    A live (current-session) index observation must never be persisted as a
    completed daily close, and must never be relabelled with a previous
    session's date.  Only a session strictly before ``today`` may be written,
    under its own true date.
    """
    session_date = _to_date(index_session_date)
    today_date = _to_date(today)
    if session_date is None or today_date is None:
        return None
    if session_date >= today_date:
        return None
    return session_date
