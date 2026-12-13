from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models.entities import Signal, Stock, WatchlistItem
from app.services.config_store import get_setting, get_signal_config
from app.services.dashboard import latest_signals
from app.services.freshness import signal_state
from app.services.market_data import latest_quotes
from app.services.serializers import signal_to_dict
from app.services.verification import consumption_state

router = APIRouter()


@router.get("/signals")
def list_signals(
    action: str | None = None,
    status: str | None = None,
    symbol: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict:
    stmt = select(Signal, Stock).join(Stock, Signal.stock_id == Stock.id)
    if action:
        stmt = stmt.where(Signal.action == action.upper())
    if status:
        stmt = stmt.where(Signal.status == status.upper())
    if symbol:
        stmt = stmt.where(Stock.symbol == symbol.upper())
    stmt = stmt.order_by(Signal.created_at.desc(), Signal.id.desc()).limit(limit)
    rows = db.execute(stmt).all()
    max_stale = int(get_signal_config(db)["max_stale_days"])
    verification = get_setting(db, "tv_stock_verification", {})
    quotes = latest_quotes(db, [st.id for _, st in rows])
    items = []
    for s, st in rows:
        q = quotes.get(st.id, {})
        consumed = consumption_state(verification, st.symbol, reference_date=q.get("date"))
        items.append(
            signal_to_dict(
                s,
                st,
                reference_date=q.get("date"),
                max_stale_days=max_stale,
                verification_state=consumed["state"],
                execution_grade=q.get("execution_grade", False),
            )
        )
    return {"items": items, "count": len(rows)}


@router.get("/signals/latest")
def latest(db: Session = Depends(get_db)) -> dict:
    pairs = latest_signals(db)
    quotes = latest_quotes(db, [st.id for _, st in pairs])
    max_stale = int(get_signal_config(db)["max_stale_days"])
    verification = get_setting(db, "tv_stock_verification", {})
    items = []
    for s, st in pairs:
        q = quotes.get(st.id, {})
        consumed = consumption_state(verification, st.symbol, reference_date=q.get("date"))
        items.append(
            signal_to_dict(
                s,
                st,
                reference_date=q.get("date"),
                max_stale_days=max_stale,
                verification_state=consumed["state"],
                execution_grade=q.get("execution_grade", False),
            )
        )
    return {"items": items}


@router.get("/watchlist")
def get_watchlist(db: Session = Depends(get_db)) -> dict:
    rows = db.execute(
        select(WatchlistItem, Stock).join(Stock, WatchlistItem.stock_id == Stock.id)
    ).all()
    ids = [st.id for _, st in rows]
    quotes = latest_quotes(db, ids)
    latest_by_stock = {st.id: s for s, st in latest_signals(db)}
    max_stale = int(get_signal_config(db)["max_stale_days"])
    verification = get_setting(db, "tv_stock_verification", {})
    items = []
    for w, stock in rows:
        quote = quotes.get(stock.id, {})
        sig = latest_by_stock.get(stock.id)
        consumed = consumption_state(verification, stock.symbol, reference_date=quote.get("date"))
        state = (
            signal_state(
                sig,
                reference_date=quote.get("date"),
                max_stale_days=max_stale,
                verification_state=consumed["state"],
                execution_grade=quote.get("execution_grade", False),
            )
            if sig is not None
            else None
        )
        items.append(
            {
                "symbol": stock.symbol,
                "name_ar": stock.name_ar,
                "price": quote.get("close"),
                "change_pct": quote.get("change_pct"),
                "signal": sig.action if sig else None,
                "score": sig.total_score if sig else None,
                "signal_state": state["state"] if state else None,
                "signal_actionable": state["actionable"] if state else False,
                "execution_eligible": state["execution_eligible"] if state else False,
                "verification_state": consumed["state"],
                "verification_reason": consumed.get("reason"),
                "data_date": state["data_date"] if state else None,
                "added_at": w.added_at.isoformat(),
            }
        )
    return {"items": items, "count": len(items)}


@router.post("/watchlist/{symbol}")
def add_watch(symbol: str, db: Session = Depends(get_db)) -> dict:
    stock = db.scalar(select(Stock).where(Stock.symbol == symbol.upper()))
    if stock is None:
        raise HTTPException(status_code=404, detail="السهم غير موجود")
    exists = db.scalar(select(WatchlistItem).where(WatchlistItem.stock_id == stock.id))
    if exists is None:
        db.add(WatchlistItem(stock_id=stock.id))
        db.commit()
    return {"ok": True, "symbol": stock.symbol, "in_watchlist": True}


@router.delete("/watchlist/{symbol}")
def remove_watch(symbol: str, db: Session = Depends(get_db)) -> dict:
    stock = db.scalar(select(Stock).where(Stock.symbol == symbol.upper()))
    if stock is None:
        raise HTTPException(status_code=404, detail="السهم غير موجود")
    item = db.scalar(select(WatchlistItem).where(WatchlistItem.stock_id == stock.id))
    if item is not None:
        db.delete(item)
        db.commit()
    return {"ok": True, "symbol": stock.symbol, "in_watchlist": False}
