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

from app.models.entities import ADJ_RAW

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


def _as_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    return value


def _round(value, digits: int = 4):
    return None if not _finite(value) else round(float(value), digits)


def _iso_date(value) -> str | None:
    d = _as_date(value)
    return d.isoformat() if d else None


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
        "execution_eligible": state == VERIFIED,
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
    tolerance: float = DEFAULT_TOLERANCE,
    max_update_age_minutes: float = DEFAULT_MAX_UPDATE_AGE_MINUTES,
    max_session_gap_days: int = DEFAULT_MAX_SESSION_GAP_DAYS,
) -> dict:
    """Classify a primary-vs-secondary close comparison.

    Precedence (first failing check wins): primary FINAL → secondary reference
    validity → price validity → adjustment basis → timestamp validity →
    staleness → session alignment → numeric comparison.
    """
    base = {
        "tolerance_pct": round(float(tolerance) * 100, 3),
        "primary_date": _iso_date(primary_date),
        "secondary_session_date": _iso_date(secondary_session_date),
        "primary_close": _round(primary_close),
        "secondary_previous_close": _round(secondary_previous_close),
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

    # Session alignment: the secondary's active session must be strictly after
    # the primary's last completed session, and close enough to assume they
    # are consecutive.
    p_date = _as_date(primary_date)
    s_date = _as_date(secondary_session_date)
    if p_date is None or s_date is None:
        return _result(SESSION_UNALIGNED, "unknown_session_alignment", base)
    if s_date <= p_date:
        return _result(SESSION_UNALIGNED, "secondary_not_ahead_of_primary", base)
    gap = (s_date - p_date).days
    base["session_gap_days"] = gap
    if gap > int(max_session_gap_days):
        return _result(SESSION_UNALIGNED, "session_gap_too_large", base)

    # Only now compare the primary FINAL close to the secondary previous close.
    deviation = abs(value / float(secondary_previous_close) - 1.0)
    base["deviation_pct"] = round(deviation * 100, 4)
    if deviation <= float(tolerance):
        return _result(VERIFIED, "match", base)
    return _result(MISMATCH, "mismatch", base)


def execution_eligible(action: str | None, state: str | None) -> bool:
    """Only a BUY/SELL with a VERIFIED close may be executed."""
    return (action or "").upper() in ("BUY", "SELL") and state == VERIFIED


def verification_state_of(verification: dict | None, symbol: str) -> str:
    """Return the explicit state for one symbol, defaulting to UNAVAILABLE."""
    if not verification or not verification.get("available"):
        return UNAVAILABLE
    entry = (verification.get("symbols") or {}).get(symbol)
    if not entry:
        return UNAVAILABLE
    state = entry.get("state")
    if state in ALL_STATES:
        return state
    ok = entry.get("ok")
    if ok is True:
        return VERIFIED
    if ok is False:
        return MISMATCH
    return UNAVAILABLE


def resolve_index_write_date(*, index_session_date, today) -> date | None:
    """Return the date an index close may be written under, or ``None``.

    A live (current-session) index observation must never be persisted as a
    completed daily close, and must never be relabelled with a previous
    session's date.  Only a session strictly before ``today`` may be written,
    under its own true date.
    """
    session_date = _as_date(index_session_date)
    today_date = _as_date(today)
    if session_date is None or today_date is None:
        return None
    if session_date >= today_date:
        return None
    return session_date
