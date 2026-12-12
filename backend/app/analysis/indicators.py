from __future__ import annotations

import numpy as np
import pandas as pd

from app.services.data_quality import (
    SUSPECT_CLOSE_JUMP_PCT,
    SUSPECT_ENVELOPE_PCT,
    SUSPECT_OPEN_CLOSE_PCT,
    SUSPECT_RANGE_PCT,
)


class InsufficientData(ValueError):
    pass


def _suspect_mask(df: pd.DataFrame) -> pd.Series:
    """Bars whose envelope is too inconsistent to trust for ranges.

    Uses the ``suspect`` flag from ``clean_frame`` when present and re-derives
    it from the raw columns otherwise, so direct callers get the same rule.
    """
    mask = pd.Series(False, index=df.index)
    if "suspect" in df.columns:
        mask = df["suspect"].fillna(False).astype(bool)
    if {"open", "high", "low", "close"} <= set(df.columns):
        ref = df["close"].abs().clip(lower=1e-9)
        violation = pd.concat(
            [
                (df["open"] - df["high"]).clip(lower=0.0),
                (df["low"] - df["open"]).clip(lower=0.0),
                (df["close"] - df["high"]).clip(lower=0.0),
                (df["low"] - df["close"]).clip(lower=0.0),
            ],
            axis=1,
        ).max(axis=1)
        violation_pct = violation / ref * 100
        open_close_gap = (df["open"] / ref - 1.0).abs() * 100
        span = (df["high"] - df["low"]) / ref * 100
        mask = (
            mask
            | (violation_pct > SUSPECT_ENVELOPE_PCT)
            | ((span > SUSPECT_RANGE_PCT) & (open_close_gap > SUSPECT_OPEN_CLOSE_PCT))
            | (span > 100.0)
        )
    return mask.fillna(False).astype(bool)


def suspect_close_jumps(df: pd.DataFrame, suspect: pd.Series | None = None) -> pd.Series:
    """Mask of suspicious bars whose own close moved abnormally against the prior close.

    A bar qualifies only when it is already classified as suspect (high/low carry
    a corporate-action signature) *and* ``|close_t / close_{t-1} - 1|`` exceeds
    :data:`SUSPECT_CLOSE_JUMP_PCT`.  Large closes on normal bars (a genuine EGX
    limit move) are therefore never counted.  The first bar has no prior close
    and is never a jump.
    """
    if df is None or len(df) == 0:
        return pd.Series(dtype=bool)
    close = df["close"].astype(float)
    if suspect is None:
        suspect = _suspect_mask(df)
    prev = close.shift(1)
    change_pct = (close / prev.where(prev > 0) - 1.0).abs() * 100.0
    return (suspect & (change_pct > SUSPECT_CLOSE_JUMP_PCT)).fillna(False).astype(bool)


def ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False, min_periods=span).mean()


def sma(series: pd.Series, window: int) -> pd.Series:
    return series.rolling(window=window, min_periods=window).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    out = 100 - (100 / (1 + rs))
    out = out.where(avg_loss != 0, 100.0)
    return out


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    macd_line = ema(close, fast) - ema(close, slow)
    signal_line = macd_line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    hist = macd_line - signal_line
    return macd_line, signal_line, hist


def atr(df: pd.DataFrame, period: int = 14, suspect: pd.Series | None = None) -> pd.Series:
    """Average True Range over a suspect-aware True Range.

    Suspicious bars have their high/low collapsed to the close, so only their
    intraday range is dropped from True Range.  The close-to-close leg
    ``|close_t - close_{t-1}|`` is kept for every bar, including suspicious
    ones, because that movement is real and removing it would understate risk.
    """
    close = df["close"].astype(float)
    if suspect is None:
        suspect = _suspect_mask(df)
    # Collapse suspicious bars to their close: the true intraday range is
    # unknown once a corporate action is mixed in, so the honest lower bound
    # is the close-to-close move.  Close-based indicators stay unchanged.
    high = df["high"].where(~suspect, close)
    low = df["low"].where(~suspect, close)
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def bollinger(close: pd.Series, window: int = 20, num_std: float = 2.0):
    mid = sma(close, window)
    std = close.rolling(window=window, min_periods=window).std(ddof=0)
    return mid - num_std * std, mid, mid + num_std * std


