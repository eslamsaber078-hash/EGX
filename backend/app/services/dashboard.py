from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import Fundamental, NewsItem, Signal, Stock, WatchlistItem
from app.services.config_store import get_signal_config, get_setting
from app.services.market_data import data_end_date, latest_index, latest_quotes
from app.services.news import news_availability
from app.services.serializers import signal_to_dict
from app.services.verification import consumption_state


def latest_signals(db: Session) -> list[tuple[Signal, Stock]]:
    ids = select(func.max(Signal.id)).group_by(Signal.stock_id).scalar_subquery()
    rows = db.execute(
        select(Signal, Stock).join(Stock, Signal.stock_id == Stock.id).where(Signal.id.in_(ids))
    ).all()
    return [(s, st) for s, st in rows]


def meta_payload(db: Session) -> dict:
    s = get_settings()
    sync = get_setting(db, "last_sync", {})
    cycle = get_setting(db, "last_cycle", {})
    verification = get_setting(db, "tv_verification", None)
    has_live_fund = (
        db.scalar(select(Fundamental.id).where(Fundamental.is_demo.is_(False)).limit(1)) is not None
    )
    return {
        "app": s.app_name,
        "demo_mode": s.demo_mode,
        "provider": s.market_data_provider,
        "is_demo_data": bool(sync.get("is_demo", True)),
        "last_update": sync.get("at"),
        "last_cycle_ok": cycle.get("ok"),
        "last_error": get_setting(db, "last_error", {}) or None,
        "data_end_date": data_end_date(db).isoformat() if data_end_date(db) else None,
        "secondary_source": None if s.demo_mode else "tradingview",
        "verification": verification,
        "fundamentals_available": has_live_fund,
        "indices_available": latest_index(db, "EGX30") is not None,
        "news": news_availability(db),
        "config": get_signal_config(db),
        "disclaimer_ar": (
            "أداة بحث ومساعدة على القرار فقط. لا تنفذ أوامر تداول. "
            "الدرجات ليست احتمالات ربح، والأداء التاريخي لا يضمن النتائج المستقبلية."
        ),
    }


def dashboard_payload(db: Session) -> dict:
    pairs = latest_signals(db)
    stock_ids = [st.id for _, st in pairs]
    quotes = latest_quotes(db, stock_ids)
    verification = get_setting(db, "tv_stock_verification", {})
    config = get_signal_config(db)
    max_stale = int(config["max_stale_days"])

    items = []
    for sig, stock in pairs:
        q = quotes.get(stock.id)
        reference_date = q.get("date") if q else None
        consumed = consumption_state(verification, stock.symbol, reference_date=reference_date)
        item = signal_to_dict(
            sig,
            stock,
            reference_date=reference_date,
            max_stale_days=max_stale,
            verification_state=consumed["state"],
            execution_grade=q.get("execution_grade") if q else False,
        )
        if q:
            item["change_pct"] = q["change_pct"]
            item["volume"] = q["volume"]
        item["verified"] = consumed["reference_verified"]
        item["verification_reason"] = consumed.get("reason")
        item["verification_state_ar"] = consumed.get("state_ar")
        items.append(item)

    counts = {
        "monitored": len(items),
        # Research counts stay visible; execution readiness is counted apart.
        "buy": sum(1 for i in items if i["research_actionable"] and i["action"] == "BUY"),
        "sell": sum(1 for i in items if i["research_actionable"] and i["action"] == "SELL"),
        "hold": sum(1 for i in items if i["state"] == "HOLD"),
        "expired": sum(1 for i in items if i["state"] == "EXPIRED"),
        "invalidated": sum(1 for i in items if i["state"] == "INVALIDATED"),
        "execution_ready": sum(1 for i in items if i["execution_eligible"]),
    }

    current = [i for i in items if i["state"] in ("ACTIVE", "HOLD")]
    # Keep research BUY signals visible even when execution is blocked; each
    # item carries execution_eligible=False plus the blocking reasons.
    buy_sorted = sorted(
        [i for i in current if i["research_actionable"]], key=lambda i: i["total_score"], reverse=True
    )
    best = buy_sorted[:5]
    if len(best) < 5:
        hold_sorted = sorted([i for i in current if i["action"] != "SELL"], key=lambda i: i["total_score"], reverse=True)
        seen = {b["symbol"] for b in best}
        best += [i for i in hold_sorted if i["symbol"] not in seen][: 5 - len(best)]

    recent = sorted(items, key=lambda i: i["created_at"] or "", reverse=True)[:8]

    changes = [i for i in items if "change_pct" in i]
    advancers = sum(1 for i in changes if i["change_pct"] > 0)
    decliners = sum(1 for i in changes if i["change_pct"] < 0)
    unchanged = len(changes) - advancers - decliners
    egx30 = latest_index(db, "EGX30")
    egx70 = latest_index(db, "EGX70")
    if egx30 and egx30["change_pct"] > 0.3 and advancers >= decliners:
        direction_ar = "السوق يميل للصعود"
    elif egx30 and egx30["change_pct"] < -0.3 and decliners >= advancers:
        direction_ar = "السوق يميل للهبوط"
    elif egx30 is None and changes and advancers >= decliners * 1.3:
        direction_ar = "السوق يميل للصعود"
    elif egx30 is None and changes and decliners >= advancers * 1.3:
        direction_ar = "السوق يميل للهبوط"
    else:
        direction_ar = "السوق يتداول عرضيًا"

    gainers = sorted(changes, key=lambda i: i["change_pct"], reverse=True)[:5]
    losers = sorted(changes, key=lambda i: i["change_pct"])[:5]

    watch_rows = db.execute(
        select(WatchlistItem, Stock).join(Stock, WatchlistItem.stock_id == Stock.id)
    ).all()
    by_symbol = {i["symbol"]: i for i in items}
    watchlist = []
    for _, stock in watch_rows:
        row = by_symbol.get(stock.symbol)
        if row:
            watchlist.append(row)

    news_count = int(db.scalar(select(func.count(NewsItem.id))) or 0)
    news = news_availability(db)
    news["items"] = []
    news["count"] = news_count
    if news_count:
        news_rows = db.scalars(select(NewsItem).order_by(NewsItem.published_at.desc()).limit(5)).all()
        news["items"] = [
            {
                "title": n.title,
                "summary": n.summary,
                "url": n.url,
                "source": n.source,
                "sentiment": n.sentiment,
                "impact": n.impact,
                "published_at": n.published_at.isoformat(),
            }
            for n in news_rows
        ]

    sync = get_setting(db, "last_sync", {})
    return {
        "meta": {
            "demo_mode": get_settings().demo_mode,
            "is_demo_data": bool(sync.get("is_demo", True)),
            "provider": sync.get("provider", get_settings().market_data_provider),
            "last_update": sync.get("at"),
            "disclaimer_ar": meta_payload(db)["disclaimer_ar"],
        },
        "indices": [i for i in (egx30, egx70) if i],
        "market": {
            "direction_ar": direction_ar,
            "advancers": advancers,
            "decliners": decliners,
            "unchanged": unchanged,
        },
        "counts": counts,
        "best_opportunities": best,
        "recent_signals": recent,
        "movers": {"gainers": gainers, "losers": losers},
        "watchlist": watchlist,
        "news": news,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
