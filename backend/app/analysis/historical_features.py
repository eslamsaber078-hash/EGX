"""Historical feature engine for chronological OHLCV data (Phase 1.1-C3).

Computes per-row features using vectorized operations with rolling windows,
respecting warm-up requirements and quality masks from historical_quality.
All decisions use only information available at or before each row.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import numpy as np
import pandas as pd

from app.analysis.indicators import (
    atr,
    bollinger,
    compute_indicators,
    ema,
    macd,
    rsi,
    sma,
    suspect_close_jumps,
)
from app.analysis.historical_quality import (
    HistoricalQualityResult,
    QualityFlag,
    assess_historical_quality,
)

FEATURE_VERSION = "v2-hist"  # Bumped due to calculation semantics changes
MIN_WARMUP_BARS = 60


class FeatureQuality(str, Enum):
    """Per-feature quality levels."""
    OK = "OK"
    DEGRADED = "DEGRADED"
    MISSING = "MISSING"
    INELIGIBLE = "INELIGIBLE"


@dataclass(frozen=True)
class RowFeatures:
    """Per-row feature values and quality metadata."""
    index: int
    date: pd.Timestamp
    values: dict[str, float | None]
    diagnostic_values: dict[str, float | None]  # Absolute price-dependent diagnostic values
    predictive_values: dict[str, float | None]  # Normalized cross-stock predictive features
    quality: dict[str, FeatureQuality]
    eligibility: dict[str, str]  # research/execution eligibility per mask
    exclusion_reasons: list[str]


@dataclass(frozen=True)
class HistoricalFeaturesResult:
    """Complete historical feature computation result."""
    rows: list[RowFeatures]
    feature_version: str
    min_warmup_bars: int
    summary: dict[str, Any]
    input_preserved: bool = True
    fingerprint: str | None = None


def _num(value, digits: int = 6) -> float | None:
    """Safe numeric conversion with rounding."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return round(number, digits)


def _return_pct_series(close: pd.Series, periods: int) -> pd.Series:
    """Compute N-period return percentage (vectorized, no forward fill)."""
    if len(close) <= periods:
        return pd.Series([None] * len(close), index=close.index)
    base = close.shift(periods)
    return ((close / base - 1.0) * 100.0).where(base > 0)


def _pct_change(close: pd.Series, periods: int = 1) -> pd.Series:
    """Compute percentage change with explicit fill_method=None to avoid implicit forward fill."""
    return close.pct_change(periods=periods, fill_method=None) * 100.0


def _rolling_drawdown_series(close: pd.Series) -> pd.Series:
    """Compute rolling drawdown from cumulative maximum (vectorized)."""
    peak = close.cummax()
    return ((close / peak - 1.0) * 100.0).where(peak > 0)


def _distance_from_high_low_series(close: pd.Series, high: pd.Series, low: pd.Series, window: int) -> tuple[pd.Series, pd.Series]:
    """Compute distance from rolling high/low over window (vectorized)."""
    rolling_high = high.rolling(window=window, min_periods=window).max()
    rolling_low = low.rolling(window=window, min_periods=window).min()
    dist_from_high = ((close / rolling_high - 1.0) * 100.0).where(rolling_high > 0)
    dist_from_low = ((close / rolling_low - 1.0) * 100.0).where(rolling_low > 0)
    return dist_from_high, dist_from_low


def _segmented_indicator(close: pd.Series, quality_result: HistoricalQualityResult, 
                         indicator_func, *args, **kwargs) -> pd.Series:
    """
    Compute indicator with segmentation at invalid observations.
    Resets indicator at each invalid/eligible boundary.
    """
    n = len(close)
    result = pd.Series([None] * n, index=close.index)
    
    # Find segment boundaries: invalid OHLC, missing sessions, extreme jumps
    segment_starts = [0]
    for i, rq in enumerate(quality_result.rows):
        if i == 0:
            continue
        if rq.is_invalid_ohlc or rq.has_missing_session or rq.has_non_finite_price:
            segment_starts.append(i)
    
    # Add end boundary
    segment_ends = segment_starts[1:] + [n]
    
    for start, end in zip(segment_starts, segment_ends):
        segment = close.iloc[start:end]
        if len(segment) > 0:
            segment_result = indicator_func(segment, *args, **kwargs)
            result.iloc[start:end] = segment_result.values
    
    return result


