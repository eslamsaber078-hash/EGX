"""Tests for historical_quality module (Phase 1.1-C2)."""
from __future__ import annotations

import math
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
            "raw_open": base_price,
            "raw_high": base_price + 1.0,
            "raw_low": base_price - 1.0,
            "raw_close": base_price,
            "adj_factor": 1.0,
        })
    return pd.DataFrame(rows)


def _base_frame_minimal(n: int = 10, start: str = "2026-01-01", base_price: float = 100.0) -> pd.DataFrame:
    """Create a clean chronological OHLCV frame without raw prices."""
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
    include_raw: bool = False,
) -> pd.DataFrame:
    """Build frame with custom values and optional provenance."""
    n = len(dates)
    rows = []
    for i in range(n):
        row = {
            "date": pd.Timestamp(dates[i]),
            "open": opens[i],
            "high": highs[i],
            "low": lows[i],
            "close": closes[i],
            "volume": volumes[i],
            "adjustment_status": adj_status[i] if adj_status else "ADJUSTED",
            "volume_basis": vol_basis[i] if vol_basis else "SHARES",
        }
        if include_raw:
            row["raw_open"] = opens[i]
            row["raw_high"] = highs[i]
            row["raw_low"] = lows[i]
            row["raw_close"] = closes[i]
            row["adj_factor"] = 1.0
        rows.append(row)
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

    # Summary eligibility distribution should count actual masks
    assert result.summary["eligibility_distribution"]["price_return"]["ELIGIBLE"] == 20
    assert result.summary["eligibility_distribution"]["ohlc_atr"]["ELIGIBLE"] == 20
    assert result.summary["eligibility_distribution"]["volume_screen"]["ELIGIBLE"] == 20
    assert result.summary["eligibility_distribution"]["execution_label"]["ELIGIBLE"] == 20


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
        include_raw=True,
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

    # Row 1: LEGACY_ADJUSTED -> execution INELIGIBLE (fail closed)
    assert result.masks.execution_label[1] == Eligibility.INELIGIBLE
    assert "legacy_adjusted_no_raw_prices_or_adj_factor" in result.masks.execution_label_reasons[1]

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
        include_raw=True,
    )
    # Make row 5 suspect (corporate action signature - suspect RANGE, not envelope)
    # Use range > 40% and gap > 10% but not envelope violation
    df.loc[5, "open"] = 100.0
    df.loc[5, "high"] = 160.0  # 60% range
    df.loc[5, "low"] = 40.0
    df.loc[5, "close"] = 150.0  # 50% gap from open

    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}

    result = assess_historical_quality(df, calendar_lookup=calendar)

    # Row 5 is suspect (SUSPECT_RANGE, not SUSPECT_ENVELOPE)
    assert result.rows[5].is_suspect is True
    assert QualityFlag.SUSPECT_RANGE in result.rows[5].flags
    assert QualityFlag.SUSPECT_ENVELOPE not in result.rows[5].flags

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


# ============================================================================
# 15. NaT dates validation
# ============================================================================
def test_nat_dates_raises():
    df = _base_frame_minimal(5)
    df.loc[2, "date"] = pd.NaT
    with pytest.raises(ValueError, match="NaT dates"):
        assess_historical_quality(df)


# ============================================================================
# 16. Non-finite prices validation
# ============================================================================
def test_non_finite_price_flagged():
    df = _base_frame_minimal(5)
    df.loc[2, "open"] = math.nan
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = assess_historical_quality(df, calendar_lookup=calendar)
    assert result.rows[2].is_invalid_ohlc is True
    assert QualityFlag.INVALID_OHLC in result.rows[2].flags
    assert result.masks.price_return[2] == Eligibility.INELIGIBLE


def test_negative_volume_flagged():
    df = _base_frame_minimal(5)
    df.loc[2, "volume"] = -100
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = assess_historical_quality(df, calendar_lookup=calendar)
    assert QualityFlag.NEGATIVE_VOLUME in result.rows[2].flags
    assert result.masks.volume_screen[2] == Eligibility.INELIGIBLE
    assert result.masks.execution_label[2] == Eligibility.INELIGIBLE


