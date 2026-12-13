from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis.fundamental import analyze_fundamental
from app.analysis.technical import analyze_technical
from app.analysis.indicators import InsufficientData
from app.database.session import get_db
from app.models.entities import CANDLE_PROVISIONAL, Fundamental, PriceDaily, Signal, Stock, WatchlistItem
from app.services.config_store import get_setting, get_signal_config
from app.services.market_data import latest_quotes, prices_df
from app.services.news import news_availability, score_news
from app.services.screener import screener, sectors
from app.services.serializers import signal_to_dict
from app.services.verification import consumption_state

router = APIRouter()


@router.get("/sectors")
def list_sectors(db: Session = Depends(get_db)) -> dict:
    return {"items": sectors(db)}


@router.get("/stocks")
def list_stocks(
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
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=500),
    db: Session = Depends(get_db),
) -> dict:
    return screener(
        db,
        search=search,
        sector=sector,
        action=action,
        trend=trend,
        min_tech=min_tech,
        min_fund=min_fund,
        price_min=price_min,
        price_max=price_max,
        min_volume=min_volume,
        sort=sort,
        page=page,
        page_size=page_size,
    )


@router.get("/stocks/{symbol}")
def stock_detail(symbol: str, db: Session = Depends(get_db)) -> dict:
    stock = db.scalar(select(Stock).where(Stock.symbol == symbol.upper()))
    if stock is None:
        raise HTTPException(status_code=404, detail="السهم غير موجود")

    df = prices_df(db, stock.id)
    if df.empty:
        raise HTTPException(status_code=404, detail="لا توجد أسعار لهذا السهم")

    try:
        tech = analyze_technical(df)
    except InsufficientData as exc:
        tech = {"score": None, "error": str(exc), "indicators": {}, "components": [], "risks": [], "trend": "sideways", "trend_ar": "غير محدد"}

    fund_row = db.scalar(
        select(Fundamental).where(Fundamental.stock_id == stock.id).order_by(Fundamental.as_of.desc()).limit(1)
    )
    fund = analyze_fundamental(fund_row)
    n_score, news_briefs, news_reason = score_news(db, stock.id)

    hist = db.execute(
        select(Signal, Stock)
        .join(Stock, Signal.stock_id == Stock.id)
        .where(Signal.stock_id == stock.id)
        .order_by(Signal.created_at.desc(), Signal.id.desc())
        .limit(25)
    ).all()
    quote = latest_quotes(db, [stock.id]).get(stock.id)
    max_stale = int(get_signal_config(db)["max_stale_days"])
    verify_state = get_setting(db, "tv_stock_verification", {}) or {}
    reference_date = quote.get("date") if quote else None
    consumed = consumption_state(verify_state, stock.symbol, reference_date=reference_date)
    verification = {
        "available": bool(verify_state.get("available")),
        "at": verify_state.get("at"),
        **(verify_state.get("symbols") or {}).get(stock.symbol, {}),
        "state": consumed["state"],
        "state_ar": consumed.get("state_ar"),
        "reason": consumed.get("reason"),
        "reference_verified": consumed["reference_verified"],
        "report_age_minutes": consumed.get("report_age_minutes"),
    }
    vstate = consumed["state"]
    signals = [
        signal_to_dict(
            s,
            stock,
            reference_date=reference_date if quote and i == 0 else None,
            max_stale_days=max_stale,
            verification_state=vstate,
            execution_grade=quote.get("execution_grade", False) if quote else False,
        )
        for i, (s, _) in enumerate(hist)
    ]
    latest = signals[0] if signals else None

    watched = db.scalar(select(WatchlistItem.id).where(WatchlistItem.stock_id == stock.id)) is not None

    # Analysis uses FINAL candles only; the chart also shows the live bar.
    display = prices_df(db, stock.id, final_only=False)
    if display.empty:
        display = df
    chart = {
        "dates": [d.isoformat() for d in display["date"]],
        "open": [round(float(x), 2) for x in display["open"]],
        "high": [round(float(x), 2) for x in display["high"]],
        "low": [round(float(x), 2) for x in display["low"]],
        "close": [round(float(x), 2) for x in display["close"]],
        "volume": [int(x) for x in display["volume"]],
        "provisional": bool(quote and quote.get("provisional")),
    }

    return {
        "symbol": stock.symbol,
        "name": stock.name,
        "name_ar": stock.name_ar,
        "sector": stock.sector,
        "sector_ar": stock.sector_ar,
        "is_demo": stock.is_demo,
        "in_watchlist": watched,
        "verification": verification,
        "quote": quote,
        "chart": chart,
        "technical": tech,
        "fundamental": fund,
        "latest_signal": latest,
        "signals": signals,
        "news": {
            **news_availability(db),
            "score": n_score,
            "items": news_briefs,
            "reason_ar": news_reason or news_availability(db)["reason_ar"],
        },
        "bars": len(df),
    }


@router.get("/stocks/{symbol}/chart")
def stock_chart(symbol: str, range: str = "1Y", db: Session = Depends(get_db)) -> dict:
    stock = db.scalar(select(Stock).where(Stock.symbol == symbol.upper()))
    if stock is None:
        raise HTTPException(status_code=404, detail="السهم غير موجود")
    limits = {"1M": 22, "3M": 66, "6M": 130, "1Y": 260, "ALL": None}
    if range not in limits:
        raise HTTPException(status_code=400, detail="المدى الزمني غير مدعوم")
    df = prices_df(db, stock.id, limit=limits[range], final_only=False)
    last_status = db.scalar(
        select(PriceDaily.status)
        .where(PriceDaily.stock_id == stock.id)
        .order_by(PriceDaily.date.desc())
        .limit(1)
    )
    return {
        "symbol": stock.symbol,
        "range": range,
        "dates": [d.isoformat() for d in df["date"]],
        "close": [round(float(x), 2) for x in df["close"]],
        "volume": [int(x) for x in df["volume"]],
        "is_demo": stock.is_demo,
        "provisional": last_status == CANDLE_PROVISIONAL,
    }
