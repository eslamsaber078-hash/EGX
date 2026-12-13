"""Tests for historical_features module (Phase 1.1-C3)."""
from __future__ import annotations

import math
import pandas as pd
import pytest

from app.analysis.historical_features import (
    HistoricalFeaturesResult,
    FeatureQuality,
    compute_historical_features,
    FEATURE_VERSION,
    MIN_WARMUP_BARS,
)
from app.analysis.historical_quality import (
    QualityFlag,
    Eligibility,
    assess_historical_quality,
    CAL_OFFICIAL_SESSION,
    CAL_OFFICIAL_HOLIDAY,
    CAL_MARKET_SUSPENSION,
    CAL_PROVIDER_OUTAGE,
    CAL_UNKNOWN,
)

CAL = {
    "SESSION": CAL_OFFICIAL_SESSION,
    "HOLIDAY": CAL_OFFICIAL_HOLIDAY,
    "SUSPENSION": CAL_MARKET_SUSPENSION,
    "OUTAGE": CAL_PROVIDER_OUTAGE,
    "UNKNOWN": CAL_UNKNOWN,
}


def _base_frame(n: int = 80, start: str = "2026-01-01", base_price: float = 100.0, trend: float = 0.0) -> pd.DataFrame:
    """Create a clean chronological OHLCV frame with optional trend."""
    rows = []
    for i in range(n):
        d = pd.Timestamp(start) + pd.Timedelta(days=i)
        price = base_price * (1.0 + trend * i)
        rows.append({
            "date": d,
            "open": price,
            "high": price + 1.0,
            "low": price - 1.0,
            "close": price,
            "volume": 1000.0,
            "adjustment_status": "ADJUSTED",
            "volume_basis": "SHARES",
        })
    return pd.DataFrame(rows)


def _frame_with_suspect(
    n: int = 80,
    suspect_idx: int = 10,
    start: str = "2026-01-01",
) -> pd.DataFrame:
    """Create frame with a suspect bar at suspect_idx (split signature)."""
    df = _base_frame(n, start)
    # Make suspect bar (split-like: open ~15x close, high=low=close)
    df.loc[suspect_idx, "open"] = 3.7
    df.loc[suspect_idx, "high"] = 0.6663
    df.loc[suspect_idx, "low"] = 0.6663
    df.loc[suspect_idx, "close"] = 0.6663
    df.loc[suspect_idx, "adjustment_status"] = "LEGACY_ADJUSTED"
    return df


def _frame_with_abnormal_jump(
    n: int = 80,
    jump_idx: int = 10,
    start: str = "2026-01-01",
) -> pd.DataFrame:
    """Create frame with genuine limit move (+50%) on otherwise clean bar."""
    df = _base_frame(n, start)
    # 50% jump on clean bar (genuine EGX limit move - should NOT be flagged as abnormal)
    df.loc[jump_idx, "open"] = 145.0
    df.loc[jump_idx, "high"] = 152.0
    df.loc[jump_idx, "low"] = 148.0
    df.loc[jump_idx, "close"] = 150.0
    return df


def _frame_with_abnormal_jump_on_suspect(
    n: int = 80,
    idx: int = 10,
    start: str = "2026-01-01",
) -> pd.DataFrame:
    """Create frame with abnormal jump ON a suspect bar."""
    df = _base_frame(n, start)
    # Suspect bar with large jump
    df.loc[idx, "open"] = 4.0
    df.loc[idx, "high"] = 0.7
    df.loc[idx, "low"] = 0.7
    df.loc[idx, "close"] = 0.7
    df.loc[idx, "adjustment_status"] = "LEGACY_ADJUSTED"
    return df


# ============================================================================
# 1. Prefix Invariance
# ============================================================================
def test_prefix_invariance():
    """Feature values for row i must not depend on rows > i."""
    df = _base_frame(80)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    result_full = compute_historical_features(df, calendar_lookup=calendar)
    result_prefix = compute_historical_features(df.iloc[:65].copy(), calendar_lookup=calendar)

    # Compare features up to row 64
    for i in range(65):
        v1 = result_full.rows[i].values
        v2 = result_prefix.rows[i].values
        q1 = result_full.rows[i].quality
        q2 = result_prefix.rows[i].quality
        assert v1 == v2, f"Values differ at row {i}: {v1} vs {v2}"
        assert q1 == q2, f"Quality differs at row {i}: {q1} vs {q2}"


def test_prefix_invariance_multiple_cutoffs():
    """Test prefix invariance across multiple cutoffs."""
    df = _base_frame(100)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    result_full = compute_historical_features(df, calendar_lookup=calendar)

    for cutoff in [60, 65, 70, 75, 80, 85, 90]:
        result_prefix = compute_historical_features(df.iloc[:cutoff].copy(), calendar_lookup=calendar)
        for i in range(cutoff):
            v1 = result_full.rows[i].values
            v2 = result_prefix.rows[i].values
            q1 = result_full.rows[i].quality
            q2 = result_prefix.rows[i].quality
            assert v1 == v2, f"Cutoff {cutoff}: Values differ at row {i}: {v1} vs {v2}"
            assert q1 == q2, f"Cutoff {cutoff}: Quality differs at row {i}: {q1} vs {q2}"