# ============================================================================
# 17. Missing provenance validation
# ============================================================================
def test_missing_provenance_flagged():
    df = pd.DataFrame({
        "date": pd.date_range("2026-01-01", periods=3),
        "open": [100, 100, 100],
        "high": [101, 101, 101],
        "low": [99, 99, 99],
        "close": [100, 100, 100],
        "volume": [1000, 1000, 1000],
        # Missing adjustment_status and volume_basis
    })
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = assess_historical_quality(df, calendar_lookup=calendar)
    assert QualityFlag.MISSING_PROVENANCE in result.rows[1].flags
    assert result.masks.execution_label[1] == Eligibility.INELIGIBLE


# ============================================================================
# 18. Invalid calendar statuses
# ============================================================================
def test_invalid_calendar_status_raises():
    df = _base_frame_minimal(3)
    calendar = {pd.Timestamp("2026-01-01"): "INVALID_STATUS"}
    with pytest.raises(ValueError, match="Invalid calendar status"):
        assess_historical_quality(df, calendar_lookup=calendar)


# ============================================================================
# 19. Missing official trading sessions between observed dates
# ============================================================================
def test_missing_official_session_detected():
    """Gap > 1 business day without calendar explanation should flag MISSING_OFFICIAL_SESSION."""
    df = _base_frame_minimal(5)
    # Normal calendar for first 3 days, then gap (Jan 4-5 is weekend, Jan 6 is Monday)
    # If we skip Jan 6 (Monday), that's a missing official session
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02", "2026-01-05", "2026-01-07"],  # Skip Jan 6 (Tue)
        opens=[100, 100, 100, 100],
        highs=[101, 101, 101, 101],
        lows=[99, 99, 99, 99],
        closes=[100, 100, 100, 100],
        volumes=[1000, 1000, 1000, 1000],
        adj_status=["ADJUSTED"]*4,
        vol_basis=["SHARES"]*4,
    )
    calendar = {
        pd.Timestamp("2026-01-01"): CAL["SESSION"],  # Thu
        pd.Timestamp("2026-01-02"): CAL["SESSION"],  # Fri
        pd.Timestamp("2026-01-05"): CAL["SESSION"],  # Mon
        pd.Timestamp("2026-01-06"): CAL["SESSION"],  # Tue - but missing from data!
        pd.Timestamp("2026-01-07"): CAL["SESSION"],  # Wed
    }
    result = assess_historical_quality(df, calendar_lookup=calendar)
    # Row 3 (Jan 7) should have MISSING_OFFICIAL_SESSION flag
    assert QualityFlag.MISSING_OFFICIAL_SESSION in result.rows[3].flags
    assert result.rows[3].has_missing_session is True
    assert result.masks.execution_label[3] == Eligibility.INELIGIBLE
    assert "missing_official_session_between_observed_dates" in result.masks.execution_label_reasons[3]


def test_gap_explained_by_holiday_not_missing():
    """Gap explained by verified holiday should NOT flag missing session."""
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02", "2026-01-05"],  # Skip Jan 6 (holiday)
        opens=[100, 100, 100],
        highs=[101, 101, 101],
        lows=[99, 99, 99],
        closes=[100, 100, 100],
        volumes=[1000, 1000, 1000],
        adj_status=["ADJUSTED"]*3,
        vol_basis=["SHARES"]*3,
    )
    calendar = {
        pd.Timestamp("2026-01-01"): CAL["SESSION"],
        pd.Timestamp("2026-01-02"): CAL["SESSION"],
        pd.Timestamp("2026-01-03"): CAL["HOLIDAY"],  # Explains the gap
        pd.Timestamp("2026-01-04"): CAL["HOLIDAY"],
        pd.Timestamp("2026-01-05"): CAL["SESSION"],
    }
    result = assess_historical_quality(df, calendar_lookup=calendar)
    # Row 2 (Jan 5) should NOT have MISSING_OFFICIAL_SESSION
    assert QualityFlag.MISSING_OFFICIAL_SESSION not in result.rows[2].flags


