"""Secondary real-market feed: TradingView's public EGX scanner.

Used for three things the primary price feed cannot provide:

1. an independent previous-close reference for verification,
2. EGX30 / EGX70 index levels and daily change,
3. real fundamentals (P/E, P/B, EPS, revenue/profit growth, D/E, dividend yield).

The feed is public but unofficial and delayed ~15 minutes (``update_mode``
reports ``delayed_streaming_900``); the UI labels it as a secondary source and
never presents it as the licensed exchange feed.  The snapshot now also carries
``change_abs``, ``time``, ``update_time``, ``update_mode``, ``current_session``,
``exchange`` and ``currency`` so downstream code can establish session
alignment and provenance instead of guessing.

Rate limits are respected with a small, bounded retry on HTTP 429 that honours
``Retry-After`` fully (including HTTP-date).  If the server demands a delay
larger than the total retry budget, the fetch stops and defers instead of
retrying prematurely.  No access control is bypassed.
"""
from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from app.services.verification import derive_previous_close

logger = logging.getLogger(__name__)

SCAN_URL = "https://scanner.tradingview.com/egypt/scan"
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; EGXIntelligence/1.0)",
    "Content-Type": "application/json",
}

INDEX_TICKERS = {"EGX30": "EGX:EGX30", "EGX70": "EGX:EGX70EWI"}

STOCK_COLUMNS = [
    "name",
    "close",
    "change",
    "change_abs",
    "volume",
    "market_cap_basic",
    "price_earnings_ttm",
    "price_book_fq",
    "dividends_yield",
    "earnings_per_share_basic_ttm",
    "debt_to_equity_fq",
    "total_revenue",
    "net_income",
    "total_revenue_yoy_growth_fy",
    "net_income_yoy_growth_fy",
    "return_on_equity",
    "time",
    "update_time",
    "update_mode",
    "current_session",
    "exchange",
    "currency",
]

INDEX_COLUMNS = [
    "name",
    "description",
    "close",
    "change",
    "change_abs",
    "volume",
    "time",
    "update_time",
    "update_mode",
    "current_session",
    "exchange",
]

# Bounded rate-limit handling.  ``RETRY_BUDGET_SECONDS`` is the *total* time we
# are willing to wait across retries.  A demanded delay above the remaining
# budget is honoured by deferring, never by retrying early.
MAX_RETRIES = 2
DEFAULT_RETRY_DELAY = 1.0
RETRY_BUDGET_SECONDS = 20.0


class RateLimitDeferred(RuntimeError):
    """Raised when the provider's 429 delay exceeds the retry budget."""

    def __init__(self, retry_after: float, reason: str = "retry_after_exceeds_budget"):
        self.retry_after = float(retry_after)
        self.reason = reason
        super().__init__(
            f"TradingView rate limit deferred: {reason}; retry_after={self.retry_after:.1f}s"
        )


def _parse_retry_after(value, *, now: datetime | None = None) -> float | None:
    """Parse a Retry-After header (delta-seconds or HTTP-date) into seconds.

    HTTP-date values are converted relative to ``now`` (UTC).  A date in the
    past yields ``0``.  Unparseable values return ``None`` so the caller can
    fall back to exponential backoff.
    """
    if value is None:
        return None
    text = str(value).strip()
    try:
        seconds = float(text)
    except (TypeError, ValueError):
        seconds = None
    if seconds is not None:
        if not math.isfinite(seconds) or seconds < 0:
            return None
        return seconds

    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    return max(0.0, (when - current).total_seconds())


def _scan(tickers: list[str], columns: list[str]) -> list[dict]:
    body = {"symbols": {"tickers": tickers, "query": {"types": []}}, "columns": columns}
    attempt = 0
    waited = 0.0
    while True:
        resp = httpx.post(SCAN_URL, json=body, headers=_HEADERS, timeout=20)
        if resp.status_code == 429:
            retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
            if attempt >= MAX_RETRIES:
                raise RateLimitDeferred(retry_after or 0.0, "retries_exhausted")
            delay = (
                DEFAULT_RETRY_DELAY * (2 ** attempt)
                if retry_after is None
                else retry_after
            )
            remaining = RETRY_BUDGET_SECONDS - waited
            if delay > remaining:
                raise RateLimitDeferred(delay, "retry_after_exceeds_budget")
            logger.warning(
                "TradingView rate limited (429); waiting %.2fs before retry %d/%d",
                delay,
                attempt + 1,
                MAX_RETRIES,
            )
            if delay > 0:
                time.sleep(delay)
            waited += max(delay, 0.0)
            attempt += 1
            continue
        resp.raise_for_status()
        payload = resp.json()
        rows = []
        for row in payload.get("data") or []:
            values = dict(zip(columns, row.get("d") or []))
            values["ticker"] = row.get("s", "")
            rows.append(values)
        return rows


def _symbol_of(ticker: str) -> str:
    return ticker.split(":")[-1]


def fetch_stock_snapshot(symbols: list[str]) -> dict[str, dict]:
    """Return {symbol: snapshot} for the requested EGX codes in one request."""
    tickers = [f"EGX:{s}" for s in symbols]
    rows = _scan(tickers, STOCK_COLUMNS)
    out: dict[str, dict] = {}
    for row in rows:
        symbol = _symbol_of(row["ticker"])
        if symbol not in symbols:
            continue
        close = row.get("close")
        change_abs = row.get("change_abs")
        out[symbol] = {
            "close": close,
            "change_pct": row.get("change"),
            "change_abs": change_abs,
            # Raw previous-session close only; None when not derivable.
            "previous_close": derive_previous_close(close, change_abs),
            "volume": row.get("volume"),
            "market_cap": row.get("market_cap_basic"),
            "pe": row.get("price_earnings_ttm"),
            "pb": row.get("price_book_fq"),
            "dividend_yield_pct": row.get("dividends_yield"),
            "eps": row.get("earnings_per_share_basic_ttm"),
            "debt_to_equity": row.get("debt_to_equity_fq"),
            "revenue": row.get("total_revenue"),
            "net_income": row.get("net_income"),
            "revenue_growth_pct": row.get("total_revenue_yoy_growth_fy"),
            "net_income_growth_pct": row.get("net_income_yoy_growth_fy"),
            "roe_pct": row.get("return_on_equity"),
            # Provenance for session alignment / freshness (epoch seconds).
            "time": row.get("time"),
            "update_time": row.get("update_time"),
            "update_mode": row.get("update_mode"),
            "current_session": row.get("current_session"),
            "exchange": row.get("exchange"),
            "currency": row.get("currency"),
        }
    return out


def fetch_indices() -> dict[str, dict]:
    """Return {EGX30|EGX70: {close, change_pct, volume, provenance...}}."""
    tickers = list(INDEX_TICKERS.values())
    rows = _scan(tickers, INDEX_COLUMNS)
    by_ticker = {row["ticker"]: row for row in rows}
    out: dict[str, dict] = {}
    for code, ticker in INDEX_TICKERS.items():
        row = by_ticker.get(ticker)
        if row is None or row.get("close") is None:
            continue
        out[code] = {
            "close": float(row["close"]),
            "change_pct": float(row["change"] or 0.0),
            "change_abs": row.get("change_abs"),
            "volume": row.get("volume"),
            "description": row.get("description") or code,
            "time": row.get("time"),
            "update_time": row.get("update_time"),
            "update_mode": row.get("update_mode"),
            "current_session": row.get("current_session"),
            "exchange": row.get("exchange"),
        }
    return out
