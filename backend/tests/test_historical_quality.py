"""Tests for historical_quality module (Phase 1.1-C2)."""
from __future__ import annotations

import pandas as pd
import pytest

from app.analysis.historical_quality import (
    HistoricalQualityResult,
    QualityFlag,
    Eligibility,
    assess_historical_quality,
    CAL_OFFICIAL_SESSION,
    CAL_OFFICIAL_HOLIDAY,
    CAL_MARKET_SUSPENSION,
    CAL_PROVIDER_OUTAGE,
    CAL_UNKNOWN,
)

# Test constants
CAL = {
    "SESSION": CAL_OFFICIAL_SESSION,
    "HOLIDAY": CAL_OFFICIAL_HOLIDAY,
    "SUSPENSION": CAL_MARKET_SUSPENSION,
    "OUTAGE": CAL_PROVIDER_OUTAGE,
    "UNKNOWN": CAL_UNKNOWN,
}


def _base_frame(n: int = 10, start: str = "2026-01-01", base_price: float = 100.0) -> pd.DataFrame:
    """Create a clean chronological OHLCV frame."""
    rows = []
    for i in range(n):
        d = pd.Timestamp(start) + pd.Timedelta(days=i)
        rows.append({
            "date": d,
            "open": base_price,
            "high": base_price + 1.0,
            "low": base_price - 1.0,
            "close": base_price,
            "volume": 1000,
            "adjustment_status": "ADJUSTED",
            "volume_basis": "SHARES",
        })
    return pd.DataFrame(rows)


def _frame_with_provenance(
    dates: list[str],
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    volumes: list[int],
    adj_status: list[str] | None = None,
    vol_basis: list[str] | None = None,
) -> pd.DataFrame:
    """Build frame with custom values and optional provenance."""
    n = len(dates)
    rows = []
    for i in range(n):
        rows.append({
            "date": pd.Timestamp(dates[i]),
            "open": opens[i],
            "high": highs[i],
            "low": lows[i],
            "close": closes[i],
            "volume": volumes[i],
            "adjustment_status": adj_status[i] if adj_status else "ADJUSTED",
            "volume_basis": vol_basis[i] if vol_basis else "SHARES",
        })
    return pd.DataFrame(rows)


# ============================================================================
# 1. Valid chronological data
# ============================================================================
def test_valid_chronological_data():
    df = _base_frame(20)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    result = assess_historical_quality(df, calendar_lookup=calendar)

    assert isinstance(result, HistoricalQualityResult)
    assert len(result.rows) == 20
    assert result.input_preserved is True
    assert result.summary["total_rows"] == 20

    # All rows should be CLEAN
    for rq in result.rows:
        assert rq.primary_flag == QualityFlag.CLEAN
        assert rq.is_suspect is False
        assert rq.is_abnormal_jump is False
        assert rq.is_zero_volume is False
        assert rq.is_invalid_ohlc is False

    # All eligibility ELIGIBLE
    for mask_name in ["price_return", "ohlc_atr", "volume_screen", "execution_label"]:
        mask = getattr(result.masks, mask_name)
        assert all(e == Eligibility.ELIGIBLE for e in mask), f"{mask_name} not all ELIGIBLE"


# ============================================================================
# 2. Invalid OHLC
# ============================================================================
def test_invalid_ohlc_rejected():
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02", "2026-01-03"],
        opens=[100, 0, 100],      # zero open
        highs=[102, 102, 102],
        lows=[98, 98, 98],
        closes=[101, 101, 101],
        volumes=[1000, 1000, 1000],
    )
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    result = assess_historical_quality(df, calendar_lookup=calendar)

    # Row 1 (index 1) has invalid OHLC
    assert result.rows[1].is_invalid_ohlc is True
    assert result.rows[1].primary_flag == QualityFlag.INVALID_OHLC
    assert QualityFlag.INVALID_OHLC in result.rows[1].flags

    # Price-return and OHLC/ATR should be INELIGIBLE for that row
    assert result.masks.price_return[1] == Eligibility.INELIGIBLE
    assert result.masks.ohlc_atr[1] == Eligibility.INELIGIBLE
    assert result.masks.execution_label[1] == Eligibility.INELIGIBLE

    # Other rows clean
    assert result.rows[0].primary_flag == QualityFlag.CLEAN
    assert result.rows[2].primary_flag == QualityFlag.CLEAN


