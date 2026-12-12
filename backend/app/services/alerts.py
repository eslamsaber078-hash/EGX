from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import AlertPreference, Notification, Signal, Stock, WatchlistItem
from app.services.config_store import get_alert_preferences

logger = logging.getLogger(__name__)


def notify_for_signal(db: Session, signal: Signal, stock: Stock, pref: AlertPreference | None = None) -> Notification | None:
    pref = pref or get_alert_preferences(db)
    if not pref.enabled or not pref.in_app:
        return None
    types = pref.signal_types or ["BUY"]
    if signal.action not in types:
        return None
    if signal.total_score < pref.min_score:
        return None
    if pref.watchlist_only:
        watched = db.scalar(select(WatchlistItem.id).where(WatchlistItem.stock_id == stock.id))
        if not watched:
            return None

    action_ar = {"BUY": "شراء", "SELL": "بيع", "HOLD": "انتظار"}[signal.action]
    title = f"إشارة {action_ar} جديدة: {stock.name_ar} ({stock.symbol})"
    body = (
        f"الدرجة الإجمالية {signal.total_score:.1f}/100 عند سعر {signal.price:,.2f} ج.م. "
        f"{signal.reasons[0] if signal.reasons else ''}"
    )
    item = Notification(signal_id=signal.id, title=title, body=body)
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def unread_count(db: Session) -> int:
    rows = db.scalars(select(Notification.id).where(Notification.is_read.is_(False))).all()
    return len(rows)


def notification_payload(n: Notification, stock_symbol: str | None = None) -> dict:
    return {
        "id": n.id,
        "signal_id": n.signal_id,
        "title": n.title,
        "body": n.body,
        "created_at": _iso(n.created_at),
        "is_read": n.is_read,
        "symbol": stock_symbol,
    }


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()
