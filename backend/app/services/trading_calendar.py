"""Unified EGX trading-calendar layer (Phase 2.2).

Calendar status is only ever asserted from an official source or an explicit
operator decision.  Stored price rows are recorded as *evidence*
(``observed_price_rows``) but never promote a date: a missing bar can be a
provider outage, and a flat bar can be a suspended stock — neither proves a
holiday, and neither proves a session either.

Date grouping uses Africa/Cairo, matching the market clock.
"""
from __future__ import annotations

import csv
import logging
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.entities import (
    CAL_MARKET_SUSPENSION,
    CAL_OFFICIAL_HOLIDAY,
    CAL_OFFICIAL_SESSION,
    CAL_PROVIDER_OUTAGE,
    CAL_UNKNOWN,
    PriceDaily,
    TradingCalendar,
    utcnow,
)

logger = logging.getLogger(__name__)

MARKET_TZ = ZoneInfo("Africa/Cairo")

VALID_STATUSES = {
    CAL_OFFICIAL_SESSION,
    CAL_OFFICIAL_HOLIDAY,
    CAL_MARKET_SUSPENSION,
    CAL_PROVIDER_OUTAGE,
    CAL_UNKNOWN,
}
# Only these may be imported from a calendar file; PROVIDER_OUTAGE is an
# operational observation and UNKNOWN is the absence of a decision.
OFFICIAL_STATUSES = {CAL_OFFICIAL_SESSION, CAL_OFFICIAL_HOLIDAY, CAL_MARKET_SUSPENSION}


def cairo_today(now: datetime | None = None) -> date:
    return (now or datetime.now(MARKET_TZ)).astimezone(MARKET_TZ).date()


def get_entry(db: Session, day: date) -> TradingCalendar | None:
    return db.scalar(select(TradingCalendar).where(TradingCalendar.date == day))


def set_status(
    db: Session,
    day: date,
    status: str,
    *,
    source: str,
    confidence: float,
    evidence: str = "",
    commit: bool = True,
) -> TradingCalendar:
    """Upsert the calendar status for ``day``. Never deletes rows."""
    if status not in VALID_STATUSES:
        raise ValueError(f"Unknown calendar status: {status}")
    if not 0.0 <= float(confidence) <= 1.0:
        raise ValueError("confidence must be within [0, 1]")
    entry = get_entry(db, day)
    if entry is None:
        entry = TradingCalendar(date=day)
        db.add(entry)
    entry.status = status
    entry.source = source[:100]
    entry.confidence = float(confidence)
    entry.evidence = evidence
    entry.updated_at = utcnow()
    if commit:
        db.commit()
    return entry


def status_for(db: Session, day: date) -> str:
    entry = get_entry(db, day)
    return entry.status if entry is not None else CAL_UNKNOWN


def is_official_session(db: Session, day: date) -> bool:
    return status_for(db, day) == CAL_OFFICIAL_SESSION


def is_settled_session(db: Session, day: date) -> bool:
    """True when a date is known to be a session and is not the live one.

    Dates whose calendar status is UNKNOWN still count as settled when they
    are strictly before today: the candle itself will be FINAL because the
    session has closed.  This keeps horizon evaluation working while the
    official calendar is not yet licensed, without inventing statuses.

    Critically: we never promote a date from price-row existence alone.
    UNKNOWN means we have no authoritative basis to call it a session
    or a holiday — it could be a provider outage, a suspended stock,
    or a genuine holiday.
    """
    if day >= cairo_today():
        return False
    status = status_for(db, day)
    # UNKNOWN does NOT count as a settled session for forward evaluation:
    # we only count observed FINAL sessions.  UNKNOWN dates remain pending
    # until an official calendar or operator decision assigns them a status.
    return status == CAL_OFFICIAL_SESSION


def is_unknown_session(db: Session, day: date) -> bool:
    """Return True when the calendar status for *day* is explicitly UNKNOWN."""
    return status_for(db, day) == CAL_UNKNOWN