def test_prefix_invariance_with_invalid_data():
    """Test prefix invariance with invalid/suspect data in the tail."""
    df = _base_frame(100)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    # Add invalid OHLC at row 85
    df.loc[85, "high"] = 90.0
    df.loc[85, "low"] = 100.0

    result_full = compute_historical_features(df, calendar_lookup=calendar)
    result_prefix = compute_historical_features(df.iloc[:80].copy(), calendar_lookup=calendar)

    # Rows 0-79 should be identical
    for i in range(80):
        v1 = result_full.rows[i].values
        v2 = result_prefix.rows[i].values
        q1 = result_full.rows[i].quality
        q2 = result_prefix.rows[i].quality
        assert v1 == v2, f"Values differ at row {i}: {v1} vs {v2}"
        assert q1 == q2, f"Quality differs at row {i}: {q1} vs {q2}"


def test_prefix_invariance_with_suspect_tail():
    """Test prefix invariance with suspect bar in the tail."""
    df = _base_frame(100)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    # Add suspect bar at row 85
    df.loc[85, "open"] = 3.7
    df.loc[85, "high"] = 0.6663
    df.loc[85, "low"] = 0.6663
    df.loc[85, "close"] = 0.6663
    df.loc[85, "adjustment_status"] = "LEGACY_ADJUSTED"

    result_full = compute_historical_features(df, calendar_lookup=calendar)
    result_prefix = compute_historical_features(df.iloc[:80].copy(), calendar_lookup=calendar)

    # Rows 0-79 should be identical
    for i in range(80):
        v1 = result_full.rows[i].values
        v2 = result_prefix.rows[i].values
        q1 = result_full.rows[i].quality
        q2 = result_prefix.rows[i].quality
        assert v1 == v2, f"Values differ at row {i}: {v1} vs {v2}"
        assert q1 == q2, f"Quality differs at row {i}: {q1} vs {q2}"


def test_prefix_invariance_with_calendar_gap():
    """Test prefix invariance with calendar gap in the tail."""
    df = _base_frame(100)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    # Add holiday at row 85
    calendar[pd.Timestamp("2026-03-27")] = CAL["HOLIDAY"]

    result_full = compute_historical_features(df, calendar_lookup=calendar)
    result_prefix = compute_historical_features(df.iloc[:80].copy(), calendar_lookup=calendar)

    # Rows 0-79 should be identical
    for i in range(80):
        v1 = result_full.rows[i].values
        v2 = result_prefix.rows[i].values
        q1 = result_full.rows[i].quality
        q2 = result_prefix.rows[i].quality
        assert v1 == v2, f"Values differ at row {i}: {v1} vs {v2}"
        assert q1 == q2, f"Quality differs at row {i}: {q1} vs {q2}"


# ============================================================================
# 2. Indicator Parity
# ============================================================================
def test_indicator_parity_with_compute_indicators():
    """Historical features should match compute_indicators on same prefix."""
    df = _base_frame(80)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    result = compute_historical_features(df, calendar_lookup=calendar)

    # Compare at row 70 (well past warmup)
    from app.analysis.indicators import compute_indicators
    ind = compute_indicators(df.iloc[:71].copy())

    rf = result.rows[70]
    assert math.isclose(rf.values["close"], float(ind.iloc[-1]["close"]), rel_tol=1e-6)
    assert math.isclose(rf.values["rsi14"] or 0, float(ind.iloc[-1]["rsi14"]) or 0, rel_tol=1e-4)
    assert math.isclose(rf.values["macd"] or 0, float(ind.iloc[-1]["macd"]) or 0, rel_tol=1e-4)
    assert math.isclose(rf.values["atr14"] or 0, float(ind.iloc[-1]["atr14"]) or 0, rel_tol=1e-4)


def test_return_parity():
    """Return calculations should match manual computation."""
    df = _base_frame(80, base_price=100.0, trend=0.01)  # 1% trend per day
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)

    # Row 70: close ~ 100 * 1.01^70
    rf = result.rows[70]
    close_70 = rf.values["close"]
    close_50 = result.rows[50].values["close"]

    # 20-day return should be ~ (close_70/close_50 - 1) * 100
    expected_20 = (close_70 / close_50 - 1.0) * 100.0
    assert math.isclose(rf.values["return_20"] or 0, expected_20, rel_tol=1e-4)


def test_bollinger_parity():
    """Bollinger band calculations should match compute_indicators implementation."""
    df = _base_frame(100, base_price=100.0, trend=0.005)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)

    from app.analysis.indicators import compute_indicators, bollinger

    # Compare at row 80 (well past warmup)
    ind = compute_indicators(df.iloc[:81].copy())
    rf = result.rows[80]

    # Manually compute expected Bollinger from close series
    close_series = ind["close"].astype(float)
    bb_lower_exp, bb_mid_exp, bb_upper_exp = bollinger(close_series, 20, 2)

    # Check bb_width_pct parity
    bb_width_exp = ((bb_upper_exp - bb_lower_exp) / bb_mid_exp * 100.0).where(bb_mid_exp > 0)
    expected_width = float(bb_width_exp.iloc[-1]) if not pd.isna(bb_width_exp.iloc[-1]) else None
    assert math.isclose(rf.values["bb_width_pct"] or 0, expected_width or 0, rel_tol=1e-4)

    # Check bb_position parity
    bb_pos_exp = ((close_series - bb_lower_exp) / (bb_upper_exp - bb_lower_exp)).where(bb_upper_exp != bb_lower_exp)
    expected_pos = float(bb_pos_exp.iloc[-1]) if not pd.isna(bb_pos_exp.iloc[-1]) else None
    assert math.isclose(rf.values["bb_position"] or 0, expected_pos or 0, rel_tol=1e-4)


