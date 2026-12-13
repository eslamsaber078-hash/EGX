from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.data_providers.base import MarketDataProvider
from app.data_providers.demo import demo_fundamentals
from app.data_providers.registry import get_provider
from app.data_providers.universe import INDEX_META
from app.core.config import get_settings
from app.models.entities import (
    ADJ_ADJUSTED,
    ADJ_UNKNOWN,
    CANDLE_FINAL,
    CANDLE_PROVISIONAL,
    Fundamental,
    IndexDaily,
    PriceDaily,
    Stock,
    TradingCalendar,
)
from app.services import tv_feed
from app.services.config_store import set_setting
from app.services.data_quality import clean_frame
from app.services.execution import candle_execution_grade, official_session_dates
from app.services.news import sync_news
from app.services.trading_calendar import cairo_today, record_evidence
from app.services.verification import (
    ALL_STATES,
    MISMATCH,
    UNAVAILABLE,
    VERIFIED,
    evaluate_verification,
    resolve_index_write_date,
)

logger = logging.getLogger(__name__)

CAIRO = ZoneInfo("Africa/Cairo")

# Primary and secondary feeds must agree within half a percent on the last close.
_VERIFY_TOLERANCE = 0.005


def _fraction(value: float | None) -> float | None:
    return None if value is None else round(float(value) / 100.0, 6)


def _as_date(value) -> date:
    return value.date() if isinstance(value, pd.Timestamp) else value


def _finite(value) -> bool:
    try:
        return value is not None and float(value) == float(value)
    except (TypeError, ValueError):
        return False


def _epoch_to_utc(value) -> datetime | None:
    """Convert an epoch-seconds field to an aware UTC datetime, or None."""
    if not _finite(value):
        return None
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _cairo_date(value: datetime | None) -> date | None:
    return value.astimezone(CAIRO).date() if value is not None else None


def _provenance(provider_name: str, record: dict) -> dict:
    """Extract raw prices and adjustment metadata supplied by the provider."""
    raw = [record.get(c) for c in ("raw_open", "raw_high", "raw_low", "raw_close")]
    has_raw = all(_finite(v) for v in raw)
    factor = record.get("adj_factor")
    method = record.get("adjustment_method") or ""
    if provider_name.lower() == "yahoo":
        # Yahoo rows are always adjusted (adjclose ratio, or split fallback).
        status = ADJ_ADJUSTED
    else:
        status = ADJ_UNKNOWN
    return {
        "raw_open": float(raw[0]) if has_raw else None,
        "raw_high": float(raw[1]) if has_raw else None,
        "raw_low": float(raw[2]) if has_raw else None,
        "raw_close": float(raw[3]) if has_raw else None,
        "adj_factor": float(factor) if _finite(factor) else None,
        "adjustment_status": status,
        "adjustment_method": str(method)[:50],
        "adjustment_source": provider_name.upper(),
        # The provider does not document whether volume follows the price
        # basis; recording UNKNOWN prevents a false raw/adjusted claim.
        "volume_basis": "UNKNOWN",
    }


def finalize_closed_sessions(db: Session, *, today: date | None = None) -> int:
    """Promote every provisional candle from a closed session to FINAL.

    No publish time is assumed: a bar becomes FINAL only once its market date
    is strictly before the current Cairo date. OHLCV values are never touched.
    """
    cutoff = today or cairo_today()
    rows = db.scalars(
        select(PriceDaily).where(
            PriceDaily.status == CANDLE_PROVISIONAL,
            PriceDaily.date < cutoff,
        )
    ).all()
    if not rows:
        return 0
    stamp = datetime.now(timezone.utc)
    for row in rows:
        row.status = CANDLE_FINAL
        row.finalized_at = stamp
    db.commit()
    logger.info("Finalized %d closed-session candles", len(rows))
    return len(rows)