# ============================================================================
# 20. Extreme close-to-close jumps independent of suspicious OHLC envelopes
# ============================================================================
def test_extreme_jump_independent_of_envelope():
    """Extreme jump on clean bar should be flagged independently."""
    # Clean bar with 60% jump (beyond EGX +50% limit) - open/close must be INSIDE high/low
    # to NOT trigger suspect envelope. Use: open=155, high=165, low=150, close=160 (60% jump from 100)
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02", "2026-01-03"],
        opens=[100, 155, 100],
        highs=[101, 165, 101],
        lows=[99, 150, 99],
        closes=[100, 160, 100],
        volumes=[1000, 1000, 1000],
    )
    result = assess_historical_quality(df)
    # Row 1: 60% jump on clean bar (open/close inside high/low so no suspect envelope)
    assert abs(result.rows[1].extreme_jump_pct - 60.0) < 0.01
    assert result.rows[1].is_abnormal_jump is True  # extreme jump sets is_abnormal_jump
    assert QualityFlag.ABNORMAL_JUMP in result.rows[1].flags
    # OHLC/ATR should be INELIGIBLE due to extreme jump
    assert result.masks.ohlc_atr[1] == Eligibility.INELIGIBLE
    assert "extreme_close_jump_independent_of_envelope" in result.masks.ohlc_atr_reasons[1]


def test_extreme_negative_jump_independent_of_envelope():
    """Extreme negative jump (< -70%) on clean bar should be flagged."""
    # Clean bar with -80% jump - open/close inside high/low
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02", "2026-01-03"],
        opens=[100, 21, 100],
        highs=[101, 22, 101],
        lows=[99, 18, 99],
        closes=[100, 20, 100],  # -80% jump
        volumes=[1000, 1000, 1000],
    )
    result = assess_historical_quality(df)
    assert abs(result.rows[1].extreme_jump_pct - (-80.0)) < 0.01
    assert result.rows[1].is_abnormal_jump is True
    assert QualityFlag.ABNORMAL_JUMP in result.rows[1].flags
    assert result.masks.ohlc_atr[1] == Eligibility.INELIGIBLE


def test_genuine_limit_move_not_extreme():
    """EGX +50% limit move should NOT be flagged as extreme."""
    # Clean bar with genuine +50% move - open/close inside high/low
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02", "2026-01-03"],
        opens=[100, 145, 100],
        highs=[101, 152, 101],
        lows=[99, 148, 99],
        closes=[100, 150, 100],  # Exactly +50%
        volumes=[1000, 1000, 1000],
    )
    result = assess_historical_quality(df)
    assert abs(result.rows[1].extreme_jump_pct - 50.0) < 0.01
    assert result.rows[1].is_abnormal_jump is False  # 50% is exactly at limit
    assert QualityFlag.ABNORMAL_JUMP not in result.rows[1].flags
    assert result.masks.ohlc_atr[1] == Eligibility.ELIGIBLE


# ============================================================================
# 21. Propagate invalid historical observations into affected eligibility windows
# ============================================================================
def test_invalid_ohlc_propagates_in_window():
    """Invalid OHLC should make subsequent rows INELIGIBLE for execution within 20-bar window."""
    df = _base_frame_minimal(30)
    df.loc[5, "high"] = 50  # Invalid: high < low
    df.loc[5, "low"] = 100
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = assess_historical_quality(df, calendar_lookup=calendar)
    
    # Row 5 is invalid
    assert result.rows[5].is_invalid_ohlc is True
    assert result.masks.execution_label[5] == Eligibility.INELIGIBLE
    
    # Rows 6-24 (within 20-bar window) should also be INELIGIBLE for execution
    for i in range(6, 25):
        assert result.masks.execution_label[i] == Eligibility.INELIGIBLE, f"Row {i} should be INELIGIBLE"
        assert "invalid_ohlc_in_recent_window" in result.masks.execution_label_reasons[i]