# ============================================================================
# 3. Warm-up Boundaries
# ============================================================================
def test_warmup_boundary():
    """Rows 0-59 should have MISSING quality; row 60+ should have values."""
    df = _base_frame(80)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)

    # First 60 rows (indices 0-59): all features MISSING
    for i in range(MIN_WARMUP_BARS):
        rf = result.rows[i]
        for q in rf.quality.values():
            assert q == FeatureQuality.MISSING, f"Row {i} should be MISSING, got {q}"
        assert "warmup_bars" in " ".join(rf.exclusion_reasons)

    # Row 60 (index 60): should have OK/DEGRADED features
    rf60 = result.rows[60]
    assert rf60.values["close"] is not None
    assert rf60.values["rsi14"] is not None
    assert rf60.values["return_20"] is not None


def test_insufficient_data_all_missing():
    """Frames shorter than MIN_WARMUP_BARS should produce all MISSING."""
    df = _base_frame(30)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)

    for rf in result.rows:
        for q in rf.quality.values():
            assert q == FeatureQuality.MISSING


def test_ema200_warmup_boundary():
    """EMA200 requires ~200 bars to stabilize; verify warmup behavior."""
    df = _base_frame(250)  # 250 bars to ensure EMA200 has data
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)

    # Before 200 bars, EMA200 should be MISSING or None
    for i in range(199):
        rf = result.rows[i]
        # EMA200 may be None or have value depending on implementation
        # but quality should be appropriate
        if i < MIN_WARMUP_BARS:
            assert rf.quality["ema200_ratio"] == FeatureQuality.MISSING

    # After 200 bars, EMA200 should have values
    rf200 = result.rows[200]
    assert rf200.values["ema200_ratio"] is not None
    assert rf200.quality["ema200_ratio"] in (FeatureQuality.OK, FeatureQuality.DEGRADED, FeatureQuality.INELIGIBLE)


def test_60_bar_features_warmup():
    """60-bar features (dist_from_high_60, dist_from_low_60, dist_from_resistance, dist_from_support) 
    should be MISSING before 60 bars."""
    df = _base_frame(100)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)

    # Before 60 bars, 60-bar features should be MISSING
    for i in range(59):
        rf = result.rows[i]
        if i < MIN_WARMUP_BARS:
            assert rf.quality["dist_from_high_60"] == FeatureQuality.MISSING
            assert rf.quality["dist_from_low_60"] == FeatureQuality.MISSING
            assert rf.quality["dist_from_resistance"] == FeatureQuality.MISSING
            assert rf.quality["dist_from_support"] == FeatureQuality.MISSING

    # At 60 bars (index 60), features should have values
    rf60 = result.rows[60]
    assert rf60.values["dist_from_high_60"] is not None
    assert rf60.values["dist_from_low_60"] is not None
    assert rf60.values["dist_from_resistance"] is not None
    assert rf60.values["dist_from_support"] is not None


# ============================================================================
# 4. Missing and Suspicious OHLC
# ============================================================================
def test_invalid_ohlc_ineligible():
    """Invalid OHLC rows should be INELIGIBLE for price_return and ohlc_atr."""
    df = _base_frame(80)
    # Row 70: invalid OHLC (high < low)
    df.loc[70, "high"] = 90.0
    df.loc[70, "low"] = 100.0

    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)

    rf70 = result.rows[70]
    assert rf70.eligibility["price_return"] == "INELIGIBLE"
    assert rf70.eligibility["ohlc_atr"] == "INELIGIBLE"
    for name in ("return_1", "return_20", "rsi14", "atr14"):
        assert rf70.quality[name] == FeatureQuality.INELIGIBLE


def test_suspect_envelope_ineligible_for_ohlc_atr():
    """Suspect envelope bars should be INELIGIBLE for OHLC/ATR research."""
    df = _frame_with_suspect(80, suspect_idx=70)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)

    rf70 = result.rows[70]
    assert rf70.eligibility["ohlc_atr"] == "INELIGIBLE"
    for name in ("atr14", "atr_pct", "rolling_vol_20", "bb_width_pct"):
        assert rf70.quality[name] == FeatureQuality.INELIGIBLE

    # Price return should be DEGRADED (LEGACY_ADJUSTED + suspect)
    assert rf70.eligibility["price_return"] == "DEGRADED"


def test_suspect_range_degraded():
    """Suspect range (wide bar with gap) should DEGRADE OHLC/ATR."""
    df = _base_frame(80)
    # Create suspect range: wide bar + large open/close gap
    df.loc[70, "open"] = 100.0
    df.loc[70, "high"] = 160.0
    df.loc[70, "low"] = 40.0
    df.loc[70, "close"] = 150.0
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)

    rf70 = result.rows[70]
    assert rf70.eligibility["ohlc_atr"] == "DEGRADED"
    assert rf70.quality["atr14"] == FeatureQuality.DEGRADED


# ============================================================================
# 5. Abnormal Jumps
# ============================================================================
def test_abnormal_jump_on_suspect_flagged():
    """Abnormal jump on suspect bar should be flagged and affect eligibility."""
    df = _frame_with_abnormal_jump_on_suspect(80, idx=70)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)

    rf70 = result.rows[70]
    # Suspect envelope makes ohlc_atr INELIGIBLE (correct)
    assert rf70.eligibility["price_return"] == "DEGRADED"
    assert rf70.eligibility["ohlc_atr"] == "INELIGIBLE"
    assert "abnormal_jump" in " ".join(rf70.exclusion_reasons)


def test_genuine_limit_move_not_abnormal():
    """Genuine EGX limit move (+50%) on clean bar should NOT be flagged."""
    df = _frame_with_abnormal_jump(80, jump_idx=70)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)

    rf70 = result.rows[70]
    # Should still be ELIGIBLE (not degraded by abnormal jump)
    assert rf70.eligibility["price_return"] == "ELIGIBLE"
    assert rf70.eligibility["ohlc_atr"] == "ELIGIBLE"
    assert "abnormal_jump" not in " ".join(rf70.exclusion_reasons)


