"""Real EGX daily data via Yahoo Finance's public chart feed.

Only symbols with verified full daily history are advertised.  The feed is a
third-party, delayed source: rows are stored with source="YAHOO" and
is_demo=False, and the UI labels the provider explicitly.  Indices are not
offered because Yahoo exposes no usable EGX30/EGX70 history.
"""
from __future__ import annotations

import logging
import math
import time
from datetime import date, datetime, timedelta, timezone

import httpx
import pandas as pd

from app.data_providers.base import ProviderError, StockMeta
from app.data_providers.universe import UNIVERSE
from app.services.data_quality import clean_frame

logger = logging.getLogger(__name__)

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; EGXIntelligence/1.0)"}

# Symbols verified to return full daily OHLCV.  ESRS/MNHD only expose a single
# bar, EKHO/QNBA are absent, and ORAS is a frozen placeholder (zero volume,
# flat 71.05 for years), so they are intentionally excluded.
_UNSUPPORTED = {"EKHO", "ESRS", "MNHD", "QNBA", "ORAS"}


def _yahoo_symbol(code: str) -> str:
    return f"{code}.CA"


class YahooProvider:
    name = "yahoo"
    is_demo = False

    def __init__(self) -> None:
        self._cache: dict[str, pd.DataFrame] = {}

    def list_stocks(self) -> list[StockMeta]:
        return [StockMeta(*row) for row in UNIVERSE if row[0] not in _UNSUPPORTED]

    def get_daily_ohlcv(self, symbol: str, start: date | None = None) -> pd.DataFrame:
        if start is None and symbol in self._cache:
            return self._cache[symbol].copy()

        if symbol in _UNSUPPORTED:
            raise ProviderError(f"{symbol} غير متاح على المصدر الحالي")
        if not any(row[0] == symbol for row in UNIVERSE):
            raise ProviderError(f"رمز غير معروف: {symbol}")

        df = self._fetch(_yahoo_symbol(symbol), start=start)
        if start is None:
            self._cache[symbol] = df
            return df.copy()
        return df[df["date"] >= start].reset_index(drop=True)

    def list_indices(self):
        return []

    def get_index_history(self, symbol: str) -> pd.DataFrame:
        raise ProviderError("تاريخ المؤشرات غير متاح من المصدر الحالي")

    def _fetch(self, yahoo_symbol: str, start: date | None = None) -> pd.DataFrame:
        last_exc: Exception | None = None
        params: dict = {"interval": "1d", "events": "div,splits"}
        if start is None:
            params["range"] = "5y"
        else:
            # Incremental refresh: only the recent window is needed.
            window_start = start - timedelta(days=10)
            params["period1"] = int(
                datetime.combine(window_start, datetime.min.time(), tzinfo=timezone.utc).timestamp()
            )
            params["period2"] = int(datetime.now(timezone.utc).timestamp())
        for attempt in range(3):
            try:
                resp = httpx.get(
                    CHART_URL.format(symbol=yahoo_symbol),
                    params=params,
                    headers=_HEADERS,
                    timeout=25,
                )
                resp.raise_for_status()
                payload = resp.json()
                return self._parse(yahoo_symbol, payload)
            except ProviderError:
                raise
            except Exception as exc:  # network/JSON errors are retried
                last_exc = exc
                time.sleep(1.5 * (attempt + 1))
        raise ProviderError(f"تعذر جلب بيانات {yahoo_symbol} من المصدر: {last_exc}")

    def _parse(self, yahoo_symbol: str, payload: dict) -> pd.DataFrame:
        results = ((payload or {}).get("chart") or {}).get("result") or []
        if not results:
            err = ((payload or {}).get("chart") or {}).get("error") or {}
            raise ProviderError(f"لا توجد بيانات لـ {yahoo_symbol}: {err.get('description', 'unknown error')}")

        result = results[0]
        stamps = result.get("timestamp") or []
        quote = result["indicators"]["quote"][0]
        adj_series = ((result["indicators"].get("adjclose") or [{}])[0]).get("adjclose") or []
        splits = _valid_splits(result.get("events") or {})

        rows: list[dict] = []
        invalid_adjustments = 0
        for i, stamp in enumerate(stamps):
            close = quote["close"][i] if i < len(quote["close"]) else None
            open_ = quote["open"][i] if i < len(quote["open"]) else None
            high = quote["high"][i] if i < len(quote["high"]) else None
            low = quote["low"][i] if i < len(quote["low"]) else None
            if None in (close, open_, high, low):
                continue

            # Yahoo's adjclose is occasionally negative (observed on EGBE), so a
            # factor is only usable when finite and strictly positive.
            factor = None
            adj = adj_series[i] if i < len(adj_series) else None
            if adj is not None:
                try:
                    candidate = float(adj) / float(close)
                except (TypeError, ValueError, ZeroDivisionError):
                    candidate = None
                if candidate is not None and math.isfinite(candidate) and 0 < candidate <= 1e6:
                    factor = candidate
            if factor is None:
                invalid_adjustments += 1

            volume = quote["volume"][i] if i < len(quote["volume"]) else None
            rows.append(
                {
                    "date": datetime.fromtimestamp(stamp, tz=timezone.utc).date(),
                    "open": float(open_),
                    "high": float(high),
                    "low": float(low),
                    "close": float(close),
                    "volume": int(volume) if volume else 0,
                    "raw_open": float(open_),
                    "raw_high": float(high),
                    "raw_low": float(low),
                    "raw_close": float(close),
                    "_factor": factor,
                }
            )

        if not rows:
            raise ProviderError(f"بيانات {yahoo_symbol} فارغة")

        use_adjclose = invalid_adjustments == 0
        if not use_adjclose:
            logger.warning(
                "%s: adjclose unusable for %d/%d rows; falling back to %d provider split events",
                yahoo_symbol,
                invalid_adjustments,
                len(rows),
                len(splits),
            )

        method = "PROVIDER_ADJCLOSE_RATIO" if use_adjclose else "PROVIDER_SPLIT_FACTOR"
        for row in rows:
            factor = row.pop("_factor") if use_adjclose else _split_price_factor(row["date"], splits)
            for col in ("open", "high", "low", "close"):
                row[col] = round(row[col] * factor, 6)
            row["adj_factor"] = round(factor, 10)
            row["adjustment_method"] = method

        columns = [
            "date", "open", "high", "low", "close", "volume",
            "raw_open", "raw_high", "raw_low", "raw_close", "adj_factor", "adjustment_method",
        ]
        df = pd.DataFrame(rows, columns=columns)
        df = df.drop_duplicates(subset="date", keep="last").sort_values("date").reset_index(drop=True)
        cleaned, report = clean_frame(df, symbol=yahoo_symbol)
        if cleaned.empty:
            raise ProviderError(f"بيانات {yahoo_symbol} غير صالحة بعد التحقق")
        if report["rejected"]:
            logger.warning("%s: dropped %d corrupt rows before storage", yahoo_symbol, report["rejected"])
        return cleaned


def _valid_splits(events: dict) -> list[tuple[date, float]]:
    """Return (split_date, price_factor) for plausible provider split events."""
    out: list[tuple[date, float]] = []
    for item in (events.get("splits") or {}).values():
        try:
            numerator = float(item.get("numerator"))
            denominator = float(item.get("denominator"))
            stamp = int(item.get("date"))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(numerator) and math.isfinite(denominator)) or numerator <= 0 or denominator <= 0:
            continue
        ratio = numerator / denominator
        if not 0.01 <= ratio <= 100:
            logger.warning("Ignoring implausible split event %s", item.get("splitRatio"))
            continue
        out.append((datetime.fromtimestamp(stamp, tz=timezone.utc).date(), denominator / numerator))
    return out


def _split_price_factor(day: date, splits: list[tuple[date, float]]) -> float:
    factor = 1.0
    for split_day, price_factor in splits:
        if day < split_day:
            factor *= price_factor
    return factor
