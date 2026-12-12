"""Secondary real-market feed: TradingView's public EGX scanner.

Used for three things the primary price feed cannot provide:

1. independent verification of the latest close for every stock,
2. EGX30 / EGX70 index levels and daily change,
3. real fundamentals (P/E, P/B, EPS, revenue/profit growth, D/E, dividend yield).

The feed is public but unofficial and delayed ~15 minutes; the UI labels it as a
secondary source and never presents it as the licensed exchange feed.
"""
from __future__ import annotations

import logging

import httpx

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
]

INDEX_COLUMNS = ["name", "description", "close", "change", "volume"]


def _scan(tickers: list[str], columns: list[str]) -> list[dict]:
    body = {"symbols": {"tickers": tickers, "query": {"types": []}}, "columns": columns}
    resp = httpx.post(SCAN_URL, json=body, headers=_HEADERS, timeout=20)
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
        out[symbol] = {
            "close": row["close"],
            "change_pct": row["change"],
            "volume": row["volume"],
            "market_cap": row["market_cap_basic"],
            "pe": row["price_earnings_ttm"],
            "pb": row["price_book_fq"],
            "dividend_yield_pct": row["dividends_yield"],
            "eps": row["earnings_per_share_basic_ttm"],
            "debt_to_equity": row["debt_to_equity_fq"],
            "revenue": row["total_revenue"],
            "net_income": row["net_income"],
            "revenue_growth_pct": row["total_revenue_yoy_growth_fy"],
            "net_income_growth_pct": row["net_income_yoy_growth_fy"],
            "roe_pct": row["return_on_equity"],
        }
    return out


def fetch_indices() -> dict[str, dict]:
    """Return {EGX30|EGX70: {close, change_pct, volume}}."""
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
            "volume": row.get("volume"),
            "description": row.get("description") or code,
        }
    return out