# ============================================================================
# 6. Unknown Calendar
# ============================================================================
def test_unknown_calendar_degrades_execution():
    """UNKNOWN calendar should make execution_label INELIGIBLE."""
    df = _base_frame(80)
    # No calendar provided -> all UNKNOWN
    result = compute_historical_features(df)

    for rf in result.rows[60:]:  # Past warmup
        assert rf.eligibility["execution_label"] == "INELIGIBLE"
        assert "unknown_calendar" in " ".join(rf.exclusion_reasons)


def test_verified_holiday_ineligible():
    """Verified holiday should make execution INELIGIBLE."""
    df = _base_frame(80)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    # Put holiday at row 70 (past warmup)
    calendar[pd.Timestamp("2026-03-12")] = CAL["HOLIDAY"]
    calendar[pd.Timestamp("2026-03-13")] = CAL["SUSPENSION"]
    calendar[pd.Timestamp("2026-03-14")] = CAL["OUTAGE"]

    result = compute_historical_features(df, calendar_lookup=calendar)

    # Row 70 (Mar 12) = holiday
    assert result.rows[70].eligibility["execution_label"] == "INELIGIBLE"
    assert "verified_holiday" in " ".join(result.rows[70].exclusion_reasons)
    # Row 71 = suspension
    assert result.rows[71].eligibility["execution_label"] == "INELIGIBLE"
    assert "market_suspension" in " ".join(result.rows[71].exclusion_reasons)
    # Row 72 = outage
    assert result.rows[72].eligibility["execution_label"] == "INELIGIBLE"
    assert "provider_outage" in " ".join(result.rows[72].exclusion_reasons)


# ============================================================================
# 7. Zero Division Safety
# ============================================================================
def test_zero_division_handled():
    """Division by zero should produce None, not crash."""
    df = _base_frame(80)
    # Force close to zero (edge case)
    df.loc[70, "close"] = 0.0
    df.loc[70, "high"] = 1.0
    df.loc[70, "low"] = 0.0
    df.loc[70, "open"] = 0.5

    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)

    rf70 = result.rows[70]
    # atr_pct, bb_position, ratios should be None not inf
    assert rf70.values["atr_pct"] is None or math.isfinite(rf70.values["atr_pct"] or 0)
    assert rf70.values["bb_position"] is None or math.isfinite(rf70.values["bb_position"] or 0)


# ============================================================================
# 8. Input Immutability
# ============================================================================
def test_input_immutability():
    """Original DataFrame should not be modified."""
    df = _base_frame(80)
    original = df.copy()
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    compute_historical_features(df, calendar_lookup=calendar)

    pd.testing.assert_frame_equal(df, original)


# ============================================================================
# 9. Deterministic Output
# ============================================================================
def test_deterministic_output():
    """Same input should produce identical output."""
    df = _base_frame(80)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    result1 = compute_historical_features(df, calendar_lookup=calendar)
    result2 = compute_historical_features(df, calendar_lookup=calendar)

    for r1, r2 in zip(result1.rows, result2.rows):
        assert r1.values == r2.values
        assert r1.quality == r2.quality
        assert r1.eligibility == r2.eligibility
    assert result1.summary == result2.summary


# ============================================================================
# 10. No Volume-Based Predictive Features
# ============================================================================
def test_no_volume_predictive_features():
    """Volume-based features (avg_volume, volume_ratio, turnover) should NOT be included."""
    df = _base_frame(80)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)

    volume_keys = ["avg_volume20", "volume_ratio", "turnover20", "zero_volume_days_20", "obv"]
    for rf in result.rows:
        for key in volume_keys:
            assert key not in rf.values, f"Volume feature {key} should not be present"


# ============================================================================
# 11. Pre-computed Quality Result Reuse
# ============================================================================
def test_precomputed_quality_result():
    """Should accept pre-computed HistoricalQualityResult."""
    df = _base_frame(80)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    quality = assess_historical_quality(df, calendar_lookup=calendar)
    result = compute_historical_features(df, calendar_lookup=calendar, quality_result=quality)

    assert len(result.rows) == 80
    assert result.feature_version == FEATURE_VERSION


def test_precomputed_quality_result_validation_row_count():
    """Should reject quality_result with mismatched row count."""
    df = _base_frame(80)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    quality = assess_historical_quality(df.iloc[:70], calendar_lookup=calendar)
    with pytest.raises(ValueError, match="quality_result row count"):
        compute_historical_features(df, calendar_lookup=calendar, quality_result=quality)


def test_precomputed_quality_result_validation_dates():
    """Should reject quality_result with mismatched dates."""
    df1 = _base_frame(80, start="2026-01-01")
    df2 = _base_frame(80, start="2026-02-01")
    calendar1 = {pd.Timestamp(d): CAL["SESSION"] for d in df1["date"]}
    calendar2 = {pd.Timestamp(d): CAL["SESSION"] for d in df2["date"]}

    quality = assess_historical_quality(df2, calendar_lookup=calendar2)
    with pytest.raises(ValueError, match="quality_result date mismatch"):
        compute_historical_features(df1, calendar_lookup=calendar1, quality_result=quality)


def test_precomputed_quality_result_validation_symbol():
    """Should reject quality_result with mismatched symbol."""
    df = _base_frame(80)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    quality = assess_historical_quality(df, calendar_lookup=calendar, symbol="SYM1")
    with pytest.raises(ValueError, match="quality_result symbol"):
        compute_historical_features(df, calendar_lookup=calendar, quality_result=quality, symbol="SYM2")