def test_high_below_low_rejected():
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02"],
        opens=[100, 100],
        highs=[102, 90],    # high < low
        lows=[98, 100],
        closes=[101, 101],
        volumes=[1000, 1000],
    )
    result = assess_historical_quality(df)
    assert result.rows[1].is_invalid_ohlc is True
    assert result.masks.price_return[1] == Eligibility.INELIGIBLE


def test_non_finite_price_rejected():
    import math
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02"],
        opens=[100, math.nan],
        highs=[102, 102],
        lows=[98, 98],
        closes=[101, 101],
        volumes=[1000, 1000],
    )
    result = assess_historical_quality(df)
    assert result.rows[1].is_invalid_ohlc is True


# ============================================================================
# 3. Suspicious candle with persisted flag=false
# ============================================================================
def test_suspicious_candle_detected_despite_false_flag():
    """Corporate-action signature in OHLC should be flagged even if suspect flag not persisted."""
    # Bar 1: normal
    # Bar 2: open=3.7, high=low=close=0.6663 (split signature)
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02"],
        opens=[100.0, 3.7002],
        highs=[101.0, 0.6663],
        lows=[99.0, 0.6663],
        closes=[100.0, 0.6663],
        volumes=[1000, 1000],
        adj_status=["ADJUSTED", "LEGACY_ADJUSTED"],
        vol_basis=["SHARES", "SHARES"],
    )
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    result = assess_historical_quality(df, calendar_lookup=calendar)

    # Row 1 should be suspect despite no persisted flag
    assert result.rows[1].is_suspect is True
    assert QualityFlag.SUSPECT_ENVELOPE in result.rows[1].flags
    assert result.rows[1].envelope_violation_pct > 10.0

    # OHLC/ATR should be INELIGIBLE for suspect envelope
    assert result.masks.ohlc_atr[1] == Eligibility.INELIGIBLE
    assert "suspect_envelope_range_unreliable" in result.masks.ohlc_atr_reasons[1]

    # Price-return should be DEGRADED (legacy adjusted + suspect)
    assert result.masks.price_return[1] == Eligibility.DEGRADED


def test_ordinary_wide_bar_not_suspect():
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02"],
        opens=[100.0, 100.0],
        highs=[101.0, 106.0],  # 6% range - normal
        lows=[99.0, 94.0],
        closes=[100.0, 104.0],
        volumes=[1000, 1000],
    )
    result = assess_historical_quality(df)
    assert result.rows[1].is_suspect is False
    assert QualityFlag.SUSPECT_ENVELOPE not in result.rows[1].flags


# ============================================================================
# 4. Abnormal price jump
# ============================================================================
def test_abnormal_price_jump_flagged():
    """Jump outside 0.70-1.43 ratio range on suspect bar should be flagged as ABNORMAL_JUMP."""
    # First create a suspect bar with corporate-action signature (split-like)
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02", "2026-01-03"],
        opens=[100.0, 4.0, 100.0],
        highs=[101.0, 0.6663, 101.0],
        lows=[99.0, 0.6663, 99.0],
        closes=[100.0, 0.6663, 100.0],  # ~99.3% drop on suspect bar
        volumes=[1000, 1000, 1000],
    )
    result = assess_historical_quality(df)

    # Row 1: suspect bar with ~99.3% jump - should be ABNORMAL_JUMP
    assert result.rows[1].is_suspect is True
    assert result.rows[1].close_jump_pct is not None
    assert abs(result.rows[1].close_jump_pct) > 90.0  # ~99.3% drop
    assert result.rows[1].is_abnormal_jump is True
    assert QualityFlag.ABNORMAL_JUMP in result.rows[1].flags

    # Normal bar with large genuine move (EGX limit +50%) should NOT be flagged
    df2 = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02"],
        opens=[100, 150],
        highs=[101, 151],
        lows=[99, 149],
        closes=[100, 150],  # +50% genuine move on clean bar
        volumes=[1000, 1000],
    )
    result2 = assess_historical_quality(df2)
    assert result2.rows[1].is_suspect is False
    assert result2.rows[1].is_abnormal_jump is False
    assert QualityFlag.ABNORMAL_JUMP not in result2.rows[1].flags


