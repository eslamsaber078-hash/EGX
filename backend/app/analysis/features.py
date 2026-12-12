"""Suspect-aware feature extraction (Phase 2.2).

Builds a canonical, JSON-serialisable feature set from a *finalized* candle
frame.  Every feature carries a quality label so downstream research can tell
a clean value from one weakened by limited history or suspicious bars:

  OK        computed from enough clean bars
  DEGRADED  computed but influenced by suspect bars / zero-volume sessions
  MISSING   not computable from the available history

The caller must pass rows already cleaned by ``clean_frame`` (envelope
repaired, suspect flagged) and restricted to FINAL candles.  Nothing here
changes the signal strategy; it only records what the data can support.
"""
from __future__ import annotations

import math

import pandas as pd

from app.analysis.indicators import compute_indicators, suspect_close_jumps
from app.models.entities import (
    SNAPSHOT_QUALITY_DEGRADED,
    SNAPSHOT_QUALITY_INVALID,
    SNAPSHOT_QUALITY_OK,
)

FEATURE_VERSION = "v1"
MIN_BARS = 60

# Features whose absence makes a snapshot unusable for analysis.
CORE_FEATURES = ("close", "atr14", "rsi14", "avg_volume20")


def _num(value, digits: int = 6) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return round(number, digits)


def _date_value(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, pd.Timestamp):
        return value.date().isoformat()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _return_pct(close: pd.Series, sessions: int) -> float | None:
    if len(close) <= sessions:
        return None
    base = close.iloc[-sessions - 1]
    if not base or not math.isfinite(float(base)) or float(base) <= 0:
        return None
    return _num((float(close.iloc[-1]) / float(base) - 1.0) * 100.0, 4)