def test_suspect_propagates_in_window():
    """Suspect bar should degrade subsequent rows within 60-bar window."""
    df = _frame_with_provenance(
        dates=[f"2026-01-{i:02d}" for i in range(1, 25)],
        opens=[100.0]*24,
        highs=[101.0]*24,
        lows=[99.0]*24,
        closes=[100.0]*24,
        volumes=[1000.0]*24,
        adj_status=["ADJUSTED"]*24,
        vol_basis=["SHARES"]*24,
        include_raw=True,
    )
    # Make row 5 suspect (SUSPECT_RANGE)
    df.loc[5, "open"] = 100.0
    df.loc[5, "high"] = 160.0  # 60% range
    df.loc[5, "low"] = 40.0
    df.loc[5, "close"] = 150.0  # 50% gap from open
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = assess_historical_quality(df, calendar_lookup=calendar)
    
    # Row 5 is suspect RANGE
    assert result.rows[5].is_suspect is True
    assert QualityFlag.SUSPECT_RANGE in result.rows[5].flags
    assert QualityFlag.SUSPECT_ENVELOPE not in result.rows[5].flags
    
    # Rows 6-10 within 60 window
    for i in range(6, 11):
        assert result.masks.price_return[i] == Eligibility.DEGRADED
        assert result.masks.ohlc_atr[i] == Eligibility.DEGRADED
        assert "suspect_bars_in_window" in result.masks.price_return_reasons[i]
    
    # Row 65 would be outside window - but we only have 24 rows


# ============================================================================
# 22. Summary eligibility distributions count actual masks
# ============================================================================
def test_summary_eligibility_counts_masks():
    """Summary eligibility_distribution should count actual masks, not primary flags."""
    df = _base_frame_minimal(10)
    df.loc[5, "high"] = 50  # Invalid: high < low (also triggers suspect envelope due to large violation)
    df.loc[5, "low"] = 100
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = assess_historical_quality(df, calendar_lookup=calendar)
    
    # Invalid row (5) is INELIGIBLE; rows 6-9 have DEGRADED due to suspect bar in 60-bar window
    # The invalid row also triggers SUSPECT_ENVELOPE because violation > 10%
    assert result.summary["eligibility_distribution"]["price_return"]["INELIGIBLE"] == 1
    assert result.summary["eligibility_distribution"]["ohlc_atr"]["INELIGIBLE"] == 1
    assert result.summary["eligibility_distribution"]["price_return"]["DEGRADED"] == 4
    assert result.summary["eligibility_distribution"]["ohlc_atr"]["DEGRADED"] == 4
    assert result.summary["eligibility_distribution"]["price_return"]["ELIGIBLE"] == 5
    assert result.summary["eligibility_distribution"]["ohlc_atr"]["ELIGIBLE"] == 5
    
    # Execution label has fail-closed: invalid row + window propagation (suspect + invalid_ohlc_in_recent_window)
    # Row 5 invalid, rows 6-9 in 20-bar window = 5 INELIGIBLE minimum
    assert result.summary["eligibility_distribution"]["execution_label"]["INELIGIBLE"] >= 5


# ============================================================================
# 23. Strengthened prefix invariance tests across all cutoffs, masks and reason codes
# ============================================================================
def test_prefix_invariance_all_masks():
    """Quality decision for row i must not depend on rows > i for ALL masks."""
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04", "2026-01-05"],
        opens=[100, 100, 3.7, 100, 100],
        highs=[101, 101, 0.6663, 101, 101],
        lows=[99, 99, 0.6663, 99, 99],
        closes=[100, 100, 0.6663, 100, 100],
        volumes=[1000, 1000, 1000, 1000, 1000],
        adj_status=["ADJUSTED", "ADJUSTED", "LEGACY_ADJUSTED", "ADJUSTED", "ADJUSTED"],
        vol_basis=["SHARES"]*5,
    )
    
    result_full = assess_historical_quality(df)
    
    # Test prefix at each cutoff
    for cutoff in [3, 4]:
        df_prefix = df.iloc[:cutoff].copy()
        result_prefix = assess_historical_quality(df_prefix)
        
        for i in range(cutoff):
            # Flags
            assert result_full.rows[i].flags == result_prefix.rows[i].flags, f"Row {i} flags differ at cutoff {cutoff}"
            # All masks
            assert result_full.masks.price_return[i] == result_prefix.masks.price_return[i], f"Row {i} price_return differs"
            assert result_full.masks.ohlc_atr[i] == result_prefix.masks.ohlc_atr[i], f"Row {i} ohlc_atr differs"
            assert result_full.masks.volume_screen[i] == result_prefix.masks.volume_screen[i], f"Row {i} volume_screen differs"
            assert result_full.masks.execution_label[i] == result_prefix.masks.execution_label[i], f"Row {i} execution_label differs"
            # Reason codes
            assert result_full.masks.price_return_reasons[i] == result_prefix.masks.price_return_reasons[i], f"Row {i} price_return reasons differ"
            assert result_full.masks.ohlc_atr_reasons[i] == result_prefix.masks.ohlc_atr_reasons[i], f"Row {i} ohlc_atr reasons differ"
            assert result_full.masks.volume_screen_reasons[i] == result_prefix.masks.volume_screen_reasons[i], f"Row {i} volume_screen reasons differ"
            assert result_full.masks.execution_label_reasons[i] == result_prefix.masks.execution_label_reasons[i], f"Row {i} execution_label reasons differ"


