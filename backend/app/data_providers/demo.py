"""Deterministic DEMO market-data provider.

Every row produced here is simulated. The API and UI label it explicitly as
DEMO data; it must never be presented as real EGX prices.
"""
from __future__ import annotations

import zlib
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from app.data_providers.base import StockMeta
from app.data_providers.universe import INDEX_META, UNIVERSE

CAIRO = ZoneInfo("Africa/Cairo")
HISTORY_START = date(2024, 1, 2)

# DEMO is a small deterministic sandbox; the live provider covers the full universe.
DEMO_UNIVERSE_SIZE = 30


def _seed(symbol: str) -> int:
    return zlib.crc32(symbol.encode()) % (2**31 - 1)


def _profile(meta: StockMeta) -> dict:
    rng = np.random.RandomState(_seed(meta.symbol))
    return {
        "base_price": float(rng.uniform(8, 220)),
        "annual_drift": float(rng.uniform(-0.30, 0.32)),
        "daily_vol": float(rng.uniform(0.011, 0.028)),
        "turnover": float(rng.choice([25e6, 45e6, 80e6, 150e6, 250e6, 4e6, 2.5e6])),
        "base_volume": 0.0,
    }


def trading_days(start: date, end: date) -> list[date]:
    """EGX trades Sunday-Thursday (Friday & Saturday are the weekend)."""
    days = pd.date_range(start, end, freq="D")
    return [d.date() for d in days if d.day_of_week not in (4, 5)]


def _generate(meta: StockMeta) -> pd.DataFrame:
    today = datetime.now(CAIRO).date()
    dates = trading_days(HISTORY_START, today)
    n = len(dates)
    p = _profile(meta)
    rng = np.random.RandomState(_seed(meta.symbol) + 7)

    drift = p["annual_drift"] / 252.0
    vol = p["daily_vol"]
    phase = rng.uniform(0, 2 * np.pi)
    waves = np.sin(np.linspace(phase, phase + rng.uniform(2.0, 4.5) * np.pi, n)) * vol * 0.7
    noise = rng.normal(0, vol, n)
    shocks = np.where(rng.random(n) < 0.008, rng.normal(0, vol * 6, n), 0.0)
    # Distinct recent momentum regimes so the screener shows clear trends.
    recent = np.zeros(n)
    bucket = _seed(meta.symbol) % 5
    if bucket == 0:
        recent[-60:] = -0.0032
    elif bucket == 1:
        recent[-50:] = 0.0028
    else:
        recent[-40:] = ((_seed(meta.symbol) % 9) - 4) * 0.0009
    returns = drift + waves + noise + shocks + recent
    prices = p["base_price"] * np.exp(np.cumsum(returns))
    prices = np.maximum(prices, 1.0)

    prev_close = np.concatenate([[prices[0]], prices[:-1]])
    gap = rng.normal(0, vol * 0.35, n)
    opens = np.maximum(prev_close * (1 + gap), 1.0)
    body = np.abs(prices - opens)
    wick = np.maximum(vol * 0.6, 0.004) * prices
    highs = np.maximum(opens, prices) + np.abs(rng.normal(0, 1, n)) * wick
    lows = np.minimum(opens, prices) - np.abs(rng.normal(0, 1, n)) * wick
    lows = np.minimum(lows, np.minimum(opens, prices))
    highs = np.maximum(highs, np.maximum(opens, prices))
    highs = np.maximum(highs, lows + 0.01)

    p["base_volume"] = max(p["turnover"] / p["base_price"], 1000)
    volume_noise = rng.lognormal(0, 0.45, n)
    vol_boost = 1 + np.minimum(np.abs(returns) / max(vol, 1e-9), 5) * 0.35
    spike = np.where(rng.random(n) < 0.02, rng.uniform(2, 4, n), 1.0)
    volumes = (p["base_volume"] * volume_noise * vol_boost * spike).astype(np.int64)
    volumes = np.maximum(volumes, 500)

    df = pd.DataFrame(
        {
            "date": dates,
            "open": np.round(opens, 2),
            "high": np.round(highs, 2),
            "low": np.round(lows, 2),
            "close": np.round(prices, 2),
            "volume": volumes,
        }
    )
    df["high"] = df[["open", "close", "high"]].max(axis=1)
    df["low"] = df[["open", "close", "low"]].min(axis=1)
    return df


class DemoMarketDataProvider:
    name = "demo"
    is_demo = True

    def __init__(self) -> None:
        self._cache: dict[str, pd.DataFrame] = {}

    def list_stocks(self) -> list[StockMeta]:
        return [StockMeta(*row) for row in UNIVERSE[:DEMO_UNIVERSE_SIZE]]

    def get_daily_ohlcv(self, symbol: str, start: date | None = None) -> pd.DataFrame:
        if symbol not in self._cache:
            meta = next((s for s in self.list_stocks() if s.symbol == symbol), None)
            if meta is None:
                raise ValueError(f"Unknown stock symbol: {symbol}")
            self._cache[symbol] = _generate(meta)
        df = self._cache[symbol].copy()
        if start is not None:
            df = df[df["date"] >= start]
        return df.reset_index(drop=True)

    def list_indices(self) -> list[IndexMeta]:
        return list(INDEX_META)

    def get_index_history(self, symbol: str) -> pd.DataFrame:
        base = 32000.0 if symbol == "EGX30" else 9800.0
        members = self.list_stocks()
        if symbol == "EGX70":
            members = members[10:]
        frames = {m.symbol: self.get_daily_ohlcv(m.symbol) for m in members}
        ref = min(len(f) for f in frames.values())
        normalized = []
        for df in frames.values():
            tail = df.tail(ref).reset_index(drop=True)
            normalized.append(tail["close"].to_numpy() / tail["close"].iloc[0])
        avg = np.mean(np.vstack(normalized), axis=0)
        dates = next(iter(frames.values())).tail(ref)["date"].tolist()
        closes = np.round(base * avg, 2)
        return pd.DataFrame({"date": dates, "close": closes})


def demo_fundamentals(meta: StockMeta, last_close: float) -> dict:
    """Deterministic, clearly-labelled demo fundamentals (never real filings)."""
    rng = np.random.RandomState(_seed(meta.symbol) + 99)
    eps = round(last_close / max(rng.uniform(5, 22), 1), 2)
    pe = round(last_close / eps, 2) if eps else None
    return {
        "period": "FY2025",
        "as_of": date(2026, 3, 31),
        "revenue_growth": round(float(rng.uniform(-0.12, 0.42)), 4),
        "net_income_growth": round(float(rng.uniform(-0.20, 0.55)), 4),
        "eps": eps,
        "pe": pe,
        "pb": round(float(rng.uniform(0.6, 4.5)), 2),
        "debt_to_equity": round(float(rng.uniform(0.1, 1.9)), 2),
        "operating_cash_flow": round(float(rng.uniform(0.3e9, 12e9)), 0),
        "profit_margin": round(float(rng.uniform(0.05, 0.42)), 4),
        "dividend_yield": round(float(rng.uniform(0.0, 0.09)), 4),
        "source": "DEMO — بيانات مالية محاكاة",
        "is_demo": True,
    }