def build_features(df: pd.DataFrame) -> dict:
    """Return feature values plus per-feature quality for the last candle."""
    if df is None or len(df) == 0:
        raise ValueError("Cannot build features from an empty frame")
    ind = compute_indicators(df)
    close = ind["close"].astype(float)
    row = ind.iloc[-1]
    prev = ind.iloc[-2] if len(ind) > 1 else row
    suspect = ind["suspect"].astype(bool)
    jumps = suspect_close_jumps(ind, suspect)

    change_pct = None
    if float(prev["close"]) > 0:
        change_pct = _num((float(row["close"]) / float(prev["close"]) - 1.0) * 100.0, 4)

    recent20 = ind.tail(20)
    clean20 = recent20.loc[~recent20["suspect"].astype(bool)]
    avg_range_20_pct = None
    if len(clean20) >= 10:
        spans = (clean20["high"].astype(float) - clean20["low"].astype(float)) / clean20["close"].astype(float)
        avg_range_20_pct = _num(float(spans.mean()) * 100.0, 4)

    zero_volume_20 = int((recent20["volume"].astype(float) <= 0).sum())

    high_60 = _num(row.get("high_60"))
    low_60 = _num(row.get("low_60"))
    range_position = None
    if high_60 is not None and low_60 is not None and high_60 > low_60:
        range_position = _num((float(row["close"]) - low_60) / (high_60 - low_60), 4)

    mid = _num(row.get("bb_mid"))
    upper = _num(row.get("bb_upper"))
    lower = _num(row.get("bb_lower"))
    bb_width_pct = None
    if mid and upper is not None and lower is not None and mid > 0:
        bb_width_pct = _num((upper - lower) / mid * 100.0, 4)

    values = {
        "close": _num(row["close"]),
        "change_pct": change_pct,
        "return_5d_pct": _return_pct(close, 5),
        "return_20d_pct": _return_pct(close, 20),
        "return_60d_pct": _return_pct(close, 60),
        "atr14": _num(row.get("atr14")),
        "atr_pct": _num((float(row["atr14"]) / float(row["close"])) * 100.0, 4)
        if _num(row.get("atr14")) and float(row["close"]) > 0
        else None,
        "avg_range_20_pct": avg_range_20_pct,
        "rsi14": _num(row.get("rsi14")),
        "ema20": _num(row.get("ema20")),
        "ema50": _num(row.get("ema50")),
        "ema200": _num(row.get("ema200")),
        "sma50": _num(row.get("sma50")),
        "sma50_slope": _num(row.get("sma50_slope")),
        "macd": _num(row.get("macd")),
        "macd_hist": _num(row.get("macd_hist")),
        "bb_width_pct": bb_width_pct,
        "high_60": high_60,
        "low_60": low_60,
        "range_position": range_position,
        "avg_volume20": _num(row.get("avg_volume20")),
        "volume_ratio": _num(row.get("volume_ratio"), 4),
        "turnover20": _num(
            (float(row["avg_volume20"]) * float(row["close"])) if _num(row.get("avg_volume20")) else None, 2
        ),
        "zero_volume_days_20": zero_volume_20,
    }

    suspect_recent60 = int(suspect.tail(60).sum())
    suspect_recent15 = int(suspect.tail(15).sum())
    jumps_recent20 = int(jumps.tail(20).sum())
    jumps_recent60 = int(jumps.tail(60).sum())

    quality: dict[str, str] = {}
    for name, value in values.items():
        if value is None:
            quality[name] = "MISSING"
    for name in ("close", "change_pct", "rsi14", "ema20", "ema50", "sma50", "sma50_slope", "macd", "macd_hist"):
        if name not in quality:
            quality[name] = "OK"
    quality["ema200"] = "OK" if values["ema200"] is not None else "MISSING"
    quality["atr14"] = "DEGRADED" if suspect_recent15 else ("OK" if values["atr14"] is not None else "MISSING")
    if values["high_60"] is None or values["low_60"] is None:
        quality["high_60"] = quality["low_60"] = "MISSING"
    elif suspect_recent60:
        quality["high_60"] = quality["low_60"] = "DEGRADED"
    else:
        quality["high_60"] = quality["low_60"] = "OK"
    quality["avg_range_20_pct"] = (
        "MISSING" if avg_range_20_pct is None else ("DEGRADED" if int(recent20["suspect"].sum()) else "OK")
    )
    for name in ("return_5d_pct", "return_20d_pct", "return_60d_pct"):
        if name in quality:
            continue
        window = 20 if name != "return_60d_pct" else 60
        quality[name] = (
            "OK" if (int(jumps.tail(window).sum()) == 0 and values[name] is not None) else
            ("MISSING" if values[name] is None else "DEGRADED")
        )
    for name in ("avg_volume20", "volume_ratio", "turnover20", "zero_volume_days_20"):
        if values[name] is None:
            quality[name] = "MISSING"
        else:
            quality[name] = "DEGRADED" if zero_volume_20 else "OK"

    exclusion_reasons: list[str] = []
    if suspect_recent60:
        exclusion_reasons.append(
            f"استُبعدت {suspect_recent60} شمعة مشتبهة من آخر 60 جلسة عن حساب high_60/low_60 وATR"
        )
    if jumps_recent20:
        exclusion_reasons.append(f"{jumps_recent20} قفزة إغلاق مشتبهة خلال آخر 20 جلسة خفّضت جودة العوائد")
    if zero_volume_20:
        exclusion_reasons.append(f"{zero_volume_20} جلسة بلا تداول خلال آخر 20 جلسة خفّضت جودة الحجم")
    if len(ind) < MIN_BARS:
        exclusion_reasons.append(f"تاريخ أقصر من {MIN_BARS} جلسة؛ بعض المؤشرات طويلة المدى غير متاحة")

    expected = [name for name in values if name not in ("ema200", "return_60d_pct")]
    available = sum(1 for name in expected if values.get(name) is not None)
    completeness = _num(available / len(expected), 4) if expected else 0.0

    if any(values.get(name) is None for name in CORE_FEATURES) or len(ind) < 40:
        quality_status = SNAPSHOT_QUALITY_INVALID
    elif len(ind) < MIN_BARS or any(label != "OK" for label in quality.values()):
        quality_status = SNAPSHOT_QUALITY_DEGRADED
    else:
        quality_status = SNAPSHOT_QUALITY_OK

    return {
        "feature_version": FEATURE_VERSION,
        "as_of": _date_value(row["date"]),
        "bars": int(len(ind)),
        "values": values,
        "feature_quality": dict(sorted(quality.items())),
        "suspect_counts": {
            "suspect_bars_total": int(suspect.sum()),
            "suspect_bars_recent60": suspect_recent60,
            "suspect_bars_recent15": suspect_recent15,
            "suspect_close_jumps_total": int(jumps.sum()),
            "suspect_close_jumps_recent20": jumps_recent20,
            "suspect_close_jumps_recent60": jumps_recent60,
            "last_suspect_date": _date_value(ind.loc[suspect, "date"].iloc[-1]) if suspect.any() else None,
            "last_suspect_close_jump_date": _date_value(ind.loc[jumps, "date"].iloc[-1]) if jumps.any() else None,
        },
        "exclusion_reasons": exclusion_reasons,
        "completeness": completeness,
        "quality_status": quality_status,
    }