def test_prefix_invariance_with_calendar():
    """Prefix invariance with calendar lookup."""
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"],
        opens=[100, 100, 100, 100],
        highs=[101, 101, 101, 101],
        lows=[99, 99, 99, 99],
        closes=[100, 100, 100, 100],
        volumes=[1000, 1000, 1000, 1000],
        adj_status=["ADJUSTED"]*4,
        vol_basis=["SHARES"]*4,
    )
    calendar = {
        pd.Timestamp("2026-01-01"): CAL["SESSION"],
        pd.Timestamp("2026-01-02"): CAL["HOLIDAY"],
        pd.Timestamp("2026-01-03"): CAL["SESSION"],
        pd.Timestamp("2026-01-04"): CAL["SESSION"],
    }
    
    result_full = assess_historical_quality(df, calendar_lookup=calendar)
    df_prefix = df.iloc[:3].copy()
    calendar_prefix = {k: v for k, v in calendar.items() if k in df_prefix["date"].values}
    result_prefix = assess_historical_quality(df_prefix, calendar_lookup=calendar_prefix)
    
    for i in range(3):
        assert result_full.rows[i].flags == result_prefix.rows[i].flags
        assert result_full.masks.execution_label[i] == result_prefix.masks.execution_label[i]


# ============================================================================
# 24. Mandatory regression tests per Phase 1.1-C3 requirements
# ============================================================================

def test_raw_prices_none_flagged():
    """Missing raw prices should flag LEGACY_ADJUSTED_ONLY."""
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02"],
        opens=[100, 100],
        highs=[101, 101],
        lows=[99, 99],
        closes=[101, 101],
        volumes=[1000, 1000],
        adj_status=["ADJUSTED", "LEGACY_ADJUSTED"],
        vol_basis=["SHARES", "SHARES"],
        include_raw=False,  # No raw prices
    )
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    result = assess_historical_quality(df, calendar_lookup=calendar)
    
    # Row 1 should have LEGACY_ADJUSTED_ONLY flag
    assert QualityFlag.LEGACY_ADJUSTED_ONLY in result.rows[1].flags
    assert result.rows[1].has_raw_prices is False
    assert result.masks.execution_label[1] == Eligibility.INELIGIBLE


def test_adj_factor_edge_cases():
    """Test adj_factor validation: zero, negative, NaN, inf all invalid."""
    import math
    for adj_val, desc in [(0.0, "zero"), (-1.0, "negative"), (math.nan, "nan"), (math.inf, "inf"), (-math.inf, "-inf")]:
        df = _frame_with_provenance(
            dates=["2026-01-01", "2026-01-02"],
            opens=[100, 100],
            highs=[101, 101],
            lows=[99, 99],
            closes=[101, 101],
            volumes=[1000, 1000],
            adj_status=["ADJUSTED", "ADJUSTED"],
            vol_basis=["SHARES", "SHARES"],
        )
        df.loc[1, "adj_factor"] = adj_val
        calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
        result = assess_historical_quality(df, calendar_lookup=calendar)
        
        assert result.rows[1].has_invalid_adj_factor is True, f"{desc}: has_invalid_adj_factor should be True"
        assert QualityFlag.INVALID_ADJ_FACTOR in result.rows[1].flags, f"{desc}: INVALID_ADJ_FACTOR flag missing"
        assert result.masks.price_return[1] == Eligibility.INELIGIBLE, f"{desc}: price_return should be INELIGIBLE"
        assert result.masks.ohlc_atr[1] == Eligibility.INELIGIBLE, f"{desc}: ohlc_atr should be INELIGIBLE"


