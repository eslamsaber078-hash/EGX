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
    """Create frame with abnormal jump on otherwise clean bar."""
    df = _base_frame(n, start)
    # 100% jump on clean bar (should NOT be flagged as abnormal)
    df.loc[jump_idx, "open"] = 200.0
    df.loc[jump_idx, "high"] = 201.0
    df.loc[jump_idx, "low"] = 199.0
    df.loc[jump_idx, "close"] = 200.0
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


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])