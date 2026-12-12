"""Early-opportunity feature extraction (Phase 2.3, research-only).

Independent of the trading-signal strategy. It describes what the finalized
price history looked like *up to the reference session* for one horizon; it
never predicts and never assigns probabilities.

Design rules (versioned together with ``OPPORTUNITY_FEATURE_VERSION``):

  * only cleaned FINAL candles enter; the caller passes the frame already
    truncated to the reference session, exactly like ``build_features``;
  * every series is trailing-only (``shift``/``rolling``/``ewm``), so a value
    at row ``t`` cannot depend on rows after ``t``;
  * relative strength versus EGX30 is reported unavailable unless the index
    history actually covers the two comparison dates — a one-row index file
    is never extrapolated;
  * each horizon is evaluated on its own window (returns, acceleration,
    higher lows, breakout level). Nothing is borrowed between horizons.

Feature quality uses the same vocabulary as Phase 2.2 snapshots:
OK / DEGRADED / MISSING.
"""
from __future__ import annotations

import math
from datetime import date

import pandas as pd

from app.analysis.indicators import InsufficientData, compute_indicators, suspect_close_jumps

OPPORTUNITY_FEATURE_VERSION = "v1"
HORIZONS = (5, 10, 20)
MIN_BARS = 60

MISSING = "MISSING"
DEGRADED = "DEGRADED"
OK = "OK"


def min_bars_for(horizon: int) -> int:
    """Bars needed to evaluate one horizon independently and causally."""
    return max(MIN_BARS, 2 * horizon + 20)


def _num(value, digits: int = 6) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return round(number, digits)


def _pct_change(last: float | None, base: float | None) -> float | None:
    if last is None or base is None or base <= 0:
        return None
    return _num((last / base - 1.0) * 100.0, 4)


def _as_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, pd.Timestamp):
        return value.date()
    if hasattr(value, "date") and not isinstance(value, date):
        return value.date()
    return value if isinstance(value, date) else None


def _relative_strength(
    index_df: pd.DataFrame | None,
    stock_dates: list,
    horizon: int,
    stock_return: float | None,
) -> tuple[float | None, str | None]:
    """Excess return vs the index over the same horizon, only when covered."""
    if stock_return is None:
        return None, "تعذّر حساب عائد السهم للأفق المطلوب."
    if index_df is None or len(index_df) == 0:
        return None, "لا يتوفر تاريخ لمؤشر EGX30؛ لم تُحسب القوة النسبية."
    frame = index_df.sort_values("date")
    if len(frame) < horizon + 1:
        return None, (
            f"تاريخ مؤشر EGX30 قصير جدًا ({len(frame)} صف)؛ "
            f"القوة النسبية تحتاج {horizon + 1} صفًا على الأقل."
        )
    close_by_date = {
        _as_date(d): float(c)
        for d, c in zip(frame["date"], frame["close"])
        if _as_date(d) is not None and _num(c) is not None and float(c) > 0
    }
    start = _as_date(stock_dates[-1 - horizon])
    end = _as_date(stock_dates[-1])
    if start not in close_by_date or end not in close_by_date:
        return None, "لا تتقاطع تواريخ المؤشر مع تواريخ السهم في نافذة الأفق؛ لم تُحسب القوة النسبية."
    index_return = _pct_change(close_by_date[end], close_by_date[start])
    if index_return is None:
        return None, "تعذّر حساب عائد المؤشر للأفق المطلوب."
    return _num(stock_return - index_return, 4), None


