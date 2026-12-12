from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models.entities import Position, Transaction
from app.schemas.requests import TradeRequest
from app.services.portfolio import execute_trade, portfolio_summary

router = APIRouter()


@router.get("/portfolio")
def get_portfolio(db: Session = Depends(get_db)) -> dict:
    return portfolio_summary(db)


@router.post("/portfolio/trade")
def trade(payload: TradeRequest, db: Session = Depends(get_db)) -> dict:
    try:
        tx = execute_trade(db, payload.symbol, payload.side, payload.quantity, payload.price)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"transaction": tx, "portfolio": portfolio_summary(db)}


@router.post("/portfolio/reset")
def reset_portfolio(db: Session = Depends(get_db)) -> dict:
    db.execute(delete(Transaction))
    db.execute(delete(Position))
    db.commit()
    return {"ok": True, "portfolio": portfolio_summary(db)}


@router.delete("/portfolio/positions/{symbol}")
def close_position(symbol: str, db: Session = Depends(get_db)) -> dict:
    from app.models.entities import Stock

    stock = db.scalar(select(Stock).where(Stock.symbol == symbol.upper()))
    if stock is None:
        raise HTTPException(status_code=404, detail="السهم غير موجود")
    pos = db.scalar(select(Position).where(Position.stock_id == stock.id))
    if pos is None or pos.quantity <= 0:
        raise HTTPException(status_code=400, detail="لا توجد كمية مفتوحة لهذا السهم")
    try:
        from app.services.portfolio import _last_close

        price = _last_close(db, stock.id)
        tx = execute_trade(db, stock.symbol, "SELL", pos.quantity, price)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"transaction": tx, "portfolio": portfolio_summary(db)}