def test_unknown_calendar_gaps_vs_explicit_missing_sessions():
    """UNKNOWN calendar gaps should NOT infer missing sessions; only explicit OFFICIAL_SESSION."""
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02", "2026-01-05"],  # Skip Mon Jan 6 (weekend Fri/Mon)
        opens=[100, 100, 100],
        highs=[101, 101, 101],
        lows=[99, 99, 99],
        closes=[100, 100, 100],
        volumes=[1000, 1000, 1000],
        adj_status=["ADJUSTED"]*3,
        vol_basis=["SHARES"]*3,
    )
    # Calendar only has SESSION for observed dates; Jan 6 is NOT in calendar (defaults to UNKNOWN)
    calendar = {
        pd.Timestamp("2026-01-01"): CAL["SESSION"],
        pd.Timestamp("2026-01-02"): CAL["SESSION"],
        pd.Timestamp("2026-01-05"): CAL["SESSION"],
        # Jan 6 intentionally absent -> defaults to UNKNOWN
    }
    result = assess_historical_quality(df, calendar_lookup=calendar)
    
    # Row 2 (Jan 5): calendar_status is SESSION (explicitly in calendar),
    # not UNKNOWN. No gap between Jan 2 and Jan 5 since Jan 3-4 are weekends.
    assert result.rows[2].calendar_status == CAL["SESSION"]
    assert QualityFlag.UNKNOWN_CALENDAR not in result.rows[2].flags
    assert QualityFlag.MISSING_OFFICIAL_SESSION not in result.rows[2].flags
    assert result.rows[2].has_missing_session is False
    
    # Test: explicit OFFICIAL_SESSION gap between observed dates should flag
    # Observed: Jan 1 (Thu), Jan 2 (Fri), Jan 6 (Tue), Jan 7 (Wed)
    # Calendar: Jan 5 (Mon) is OFFICIAL_SESSION but NOT in observed data
    df4 = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02", "2026-01-06", "2026-01-07"],
        opens=[100, 100, 100, 100],
        highs=[101, 101, 101, 101],
        lows=[99, 99, 99, 99],
        closes=[100, 100, 100, 100],
        volumes=[1000, 1000, 1000, 1000],
        adj_status=["ADJUSTED"]*4,
        vol_basis=["SHARES"]*4,
    )
    calendar_explicit = {
        pd.Timestamp("2026-01-01"): CAL["SESSION"],  # Thu
        pd.Timestamp("2026-01-02"): CAL["SESSION"],  # Fri
        pd.Timestamp("2026-01-03"): CAL["HOLIDAY"],  # Sat - holiday, explains gap
        pd.Timestamp("2026-01-04"): CAL["HOLIDAY"],  # Sun - holiday
        pd.Timestamp("2026-01-05"): CAL["SESSION"],  # Mon - OFFICIAL SESSION but missing from data!
        pd.Timestamp("2026-01-06"): CAL["SESSION"],  # Tue - observed
        pd.Timestamp("2026-01-07"): CAL["SESSION"],  # Wed - observed
    }
    result3 = assess_historical_quality(df4, calendar_lookup=calendar_explicit)
    
    # Row 2 (Jan 6) should have MISSING_OFFICIAL_SESSION because calendar explicitly 
    # identifies Jan 5 as OFFICIAL_SESSION between observed dates (Jan 2 and Jan 6)
    assert QualityFlag.MISSING_OFFICIAL_SESSION in result3.rows[2].flags
    assert result3.rows[2].has_missing_session is True
    
    # Row 3 (Jan 7) - no gap between Jan 6 and Jan 7
    assert QualityFlag.MISSING_OFFICIAL_SESSION not in result3.rows[3].flags