def compute_opportunity_features(
    df: pd.DataFrame,
    *,
    horizon: int,
    today: date | None = None,
    index_df: pd.DataFrame | None = None,
) -> dict:
    """Return horizon-scoped features for the last finalized candle.

    ``df`` must already contain only FINAL candles up to the reference
    session. Raises :class:`InsufficientData` when the frame cannot support
    the requested horizon at all.
    """
    if horizon not in HORIZONS:
        raise ValueError(f"Unsupported horizon: {horizon}")
    required = {"date", "open", "high", "low", "close", "volume"}
    if df is None or len(df) == 0:
        raise ValueError("Cannot compute opportunity features from an empty frame")
    missing_cols = required - set(df.columns)
    if missing_cols:
        raise ValueError(f"Missing OHLCV columns: {sorted(missing_cols)}")

    need = min_bars_for(horizon)
    if len(df) < need:
        raise InsufficientData(
            f"Need at least {need} FINAL candles for horizon {horizon}, got {len(df)}"
        )

    frame = df.sort_values("date").reset_index(drop=True)
    ind = compute_indicators(frame)
    close = ind["close"].astype(float)
    volume = ind["volume"].astype(float)
    dates = list(ind["date"])
    row = ind.iloc[-1]
    last_close = float(row["close"])
    suspect = ind["suspect"].astype(bool)
    jumps = suspect_close_jumps(ind, suspect)

    suspect_recent15 = int(suspect.tail(15).sum())
    suspect_recent60 = int(suspect.tail(60).sum())
    jumps_recent20 = int(jumps.tail(20).sum())
    zero_volume_20 = int((volume.tail(20) <= 0).sum())

    features: dict[str, float | int | bool | None] = {}
    quality: dict[str, str] = {}
    unavailable: dict[str, dict] = {}
    notes: list[str] = []

    def put(name: str, value, level: str = OK):
        features[name] = value
        quality[name] = MISSING if value is None else level

    def flag(name: str, available: bool, reason: str, level: str = OK):
        unavailable[name] = {"available": available, "reason_ar": reason}
        quality[name] = level

    # ------------------------------------------------------------------
    # Momentum
    # ------------------------------------------------------------------
    rsi_series = ind["rsi14"].astype(float)
    rsi_now = _num(rsi_series.iloc[-1])
    rsi_prev3 = _num(rsi_series.iloc[-4]) if len(rsi_series) >= 4 else None
    put("rsi14", rsi_now, DEGRADED if jumps_recent20 else OK)
    put(
        "rsi_slope_3",
        _num((rsi_now - rsi_prev3) / 3.0, 4) if rsi_now is not None and rsi_prev3 is not None else None,
        DEGRADED if jumps_recent20 else OK,
    )

    hist = ind["macd_hist"].astype(float)
    hist_now = _num(hist.iloc[-1])
    hist_prev5 = _num(hist.iloc[-6]) if len(hist) >= 6 else None
    put("macd_hist", hist_now)
    put(
        "macd_hist_change_5",
        _num(hist_now - hist_prev5) if hist_now is not None and hist_prev5 is not None else None,
    )
    recent_hist = hist.tail(10)
    turns_up = int(((recent_hist > 0) & (recent_hist.shift(1) <= 0)).sum()) if len(recent_hist) > 1 else 0
    put("macd_hist_turns_up_10", turns_up)

    ema20 = _num(row.get("ema20"))
    ema50 = _num(row.get("ema50"))
    ema200 = _num(row.get("ema200"))
    put("close_above_ema20_pct", _pct_change(last_close, ema20))
    put("ema20_above_ema50_pct", _pct_change(ema20, ema50))
    if ema20 is not None and ema50 is not None and ema200 is not None:
        put("ema_stack_bullish", bool(ema20 > ema50 > ema200))
    else:
        put("ema_stack_bullish", None)
        flag("ema_stack_bullish", False, f"تاريخ أقصر من 200 جلسة؛ لا يمكن تأكيد ترتيب المتوسطات الثلاث.")

    ema20_s = ind["ema20"].astype(float)
    ema50_s = ind["ema50"].astype(float)
    cross_window = min(horizon, len(ind) - 1)
    golden_cross = False
    if cross_window > 0 and ema20_s.notna().iloc[-cross_window - 1 :].all() and ema50_s.notna().iloc[-cross_window - 1 :].all():
        segment = (ema20_s > ema50_s).tail(cross_window + 1).reset_index(drop=True)
        golden_cross = bool((segment.iloc[1:] & ~segment.iloc[:-1].astype(bool)).any())
    put("golden_cross_recent", golden_cross)

    return_h = _pct_change(last_close, _num(close.iloc[-1 - horizon]))
    put("return_h_pct", return_h, DEGRADED if int(jumps.tail(horizon + 1).sum()) else OK)

    if len(close) >= 2 * horizon + 1:
        prior = _pct_change(_num(close.iloc[-1 - horizon]), _num(close.iloc[-1 - 2 * horizon]))
        accel = _num(return_h - prior, 4) if return_h is not None and prior is not None else None
    else:
        accel = None
    put("momentum_acceleration_pct", accel)

    rs, rs_reason = _relative_strength(index_df, dates, horizon, return_h)
    put("relative_strength_h_pct", rs)
    if rs_reason:
        flag("relative_strength_h_pct", False, rs_reason, MISSING)

    # ------------------------------------------------------------------
    # Volume & liquidity
    # ------------------------------------------------------------------
    avg20 = volume.rolling(20, min_periods=20).mean()
    prev_avg20 = avg20.shift(20)
    volume_ratio = _num(row.get("volume_ratio"))
    put("volume_ratio", volume_ratio, DEGRADED if zero_volume_20 else OK)
    put(
        "avg_turnover_20",
        _num(_num(row.get("avg_volume20")) * last_close, 2)
        if _num(row.get("avg_volume20")) is not None
        else None,
        DEGRADED if zero_volume_20 else OK,
    )
    turnover_change = None
    if len(avg20) > 20 and _num(prev_avg20.iloc[-1]) and _num(prev_avg20.iloc[-1]) > 0:
        turnover_change = _pct_change(_num(avg20.iloc[-1]), _num(prev_avg20.iloc[-1]))
    put("turnover_change_pct", turnover_change, DEGRADED if zero_volume_20 else OK)

    window = ind.tail(20)
    nonzero_ratio = float((window["volume"].astype(float) > 0).mean())
    put("nonzero_volume_ratio_20", _num(nonzero_ratio, 4))

    turnover_series = close * volume
    t20 = turnover_series.tail(20)
    turn_mean = float(t20.mean()) if len(t20) else 0.0
    turn_cv = _num(float(t20.std(ddof=0)) / turn_mean, 4) if turn_mean > 0 else None
    put("turnover_cv_20", turn_cv, DEGRADED if zero_volume_20 else OK)

    up_days = close.tail(20) > close.shift(1).tail(20)
    total_vol = float(volume.tail(20).sum())
    up_volume_share = None
    if total_vol > 0:
        up_volume_share = _num(float(volume.tail(20)[up_days].sum()) / total_vol, 4)
    put("up_volume_share_20", up_volume_share, DEGRADED if zero_volume_20 else OK)

    unusual = bool(volume_ratio is not None and volume_ratio >= 2.0)
    put("unusual_volume", unusual)
    if unusual:
        notes.append("نشاط حجم غير معتاد في آخر جلسة؛ هذا وصف للبيانات وليس دليلًا على تجميع مؤسسي.")

    # ------------------------------------------------------------------
    # Price structure
    # ------------------------------------------------------------------
    clean_high = ind["high"].astype(float).where(~suspect)
    clean_low = ind["low"].astype(float).where(~suspect)
    breakout_window = max(2 * horizon, 20)
    prior_high = clean_high.rolling(breakout_window, min_periods=breakout_window // 2).max().shift(1)
    prior_high_now = _num(prior_high.iloc[-1])
    put("distance_to_breakout_pct", _pct_change(prior_high_now, last_close), DEGRADED if suspect_recent60 else OK)
    put(
        "early_breakout",
        bool(prior_high_now is not None and last_close > prior_high_now),
        DEGRADED if suspect_recent60 else OK,
    )

    window_now = clean_low.tail(horizon).min()
    window_prev = clean_low.tail(2 * horizon).head(horizon).min()
    low_slope = None
    if _num(window_now) is not None and _num(window_prev) is not None and float(window_prev) > 0:
        low_slope = _pct_change(float(window_now), float(window_prev))
    put("low_slope_pct", low_slope, DEGRADED if suspect_recent60 else OK)
    put("higher_lows", bool(low_slope is not None and low_slope > 0), DEGRADED if suspect_recent60 else OK)

    high_60 = _num(row.get("high_60"))
    low_60 = _num(row.get("low_60"))
    range_position = None
    if high_60 is not None and low_60 is not None and high_60 > low_60:
        range_position = _num((last_close - low_60) / (high_60 - low_60), 4)
    put("range_position", range_position, DEGRADED if suspect_recent60 else OK)
    put("high_60", high_60, DEGRADED if suspect_recent60 else OK)
    put("low_60", low_60, DEGRADED if suspect_recent60 else OK)

    bb_mid = ind["bb_mid"].astype(float)
    bb_width = (ind["bb_upper"].astype(float) - ind["bb_lower"].astype(float)) / bb_mid * 100.0
    bb_width_now = _num(bb_width.iloc[-1])
    bb_median = bb_width.tail(60).median()
    width_ratio = _num(bb_width_now / float(bb_median), 4) if bb_width_now is not None and _num(bb_median) and float(bb_median) > 0 else None
    put("bb_width_pct", bb_width_now)
    put("bb_width_ratio_60", width_ratio)
    put("volatility_compressed", bool(width_ratio is not None and width_ratio <= 0.75))
    if width_ratio is not None and width_ratio <= 0.75:
        notes.append("تقلص واضح في نطاق التذبذب (Bollinger) مقارنة بآخر 60 جلسة.")

    atr_now = _num(row.get("atr14"))
    atr_prev = _num(ind["atr14"].astype(float).iloc[-1 - horizon])
    put("atr_change_pct", _pct_change(atr_now, atr_prev), DEGRADED if suspect_recent15 else OK)

    above_ema20 = (close.tail(20) > ema20_s.tail(20)).mean()
    put("trend_quality_20", _num(float(above_ema20), 4))
    put("sma50_slope", _num(row.get("sma50_slope"), 6))

    # ------------------------------------------------------------------
    # Risk
    # ------------------------------------------------------------------
    atr_pct_now = _num(row.get("atr14") / last_close * 100.0) if atr_now and last_close > 0 else None
    put("atr_pct", atr_pct_now, DEGRADED if suspect_recent15 else OK)
    atr_pct_series = ind["atr14"].astype(float) / close * 100.0
    atr_median = atr_pct_series.tail(60).median()
    put(
        "atr_pct_ratio_60",
        _num(atr_pct_now / float(atr_median), 4) if atr_pct_now is not None and _num(atr_median) and float(atr_median) > 0 else None,
    )
    put("suspect_bars_recent15", suspect_recent15)
    put("suspect_bars_recent60", suspect_recent60)
    put("suspect_jumps_recent20", jumps_recent20)
    put("zero_volume_days_20", zero_volume_20)

    as_of = _as_date(row["date"])
    stale_days = (today - as_of).days if today is not None and as_of is not None else None
    put("stale_days", stale_days)

    invalidation_level = None
    if atr_now is not None and atr_now > 0:
        swing_low = _num(clean_low.tail(horizon).min())
        atr_stop = _num(last_close - 2.0 * atr_now)
        candidates = [v for v in (swing_low, atr_stop) if v is not None and v < last_close]
        if candidates:
            invalidation_level = _num(max(candidates))
    put("invalidation_level", invalidation_level, DEGRADED if suspect_recent15 else OK)
    put(
        "distance_to_invalidation_atr",
        _num((last_close - invalidation_level) / atr_now, 4)
        if invalidation_level is not None and atr_now
        else None,
    )

    missing_count = sum(1 for v in features.values() if v is None)
    features["missing_feature_count"] = missing_count
    quality["missing_feature_count"] = OK

    return {
        "feature_version": OPPORTUNITY_FEATURE_VERSION,
        "horizon": horizon,
        "as_of": as_of.isoformat() if as_of else None,
        "bars": int(len(ind)),
        "min_bars": need,
        "features": features,
        "feature_quality": dict(sorted(quality.items())),
        "unavailable": unavailable,
        "suspect_counts": {
            "suspect_bars_recent15": suspect_recent15,
            "suspect_bars_recent60": suspect_recent60,
            "suspect_jumps_recent20": jumps_recent20,
            "zero_volume_days_20": zero_volume_20,
        },
        "notes_ar": notes,
    }