def obv(df: pd.DataFrame) -> pd.Series:
    direction = np.sign(df["close"].diff()).fillna(0.0)
    return (direction * df["volume"]).cumsum()


def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    required = {"date", "open", "high", "low", "close", "volume"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Missing OHLCV columns: {sorted(missing)}")
    if len(df) < 40:
        raise InsufficientData(f"Need at least 40 daily candles, got {len(df)}")

    out = df.copy().reset_index(drop=True)
    close = out["close"].astype(float)
    suspect = _suspect_mask(out)

    out["ema20"] = ema(close, 20)
    out["ema50"] = ema(close, 50)
    out["ema200"] = ema(close, 200)
    out["sma50"] = sma(close, 50)
    out["rsi14"] = rsi(close, 14)
    macd_line, macd_signal, macd_hist = macd(close)
    out["macd"] = macd_line
    out["macd_signal"] = macd_signal
    out["macd_hist"] = macd_hist
    lower, mid, upper = bollinger(close)
    out["bb_lower"] = lower
    out["bb_mid"] = mid
    out["bb_upper"] = upper
    out["atr14"] = atr(out, 14, suspect=suspect)
    out["obv"] = obv(out)
    out["avg_volume20"] = out["volume"].rolling(20, min_periods=20).mean()
    out["volume_ratio"] = out["volume"] / out["avg_volume20"]
    # Suspicious highs/lows must not become fake support/resistance levels.
    out["high_60"] = out["high"].where(~suspect).rolling(60, min_periods=20).max()
    out["low_60"] = out["low"].where(~suspect).rolling(60, min_periods=20).min()
    out["sma50_slope"] = out["sma50"].diff(10) / out["sma50"].shift(10)
    out["suspect"] = suspect
    return out


def latest_snapshot(df: pd.DataFrame) -> dict:
    ind = compute_indicators(df)
    row = ind.iloc[-1]

    def val(key):
        v = row.get(key)
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return None
        return float(v)

    prev = ind.iloc[-2] if len(ind) > 1 else row
    change_pct = 0.0
    if prev["close"]:
        change_pct = (row["close"] / prev["close"] - 1) * 100

    jumps = suspect_close_jumps(ind, ind["suspect"])
    last_jump_date = str(ind.loc[jumps, "date"].iloc[-1]) if jumps.any() else None

    return {
        "close": float(row["close"]),
        "change_pct": round(float(change_pct), 2),
        "ema20": val("ema20"),
        "ema50": val("ema50"),
        "ema200": val("ema200"),
        "sma50": val("sma50"),
        "sma50_slope": val("sma50_slope"),
        "rsi14": val("rsi14"),
        "macd": val("macd"),
        "macd_signal": val("macd_signal"),
        "macd_hist": val("macd_hist"),
        "bb_lower": val("bb_lower"),
        "bb_mid": val("bb_mid"),
        "bb_upper": val("bb_upper"),
        "atr14": val("atr14"),
        "atr_pct": (val("atr14") / val("close") * 100) if val("atr14") and val("close") else None,
        "avg_volume20": val("avg_volume20"),
        "volume_ratio": val("volume_ratio"),
        "support": val("low_60"),
        "resistance": val("high_60"),
        "obv": val("obv"),
        "history_days": int(len(ind)),
        "data_quality": {
            "suspect_bars": int(ind["suspect"].sum()),
            "suspect_bars_recent60": int(ind["suspect"].tail(60).sum()),
            "last_suspect_date": (
                str(ind.loc[ind["suspect"], "date"].iloc[-1]) if ind["suspect"].any() else None
            ),
            "suspect_close_jumps": int(jumps.sum()),
            "suspect_close_jumps_recent60": int(jumps.tail(60).sum()),
            "last_suspect_close_jump_date": last_jump_date,
        },
    }