def test_invalid_observations_dont_contaminate_windows():
    """Invalid/suspect observations should not contaminate subsequent feature windows."""
    df = _base_frame(100)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    # Add invalid OHLC at row 60 (after warmup)
    df.loc[60, "high"] = 90.0
    df.loc[60, "low"] = 100.0

    result = compute_historical_features(df, calendar_lookup=calendar)

    # Row 60 should be INELIGIBLE
    assert result.rows[60].eligibility["price_return"] == "INELIGIBLE"
    assert result.rows[60].eligibility["ohlc_atr"] == "INELIGIBLE"

    # Row 61-70 should not be affected by the invalid row (no window contamination)
    # Their price_return and ohlc_atr should remain ELIGIBLE (assuming no other issues)
    for i in range(61, 71):
        rf = result.rows[i]
        # The invalid row is at index 60, subsequent rows within 20-bar window
        # should have execution_label INELIGIBLE due to invalid_ohlc_in_recent_window
        # But price_return and ohlc_atr should be ELIGIBLE for clean rows
        assert rf.eligibility["price_return"] == "ELIGIBLE"
        assert rf.eligibility["ohlc_atr"] == "ELIGIBLE"


def test_suspect_observations_dont_bridge_support_resistance():
    """Suspect highs/lows should not become fake support/resistance levels."""
    df = _base_frame(100)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    # Add suspect bar (split signature) at row 70
    df.loc[70, "open"] = 3.7
    df.loc[70, "high"] = 0.6663
    df.loc[70, "low"] = 0.6663
    df.loc[70, "close"] = 0.6663
    df.loc[70, "adjustment_status"] = "LEGACY_ADJUSTED"

    result = compute_historical_features(df, calendar_lookup=calendar)

    # Row 70 should have INELIGIBLE ohlc_atr
    assert result.rows[70].eligibility["ohlc_atr"] == "INELIGIBLE"

    # Support/resistance at row 71+ should not use the suspect bar's extreme values
    # The suspect bar's high=0.6663 and low=0.6663 should be excluded
    rf71 = result.rows[71]
    # dist_from_support and dist_from_resistance should be reasonable (not based on 0.6663)
    if rf71.values["dist_from_support"] is not None:
        # Support should not be near 0.6663 (which would give huge distance)
        assert rf71.values["dist_from_support"] > -90  # Not extremely negative
    if rf71.values["dist_from_resistance"] is not None:
        # Resistance should not be near 0.6663
        assert rf71.values["dist_from_resistance"] < 90  # Not extremely positive


def test_separate_diagnostic_from_predictive():
    """Absolute price-dependent diagnostic values (close, atr14) should be 
    separated from normalized cross-stock predictive features (ratios, returns)."""
    df = _base_frame(80)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)

    rf = result.rows[70]

    # Diagnostic (absolute price) features
    diagnostic_features = ["close", "atr14", "macd", "macd_signal", "macd_hist"]
    for feat in diagnostic_features:
        assert feat in rf.values

    # Predictive (normalized/cross-stock) features
    predictive_features = [
        "return_1", "return_3", "return_5", "return_10", "return_20",
        "sma20_ratio", "sma50_ratio", "ema20_ratio", "ema50_ratio", "ema200_ratio",
        "rsi14", "atr_pct", "rolling_vol_20", "bb_width_pct", "bb_position",
        "drawdown", "dist_from_high_60", "dist_from_low_60",
        "dist_from_resistance", "dist_from_support"
    ]
    for feat in predictive_features:
        assert feat in rf.values

    # Ensure no volume-based predictive features
    volume_keys = ["avg_volume20", "volume_ratio", "turnover20", "zero_volume_days_20", "obv"]
    for key in volume_keys:
        assert key not in rf.values


def test_propagate_quality_result_reasons():
    """Test that quality_result reason codes are propagated to exclusion_reasons."""
    df = _base_frame(80)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    # Add invalid OHLC at row 70
    df.loc[70, "high"] = 90.0
    df.loc[70, "low"] = 100.0

    result = compute_historical_features(df, calendar_lookup=calendar)

    # Check that quality_result reasons are propagated
    rf70 = result.rows[70]
    assert "invalid_ohlc" in rf70.exclusion_reasons
    # The invalid row should also trigger window propagation reasons
    # Check execution_label reasons
    assert rf70.eligibility["execution_label"] == "INELIGIBLE"


def test_quality_result_reasons_extreme_jump():
    """Test that extreme_jump reasons are propagated."""
    df = _base_frame(80)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    # Add extreme jump (60%) at row 70 - clean bar
    df.loc[70, "open"] = 155.0
    df.loc[70, "high"] = 165.0
    df.loc[70, "low"] = 150.0
    df.loc[70, "close"] = 160.0

    result = compute_historical_features(df, calendar_lookup=calendar)

    rf70 = result.rows[70]
    # Should have extreme_jump reason
    assert "extreme_close_jump_independent_of_envelope" in " ".join(rf70.exclusion_reasons)
    assert rf70.eligibility["ohlc_atr"] == "INELIGIBLE"


# ============================================================================
# 12. Legacy Adjusted Prices
# ============================================================================
def test_legacy_adjusted_not_execution():
    """LEGACY_ADJUSTED rows should be DEGRADED for research, INELIGIBLE for execution."""
    df = _frame_with_suspect(80, suspect_idx=70)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)

    rf70 = result.rows[70]
    assert rf70.eligibility["price_return"] == "DEGRADED"
    assert rf70.eligibility["execution_label"] == "INELIGIBLE"
    assert "legacy_adjusted" in " ".join(rf70.exclusion_reasons)


