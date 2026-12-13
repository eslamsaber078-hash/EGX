"""Execution eligibility, kept strictly separate from reference verification.

A verified previous close proves only that two independent feeds agree on one
completed session's close.  It does **not** prove that the underlying candle is
safe to execute on.  This module therefore applies the execution-grade data
requirements (FINAL candle, compliant prices, known volume basis, positive
volume, and an officially verified trading session).

The current data set is expected to fail several of these checks (for example
``volume_basis = UNKNOWN`` and a calendar with no ``OFFICIAL_SESSION`` rows),
so execution stays blocked by design.  Never lower these rules to manufacture
execution readiness.
"""
from __future__ import annotations

import math
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import (
    ADJ_LEGACY_ADJUSTED,
    CAL_OFFICIAL_SESSION,
    CANDLE_FINAL,
    PriceDaily,
    TradingCalendar,
)

EXECUTION_REASON_AR = {
    "missing_price_row": "لا توجد شمعة سعرية مرجعية.",
    "provisional_candle": "الشمعة المرجعية غير نهائية (PROVISIONAL).",
    "invalid_price": "سعر الإغلاق غير صالح أو غير منتهٍ.",
    "demo_data": "بيانات تجريبية؛ غير صالحة للتنفيذ.",
    "legacy_adjusted_no_raw_prices_or_adj_factor": "أسعار معدّلة قديمة بلا سعر خام أو معامل تعديل.",
    "unknown_volume_basis": "أساس حجم التداول غير معروف.",
    "invalid_volume": "حجم التداول غير صالح أو غير موجب.",
    "calendar_not_official_session": "الجلسة غير مؤكدة من تقويم رسمي (OFFICIAL_SESSION).",
    "not_actionable": "الإشارة ليست شراء/بيع بحثيًا.",
    "not_fresh_active": "الإشارة ليست سارية وحديثة.",
    "reference_not_verified": "سعر المرجع لم يُتحقق منه بمصدر ثانٍ.",
    "execution_grade_not_established": "بيانات التنفيذ غير مؤهلة (جودة/تقويم/حجم).",
}


def _finite(value) -> bool:
    try:
        return value is not None and math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _finite_positive(value) -> bool:
    return _finite(value) and float(value) > 0.0


def candle_execution_grade(candle: dict | None) -> dict:
    """Return the execution-grade verdict for one candle dictionary.

    Required keys: ``status``, ``close``, ``raw_close``, ``adj_factor``,
    ``adjustment_status``, ``volume_basis``, ``volume``, ``calendar_status``,
    and optionally ``is_demo``/``source``.
    """
    reasons: list[str] = []
    if candle is None:
        reasons.append("missing_price_row")
    else:
        status = str(candle.get("status") or "").upper()
        if status != CANDLE_FINAL:
            reasons.append("provisional_candle")
        if not _finite_positive(candle.get("close")):
            reasons.append("invalid_price")
        if candle.get("is_demo") is True or str(candle.get("source") or "").upper() == "DEMO":
            reasons.append("demo_data")

        raw_close = candle.get("raw_close")
        adj_factor = candle.get("adj_factor")
        has_raw = _finite_positive(raw_close)
        has_adj = _finite_positive(adj_factor)
        if not has_raw and not has_adj:
            reasons.append("legacy_adjusted_no_raw_prices_or_adj_factor")
        elif str(candle.get("adjustment_status") or "").upper() == ADJ_LEGACY_ADJUSTED and not has_raw:
            reasons.append("legacy_adjusted_no_raw_prices_or_adj_factor")

        basis = str(candle.get("volume_basis") or "").upper()
        if not basis or basis == "UNKNOWN":
            reasons.append("unknown_volume_basis")
        if not _finite_positive(candle.get("volume")):
            reasons.append("invalid_volume")
        if str(candle.get("calendar_status") or "").upper() != CAL_OFFICIAL_SESSION:
            reasons.append("calendar_not_official_session")

    return {
        "execution_grade": not reasons,
        "execution_block_reasons": reasons,
        "execution_block_reasons_ar": [EXECUTION_REASON_AR[r] for r in reasons],
    }


def latest_final_candle_grade(db: Session, stock_id: int) -> dict:
    """Load the latest FINAL candle and grade it for execution."""
    row = db.execute(
        select(
            PriceDaily.date,
            PriceDaily.status,
            PriceDaily.close,
            PriceDaily.raw_close,
            PriceDaily.adj_factor,
            PriceDaily.adjustment_status,
            PriceDaily.volume_basis,
            PriceDaily.volume,
            PriceDaily.source,
            PriceDaily.is_demo,
        )
        .where(
            PriceDaily.stock_id == stock_id,
            PriceDaily.status == CANDLE_FINAL,
            PriceDaily.close > 0,
            PriceDaily.open > 0,
            PriceDaily.low > 0,
            PriceDaily.high >= PriceDaily.low,
        )
        .order_by(PriceDaily.date.desc())
        .limit(1)
    ).first()
    if row is None:
        return candle_execution_grade(None)
    calendar_status = db.scalar(
        select(TradingCalendar.status).where(TradingCalendar.date == row.date)
    )
    result = candle_execution_grade(
        {
            "status": row.status,
            "close": row.close,
            "raw_close": row.raw_close,
            "adj_factor": row.adj_factor,
            "adjustment_status": row.adjustment_status,
            "volume_basis": row.volume_basis,
            "volume": row.volume,
            "calendar_status": calendar_status,
            "source": row.source,
            "is_demo": row.is_demo,
        }
    )
    result["date"] = row.date.isoformat()
    return result


def official_session_dates(db: Session, start: date, end: date) -> frozenset[date]:
    """Return dates explicitly verified as official EGX sessions."""
    rows = db.scalars(
        select(TradingCalendar.date).where(
            TradingCalendar.status == CAL_OFFICIAL_SESSION,
            TradingCalendar.date >= start,
            TradingCalendar.date <= end,
        )
    ).all()
    return frozenset(rows)