def _secondary_feed(db: Session, stocks: list[Stock], stats: dict) -> None:
    """Verify FINAL closes, store real fundamentals and completed index levels.

    Comparison rules (Phase L2.1):

      * only the last **FINAL** primary candle is selected (a PROVISIONAL
        same-day bar is never used);
      * the secondary reference is its derived *previous close*
        (``close - change_abs``), never the live current-session quote;
      * prices are compared raw-to-raw and only when sessions align.

    Every outcome is an explicit :mod:`app.services.verification` state.  Any
    failure is contained: the primary sync still succeeds and the stored state
    becomes ``UNAVAILABLE`` (fail closed) instead of silently passing.
    """
    by_symbol = {s.symbol: s for s in stocks}
    if not by_symbol:
        return
    symbols = list(by_symbol)
    try:
        quotes = tv_feed.fetch_stock_snapshot(symbols)
    except Exception as exc:  # network/HTTP errors must not break the sync
        logger.warning("Secondary verification unavailable: %s", exc)
        unavailable = {
            sym: {"state": UNAVAILABLE, "ok": None, "reason": "feed_unavailable"}
            for sym in symbols
        }
        report = {
            "available": False,
            "at": datetime.now(timezone.utc).isoformat(),
            "provider": "tradingview",
            "error": str(exc)[:200],
            "total": len(symbols),
            "verified": 0,
            "states": {UNAVAILABLE: len(symbols)},
        }
        stats["verification"] = report
        set_setting(db, "tv_verification", report)
        set_setting(
            db,
            "tv_stock_verification",
            {"available": False, "at": report["at"], "states": report["states"], "symbols": unavailable},
        )
        return

    observed_at = datetime.now(timezone.utc)
    today = cairo_today()
    # Session alignment is only accepted from an explicitly verified calendar.
    verified_sessions = official_session_dates(
        db, today - timedelta(days=45), today + timedelta(days=7)
    )
    verified = 0
    mismatches: list[dict] = []
    missing: list[str] = []
    fundamentals = 0
    per_stock: dict[str, dict] = {}
    state_counts: dict[str, int] = {state: 0 for state in ALL_STATES}

    for symbol, stock in by_symbol.items():
        quote = quotes.get(symbol)
        if quote is None:
            missing.append(symbol)
            per_stock[symbol] = {"state": UNAVAILABLE, "ok": None, "reason": "missing"}
            state_counts[UNAVAILABLE] += 1
            continue

        # Explicit FINAL-only selection: a PROVISIONAL same-day bar is ignored.
        last = db.execute(
            select(
                PriceDaily.date,
                PriceDaily.close,
                PriceDaily.raw_close,
                PriceDaily.adj_factor,
                PriceDaily.adjustment_status,
                PriceDaily.status,
            )
            .where(
                PriceDaily.stock_id == stock.id,
                PriceDaily.status == CANDLE_FINAL,
                PriceDaily.close > 0,
                PriceDaily.high >= PriceDaily.low,
            )
            .order_by(PriceDaily.date.desc())
            .limit(1)
        ).first()

        if last is None:
            per_stock[symbol] = {"state": UNAVAILABLE, "ok": None, "reason": "no_final_primary"}
            state_counts[UNAVAILABLE] += 1
            continue

        # Never substitute ``update_time`` for a missing session ``time``: the
        # delivery timestamp is not an exchange session timestamp.
        session_dt = _epoch_to_utc(quote.get("time"))
        secondary_session_date = _cairo_date(session_dt)
        secondary_update_time = _epoch_to_utc(quote.get("update_time"))

        result = evaluate_verification(
            primary_date=last.date,
            primary_status=last.status,
            primary_close=last.close,
            primary_raw_close=last.raw_close,
            primary_adj_factor=last.adj_factor,
            primary_adjustment_status=last.adjustment_status,
            secondary_previous_close=quote.get("previous_close"),
            secondary_session_date=secondary_session_date,
            secondary_update_time=secondary_update_time,
            observed_at=observed_at,
            verified_sessions=verified_sessions,
            tolerance=_VERIFY_TOLERANCE,
        )
        result["update_mode"] = quote.get("update_mode")
        result["current_session"] = quote.get("current_session")
        per_stock[symbol] = result
        state_counts[result["state"]] = state_counts.get(result["state"], 0) + 1
        if result["state"] == VERIFIED:
            verified += 1
        elif result["state"] == MISMATCH:
            mismatches.append(
                {
                    "symbol": symbol,
                    "primary_close": result.get("primary_comparison_value"),
                    "secondary_close": result.get("secondary_previous_close"),
                    "deviation_pct": result.get("deviation_pct"),
                }
            )

        # Fundamentals are independent of the price-comparison verdict.
        exists = db.scalar(
            select(Fundamental.id)
            .where(
                Fundamental.stock_id == stock.id,
                Fundamental.as_of == last.date,
                Fundamental.source == "TRADINGVIEW",
            )
            .limit(1)
        )
        if exists is not None:
            continue
        revenue = quote.get("revenue")
        net_income = quote.get("net_income")
        profit_margin = None
        if revenue and net_income is not None and revenue > 0:
            profit_margin = round(float(net_income) / float(revenue), 6)
        db.add(
            Fundamental(
                stock_id=stock.id,
                period="TTM",
                as_of=last.date,
                revenue_growth=_fraction(quote.get("revenue_growth_pct")),
                net_income_growth=_fraction(quote.get("net_income_growth_pct")),
                eps=quote.get("eps"),
                pe=quote.get("pe"),
                pb=quote.get("pb"),
                debt_to_equity=quote.get("debt_to_equity"),
                operating_cash_flow=None,
                profit_margin=profit_margin,
                dividend_yield=_fraction(quote.get("dividend_yield_pct")),
                source="TRADINGVIEW",
                is_demo=False,
            )
        )
        fundamentals += 1
    db.commit()
    stats["fundamentals"] += fundamentals

    # Index observations: only a completed session may be persisted, under its
    # own true date.  A live current-session quote is never written (and must
    # never be relabelled with a previous session's date).
    indices = 0
    try:
        index_quotes = tv_feed.fetch_indices()
    except Exception as exc:
        logger.warning("Secondary index feed unavailable: %s", exc)
        index_quotes = {}
    if index_quotes:
        meta_by_code = {m.symbol: m for m in INDEX_META}
        today = cairo_today()
        for code, values in index_quotes.items():
            meta = meta_by_code.get(code)
            if meta is None:
                continue
            # No update_time substitution for a missing session ``time``.
            idx_dt = _epoch_to_utc(values.get("time"))
            write_date = resolve_index_write_date(
                index_session_date=_cairo_date(idx_dt), today=today
            )
            if write_date is None:
                continue
            exists = db.scalar(
                select(IndexDaily.id)
                .where(IndexDaily.symbol == code, IndexDaily.date == write_date)
                .limit(1)
            )
            if exists is not None:
                continue
            db.add(
                IndexDaily(
                    symbol=code,
                    name_ar=meta.name_ar,
                    date=write_date,
                    close=float(values["close"]),
                    change_pct=round(float(values["change_pct"]), 2),
                    is_demo=False,
                )
            )
            indices += 1
        db.commit()
        stats["indices"] += indices

    report = {
        "available": True,
        "at": observed_at.isoformat(),
        "provider": "tradingview",
        "verified": verified,
        "total": len(by_symbol),
        "mismatches": mismatches,
        "missing": missing,
        "states": state_counts,
        "fundamentals": fundamentals,
        "indices": indices,
    }
    stats["verification"] = report
    set_setting(db, "tv_verification", report)
    set_setting(
        db,
        "tv_stock_verification",
        {"available": True, "at": report["at"], "states": state_counts, "symbols": per_stock},
    )