def compute_historical_features(
    df: pd.DataFrame,
    *,
    calendar_lookup: dict[pd.Timestamp, str] | None = None,
    symbol: str | None = None,
    quality_result: HistoricalQualityResult | None = None,
) -> HistoricalFeaturesResult:
    """
    Compute chronological features for each eligible historical row.

    Args:
        df: DataFrame with columns date, open, high, low, close, volume.
            Optional provenance: adjustment_status, volume_basis, raw_*, adj_factor.
            Must be sorted by date ascending with unique dates.
        calendar_lookup: Optional mapping date -> calendar status.
        symbol: Optional symbol for reporting.
        quality_result: Optional pre-computed HistoricalQualityResult (to avoid re-computation).

    Returns:
        HistoricalFeaturesResult with per-row features, quality, eligibility, and summary.
    """
    # Validate input structure
    required_cols = {"date", "open", "high", "low", "close", "volume"}
    missing = required_cols - set(df.columns)
    if missing:
        raise ValueError(f"Missing required columns: {sorted(missing)}")

    dates = pd.to_datetime(df["date"])
    if dates.duplicated().any():
        raise ValueError(f"Duplicate dates found: {dates[dates.duplicated()].unique().tolist()}")
    if not dates.is_monotonic_increasing:
        raise ValueError("Dates must be sorted ascending (chronological order)")

    # Preserve original input
    original_df = df.copy()

    # Get or compute quality assessment
    if quality_result is None:
        quality_result = assess_historical_quality(df, calendar_lookup=calendar_lookup, symbol=symbol)
    else:
        # Validate supplied quality_result against input - reject if ANY relevant value changed
        if len(quality_result.rows) != len(df):
            raise ValueError(f"quality_result row count ({len(quality_result.rows)}) does not match input df ({len(df)})")
        # Validate dates match
        for i, (q_row, d_row) in enumerate(zip(quality_result.rows, df.itertuples())):
            if pd.Timestamp(q_row.date) != pd.Timestamp(d_row.date):
                raise ValueError(f"quality_result date mismatch at row {i}: {q_row.date} vs {d_row.date}")
        # Validate symbol if provided
        if symbol and quality_result.summary.get("symbol") and quality_result.summary["symbol"] != symbol:
            raise ValueError(f"quality_result symbol ({quality_result.summary['symbol']}) does not match input ({symbol})")
        # Validate fingerprint - reject if any relevant price/volume/provenance/calendar changed
        from app.analysis.historical_quality import _compute_fingerprint
        current_fingerprint = _compute_fingerprint(df, calendar_lookup, symbol)
        if quality_result.summary.get("fingerprint") != current_fingerprint:
            raise ValueError("quality_result fingerprint mismatch: input data has changed")

    n = len(df)
    if n == 0:
        return HistoricalFeaturesResult(
            rows=[],
            feature_version=FEATURE_VERSION,
            min_warmup_bars=MIN_WARMUP_BARS,
            summary={"total_rows": 0, "eligible_rows": 0},
            input_preserved=True,
        )

    # Compute all indicators vectorized on full frame (causal: only uses past data)
    # compute_indicators requires at least 40 bars; for shorter frames, we handle gracefully
    if len(df) < 40:
        # Create minimal indicator frame with NaN values
        ind = df.copy()
        ind["date"] = pd.to_datetime(ind["date"])
        for col in ["ema20", "ema50", "ema200", "sma50", "sma50_slope", "rsi14",
                    "macd", "macd_signal", "macd_hist", "bb_lower", "bb_mid", "bb_upper",
                    "atr14", "avg_volume20", "volume_ratio", "high_60", "low_60", "obv", "suspect"]:
            ind[col] = np.nan
    else:
        ind = compute_indicators(df)

    # Extract indicator columns (already computed causally by compute_indicators)
    close = ind["close"].astype(float)
    high = ind["high"].astype(float)
    low = ind["low"].astype(float)
    volume = ind["volume"].astype(float)

    # Pre-compute vectorized features for all rows
    # Returns: 1, 3, 5, 10, 20 bars
    return_1 = _return_pct_series(close, 1)
    return_3 = _return_pct_series(close, 3)
    return_5 = _return_pct_series(close, 5)
    return_10 = _return_pct_series(close, 10)
    return_20 = _return_pct_series(close, 20)

    # SMA/EMA ratios (close / SMA, close / EMA)
    sma20 = sma(close, 20)
    sma50 = sma(close, 50)
    ema20 = ema(close, 20)
    ema50 = ema(close, 50)
    ema200 = ema(close, 200)

    sma20_ratio = (close / sma20 - 1.0) * 100.0
    sma50_ratio = (close / sma50 - 1.0) * 100.0
    ema20_ratio = (close / ema20 - 1.0) * 100.0
    ema50_ratio = (close / ema50 - 1.0) * 100.0
    ema200_ratio = (close / ema200 - 1.0) * 100.0

    # RSI 14
    rsi14 = rsi(close, 14)

    # MACD
    macd_line, macd_signal, macd_hist = macd(close)

    # ATR percentage
    atr14 = atr(ind, 14)
    atr_pct = (atr14 / close * 100.0).where(close > 0)

    # Rolling volatility (20-period std of returns) - use explicit fill_method=None
    ret_1d = _pct_change(close, 1) / 100.0  # pct_change returns percentage, we need decimal
    rolling_vol_20 = ret_1d.rolling(window=20, min_periods=20).std(ddof=0) * 100.0

    # Bollinger Band position and width (20, 2)
    bb_lower, bb_mid, bb_upper = bollinger(close, 20, 2)
    bb_width_pct = ((bb_upper - bb_lower) / bb_mid * 100.0).where(bb_mid > 0)
    bb_position = ((close - bb_lower) / (bb_upper - bb_lower)).where(bb_upper != bb_lower)

    # Rolling drawdown
    drawdown = _rolling_drawdown_series(close)

    # Distance from rolling highs/lows (60-period)
    dist_from_high_60, dist_from_low_60 = _distance_from_high_low_series(close, high, low, 60)

    # Support and resistance (60-period) - EXCLUDE suspicious highs/lows
    # This prevents invalid observations from contaminating support/resistance
    suspect_mask = ind["suspect"].astype(bool)
    clean_high = high.where(~suspect_mask)
    clean_low = low.where(~suspect_mask)
    high_60 = clean_high.rolling(window=60, min_periods=20).max()
    low_60 = clean_low.rolling(window=60, min_periods=20).min()

    # Support/resistance distances (normalized)
    dist_from_resistance = ((close / high_60 - 1.0) * 100.0).where(high_60 > 0)
    dist_from_support = ((close / low_60 - 1.0) * 100.0).where(low_60 > 0)

    # Jump mask
    jump_mask = suspect_close_jumps(ind, suspect_mask)

    # Rolling counts for quality context (vectorized) - DEDUPLICATED
    suspect_rolling_60 = suspect_mask.rolling(window=60, min_periods=1).sum()
    suspect_rolling_15 = suspect_mask.rolling(window=15, min_periods=1).sum()
    jump_rolling_20 = jump_mask.rolling(window=20, min_periods=1).sum()
    jump_rolling_60 = jump_mask.rolling(window=60, min_periods=1).sum()

    # Build per-row feature objects
    rows: list[RowFeatures] = []

    for i in range(n):
        date_val = pd.Timestamp(df.iloc[i]["date"])
        rq = quality_result.rows[i]

        # Determine research eligibility from quality masks
        price_return_elig = quality_result.masks.price_return[i].value
        ohlc_atr_elig = quality_result.masks.ohlc_atr[i].value

        # Collect diagnostic (absolute price-dependent) values
        diagnostic_values = {
            "close": _num(close.iloc[i]),
            "atr14": _num(atr14.iloc[i]),
            "macd": _num(macd_line.iloc[i]),
            "macd_signal": _num(macd_signal.iloc[i]),
            "macd_hist": _num(macd_hist.iloc[i]),
        }

        # Collect predictive (normalized cross-stock) feature values
        predictive_values = {
            "return_1": _num(return_1.iloc[i]),
            "return_3": _num(return_3.iloc[i]),
            "return_5": _num(return_5.iloc[i]),
            "return_10": _num(return_10.iloc[i]),
            "return_20": _num(return_20.iloc[i]),
            "sma20_ratio": _num(sma20_ratio.iloc[i]),
            "sma50_ratio": _num(sma50_ratio.iloc[i]),
            "ema20_ratio": _num(ema20_ratio.iloc[i]),
            "ema50_ratio": _num(ema50_ratio.iloc[i]),
            "ema200_ratio": _num(ema200_ratio.iloc[i]),
            "rsi14": _num(rsi14.iloc[i]),
            "atr_pct": _num(atr_pct.iloc[i]),
            "rolling_vol_20": _num(rolling_vol_20.iloc[i]),
            "bb_width_pct": _num(bb_width_pct.iloc[i]),
            "bb_position": _num(bb_position.iloc[i]),
            "drawdown": _num(drawdown.iloc[i]),
            "dist_from_high_60": _num(dist_from_high_60.iloc[i]),
            "dist_from_low_60": _num(dist_from_low_60.iloc[i]),
            "dist_from_resistance": _num(dist_from_resistance.iloc[i]),
            "dist_from_support": _num(dist_from_support.iloc[i]),
        }

        # Merge for backward compatibility
        values = {**diagnostic_values, **predictive_values}

        # Determine per-feature quality
        quality: dict[str, FeatureQuality] = {}

        # Warm-up check: need at least MIN_WARMUP_BARS observed bars
        has_warmup = i >= MIN_WARMUP_BARS

        if not has_warmup:
            # All features MISSING during warm-up
            for name in values:
                quality[name] = FeatureQuality.MISSING
        else:
            # Per-feature quality based on availability and suspect context
            for name, val in values.items():
                if val is None:
                    quality[name] = FeatureQuality.MISSING
                else:
                    quality[name] = FeatureQuality.OK

            # Degrade based on suspect bars in window (if eligible for research)
            if price_return_elig == "DEGRADED":
                for name in ("return_1", "return_3", "return_5", "return_10", "return_20",
                             "sma20_ratio", "sma50_ratio", "ema20_ratio", "ema50_ratio", "ema200_ratio",
                             "rsi14", "macd", "macd_signal", "macd_hist"):
                    if quality[name] == FeatureQuality.OK:
                        quality[name] = FeatureQuality.DEGRADED

            if ohlc_atr_elig == "DEGRADED":
                for name in ("atr14", "atr_pct", "rolling_vol_20", "bb_width_pct", "bb_position",
                             "drawdown", "dist_from_high_60", "dist_from_low_60"):
                    if quality[name] == FeatureQuality.OK:
                        quality[name] = FeatureQuality.DEGRADED

            # INELIGIBLE features get explicit quality
            if price_return_elig == "INELIGIBLE":
                for name in ("return_1", "return_3", "return_5", "return_10", "return_20",
                             "sma20_ratio", "sma50_ratio", "ema20_ratio", "ema50_ratio", "ema200_ratio",
                             "rsi14", "macd", "macd_signal", "macd_hist"):
                    quality[name] = FeatureQuality.INELIGIBLE

            if ohlc_atr_elig == "INELIGIBLE":
                for name in ("atr14", "atr_pct", "rolling_vol_20", "bb_width_pct", "bb_position",
                             "drawdown", "dist_from_high_60", "dist_from_low_60",
                             "dist_from_resistance", "dist_from_support"):
                    quality[name] = FeatureQuality.INELIGIBLE

        # IMPORTANT: Every predictive feature marked MISSING or INELIGIBLE MUST have value None
        # Set predictive values to None when quality is MISSING or INELIGIBLE
        for name, val in predictive_values.items():
            if quality.get(name) in (FeatureQuality.MISSING, FeatureQuality.INELIGIBLE):
                predictive_values[name] = None
                values[name] = None

        # Eligibility summary
        eligibility = {
            "price_return": price_return_elig,
            "ohlc_atr": ohlc_atr_elig,
            "volume_screen": quality_result.masks.volume_screen[i].value,
            "execution_label": quality_result.masks.execution_label[i].value,
        }

        # Propagate all relevant eligibility reason codes from historical_quality
        # Map quality_result masks to feature exclusion reasons
        price_return_reasons = quality_result.masks.price_return_reasons[i] if hasattr(quality_result.masks, "price_return_reasons") else []
        ohlc_atr_reasons = quality_result.masks.ohlc_atr_reasons[i] if hasattr(quality_result.masks, "ohlc_atr_reasons") else []

        # Exclusion reasons from quality_result
        exclusion_reasons = []
        if not has_warmup:
            exclusion_reasons.append(f"warmup_bars_{i+1}_of_{MIN_WARMUP_BARS}")
        if rq.is_invalid_ohlc:
            exclusion_reasons.append("invalid_ohlc")
        if rq.is_suspect:
            if QualityFlag.SUSPECT_ENVELOPE in rq.flags:
                exclusion_reasons.append("suspect_envelope")
            else:
                exclusion_reasons.append("suspect_range")
        if rq.is_abnormal_jump:
            exclusion_reasons.append("abnormal_jump")
        if rq.calendar_status == "UNKNOWN":
            exclusion_reasons.append("unknown_calendar")
        elif rq.calendar_status == "OFFICIAL_HOLIDAY":
            exclusion_reasons.append("verified_holiday")
        elif rq.calendar_status == "MARKET_SUSPENSION":
            exclusion_reasons.append("market_suspension")
        elif rq.calendar_status == "PROVIDER_OUTAGE":
            exclusion_reasons.append("provider_outage")
        if rq.adjustment_status == "LEGACY_ADJUSTED":
            exclusion_reasons.append("legacy_adjusted")
        # Propagate additional quality_result reasons
        for reason in price_return_reasons:
            if reason not in exclusion_reasons:
                exclusion_reasons.append(reason)
        for reason in ohlc_atr_reasons:
            if reason not in exclusion_reasons:
                exclusion_reasons.append(reason)

        rows.append(RowFeatures(
            index=i,
            date=date_val,
            values=values,
            diagnostic_values=diagnostic_values,
            predictive_values=predictive_values,
            quality=quality,
            eligibility=eligibility,
            exclusion_reasons=exclusion_reasons,
        ))

    # Summary
    eligible_count = sum(1 for r in rows if r.eligibility["price_return"] == "ELIGIBLE")
    degraded_count = sum(1 for r in rows if r.eligibility["price_return"] == "DEGRADED")
    ineligible_count = sum(1 for r in rows if r.eligibility["price_return"] == "INELIGIBLE")

    feature_names = list(rows[0].values.keys()) if rows else []
    feature_quality_dist: dict[str, dict[str, int]] = {}
    for name in feature_names:
        dist: dict[str, int] = {}
        for r in rows:
            q = r.quality.get(name, FeatureQuality.MISSING).value
            dist[q] = dist.get(q, 0) + 1
        feature_quality_dist[name] = dist

    # Compute fingerprint for validation
    from app.analysis.historical_quality import _compute_fingerprint
    fingerprint = _compute_fingerprint(df, calendar_lookup, symbol)

    summary = {
        "symbol": symbol,
        "total_rows": n,
        "eligible_rows": eligible_count,
        "degraded_rows": degraded_count,
        "ineligible_rows": ineligible_count,
        "date_range": {
            "start": str(rows[0].date.date()) if rows else None,
            "end": str(rows[-1].date.date()) if rows else None,
        },
        "feature_count": len(feature_names),
        "feature_quality_distribution": feature_quality_dist,
        "quality_flags": quality_result.summary["flag_counts"],
    }

    return HistoricalFeaturesResult(
        rows=rows,
        feature_version=FEATURE_VERSION,
        min_warmup_bars=MIN_WARMUP_BARS,
        summary=summary,
        input_preserved=True,
        fingerprint=fingerprint,
    )