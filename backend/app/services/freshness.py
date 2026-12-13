"""One freshness policy for every surface that shows a signal.

Research and execution are separated.  Fresh ACTIVE BUY/SELL signals stay
research-actionable, while execution additionally requires a revalidated
``VERIFIED`` reference close and an execution-grade candle.  Expired,
invalidated and plain HOLD signals stay available for history and audit, but
are never counted as current opportunities.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from app.services.verification import ALL_STATES, UNAVAILABLE, VERIFIED

CAIRO = ZoneInfo("Africa/Cairo")

ACTIVE = "ACTIVE"
HOLD = "HOLD"
EXPIRED = "EXPIRED"
INVALIDATED = "INVALIDATED"

STATE_AR = {
    ACTIVE: "سارية",
    HOLD: "انتظار",
    EXPIRED: "منتهية",
    INVALIDATED: "ملغاة",
}


def _today() -> date:
    return datetime.now(CAIRO).date()


def _as_date(value: date | datetime | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(CAIRO).date() if value.tzinfo else value.date()
    return value


def signal_state(
    signal,
    *,
    reference_date: date | datetime | None = None,
    max_stale_days: int = 4,
    verification_state: str | None = None,
    execution_grade: bool | None = None,
) -> dict:
    """Classify a stored signal and decide whether it is actionable now.

    ``reference_date`` should be the last valid price session for the freshest
    signal; historical rows fall back to the signal's own timestamp so old
    recommendations age out instead of looking current.

    Execution is fail-closed and deliberately stricter than research:

    * a missing ``verification_state`` is treated as ``UNAVAILABLE``;
    * a missing ``execution_grade`` is treated as *not established*;
    * only a fresh BUY/SELL with ``VERIFIED`` reference verification **and**
    * ``execution_grade is True`` is execution-eligible.

    The research action is always preserved in ``state``/``research_actionable``;
    missing evidence is never rewritten into a fake HOLD.
    """
    ref = _as_date(reference_date) or _as_date(signal.created_at)
    age_days = max(0, (_today() - ref).days) if ref else None
    action = (signal.action or "").upper()

    if (signal.status or "").upper() == INVALIDATED:
        state = INVALIDATED
        reason = "أُبطلت هذه الإشارة عندما تغيّر التقييم في دورة أحدث."
    elif (signal.data_freshness or "").startswith("قديمة"):
        state = EXPIRED
        reason = "بيانات الإشارة أقدم من الحد المسموح؛ لا تُعد توصية حالية."
    elif age_days is None or age_days > max_stale_days:
        state = EXPIRED
        reason = (
            f"آخر بيانات موثوقة منذ {age_days} يوم (الحد {max_stale_days})؛ التوصية غير صالحة للتنفيذ الآن."
            if age_days is not None
            else "لا يوجد تاريخ بيانات موثوق لهذه الإشارة."
        )
    elif action == "HOLD":
        state = HOLD
        reason = "توصية انتظار؛ لا يوجد اتجاه واضح للتنفيذ."
    else:
        state = ACTIVE
        reason = "إشارة حديثة ضمن حد الحداثة المعتمد."

    research_actionable = state == ACTIVE and action in ("BUY", "SELL")
    effective_verification = verification_state if verification_state in ALL_STATES else UNAVAILABLE
    grade_established = execution_grade is True
    execution_ready = (
        research_actionable
        and effective_verification == VERIFIED
        and grade_established
    )

    execution_block_reasons: list[str] = []
    if not research_actionable:
        execution_block_reasons.append("not_actionable")
    if effective_verification != VERIFIED:
        execution_block_reasons.append("reference_not_verified")
    if not grade_established:
        execution_block_reasons.append("execution_grade_not_established")

    return {
        "state": state,
        "state_ar": STATE_AR[state],
        # ``actionable`` stays the execution gate for existing callers.
        "actionable": execution_ready,
        "research_actionable": research_actionable,
        "execution_eligible": execution_ready,
        "reference_verified": effective_verification == VERIFIED,
        "verification_state": effective_verification,
        "execution_grade": grade_established,
        "execution_block_reasons": execution_block_reasons,
        "data_date": ref.isoformat() if ref else None,
        "age_days": age_days,
        "max_stale_days": max_stale_days,
        "freshness_reason_ar": reason,
    }


def is_actionable(
    signal,
    *,
    reference_date=None,
    max_stale_days: int = 4,
    verification_state: str | None = None,
    execution_grade: bool | None = None,
) -> bool:
    return signal_state(
        signal,
        reference_date=reference_date,
        max_stale_days=max_stale_days,
        verification_state=verification_state,
        execution_grade=execution_grade,
    )["actionable"]