def test_normal_limit_move_not_abnormal_jump():
    """Genuine EGX limit move (+50%) on clean bar should NOT be flagged."""
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02"],
        opens=[100, 150],
        highs=[101, 151],
        lows=[99, 149],
        closes=[100, 150],  # +50% genuine move
        volumes=[1000, 1000],
    )
    result = assess_historical_quality(df)
    assert result.rows[1].close_jump_pct == 50.0
    assert result.rows[1].is_abnormal_jump is False
    assert QualityFlag.ABNORMAL_JUMP not in result.rows[1].flags


# ============================================================================
# 5. Zero volume
# ============================================================================
def test_zero_volume_flagged():
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02", "2026-01-03"],
        opens=[100.0, 100.0, 100.0],
        highs=[101.0, 101.0, 101.0],
        lows=[99.0, 99.0, 99.0],
        closes=[101.0, 101.0, 101.0],
        volumes=[1000.0, 0.0, 1000.0],  # zero volume
    )
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    result = assess_historical_quality(df, calendar_lookup=calendar)

    assert result.rows[1].is_zero_volume is True
    assert QualityFlag.ZERO_VOLUME in result.rows[1].flags
    assert result.masks.volume_screen[1] == Eligibility.INELIGIBLE
    assert result.masks.execution_label[1] == Eligibility.INELIGIBLE
    assert "zero_volume" in result.masks.execution_label_reasons[1]


# ============================================================================
# 6. Unknown volume basis
# ============================================================================
def test_unknown_volume_basis_flagged():
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02"],
        opens=[100, 100],
        highs=[101, 101],
        lows=[99, 99],
        closes=[101, 101],
        volumes=[1000, 1000],
        vol_basis=["SHARES", "UNKNOWN"],
    )
    result = assess_historical_quality(df)

    assert QualityFlag.UNKNOWN_VOLUME_BASIS in result.rows[1].flags
    assert result.masks.volume_screen[1] == Eligibility.INELIGIBLE
    assert "unknown_volume_basis" in result.masks.volume_screen_reasons[1]
    assert result.masks.execution_label[1] == Eligibility.INELIGIBLE


# ============================================================================
# 7. Unknown calendar
# ============================================================================
def test_unknown_calendar_flagged():
    df = _base_frame(5)
    # No calendar provided -> all UNKNOWN
    result = assess_historical_quality(df)

    for rq in result.rows:
        assert QualityFlag.UNKNOWN_CALENDAR in rq.flags
        assert rq.calendar_status == CAL_UNKNOWN
        # Execution label INELIGIBLE due to unknown calendar
        assert result.masks.execution_label[result.rows.index(rq)] == Eligibility.INELIGIBLE


def test_verified_missing_session():
    df = _base_frame(5)
    calendar = {
        pd.Timestamp("2026-01-01"): CAL["SESSION"],
        pd.Timestamp("2026-01-02"): CAL["HOLIDAY"],
        pd.Timestamp("2026-01-03"): CAL["SUSPENSION"],
        pd.Timestamp("2026-01-04"): CAL["OUTAGE"],
        pd.Timestamp("2026-01-05"): CAL["SESSION"],
    }
    result = assess_historical_quality(df, calendar_lookup=calendar)

    # Holiday, suspension, outage should have VERIFIED_MISSING_SESSION flag
    for i, status in enumerate([CAL["HOLIDAY"], CAL["SUSPENSION"], CAL["OUTAGE"]]):
        rq = result.rows[i + 1]
        assert rq.calendar_status == status
        # Not UNKNOWN_CALENDAR, but specific status
        assert QualityFlag.UNKNOWN_CALENDAR not in rq.flags

    # Holiday -> execution ineligible
    assert result.masks.execution_label[1] == Eligibility.INELIGIBLE
    assert "verified_holiday" in result.masks.execution_label_reasons[1]


# ============================================================================
# 8. Duplicate dates
# ============================================================================
def test_duplicate_dates_rejected():
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02", "2026-01-02"],  # duplicate
        opens=[100, 100, 101],
        highs=[101, 101, 102],
        lows=[99, 99, 100],
        closes=[101, 101, 102],
        volumes=[1000, 1000, 1000],
    )
    with pytest.raises(ValueError, match="Duplicate dates"):
        assess_historical_quality(df)