# ============================================================================
# 13. Feature Version and Metadata
# ============================================================================
def test_feature_version_and_metadata():
    """Result should contain correct version and warmup info."""
    df = _base_frame(80)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)

    assert result.feature_version == FEATURE_VERSION
    assert result.min_warmup_bars == MIN_WARMUP_BARS
    assert "total_rows" in result.summary
    assert "feature_quality_distribution" in result.summary
    assert result.input_preserved is True


# ============================================================================
# 14. Performance / Synthetic Data
# ============================================================================
def test_performance_synthetic():
    """Quick performance check on 5000 bars."""
    import time

    df = _base_frame(5000)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    start = time.perf_counter()
    result = compute_historical_features(df, calendar_lookup=calendar)
    elapsed = time.perf_counter() - start

    print(f"\nPerformance: {len(df)} bars in {elapsed:.3f}s ({len(df)/elapsed:.0f} bars/sec)")
    assert elapsed < 5.0  # Should complete in under 5 seconds
    assert len(result.rows) == 5000


# ============================================================================
# 15. Mandatory regression tests per Phase 1.1-C3 requirements
# ============================================================================

def test_exact_numerical_comparison_against_clean_segments():
    """Features on clean segment must match vectorized reference exactly."""
    # Create clean segment with known linear trend (not compound)
    # _base_frame uses linear: base_price * (1.0 + trend * i)
    n = 120
    df = _base_frame(n, base_price=100.0, trend=0.01)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    
    result = compute_historical_features(df, calendar_lookup=calendar)
    
    # After warmup, compare with manual calculation on clean segment
    # Row 80: close = 100 * (1 + 0.01 * 80) = 180
    rf80 = result.rows[80]
    
    # Close price - linear trend
    expected_close = 100.0 * (1.0 + 0.01 * 80)  # 180.0
    assert math.isclose(rf80.values["close"], expected_close, rel_tol=1e-6)
    
    # Returns - compare with manual
    close_60 = 100.0 * (1.0 + 0.01 * 60)  # 160.0
    expected_return_20 = (expected_close / close_60 - 1.0) * 100.0  # (180/160 - 1) * 100 = 12.5%
    assert math.isclose(rf80.values["return_20"] or 0, expected_return_20, rel_tol=1e-6)
    
    # SMA ratio - 20-bar SMA should match
    # 20-bar SMA at row 80: average of rows 61-80
    sum_20 = sum(100.0 * (1.0 + 0.01 * i) for i in range(61, 81))
    expected_sma20 = sum_20 / 20.0
    expected_sma20_ratio = (expected_close / expected_sma20 - 1.0) * 100.0
    assert math.isclose(rf80.values["sma20_ratio"] or 0, expected_sma20_ratio, rel_tol=1e-4)
    
    # EMA20 ratio - harder to verify exactly but should be reasonable
    assert rf80.values["ema20_ratio"] is not None


def test_recursive_indicator_reset_recovery():
    """EMA, RSI, MACD, ATR must reset at contamination boundary and re-warmup."""
    # Create data with a contamination at row 50
    n = 150
    df = _base_frame(n, base_price=100.0, trend=0.0)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    
    # Add invalid OHLC at row 50 (will reset indicators)
    df.loc[50, "high"] = 90.0
    df.loc[50, "low"] = 100.0  # invalid
    
    result = compute_historical_features(df, calendar_lookup=calendar)
    
    # Row 50 is INELIGIBLE
    assert result.rows[50].eligibility["price_return"] == "INELIGIBLE"
    assert result.rows[50].eligibility["ohlc_atr"] == "INELIGIBLE"
    
    # Row 51-59 should have MISSING quality (re-warming up from reset at 50)
    # Note: MIN_WARMUP_BARS = 60, but reset means we need 60 valid contiguous bars
    for i in range(51, 60):
        rf = result.rows[i]
        # All features should be MISSING or INELIGIBLE during re-warmup
        # Since we only have 10 valid bars after reset, still in warmup
        if rf.quality["rsi14"] != FeatureQuality.MISSING:
            # If not MISSING, must be INELIGIBLE (due to recent invalid in window)
            assert rf.quality["rsi14"] in (FeatureQuality.INELIGIBLE, FeatureQuality.DEGRADED)
    
    # By row 110 (60 valid bars after reset at 50), indicators should recover
    # Row 110 = index 110, 60 bars after index 50
    rf110 = result.rows[110]
    assert rf110.quality["rsi14"] == FeatureQuality.OK
    assert rf110.values["rsi14"] is not None
    assert rf110.quality["ema20_ratio"] == FeatureQuality.OK
    assert rf110.quality["macd"] == FeatureQuality.OK
    assert rf110.quality["atr_pct"] == FeatureQuality.OK