def test_mixed_holiday_missing_session_gaps():
    """Mixed holiday and genuine missing session gaps should be handled correctly."""
    # Jan 1 (Thu) - SESSION
    # Jan 2 (Fri) - SESSION
    # Jan 5 (Mon) - HOLIDAY (explained gap)
    # Jan 6 (Tue) - missing SESSION (unexplained)
    # Jan 7 (Wed) - SESSION
    df = _frame_with_provenance(
        dates=["2026-01-01", "2026-01-02", "2026-01-05", "2026-01-07"],
        opens=[100, 100, 100, 100],
        highs=[101, 101, 101, 101],
        lows=[99, 99, 99, 99],
        closes=[100, 100, 100, 100],
        volumes=[1000, 1000, 1000, 1000],
        adj_status=["ADJUSTED"]*4,
        vol_basis=["SHARES"]*4,
    )
    calendar = {
        pd.Timestamp("2026-01-01"): CAL["SESSION"],  # Thu
        pd.Timestamp("2026-01-02"): CAL["SESSION"],  # Fri
        pd.Timestamp("2026-01-03"): CAL["HOLIDAY"],  # Sat - holiday
        pd.Timestamp("2026-01-04"): CAL["HOLIDAY"],  # Sun - holiday
        pd.Timestamp("2026-01-05"): CAL["HOLIDAY"],  # Mon - holiday
        pd.Timestamp("2026-01-06"): CAL["SESSION"],  # Tue - OFFICIAL SESSION but missing from data!
        pd.Timestamp("2026-01-07"): CAL["SESSION"],  # Wed
    }
    result = assess_historical_quality(df, calendar_lookup=calendar)
    
    # Row 2 (Jan 5) - HOLIDAY: gap explained by calendar, no MISSING_OFFICIAL_SESSION
    assert QualityFlag.MISSING_OFFICIAL_SESSION not in result.rows[2].flags
    assert result.rows[2].calendar_status == CAL["HOLIDAY"]
    
    # Row 3 (Jan 7) - after missing Tue session: should have MISSING_OFFICIAL_SESSION
    assert QualityFlag.MISSING_OFFICIAL_SESSION in result.rows[3].flags
    assert result.rows[3].has_missing_session is True
    assert result.masks.execution_label[3] == Eligibility.INELIGIBLE


def test_changed_ohlcv_with_identical_dates_counts_fingerprint_changes():
    """Fingerprint should change when OHLCV values change, even with same dates/counts."""
    df1 = _base_frame_minimal(10)
    df2 = _base_frame_minimal(10)
    df2.loc[5, "close"] = 150.0  # Change one price
    
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df1["date"]}
    
    result1 = assess_historical_quality(df1, calendar_lookup=calendar, symbol="TEST")
    result2 = assess_historical_quality(df2, calendar_lookup=calendar, symbol="TEST")
    
    assert result1.summary["fingerprint"] != result2.summary["fingerprint"]


def test_changed_calendar_with_identical_prices_fingerprint_changes():
    """Fingerprint should change when calendar changes, even with identical prices."""
    df = _base_frame_minimal(10)
    calendar1 = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    calendar2 = calendar1.copy()
    calendar2[pd.Timestamp("2026-01-05")] = CAL["HOLIDAY"]  # Change one calendar entry
    
    result1 = assess_historical_quality(df, calendar_lookup=calendar1, symbol="TEST")
    result2 = assess_historical_quality(df, calendar_lookup=calendar2, symbol="TEST")
    
    assert result1.summary["fingerprint"] != result2.summary["fingerprint"]


def test_fingerprint_validation_rejects_changed_input():
    """quality_result should be rejected when any relevant input changed."""
    df = _base_frame_minimal(10)
    calendar = {pd.Timestamp(d): CAL["SESSION"] for d in df["date"]}
    
    # Get quality result from original data
    quality_result = assess_historical_quality(df, calendar_lookup=calendar, symbol="TEST")
    
    # Now change the input data
    df_changed = df.copy()
    df_changed.loc[5, "close"] = 150.0
    
    # Should raise ValueError on fingerprint mismatch
    from app.analysis.historical_features import compute_historical_features
    import pytest
    with pytest.raises(ValueError, match="fingerprint mismatch"):
        compute_historical_features(df_changed, calendar_lookup=calendar, symbol="TEST", quality_result=quality_result)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])