def ensure_unknown_from_observed_rows(db: Session, *, since: date | None = None) -> int:
    """Refresh calendar entries from observed price rows, setting STATUS to UNKNOWN.

    This function creates or updates TradingCalendar rows with status=UNKNOWN
    for dates that have stored price data but no official status.  It does NOT
    upgrade any date from UNKNOWN to any other status — absence of bars is not
    proof of a holiday, and a flat bar is not proof of a session.

    Returns the number of dates touched (created or updated).
    """
    from app.models.entities import CAL_UNKNOWN
    query = select(PriceDaily.date, func.count(PriceDaily.id)).group_by(PriceDaily.date)
    if since is not None:
        query = query.where(PriceDaily.date >= since)
    counts = dict(db.execute(query).all())
    existing = {}
    if counts:
        existing = {
            row.date: row
            for row in db.scalars(
                select(TradingCalendar).where(TradingCalendar.date.in_(list(counts)))
            ).all()
        }

    touched = 0
    for day, count in counts.items():
        entry = existing.get(day)
        if entry is None:
            db.add(
                TradingCalendar(
                    date=day,
                    status=CAL_UNKNOWN,
                    source="OBSERVED_PRICE_ROWS",
                    confidence=0.0,
                    observed_price_rows=int(count),
                    evidence="عدد الصفوف السعرية المخزنة فقط؛ لا يوجد مصدر تقويم رسمي مسجل لهذا التاريخ. "
                    "لا تُستنتج حالة السوق من غياب السجلات وحدها.",
                )
            )
            touched += 1
        elif entry.status != CAL_UNKNOWN:
            entry.status = CAL_UNKNOWN
            entry.source = "OBSERVED_PRICE_ROWS"
            entry.confidence = 0.0
            entry.observed_price_rows = int(count)
            entry.evidence = "تم إعادة تصنيف الحالة إلى UNKNOWN لحذف الاستنتاج غير المبرر."
            entry.updated_at = utcnow()
            touched += 1
        elif entry.observed_price_rows != int(count):
            entry.observed_price_rows = int(count)
            entry.updated_at = utcnow()
            touched += 1
    if touched:
        db.commit()
    return touched


def record_evidence(db: Session, *, since: date | None = None) -> int:
    """Refresh observed-row counts for stored price dates.

    Creates UNKNOWN entries for dates that have no calendar row yet and only
    updates evidence fields on existing rows. The status is never touched.
    Returns the number of dates seen.
    """
    query = select(PriceDaily.date, func.count(PriceDaily.id)).group_by(PriceDaily.date)
    if since is not None:
        query = query.where(PriceDaily.date >= since)
    counts = dict(db.execute(query).all())
    existing = {
        row.date: row
        for row in db.scalars(
            select(TradingCalendar).where(TradingCalendar.date.in_(list(counts)))
        ).all()
    } if counts else {}

    touched = 0
    for day, count in counts.items():
        entry = existing.get(day)
        if entry is None:
            db.add(
                TradingCalendar(
                    date=day,
                    status=CAL_UNKNOWN,
                    source="OBSERVED_PRICE_ROWS",
                    confidence=0.0,
                    observed_price_rows=int(count),
                    evidence="عدد الصفوف السعرية المخزنة فقط؛ لا يوجد مصدر تقويم رسمي مسجل لهذا التاريخ",
                )
            )
            touched += 1
        elif entry.observed_price_rows != int(count):
            entry.observed_price_rows = int(count)
            entry.updated_at = utcnow()
            touched += 1
    if touched:
        db.commit()
    return len(counts)


def record_provider_outage(db: Session, day: date, *, detail: str = "") -> TradingCalendar | None:
    """Flag today's fetch failure, but never overwrite an official status."""
    entry = get_entry(db, day)
    if entry is not None and entry.status in OFFICIAL_STATUSES:
        return entry
    return set_status(
        db,
        day,
        CAL_PROVIDER_OUTAGE,
        source="SYNC_PROVIDER",
        confidence=0.0,
        evidence=detail or "فشل جلب بيانات الجلسة من المزود؛ لا استنتاج عن حالة السوق",
    )


def import_official_calendar(db: Session, path: str | Path) -> dict:
    """Import a CSV of officially sourced dates.

    Expected header: ``date,status,source,confidence,evidence``.
    Only OFFICIAL_SESSION / OFFICIAL_HOLIDAY / MARKET_SUSPENSION are accepted;
    every other row is skipped and reported, never silently converted.
    """
    path = Path(path)
    stats = {"imported": 0, "skipped_status": 0, "skipped_invalid": 0, "statuses": {}}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"date", "status", "source"}
        if not required.issubset({(name or "").strip().lower() for name in reader.fieldnames or []}):
            raise ValueError(f"CSV must contain columns: {sorted(required)}")
        for raw in reader:
            row = {(key or "").strip().lower(): (value or "").strip() for key, value in raw.items()}
            try:
                day = date.fromisoformat(row["date"])
            except (KeyError, ValueError):
                stats["skipped_invalid"] += 1
                continue
            status = row["status"].upper()
            if status not in OFFICIAL_STATUSES:
                stats["skipped_status"] += 1
                continue
            try:
                confidence = float(row.get("confidence") or 1.0)
            except ValueError:
                stats["skipped_invalid"] += 1
                continue
            source = row.get("source") or "OFFICIAL_CALENDAR_IMPORT"
            set_status(
                db,
                day,
                status,
                source=source,
                confidence=confidence,
                evidence=row.get("evidence") or "مصدر تقويم رسمي مستورد",
                commit=False,
            )
            stats["imported"] += 1
            stats["statuses"][status] = stats["statuses"].get(status, 0) + 1
    db.commit()
    logger.info("Calendar import %s: %s", path, stats)
    return stats


def summary(db: Session) -> dict:
    rows = db.execute(
        select(TradingCalendar.status, func.count(TradingCalendar.id)).group_by(TradingCalendar.status)
    ).all()
    return {status: int(count) for status, count in rows}