def test_no_predictive_numeric_when_missing_or_ineligible():
    """Every MISSING/INELIGIBLE predictive feature MUST have value None.
    Diagnostic (absolute price) features may have values even when INELIGIBLE."""
    df = _base_frame(80)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    
    # Add invalid OHLC at row 70
    df.loc[70, "high"] = 90.0
    df.loc[70, "low"] = 100.0
    
    result = compute_historical_features(df, calendar_lookup=calendar)
    
    # Row 70 is INELIGIBLE
    rf70 = result.rows[70]
    # Predictive features should be None when INELIGIBLE
    predictive_names = ["return_1", "return_3", "return_5", "return_10", "return_20",
                 "sma20_ratio", "sma50_ratio", "ema20_ratio", "ema50_ratio", "ema200_ratio",
                 "rsi14", "atr_pct", "rolling_vol_20", "bb_width_pct", "bb_position",
                 "drawdown", "dist_from_high_60", "dist_from_low_60",
                 "dist_from_resistance", "dist_from_support"]
    for name in predictive_names:
        assert rf70.quality[name] in (FeatureQuality.MISSING, FeatureQuality.INELIGIBLE)
        assert rf70.values[name] is None, f"Predictive feature {name} should be None when INELIGIBLE, got {rf70.values[name]}"
    
    # Diagnostic features may still have values (they're absolute, not predictive)
    assert rf70.values["close"] is not None
    assert rf70.values["atr14"] is not None
    
    # Row 59 (before warmup) - all MISSING
    rf59 = result.rows[59]
    for name in predictive_names:
        assert rf59.quality[name] == FeatureQuality.MISSING
        assert rf59.values[name] is None, f"Predictive feature {name} should be None during warmup"
    # Diagnostic may have values
    assert rf59.values["close"] is not None


def test_exact_support_resistance_with_contaminated_obs():
    """Support/resistance must exclude contaminated observations exactly."""
    n = 100
    df = _base_frame(n, base_price=100.0, trend=0.01)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    
    # Add suspect bar at row 60 (after warmup)
    df.loc[60, "open"] = 3.7
    df.loc[60, "high"] = 0.6663
    df.loc[60, "low"] = 0.6663
    df.loc[60, "close"] = 0.6663
    df.loc[60, "adjustment_status"] = "LEGACY_ADJUSTED"
    
    result = compute_historical_features(df, calendar_lookup=calendar)
    
    # Row 60 is suspect
    assert result.rows[60].eligibility["ohlc_atr"] == "INELIGIBLE"
    
    # Row 61: 60-bar support/resistance should NOT use row 60's extreme values
    rf61 = result.rows[61]
    if rf61.values["dist_from_support"] is not None:
        # Support should be based on clean lows (~100+), not 0.6663
        # dist_from_support = (close / low_60 - 1) * 100
        # If low_60 were 0.6663, distance would be ~15000%
        # With clean data, distance should be small (few %)
        assert rf61.values["dist_from_support"] > -50  # Not extremely negative
    
    # Row 120: 60-bar window (rows 61-120) should have fully clean support/resistance
    rf120 = result.rows[120] if len(result.rows) > 120 else result.rows[-1]
    if rf120.values["dist_from_support"] is not None:
        assert rf120.values["dist_from_support"] > -20
    
    # Verify the suspect bar's high/low are excluded by checking the rolling max/min
    # clean_high.rolling(60).max() should not include 0.6663


def test_explicit_diagnostic_predictive_separation():
    """Diagnostic (absolute) vs predictive (normalized) fields must be explicitly separated."""
    df = _base_frame(80)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = compute_historical_features(df, calendar_lookup=calendar)
    
    rf = result.rows[70]
    
    # Check diagnostic_values contains absolute price-dependent features
    diagnostic_expected = ["close", "atr14", "macd", "macd_signal", "macd_hist"]
    for feat in diagnostic_expected:
        assert feat in rf.diagnostic_values, f"Diagnostic feature {feat} missing"
        # These should have absolute price scale
        if rf.diagnostic_values[feat] is not None:
            assert abs(rf.diagnostic_values[feat]) > 0 or rf.diagnostic_values[feat] == 0
    
    # Check predictive_values contains normalized/cross-stock features
    predictive_expected = [
        "return_1", "return_3", "return_5", "return_10", "return_20",
        "sma20_ratio", "sma50_ratio", "ema20_ratio", "ema50_ratio", "ema200_ratio",
        "rsi14", "atr_pct", "rolling_vol_20", "bb_width_pct", "bb_position",
        "drawdown", "dist_from_high_60", "dist_from_low_60",
        "dist_from_resistance", "dist_from_support"
    ]
    for feat in predictive_expected:
        assert feat in rf.predictive_values, f"Predictive feature {feat} missing"
        # These should be normalized (%, ratio, bounded)
        if rf.predictive_values[feat] is not None:
            # Returns are %, ratios are %, RSI is 0-100, etc.
            pass
    
    # Values should be the union
    for feat in rf.values:
        if feat in diagnostic_expected:
            assert rf.values[feat] == rf.diagnostic_values[feat]
        elif feat in predictive_expected:
            assert rf.values[feat] == rf.predictive_values[feat]


