from __future__ import annotations

import math
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Position, PriceDaily, Stock, Transaction

FEE_RATE = 0.0015
START_CASH = 1_000_000.0


def _last_close(db: Session, stock_id: int) -> float | None:
    v = db.scalar(
        select(PriceDaily.close)
        .where(PriceDaily.stock_id == stock_id)
        .order_by(PriceDaily.date.desc())
        .limit(1)
    )
    return float(v) if v is not None else None


def _cash_balance(db: Session) -> float:
    """Cash = start capital - buy outflows (incl. fees) + sell inflows (net of fees)."""
    buys = db.scalars(select(Transaction).where(Transaction.side == "BUY")).all()
    sells = db.scalars(select(Transaction).where(Transaction.side == "SELL")).all()
    return START_CASH - sum(t.quantity * t.price + t.fee for t in buys) + sum(
        t.quantity * t.price - t.fee for t in sells
    )


def execute_trade(db: Session, symbol: str, side: str, quantity: float, price: float | None = None) -> dict:
    side = side.upper()
    if side not in ("BUY", "SELL"):
        raise ValueError("side must be BUY or SELL")
    if not math.isfinite(quantity) or quantity <= 0:
        raise ValueError("quantity must be a positive number")

    stock = db.scalar(select(Stock).where(Stock.symbol == symbol.upper()))
    if stock is None:
        raise ValueError(f"Unknown symbol: {symbol}")
    if price is None:
        price = _last_close(db, stock.id)
    if price is None or not math.isfinite(price) or price <= 0:
        raise ValueError("No valid price available for this stock")

    fee = round(quantity * price * FEE_RATE, 2)
    now = datetime.now(timezone.utc)
    pos = db.scalar(select(Position).where(Position.stock_id == stock.id))

    if side == "BUY":
        cost = quantity * price + fee
        cash = _cash_balance(db)
        if cost > cash + 1e-6:
            raise ValueError(
                f"الرصيد النقدي غير كافٍ: المطلوب {round(cost, 2)} ج.م والمتاح {round(cash, 2)} ج.م"
            )
        if pos is None:
            pos = Position(stock_id=stock.id, quantity=quantity, avg_price=(quantity * price + fee) / quantity)
            db.add(pos)
        else:
            total_qty = pos.quantity + quantity
            pos.avg_price = (pos.quantity * pos.avg_price + quantity * price + fee) / total_qty
            pos.quantity = total_qty
            pos.updated_at = now
        realized = 0.0
    else:
        if pos is None or pos.quantity < quantity:
            raise ValueError("لا تملك كمية كافية من هذا السهم للبيع")
        realized = round(quantity * (price - pos.avg_price) - fee, 2)
        pos.quantity = round(pos.quantity - quantity, 4)
        pos.realized_pnl = round((pos.realized_pnl or 0) + realized, 2)
        pos.updated_at = now

    tx = Transaction(
        stock_id=stock.id,
        side=side,
        quantity=quantity,
        price=price,
        fee=fee,
        realized_pnl=realized,
        executed_at=now,
    )
    db.add(tx)
    db.commit()
    db.refresh(tx)
    return {
        "id": tx.id,
        "symbol": stock.symbol,
        "side": side,
        "quantity": quantity,
        "price": price,
        "fee": fee,
        "realized_pnl": realized,
        "executed_at": now.isoformat(),
    }


def portfolio_summary(db: Session) -> dict:
    positions = db.scalars(select(Position).where(Position.quantity > 0)).all()
    stocks = {s.id: s for s in db.scalars(select(Stock)).all()}
    rows = []
    total_mv = 0.0
    total_cost = 0.0
    for p in positions:
        close = _last_close(db, p.stock_id) or p.avg_price
        mv = close * p.quantity
        cost = p.avg_price * p.quantity
        total_mv += mv
        total_cost += cost
        stock = stocks[p.stock_id]
        rows.append(
            {
                "symbol": stock.symbol,
                "name_ar": stock.name_ar,
                "quantity": p.quantity,
                "avg_price": round(p.avg_price, 2),
                "current_price": round(close, 2),
                "market_value": round(mv, 2),
                "cost_basis": round(cost, 2),
                "unrealized_pnl": round(mv - cost, 2),
                "pnl_pct": round((mv / cost - 1) * 100, 2) if cost else 0.0,
                "realized_pnl": round(p.realized_pnl or 0, 2),
                "is_demo": True,
            }
        )
    for r in rows:
        r["weight_pct"] = round(r["market_value"] / total_mv * 100, 2) if total_mv else 0.0

    sells = db.scalars(select(Transaction).where(Transaction.side == "SELL")).all()
    cash = _cash_balance(db)
    realized = sum(t.realized_pnl for t in sells)
    unrealized = total_mv - total_cost

    txs = db.scalars(select(Transaction).order_by(Transaction.executed_at.desc()).limit(50)).all()
    history = [
        {
            "id": t.id,
            "symbol": stocks[t.stock_id].symbol,
            "name_ar": stocks[t.stock_id].name_ar,
            "side": t.side,
            "quantity": t.quantity,
            "price": round(t.price, 2),
            "fee": round(t.fee, 2),
            "realized_pnl": round(t.realized_pnl or 0, 2),
            "executed_at": t.executed_at.isoformat(),
        }
        for t in txs
    ]

    return {
        "start_cash": START_CASH,
        "cash": round(cash, 2),
        "market_value": round(total_mv, 2),
        "cost_basis": round(total_cost, 2),
        "equity": round(cash + total_mv, 2),
        "unrealized_pnl": round(unrealized, 2),
        "realized_pnl": round(realized, 2),
        "total_pnl": round(unrealized + realized, 2),
        "return_pct": round(((cash + total_mv) / START_CASH - 1) * 100, 2),
        "positions": rows,
        "transactions": history,
        "is_demo": True,
        "note_ar": "محفظة افتراضية للتعلم والاختبار فقط — لا ترسل أي أوامر حقيقية.",
    }