# ============================================================================
# 9. Unsorted dates
# ============================================================================
def test_unsorted_dates_rejected():
    df = _frame_with_provenance(
        dates=["2026-01-02", "2026-01-01"],  # unsorted
        opens=[100, 100],
        highs=[101, 101],
        lows=[99, 99],
        closes=[101, 101],
        volumes=[1000, 1000],
    )
    with pytest.raises(ValueError, match="sorted ascending"):
        assess_historical_quality(df)


# ============================================================================
# 10. Input immutability
# ============================================================================
def test_input_immutability():
    df = _base_frame(5)
    original = df.copy()

    result = assess_historical_quality(df)

    # Original dataframe unchanged
    pd.testing.assert_frame_equal(df, original)
    assert result.input_preserved is True


# ============================================================================
# 11. Prefix invariance (future rows don't change past quality)
# ============================================================================
def test_prefix_invariance():
    """Quality decision for row i must not depend on rows > i."""
    # Create frame with a suspect bar at position 2
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"],
        opens=[100, 100, 3.7, 100],
        highs=[101, 101, 0.6663, 101],
        lows=[99, 99, 0.6663, 99],
        closes=[100, 100, 0.6663, 100],
        volumes=[1000, 1000, 1000, 1000],
    )

    result_full = assess_historical_quality(df)

    # Now assess only first 3 rows
    df_prefix = df.iloc[:3].copy()
    result_prefix = assess_historical_quality(df_prefix)

    # Row 0 and 1 quality should be identical
    for i in [0, 1]:
        assert result_full.rows[i].flags == result_prefix.rows[i].flags
        assert result_full.masks.price_return[i] == result_prefix.masks.price_return[i]
        assert result_full.masks.ohlc_atr[i] == result_prefix.masks.ohlc_atr[i]
        assert result_full.masks.execution_label[i] == result_prefix.masks.execution_label[i]

    # Row 2 (suspect) should be identical
    assert result_full.rows[2].flags == result_prefix.rows[2].flags


# ============================================================================
# 12. Legacy adjusted prices not execution-grade
# ============================================================================
def test_legacy_adjusted_not_execution_grade():
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02"],
        opens=[100, 100],
        highs=[101, 101],
        lows=[99, 99],
        closes=[101, 101],
        volumes=[1000, 1000],
        adj_status=["ADJUSTED", "LEGACY_ADJUSTED"],
        vol_basis=["SHARES", "SHARES"],
    )
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    result = assess_historical_quality(df, calendar_lookup=calendar)

    # Row 1: LEGACY_ADJUSTED -> execution INELIGIBLE
    assert result.masks.execution_label[1] == Eligibility.INELIGIBLE
    assert "legacy_adjusted_no_raw_prices" in result.masks.execution_label_reasons[1]

    # But price_return may be ELIGIBLE if clean
    assert result.masks.price_return[1] == Eligibility.ELIGIBLE


# ============================================================================
# 13. Rolling window context affects eligibility
# ============================================================================
def test_rolling_window_degrades_eligibility():
    """Recent suspect bars should degrade subsequent rows' eligibility."""
    df = _frame_with_provenance(
        dates=[f"2026-01-{i:02d}" for i in range(1, 25)],
        opens=[100.0]*24,
        highs=[101.0]*24,
        lows=[99.0]*24,
        closes=[100.0]*24,
        volumes=[1000.0]*24,
    )
    # Make row 5 suspect (corporate action signature)
    df.loc[5, "open"] = 3.7
    df.loc[5, "high"] = 0.6663
    df.loc[5, "low"] = 0.6663
    df.loc[5, "close"] = 0.6663

    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    result = assess_historical_quality(df, calendar_lookup=calendar)

    # Row 5 is suspect
    assert result.rows[5].is_suspect is True

    # Rows 6-10 (within 60 window) should have DEGRADED price_return and ohlc_atr
    for i in range(6, 11):
        assert result.masks.price_return[i] == Eligibility.DEGRADED
        assert result.masks.ohlc_atr[i] == Eligibility.DEGRADED
        assert "suspect_bars_in_window" in result.masks.price_return_reasons[i]


# ============================================================================
# 14. Missing columns validation
# ============================================================================
def test_missing_columns_raises():
    df = pd.DataFrame({"date": ["2026-01-01"], "open": [100]})
    with pytest.raises(ValueError, match="Missing required columns"):
        assess_historical_quality(df)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])