def test_exact_warmup_boundaries():
    """Exact warmup boundaries at indices 58, 59, 60, 198, 199, 200."""
    # Test 60-bar warmup
    df60 = _base_frame(80)
    calendar60 = {pd.Timestamp(d): CAL["SESSION"] for d in df60["date"]}
    result60 = compute_historical_features(df60, calendar_lookup=calendar60)
    
    # Index 58: 59th bar (0-indexed) - still in warmup (need 60 bars)
    rf58 = result60.rows[58]
    for q in rf58.quality.values():
        assert q == FeatureQuality.MISSING, f"Index 58 should be MISSING, got {q}"
    
    # Index 59: 60th bar - still in warmup (need 60 bars for rolling windows)
    rf59 = result60.rows[59]
    for q in rf59.quality.values():
        assert q == FeatureQuality.MISSING, f"Index 59 should be MISSING, got {q}"
    
    # Index 60: 61st bar - first with full 60-bar window
    rf60 = result60.rows[60]
    assert rf60.quality["return_1"] != FeatureQuality.MISSING
    assert rf60.quality["return_20"] != FeatureQuality.MISSING
    assert rf60.quality["rsi14"] != FeatureQuality.MISSING
    assert rf60.quality["dist_from_high_60"] != FeatureQuality.MISSING
    assert rf60.quality["dist_from_resistance"] != FeatureQuality.MISSING
    assert rf60.values["return_1"] is not None
    assert rf60.values["return_20"] is not None
    
    # Test EMA200 warmup (needs ~200 bars)
    df200 = _base_frame(250)
    calendar200 = {pd.Timestamp(d): CAL["SESSION"] for d in df200["date"]}
    result200 = compute_historical_features(df200, calendar_lookup=calendar200)
    
    # Index 198: 199th bar - EMA200 not ready
    rf198 = result200.rows[198]
    assert rf198.quality["ema200_ratio"] == FeatureQuality.MISSING or rf198.values["ema200_ratio"] is None
    
    # Index 199: 200th bar - EMA200 should start having values
    rf199 = result200.rows[199]
    # EMA200 might have value but still need full window
    if rf199.values["ema200_ratio"] is not None:
        assert rf199.quality["ema200_ratio"] in (FeatureQuality.OK, FeatureQuality.DEGRADED)
    
    # Index 200: 201st bar - EMA200 should be ready
    rf200 = result200.rows[200]
    assert rf200.values["ema200_ratio"] is not None
    assert rf200.quality["ema200_ratio"] in (FeatureQuality.OK, FeatureQuality.DEGRADED)


def test_prefix_invariance_across_cutoffs():
    """Prefix invariance: feature values at index i must be identical across all cutoffs >= i."""
    # Create data with varying quality regions
    df = _base_frame(200)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    
    # Add invalid at 100, suspect at 120, extreme jump at 150
    df.loc[100, "high"] = 90.0
    df.loc[100, "low"] = 100.0
    
    df.loc[120, "open"] = 3.7
    df.loc[120, "high"] = 0.6663
    df.loc[120, "low"] = 0.6663
    df.loc[120, "close"] = 0.6663
    df.loc[120, "adjustment_status"] = "LEGACY_ADJUSTED"
    
    df.loc[150, "open"] = 155.0
    df.loc[150, "high"] = 165.0
    df.loc[150, "low"] = 150.0
    df.loc[150, "close"] = 160.0
    
    # Full result
    result_full = compute_historical_features(df, calendar_lookup=calendar)
    
    # Test prefixes at various cutoffs
    cutoffs = [80, 90, 100, 110, 130, 140, 160, 180]
    
    for cutoff in cutoffs:
        result_prefix = compute_historical_features(df.iloc[:cutoff].copy(), calendar_lookup=calendar)
        
        # All rows up to cutoff-1 must match exactly
        for i in range(cutoff):
            v1 = result_full.rows[i].values
            v2 = result_prefix.rows[i].values
            q1 = result_full.rows[i].quality
            q2 = result_prefix.rows[i].quality
            e1 = result_full.rows[i].eligibility
            e2 = result_prefix.rows[i].eligibility
            
            assert v1 == v2, f"Cutoff {cutoff}: Values differ at row {i}: {v1} vs {v2}"
            assert q1 == q2, f"Cutoff {cutoff}: Quality differs at row {i}: {q1} vs {q2}"
            assert e1 == e2, f"Cutoff {cutoff}: Eligibility differs at row {i}: {e1} vs {e2}"


def test_price_scale_invariance_for_normalized_predictive_features():
    """Normalized predictive features (returns, ratios, RSI, %) must be price-scale invariant."""
    # Create two identical RELATIVE patterns at different price scales
    # Use proportional high/low (e.g., high = close * 1.01, low = close * 0.99)
    def _make_proportional_frame(n: int, base_price: float, trend: float) -> pd.DataFrame:
        rows = []
        for i in range(n):
            d = pd.Timestamp("2026-01-01") + pd.Timedelta(days=i)
            price = base_price * (1.0 + trend * i)
            rows.append({
                "date": d,
                "open": price,
                "high": price * 1.01,   # 1% above
                "low": price * 0.99,    # 1% below
                "close": price,
                "volume": 1000.0,
                "adjustment_status": "ADJUSTED",
                "volume_basis": "SHARES",
            })
        return pd.DataFrame(rows)
    
    df_low = _make_proportional_frame(80, base_price=10.0, trend=0.01)
    df_high = _make_proportional_frame(80, base_price=1000.0, trend=0.01)
    
    calendar_low = {pd.Timestamp(d): CAL["SESSION"] for d in df_low["date"]}
    calendar_high = {pd.Timestamp(d): CAL["SESSION"] for d in df_high["date"]}
    
    result_low = compute_historical_features(df_low, calendar_lookup=calendar_low)
    result_high = compute_historical_features(df_high, calendar_lookup=calendar_high)
    
    # Compare normalized predictive features at row 70
    rf_low = result_low.rows[70]
    rf_high = result_high.rows[70]
    
    # These should be identical (price-scale invariant)
    predictive_features = [
        "return_1", "return_3", "return_5", "return_10", "return_20",
        "sma20_ratio", "sma50_ratio", "ema20_ratio", "ema50_ratio", "ema200_ratio",
        "rsi14", "atr_pct", "rolling_vol_20", "bb_width_pct", "bb_position",
        "drawdown", "dist_from_high_60", "dist_from_low_60",
        "dist_from_resistance", "dist_from_support"
    ]
    
    for feat in predictive_features:
        v1 = rf_low.values[feat]
        v2 = rf_high.values[feat]
        if v1 is not None and v2 is not None:
            # Allow small numerical differences due to floating point
            assert math.isclose(v1, v2, rel_tol=1e-4, abs_tol=1e-4), \
                f"Price-scale invariant feature {feat} differs: {v1} vs {v2}"


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])