def sync_market_data(db: Session, provider: MarketDataProvider | None = None) -> dict:
    """Fetch provider data and upsert stocks, daily prices, indices and fundamentals."""
    provider = provider or get_provider()
    finalized = finalize_closed_sessions(db)
    stocks_meta = provider.list_stocks()
    stats = {
        "stocks": 0,
        "prices": 0,
        "prices_refreshed": 0,
        "prices_frozen": 0,
        "finalized": finalized,
        "indices": 0,
        "fundamentals": 0,
        "errors": [],
    }
    quality = {"rejected": 0, "repaired_envelope": 0, "jumps": 0, "suspect": 0, "symbols": []}

    last_dates = dict(
        db.execute(
            select(Stock.symbol, func.max(PriceDaily.date))
            .join(PriceDaily, PriceDaily.stock_id == Stock.id)
            .group_by(Stock.symbol)
        ).all()
    )

    # Fetch OHLCV outside the upsert loop: sequential downloads for ~180
    # symbols would exceed the UI refresh timeout, and every request only
    # needs the recent window once history exists.
    fetched: dict[str, tuple] = {}
    if provider.is_demo:
        for meta in stocks_meta:
            try:
                fetched[meta.symbol] = (provider.get_daily_ohlcv(meta.symbol, last_dates.get(meta.symbol)), None)
            except Exception as exc:
                fetched[meta.symbol] = (None, exc)
    elif stocks_meta:
        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = {
                pool.submit(provider.get_daily_ohlcv, m.symbol, last_dates.get(m.symbol)): m.symbol
                for m in stocks_meta
            }
            for future in as_completed(futures):
                symbol = futures[future]
                try:
                    fetched[symbol] = (future.result(), None)
                except Exception as exc:
                    fetched[symbol] = (None, exc)

    for meta in stocks_meta:
        stock = db.scalar(select(Stock).where(Stock.symbol == meta.symbol))
        if stock is None:
            stock = Stock(
                symbol=meta.symbol,
                name=meta.name,
                name_ar=meta.name_ar,
                sector=meta.sector,
                sector_ar=meta.sector_ar,
                is_demo=provider.is_demo,
            )
            db.add(stock)
            db.commit()
            db.refresh(stock)
        else:
            stock.name = meta.name
            stock.name_ar = meta.name_ar
            stock.sector = meta.sector
            stock.sector_ar = meta.sector_ar
            stock.is_demo = provider.is_demo
            stock.is_active = True
            db.commit()
        stats["stocks"] += 1

        df, fetch_error = fetched.get(meta.symbol, (None, "لم تُجلب البيانات"))
        if df is None:
            logger.error("Price sync failed for %s: %s", meta.symbol, fetch_error)
            stats["errors"].append(f"{meta.symbol}: {fetch_error}")
            continue

        # Never let corrupt history reach indicators: reject invalid rows and
        # repair the OHLC envelope before anything is stored.
        try:
            df, report = clean_frame(df, symbol=meta.symbol)
        except ValueError as exc:
            logger.error("Price validation failed for %s: %s", meta.symbol, exc)
            stats["errors"].append(f"{meta.symbol}: {exc}")
            continue
        if (
            report["rejected"]
            or report["repaired_envelope"]
            or report["jumps_count"]
            or report["suspect_rows"]
        ):
            quality["rejected"] += report["rejected"]
            quality["repaired_envelope"] += report["repaired_envelope"]
            quality["jumps"] += report["jumps_count"]
            quality["suspect"] += report["suspect_rows"]
            quality["symbols"].append(
                {
                    "symbol": meta.symbol,
                    "rejected": report["rejected"],
                    "repaired_envelope": report["repaired_envelope"],
                    "jumps": report["jumps_count"],
                    "suspect": report["suspect_rows"],
                    "reasons": report["reasons"],
                }
            )
        if df.empty:
            stats["errors"].append(f"{meta.symbol}: لا توجد صفوف صالحة بعد التحقق")
            continue

        last_date = db.scalar(select(func.max(PriceDaily.date)).where(PriceDaily.stock_id == stock.id))
        today = cairo_today()
        # Keep the last stored date in the frame: when it is still PROVISIONAL
        # the same-day bar is refreshed in place instead of duplicated.
        if last_date is not None:
            df = df[df["date"] >= last_date]
        if not df.empty:
            start = min(_as_date(d) for d in df["date"])
            existing = {
                row.date: row
                for row in db.scalars(
                    select(PriceDaily).where(
                        PriceDaily.stock_id == stock.id,
                        PriceDaily.date >= start,
                    )
                ).all()
            }
            stamp = datetime.now(timezone.utc)
            inserted = refreshed = frozen = 0
            for record in df.to_dict("records"):
                day = _as_date(record["date"])
                status = CANDLE_FINAL if day < today else CANDLE_PROVISIONAL
                provenance = _provenance(provider.name, record)
                bar = existing.get(day)
                if bar is None:
                    db.add(
                        PriceDaily(
                            stock_id=stock.id,
                            date=day,
                            open=float(record["open"]),
                            high=float(record["high"]),
                            low=float(record["low"]),
                            close=float(record["close"]),
                            volume=int(record["volume"]),
                            source=provider.name.upper(),
                            is_demo=provider.is_demo,
                            status=status,
                            received_at=stamp,
                            finalized_at=stamp if status == CANDLE_FINAL else None,
                            **provenance,
                        )
                    )
                    inserted += 1
                elif bar.status == CANDLE_PROVISIONAL:
                    # Same-day refresh: only an unfinished bar may change.
                    bar.open = float(record["open"])
                    bar.high = float(record["high"])
                    bar.low = float(record["low"])
                    bar.close = float(record["close"])
                    bar.volume = int(record["volume"])
                    bar.received_at = stamp
                    for key, value in provenance.items():
                        setattr(bar, key, value)
                    refreshed += 1
                else:
                    # A FINAL candle is immutable: never repriced, never rewritten.
                    frozen += 1
            db.commit()
            stats["prices"] += inserted
            stats["prices_refreshed"] += refreshed
            stats["prices_frozen"] += frozen

        has_fund = db.scalar(select(Fundamental.id).where(Fundamental.stock_id == stock.id).limit(1))
        if has_fund is None and provider.is_demo:
            last_close = float(
                db.scalar(
                    select(PriceDaily.close)
                    .where(PriceDaily.stock_id == stock.id)
                    .order_by(PriceDaily.date.desc())
                    .limit(1)
                )
                or 0.0
            )
            data = demo_fundamentals(meta, last_close)
            db.add(Fundamental(stock_id=stock.id, **data))
            db.commit()
            stats["fundamentals"] += 1

    # Stocks the current provider cannot serve must not appear as tradable.
    if stocks_meta:
        served = {m.symbol for m in stocks_meta}
        for stale in db.scalars(select(Stock).where(Stock.is_active.is_(True))).all():
            if stale.symbol not in served:
                stale.is_active = False
        db.commit()

    if not provider.is_demo:
        active = db.scalars(select(Stock).where(Stock.is_active.is_(True))).all()
        _secondary_feed(db, list(active), stats)
        if (get_settings().news_provider or "none").lower() not in ("", "none"):
            try:
                stats["news"] = sync_news(db, list(active))
            except Exception as exc:  # news must never break the price cycle
                logger.warning("News sync failed: %s", exc)
                stats["news"] = {"available": False, "error": str(exc)[:200]}

    # indices
    for idx in provider.list_indices():
        try:
            hist = provider.get_index_history(idx.symbol)
        except Exception as exc:
            logger.exception("Index sync failed for %s", idx.symbol)
            stats["errors"].append(f"{idx.symbol}: {exc}")
            continue
        last_idx_date = db.scalar(select(func.max(IndexDaily.date)).where(IndexDaily.symbol == idx.symbol))
        if last_idx_date is not None:
            hist = hist[hist["date"] > last_idx_date]
        prev_close = None
        if not hist.empty:
            existing_last = db.scalar(
                select(IndexDaily.close)
                .where(IndexDaily.symbol == idx.symbol)
                .order_by(IndexDaily.date.desc())
                .limit(1)
            )
            prev_close = float(existing_last) if existing_last is not None else float(hist.iloc[0]["close"])
            for row in hist.itertuples():
                change = ((float(row.close) / prev_close) - 1) * 100 if prev_close else 0.0
                db.add(
                    IndexDaily(
                        symbol=idx.symbol,
                        name_ar=idx.name_ar,
                        date=row.date,
                        close=float(row.close),
                        change_pct=round(change, 2),
                        is_demo=provider.is_demo,
                    )
                )
                prev_close = float(row.close)
            db.commit()
            stats["indices"] += len(hist)

    if quality["rejected"] or quality["repaired_envelope"] or quality["jumps"] or quality["suspect"]:
        stats["data_quality"] = quality
        logger.warning(
            "Data quality: %d rejected rows, %d envelope repairs, %d abnormal jumps, %d suspicious bars",
            quality["rejected"],
            quality["repaired_envelope"],
            quality["jumps"],
            quality["suspect"],
        )

    # Calendar evidence stays observational: counts only, status untouched.
    try:
        record_evidence(db, since=data_start_date(db))
    except Exception as exc:  # calendar bookkeeping must not break the sync
        logger.warning("Calendar evidence refresh failed: %s", exc)
        stats["errors"].append(f"calendar: {exc}")

    set_setting(
        db,
        "last_sync",
        {
            "at": datetime.now(timezone.utc).isoformat(),
            "provider": provider.name,
            "is_demo": provider.is_demo,
            "stats": stats,
        },
    )
    if stats["errors"]:
        set_setting(db, "last_error", {"at": datetime.now(timezone.utc).isoformat(), "errors": stats["errors"][:10]})
    return stats


