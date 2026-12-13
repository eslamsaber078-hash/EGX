from __future__ import annotations

from datetime import date, datetime, timezone

from app.models.entities import Notification, Signal, Stock
from app.services.freshness import signal_state
from app.services.verification import MISMATCH, VERIFIED, consumption_state


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def verification_status(verification: dict | None, symbol: str) -> bool | None:
    """True only when a stored report still revalidates to ``VERIFIED``.

    Legacy ``ok=True`` records are deliberately *not* reported as verified:
    they lack current evidence.  ``False`` is returned for an explicit or
    legacy mismatch, and ``None`` when no trustworthy verdict exists.
    """
    state = consumption_state(verification, symbol)["state"]
    if state == VERIFIED:
        return True
    if state == MISMATCH:
        return False
    return None


def signal_to_dict(
    sig: Signal,
    stock: Stock,
    *,
    reference_date: date | datetime | None = None,
    max_stale_days: int = 4,
    verification_state: str | None = None,
    execution_grade: bool | None = None,
) -> dict:
    state = signal_state(
        sig,
        reference_date=reference_date,
        max_stale_days=max_stale_days,
        verification_state=verification_state,
        execution_grade=execution_grade,
    )
    return {
        "id": sig.id,
        "symbol": stock.symbol,
        "name": stock.name,
        "name_ar": stock.name_ar,
        "sector": stock.sector,
        "sector_ar": stock.sector_ar,
        "action": sig.action,
        "total_score": sig.total_score,
        "technical_score": sig.technical_score,
        "fundamental_score": sig.fundamental_score,
        "news_score": sig.news_score,
        "price": sig.price,
        "created_at": _iso(sig.created_at),
        "reasons": sig.reasons or [],
        "risks": sig.risks or [],
        "entry_low": sig.entry_low,
        "entry_high": sig.entry_high,
        "stop_loss": sig.stop_loss,
        "target1": sig.target1,
        "target2": sig.target2,
        "risk_reward": sig.risk_reward,
        "status": sig.status,
        "trend": sig.trend,
        "data_freshness": sig.data_freshness,
        "is_demo": sig.is_demo,
        **state,
    }


def notification_to_dict(n: Notification, symbol: str | None = None) -> dict:
    return {
        "id": n.id,
        "signal_id": n.signal_id,
        "title": n.title,
        "body": n.body,
        "created_at": _iso(n.created_at),
        "is_read": n.is_read,
        "symbol": symbol,
    }
