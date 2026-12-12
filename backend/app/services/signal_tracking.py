"""Signal tracking foundation (Phase 2.2).

Every stored signal gets forward-tracking rows at fixed horizons (5/10/20
finalized sessions).  The table records *what was decided* and *when the
outcome becomes measurable* — never a probability, an expected return, or any
number computed before the horizon has actually elapsed.

Outcome evaluation counts only FINAL candles of the stock itself: no calendar
inference, no provisional bars, no interpolation of missing sessions.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.entities import (
    CANDLE_FINAL,
    OUTCOME_COMPLETED,
    OUTCOME_INVALID,
    OUTCOME_PENDING,
    SIGNAL_TRACK_ACTIVE,
    SIGNAL_TRACK_INVALIDATED,
    PriceDaily,
    Signal,
    SignalOutcome,
    SignalTracking,
    Stock,
    utcnow,
)
from app.services.trading_calendar import MARKET_TZ, cairo_today

logger = logging.getLogger(__name__)

HORIZONS = (5, 10, 20)
STRATEGY_VERSION = "v1"


def signal_date_for(created_at: datetime) -> date:
    """Market date of a signal, using the Cairo clock."""
    moment = created_at if created_at.tzinfo else created_at.replace(tzinfo=timezone.utc)
    return moment.astimezone(MARKET_TZ).date()


def _invalidation_conditions(signal: Signal, horizon: int) -> list[dict]:
    conditions = [
        {"kind": "horizon_elapsed", "sessions": horizon, "basis": "FINAL candles only"},
    ]
    if signal.action in ("BUY", "SELL") and signal.stop_loss:
        conditions.insert(
            0,
            {
                "kind": "close_beyond_stop",
                "price": round(float(signal.stop_loss), 4),
                "basis": "FINAL close",
            },
        )
    return conditions


def track_signal(
    db: Session,
    signal: Signal,
    stock: Stock,
    *,
    snapshot=None,
    strategy_version: str = STRATEGY_VERSION,
    horizons: tuple[int, ...] = HORIZONS,
    commit: bool = True,
) -> list[SignalTracking]:
    """Ensure one tracking row per horizon exists for ``signal``."""
    day = signal_date_for(signal.created_at)
    entry = float(signal.price) if signal.price and float(signal.price) > 0 else None
    quality = snapshot.quality_status if snapshot is not None else "UNKNOWN"
    created: list[SignalTracking] = []
    for horizon in horizons:
        existing = db.scalar(
            select(SignalTracking).where(
                SignalTracking.stock_id == stock.id,
                SignalTracking.signal_date == day,
                SignalTracking.signal_type == signal.action,
                SignalTracking.horizon == horizon,
                SignalTracking.strategy_version == strategy_version,
            )
        )
        if existing is not None:
            continue
        tracking = SignalTracking(
            stock_id=stock.id,
            symbol=stock.symbol,
            signal_id=signal.id,
            snapshot_id=snapshot.id if snapshot is not None else None,
            signal_date=day,
            signal_type=signal.action,
            horizon=horizon,
            strategy_version=strategy_version,
            entry_price=entry,
            quality_status=quality,
            invalidation_conditions=_invalidation_conditions(signal, horizon),
        )
        tracking.outcome = SignalOutcome(
            status=OUTCOME_PENDING,
            sessions_elapsed=0,
            entry_price=entry,
        )
        try:
            # Savepoint: if the same identity is inserted by a concurrent cycle
            # between our lookup and flush, only this insert is rolled back.
            with db.begin_nested():
                db.add(tracking)
                db.flush()
        except IntegrityError:
            logger.info(
                "Tracking identity already exists for %s %s h%d",
                stock.symbol,
                signal.action,
                horizon,
            )
            continue
        created.append(tracking)
    if created and commit:
        db.commit()
    return created


def _final_bars(db: Session, stock_id: int, after: date, before: date) -> list[PriceDaily]:
    return list(
        db.scalars(
            select(PriceDaily)
            .where(
                PriceDaily.stock_id == stock_id,
                PriceDaily.status == CANDLE_FINAL,
                PriceDaily.date > after,
                PriceDaily.date < before,
            )
            .order_by(PriceDaily.date)
        ).all()
    )


def _entry_for(db: Session, tracking: SignalTracking) -> float | None:
    if tracking.entry_price and tracking.entry_price > 0:
        return float(tracking.entry_price)
    close = db.scalar(
        select(PriceDaily.close)
        .where(
            PriceDaily.stock_id == tracking.stock_id,
            PriceDaily.status == CANDLE_FINAL,
            PriceDaily.date <= tracking.signal_date,
        )
        .order_by(PriceDaily.date.desc())
        .limit(1)
    )
    return float(close) if close and float(close) > 0 else None


def evaluate_due_outcomes(
    db: Session,
    *,
    as_of: date | None = None,
    commit: bool = True,
) -> dict:
    """Fill outcomes whose horizon has fully elapsed in FINAL sessions.

    Rows below their horizon only have ``sessions_elapsed`` updated; no price
    numbers are written for them.
    """
    cutoff = as_of or cairo_today()
    rows = db.execute(
        select(SignalTracking, SignalOutcome)
        .join(SignalOutcome, SignalOutcome.tracking_id == SignalTracking.id)
        .where(SignalOutcome.status == OUTCOME_PENDING)
    ).all()
    summary = {"checked": 0, "waiting": 0, "completed": 0, "invalid": 0, "invalidated": 0}
    for tracking, outcome in rows:
        summary["checked"] += 1
        bars = _final_bars(db, tracking.stock_id, tracking.signal_date, cutoff)
        outcome.sessions_elapsed = len(bars)
        if len(bars) < tracking.horizon:
            summary["waiting"] += 1
            continue

        window = bars[: tracking.horizon]
        entry = _entry_for(db, tracking)
        if entry is None:
            outcome.status = OUTCOME_INVALID
            outcome.notes = "لا يوجد سعر مرجعي نهائي صالح"
            summary["invalid"] += 1
            continue

        closes = [float(b.close) for b in window]
        outcome.entry_price = round(entry, 6)
        outcome.exit_price = round(closes[-1], 6)
        outcome.return_pct = round((closes[-1] / entry - 1.0) * 100.0, 4)
        outcome.max_adverse_pct = round((min(closes) / entry - 1.0) * 100.0, 4)
        outcome.max_favorable_pct = round((max(closes) / entry - 1.0) * 100.0, 4)
        outcome.outcome_date = window[-1].date
        outcome.evaluated_at = utcnow()
        outcome.status = OUTCOME_COMPLETED
        outcome.data_quality = "FINAL_ONLY"
        summary["completed"] += 1

        stop = next(
            (c.get("price") for c in (tracking.invalidation_conditions or []) if c.get("kind") == "close_beyond_stop"),
            None,
        )
        if stop:
            if tracking.signal_type == "BUY" and min(closes) < float(stop):
                tracking.invalidation_state = SIGNAL_TRACK_INVALIDATED
                summary["invalidated"] += 1
            elif tracking.signal_type == "SELL" and max(closes) > float(stop):
                tracking.invalidation_state = SIGNAL_TRACK_INVALIDATED
                summary["invalidated"] += 1
        tracking.invalidation_state = tracking.invalidation_state or SIGNAL_TRACK_ACTIVE

    if commit:
        db.commit()
    return summary