def prices_df(db: Session, stock_id: int, limit: int | None = None, *, final_only: bool = True) -> pd.DataFrame:
    """Return cleaned candles ordered by date.

    ``final_only`` (default) hides the live PROVISIONAL bar so signals,
    backtests and snapshots can never consume an unfinished session. The
    chart endpoint passes ``False`` to display the live bar explicitly.
    """
    query = select(PriceDaily).where(
        PriceDaily.stock_id == stock_id,
        PriceDaily.close > 0,
        PriceDaily.open > 0,
        PriceDaily.low > 0,
        PriceDaily.high >= PriceDaily.low,
    )
    if final_only:
        query = query.where(PriceDaily.status == CANDLE_FINAL)
    rows = db.scalars(query.order_by(PriceDaily.date)).all()
    if limit:
        rows = rows[-limit:]
    df = pd.DataFrame(
        [
            {
                "date": r.date,
                "open": r.open,
                "high": r.high,
                "low": r.low,
                "close": r.close,
                "volume": r.volume,
            }
            for r in rows
        ]
    )
    cleaned, _report = clean_frame(df)
    return cleaned


def latest_quotes(db: Session, stock_ids: list[int]) -> dict[int, dict]:
    """Return last close, previous close and execution provenance per stock."""
    if not stock_ids:
        return {}
    ranked = (
        select(
            PriceDaily.stock_id,
            PriceDaily.date,
            PriceDaily.close,
            PriceDaily.raw_close,
            PriceDaily.adj_factor,
            PriceDaily.adjustment_status,
            PriceDaily.volume_basis,
            PriceDaily.volume,
            PriceDaily.status,
            PriceDaily.source,
            PriceDaily.is_demo,
            func.row_number()
            .over(partition_by=PriceDaily.stock_id, order_by=PriceDaily.date.desc())
            .label("rn"),
        )
        .where(
            PriceDaily.stock_id.in_(stock_ids),
            PriceDaily.close > 0,
            PriceDaily.open > 0,
            PriceDaily.low > 0,
            PriceDaily.high >= PriceDaily.low,
        )
        .subquery()
    )
    rows = db.execute(
        select(
            ranked.c.stock_id,
            ranked.c.date,
            ranked.c.close,
            ranked.c.raw_close,
            ranked.c.adj_factor,
            ranked.c.adjustment_status,
            ranked.c.volume_basis,
            ranked.c.volume,
            ranked.c.status,
            ranked.c.source,
            ranked.c.is_demo,
            ranked.c.rn,
        )
        .where(ranked.c.rn <= 2)
        .order_by(ranked.c.stock_id, ranked.c.rn)
    ).all()
    grouped: dict[int, list] = {}
    for row in rows:
        grouped.setdefault(int(row.stock_id), []).append(row)

    latest_dates = {series[0].date for series in grouped.values() if series}
    calendar: dict = {}
    if latest_dates:
        calendar = dict(
            db.execute(
                select(TradingCalendar.date, TradingCalendar.status).where(
                    TradingCalendar.date.in_(latest_dates)
                )
            ).all()
        )

    out: dict[int, dict] = {}
    for sid, series in grouped.items():
        latest = series[0]
        prev = series[1] if len(series) > 1 else latest
        grade = candle_execution_grade(
            {
                "status": latest.status,
                "close": latest.close,
                "raw_close": latest.raw_close,
                "adj_factor": latest.adj_factor,
                "adjustment_status": latest.adjustment_status,
                "volume_basis": latest.volume_basis,
                "volume": latest.volume,
                "calendar_status": calendar.get(latest.date),
                "source": latest.source,
                "is_demo": latest.is_demo,
            }
        )
        out[sid] = {
            "close": float(latest.close),
            "prev_close": float(prev.close),
            "change_pct": round((float(latest.close) / float(prev.close) - 1) * 100, 2)
            if float(prev.close)
            else 0.0,
            "volume": int(latest.volume),
            "date": latest.date,
            "status": latest.status,
            "provisional": latest.status == CANDLE_PROVISIONAL,
            "is_final": latest.status == CANDLE_FINAL,
            "raw_close": latest.raw_close,
            "adj_factor": latest.adj_factor,
            "adjustment_status": latest.adjustment_status,
            "volume_basis": latest.volume_basis,
            "calendar_status": calendar.get(latest.date),
            "execution_grade": grade["execution_grade"],
            "execution_block_reasons": grade["execution_block_reasons"],
        }
    return out


def latest_index(db: Session, symbol: str) -> dict | None:
    rows = db.execute(
        select(IndexDaily.date, IndexDaily.close, IndexDaily.change_pct, IndexDaily.name_ar, IndexDaily.is_demo)
        .where(IndexDaily.symbol == symbol)
        .order_by(IndexDaily.date.desc())
        .limit(2)
    ).all()
    if not rows:
        return None
    return {
        "symbol": symbol,
        "name_ar": rows[0].name_ar,
        "close": float(rows[0].close),
        "change_pct": float(rows[0].change_pct),
        "date": rows[0].date.isoformat(),
        "is_demo": rows[0].is_demo,
    }


def data_start_date(db: Session) -> date | None:
    return db.scalar(select(func.min(PriceDaily.date)))


def data_end_date(db: Session) -> date | None:
    return db.scalar(select(func.max(PriceDaily.date)))
