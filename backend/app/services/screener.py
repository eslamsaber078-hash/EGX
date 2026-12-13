from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.entities import Stock
from app.services.config_store import get_setting, get_signal_config
from app.services.dashboard import latest_signals
from app.services.market_data import latest_quotes
from app.services.serializers import signal_to_dict
from app.services.verification import consumption_state


def sectors(db: Session) -> list[dict]:
    stocks = db.query(Stock).filter(Stock.is_active.is_(True)).all()
    seen: dict[str, str] = {}
    for s in stocks:
        seen.setdefault(s.sector, s.sector_ar)
    return [{"key": k, "label_ar": v} for k, v in sorted(seen.items(), key=lambda kv: kv[1])]


def screener(
    db: Session,
    search: str | None = None,
    sector: str | None = None,
    action: str | None = None,
    trend: str | None = None,
    min_tech: float | None = None,
    min_fund: float | None = None,
    price_min: float | None = None,
    price_max: float | None = None,
    min_volume: int | None = None,
    sort: str = "score_desc",
    page: int = 1,
    page_size: int = 20,
) -> dict:
    pairs = latest_signals(db)
    quotes = latest_quotes(db, [st.id for _, st in pairs])
    verification = get_setting(db, "tv_stock_verification", {})
    config = get_signal_config(db)
    max_stale = int(config["max_stale_days"])
    rows = []
    for sig, stock in pairs:
        q = quotes.get(stock.id, {})
        consumed = consumption_state(verification, stock.symbol, reference_date=q.get("date"))
        item = signal_to_dict(
            sig,
            stock,
            reference_date=q.get("date"),
            max_stale_days=max_stale,
            verification_state=consumed["state"],
            execution_grade=q.get("execution_grade", False),
        )
        item["change_pct"] = q.get("change_pct")
        item["volume"] = q.get("volume")
        item["verified"] = consumed["reference_verified"]
        item["verification_reason"] = consumed.get("reason")

        if search:
            needle = search.strip().lower()
            hay = f"{stock.symbol} {stock.name} {stock.name_ar}".lower()
            if needle not in hay:
                continue
        if sector and stock.sector != sector:
            continue
        if action:
            wanted = action.upper()
            if sig.action != wanted:
                continue
            # Action filters mean "current research opportunities": expired
            # history must not surface.  Execution eligibility is reported on
            # each item instead of hiding a valid research action.
            if wanted in ("BUY", "SELL") and not item["research_actionable"]:
                continue
        if trend and sig.trend != trend:
            continue
        if min_tech is not None and (sig.technical_score or 0) < min_tech:
            continue
        if min_fund is not None and (sig.fundamental_score is None or sig.fundamental_score < min_fund):
            continue
        if price_min is not None and sig.price < price_min:
            continue
        if price_max is not None and sig.price > price_max:
            continue
        if min_volume is not None and (q.get("volume") or 0) < min_volume:
            continue
        rows.append(item)

    sorters = {
        "score_desc": lambda i: i["total_score"],
        "score_asc": lambda i: i["total_score"],
        "change_desc": lambda i: i.get("change_pct") or 0,
        "change_asc": lambda i: i.get("change_pct") or 0,
        "name": lambda i: i["symbol"],
        "volume_desc": lambda i: i.get("volume") or 0,
    }
    key = sorters.get(sort, sorters["score_desc"])
    rows.sort(key=key, reverse=sort not in ("score_asc", "change_asc", "name"))

    total = len(rows)
    page = max(1, page)
    page_size = max(1, min(500, page_size))
    start = (page - 1) * page_size
    return {
        "items": rows[start : start + page_size],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, (total + page_size - 1) // page_size),
        "filtered": True,
    }
