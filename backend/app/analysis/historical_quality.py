"""Historical quality assessment for chronological OHLCV data (Phase 1.1-C3).

Provides per-row quality flags and eligibility masks for research and execution
decision-making. All decisions use only information available at or before each row.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal

import numpy as np
import pandas as pd

from app.services.data_quality import (
    JUMP_HIGH,
    JUMP_LOW,
    SUSPECT_CLOSE_JUMP_PCT,
    SUSPECT_ENVELOPE_PCT,
    SUSPECT_OPEN_CLOSE_PCT,
    SUSPECT_RANGE_PCT,
    clean_frame,
    detect_jumps,
    envelope_violation_pct,
    is_suspect_row,
    row_problem,
)
from app.analysis.indicators import _suspect_mask, suspect_close_jumps

# Calendar status constants (mirror entities.py)
CAL_OFFICIAL_SESSION = "OFFICIAL_SESSION"
CAL_OFFICIAL_HOLIDAY = "OFFICIAL_HOLIDAY"
CAL_MARKET_SUSPENSION = "MARKET_SUSPENSION"
CAL_PROVIDER_OUTAGE = "PROVIDER_OUTAGE"
CAL_UNKNOWN = "UNKNOWN"

VALID_CALENDAR_STATUSES = {
    CAL_OFFICIAL_SESSION,
    CAL_OFFICIAL_HOLIDAY,
    CAL_MARKET_SUSPENSION,
    CAL_PROVIDER_OUTAGE,
    CAL_UNKNOWN,
}


class Eligibility(str, Enum):
    """Research/execution eligibility levels."""
    ELIGIBLE = "ELIGIBLE"
    DEGRADED = "DEGRADED"
    INELIGIBLE = "INELIGIBLE"


class QualityFlag(str, Enum):
    """Row-level quality flags."""
    CLEAN = "CLEAN"
    INVALID_OHLC = "INVALID_OHLC"
    SUSPECT_ENVELOPE = "SUSPECT_ENVELOPE"
    SUSPECT_RANGE = "SUSPECT_RANGE"
    ABNORMAL_JUMP = "ABNORMAL_JUMP"
    ZERO_VOLUME = "ZERO_VOLUME"
    UNKNOWN_VOLUME_BASIS = "UNKNOWN_VOLUME_BASIS"
    UNKNOWN_CALENDAR = "UNKNOWN_CALENDAR"
    VERIFIED_MISSING_SESSION = "VERIFIED_MISSING_SESSION"
    MISSING_OFFICIAL_SESSION = "MISSING_OFFICIAL_SESSION"
    DUPLICATE_DATE = "DUPLICATE_DATE"
    UNSORTED_DATES = "UNSORTED_DATES"
    LEGACY_ADJUSTED_ONLY = "LEGACY_ADJUSTED_ONLY"
    INVALID_DATE = "INVALID_DATE"
    NEGATIVE_VOLUME = "NEGATIVE_VOLUME"
    MISSING_PROVENANCE = "MISSING_PROVENANCE"
    # Phase 1.1-C3 additions
    NON_FINITE_PRICE = "NON_FINITE_PRICE"
    INVALID_ADJ_FACTOR = "INVALID_ADJ_FACTOR"


@dataclass(frozen=True)
class RowQuality:
    """Per-row quality assessment."""
    index: int
    date: pd.Timestamp
    flags: frozenset[QualityFlag]
    is_suspect: bool
    is_abnormal_jump: bool
    is_zero_volume: bool
    is_invalid_ohlc: bool
    adjustment_status: str
    volume_basis: str
    calendar_status: str
    rejection_code: str | None
    volume_issue: str | None
    envelope_violation_pct: float
    close_jump_pct: float | None
    has_raw_prices: bool
    has_adj_factor: bool
    has_missing_session: bool
    extreme_jump_pct: float | None
    has_non_finite_price: bool
    has_invalid_adj_factor: bool
    adj_factor: float | None = None

    @property
    def primary_flag(self) -> QualityFlag:
        """Most severe flag for sorting/display."""
        if self.is_invalid_ohlc:
            return QualityFlag.INVALID_OHLC
        if self.is_suspect:
            if self.envelope_violation_pct > SUSPECT_ENVELOPE_PCT:
                return QualityFlag.SUSPECT_ENVELOPE
            return QualityFlag.SUSPECT_RANGE
        if self.is_abnormal_jump:
            return QualityFlag.ABNORMAL_JUMP
        if self.is_zero_volume:
            return QualityFlag.ZERO_VOLUME
        if self.volume_basis == "UNKNOWN":
            return QualityFlag.UNKNOWN_VOLUME_BASIS
        if self.calendar_status == CAL_UNKNOWN:
            return QualityFlag.UNKNOWN_CALENDAR
        if self.has_missing_session:
            return QualityFlag.MISSING_OFFICIAL_SESSION
        if self.adjustment_status == "LEGACY_ADJUSTED":
            return QualityFlag.LEGACY_ADJUSTED_ONLY
        return QualityFlag.CLEAN


@dataclass(frozen=True)
class EligibilityMasks:
    """Per-row eligibility for different research purposes."""
    # Price-return research on adjusted closes
    price_return: list[Eligibility]
    # OHLC-based research (levels, ranges, patterns)
    ohlc_atr: list[Eligibility]
    # Volume-based screening (not predictive)
    volume_screen: list[Eligibility]
    # Execution-grade trade labels (requires verified calendar, raw prices, etc.)
    execution_label: list[Eligibility]

    # Reason codes for INELIGIBLE/DEGRADED rows
    price_return_reasons: list[list[str]] = field(default_factory=list)
    ohlc_atr_reasons: list[list[str]] = field(default_factory=list)
    volume_screen_reasons: list[list[str]] = field(default_factory=list)
    execution_label_reasons: list[list[str]] = field(default_factory=list)


@dataclass(frozen=True)
class HistoricalQualityResult:
    """Complete quality assessment result."""
    rows: list[RowQuality]
    masks: EligibilityMasks
    summary: dict[str, Any]
    input_preserved: bool = True
    algorithm_version: str = "v1-hist-qual"


def _validate_adj_factor(adj_factor) -> tuple[bool, float | None]:
    """Validate adj_factor as finite and strictly positive."""
    if adj_factor is None:
        return False, None
    try:
        f = float(adj_factor)
    except (TypeError, ValueError):
        return False, None
    if not math.isfinite(f):
        return False, None
    if f <= 0:
        return False, None
    return True, f


def _compute_fingerprint(df: pd.DataFrame, calendar_lookup: dict | None, symbol: str | None) -> str:
    """Compute deterministic input fingerprint."""
    import hashlib
    # Hash dates, OHLCV, provenance, symbol, calendar, algorithm version
    h = hashlib.sha256()
    # Dates
    for d in pd.to_datetime(df["date"]):
        h.update(str(d).encode())
    # OHLCV
    for col in ["open", "high", "low", "close", "volume"]:
        for v in df[col].tolist():
            h.update(str(v).encode())
    # Provenance
    for col in ["adjustment_status", "volume_basis"]:
        if col in df.columns:
            for v in df[col].tolist():
                h.update(str(v).encode())
    # Calendar
    if calendar_lookup:
        for k, v in sorted(calendar_lookup.items()):
            h.update(str(k).encode())
            h.update(str(v).encode())
    # Symbol
    if symbol:
        h.update(symbol.encode())
    return h.hexdigest()[:16]


def assess_historical_quality(
    df: pd.DataFrame,
    *,
    calendar_lookup: dict[pd.Timestamp, str] | None = None,
    symbol: str | None = None,
) -> HistoricalQualityResult:
    """
    Assess per-row quality and eligibility for chronological OHLCV data.

    Args:
        df: DataFrame with columns date, open, high, low, close, volume.
            Optional provenance columns: adjustment_status, volume_basis,
            raw_open, raw_high, raw_low, raw_close, adj_factor.
            Must be sorted by date ascending with unique dates.
        calendar_lookup: Optional mapping date -> calendar status
            (OFFICIAL_SESSION, OFFICIAL_HOLIDAY, MARKET_SUSPENSION,
            PROVIDER_OUTAGE, UNKNOWN). If absent, all dates default to UNKNOWN.
        symbol: Optional symbol for reporting.

    Returns:
        HistoricalQualityResult with per-row flags, eligibility masks, and summary.

    Raises:
        ValueError: If input has duplicate dates, unsorted dates, or missing columns.
    """
    # Validate input structure
    required_cols = {"date", "open", "high", "low", "close", "volume"}
    missing = required_cols - set(df.columns)
    if missing:
        raise ValueError(f"Missing required columns: {sorted(missing)}")

    # Check for duplicate dates
    dates = pd.to_datetime(df["date"])
    if dates.duplicated().any():
        dup_dates = dates[dates.duplicated()].unique()
        raise ValueError(f"Duplicate dates found: {dup_dates.tolist()}")

    # Preserve original input
    original_df = df.copy()

    # Run clean_frame for validation and suspect detection (without dropping rows)
    # We need to process row-by-row to preserve all rows including rejected ones
    n_rows = len(df)
    row_qualities: list[RowQuality] = []

    # Build calendar lookup with default UNKNOWN
    cal_lookup = calendar_lookup or {}
    default_cal_status = CAL_UNKNOWN

    # Validate dates for NaT FIRST - before any date operations
    raw_dates = pd.to_datetime(df["date"], errors='coerce')
    has_nat = raw_dates.isna().any()
    if has_nat:
        nat_indices = raw_dates[raw_dates.isna()].index.tolist()
        raise ValueError(f"NaT dates found at indices: {nat_indices}")

    dates = raw_dates

    # Validate calendar statuses
    for dt, status in cal_lookup.items():
        if status not in VALID_CALENDAR_STATUSES:
            raise ValueError(f"Invalid calendar status '{status}' for date {dt}. Valid: {VALID_CALENDAR_STATUSES}")

    # Check for duplicate dates
    if dates.duplicated().any():
        dup_dates = dates[dates.duplicated()].unique()
        raise ValueError(f"Duplicate dates found: {dup_dates.tolist()}")

    # Check for unsorted dates (NaT already handled above)
    if not dates.is_monotonic_increasing:
        raise ValueError("Dates must be sorted ascending (chronological order)")

    # Compute close jumps using detect_jumps logic (but keep all rows)
    closes = df["close"].astype(float).tolist()
    close_jumps_pct: list[float | None] = [None] * n_rows
    for i in range(1, n_rows):
        prev = closes[i - 1]
        if prev > 0:
            ratio = closes[i] / prev
            close_jumps_pct[i] = (ratio - 1.0) * 100.0

    # Compute envelope violations for each row
    envelope_violations: list[float] = []
    for _, row in df.iterrows():
        violation = envelope_violation_pct(
            row["open"], row["high"], row["low"], row["close"]
        )
        envelope_violations.append(violation)

    # Build suspect mask using indicators._suspect_mask (which re-derives from OHLC)
    # This ensures we don't trust persisted suspect_flag
    df_for_suspect = df.copy()
    df_for_suspect["date"] = pd.to_datetime(df_for_suspect["date"])
    suspect_mask = _suspect_mask(df_for_suspect)

    # Detect suspect close jumps (abnormal jumps on already-suspect bars)
    jump_mask = suspect_close_jumps(df_for_suspect, suspect_mask)

    # Detect missing official trading sessions between observed dates
    # Only flag MISSING_OFFICIAL_SESSION when calendar EXPLICITLY identifies 
    # an absent date as OFFICIAL_SESSION. UNKNOWN dates must remain unknown.
    missing_session_indices: set[int] = set()
    if n_rows > 1:
        for i in range(1, n_rows):
            prev_date = dates.iloc[i - 1]
            curr_date = dates.iloc[i]
            
            # Check each date between prev_date and curr_date (exclusive)
            gap_date = prev_date + pd.Timedelta(days=1)
            while gap_date < curr_date:
                # Only consider business days (Mon-Fri, 0-4)
                if gap_date.weekday() < 5:  # Mon=0, Fri=4
                    gap_cal = cal_lookup.get(gap_date, CAL_UNKNOWN)
                    # ONLY flag as missing session if calendar EXPLICITLY says OFFICIAL_SESSION
                    if gap_cal == CAL_OFFICIAL_SESSION:
                        missing_session_indices.add(i)
                        break  # One missing session per gap is enough
                    # If calendar says HOLIDAY/SUSPENSION/OUTAGE, gap is explained
                    # If calendar says UNKNOWN or not present, we DO NOT infer missing session
                gap_date += pd.Timedelta(days=1)

    # Detect extreme close-to-close jumps independently of suspicious OHLC envelopes
    # Use detect_jumps logic for independent jump detection
    extreme_jump_pct_list: list[float | None] = [None] * n_rows
    is_extreme_jump: list[bool] = [False] * n_rows
    for i in range(1, n_rows):
        prev_close = closes[i - 1]
        curr_close = closes[i]
        if prev_close > 0 and curr_close > 0:
            ratio = curr_close / prev_close
            jump_pct = (ratio - 1.0) * 100.0
            extreme_jump_pct_list[i] = jump_pct
            # Extreme if > 50% (beyond EGX limit) or < -70% (beyond split)
            if jump_pct > 50.0 or jump_pct < -70.0:
                is_extreme_jump[i] = True

    # Process each row
    for i, (_, row) in enumerate(df.iterrows()):
        date_val = pd.Timestamp(row["date"])
        cal_status = cal_lookup.get(date_val, default_cal_status)

        # Get provenance
        adj_status = str(row.get("adjustment_status", "UNKNOWN"))
        vol_basis = str(row.get("volume_basis", "UNKNOWN"))

        # Validate adj_factor as finite and strictly positive - ONLY when present
        has_adj_factor_col = "adj_factor" in df.columns
        adj_factor_val = row.get("adj_factor") if has_adj_factor_col else None
        adj_factor_valid, adj_factor_parsed = _validate_adj_factor(adj_factor_val) if has_adj_factor_col else (False, None)
        has_invalid_adj_factor = has_adj_factor_col and not adj_factor_valid
        # has_adj_factor should be True only when column exists AND is valid
        has_adj_factor = has_adj_factor_col and adj_factor_valid

        # Check invalid OHLC using row_problem
        rejection_code, volume_issue, _ = row_problem(
            row["open"], row["high"], row["low"], row["close"], row["volume"]
        )
        is_invalid_ohlc = rejection_code is not None

        # Validate non-finite prices
        prices = [row["open"], row["high"], row["low"], row["close"]]
        has_non_finite_price = any(not math.isfinite(float(p)) for p in prices)

        # Validate negative volume
        vol_val = float(row["volume"])
        is_negative_volume = vol_val < 0

        # Check missing provenance
        has_missing_provenance = (
            "adjustment_status" not in df.columns or
            "volume_basis" not in df.columns or
            pd.isna(row.get("adjustment_status")) or
            pd.isna(row.get("volume_basis"))
        )

        # Suspect detection (re-derived, not trusted from DB)
        is_suspect = bool(suspect_mask.iloc[i])
        envelope_viol = envelope_violations[i]

        # Zero volume
        is_zero_volume = vol_val <= 0

        # Abnormal jump (on suspect bar only)
        is_abnormal_jump = bool(jump_mask.iloc[i])

        # Close jump percentage
        close_jump = close_jumps_pct[i]

        # Extreme jump (independent of suspect status)
        extreme_jump = is_extreme_jump[i]
        extreme_jump_pct = extreme_jump_pct_list[i]

        # Missing session detection
        has_missing_session = i in missing_session_indices

        # Check raw prices availability
        has_raw_prices = all(col in df.columns for col in ["raw_open", "raw_high", "raw_low", "raw_close"])
        has_adj_factor_col = "adj_factor" in df.columns

        # Build flags with priority order
        # 1. INVALID_OHLC (highest priority - structural corruption)
        # 2. SUSPECT_ENVELOPE / SUSPECT_RANGE (OHLC envelope issues)
        # 3. ABNORMAL_JUMP / extreme_jump (price jumps)
        # 4. ZERO_VOLUME / NEGATIVE_VOLUME (volume issues)
        # 5. UNKNOWN_VOLUME_BASIS (missing provenance)
        # 6. MISSING_OFFICIAL_SESSION (gap in calendar, only when explicitly OFFICIAL_SESSION missing)
        # 7. UNKNOWN_CALENDAR (no calendar info)
        # 8. LEGACY_ADJUSTED_ONLY (no raw prices)
        # 9. NON_FINITE_PRICE (non-finite prices)
        # 10. INVALID_ADJ_FACTOR (invalid adjustment factor)
        # 11. MISSING_PROVENANCE (missing columns)
        
        flags: set[QualityFlag] = set()
        
        # Structural invalid OHLC first (highest priority)
        if is_invalid_ohlc:
            flags.add(QualityFlag.INVALID_OHLC)
        
        # Suspect envelope/range
        if is_suspect:
            if envelope_viol > SUSPECT_ENVELOPE_PCT:
                flags.add(QualityFlag.SUSPECT_ENVELOPE)
            else:
                flags.add(QualityFlag.SUSPECT_RANGE)
        
        # Jumps - abnormal (including extreme)
        if is_abnormal_jump or extreme_jump:
            flags.add(QualityFlag.ABNORMAL_JUMP)
        
        # Volume issues
        if is_zero_volume:
            flags.add(QualityFlag.ZERO_VOLUME)
        if is_negative_volume:
            flags.add(QualityFlag.NEGATIVE_VOLUME)
        
        # Provenance
        if vol_basis == "UNKNOWN":
            flags.add(QualityFlag.UNKNOWN_VOLUME_BASIS)
        if has_missing_provenance:
            flags.add(QualityFlag.MISSING_PROVENANCE)
        
        # Session issues - ONLY flag MISSING_OFFICIAL_SESSION when calendar explicitly shows OFFICIAL_SESSION missing
        # UNKNOWN dates must remain unknown, never infer official missing sessions from calendar gaps alone
        if has_missing_session and cal_status == CAL_OFFICIAL_SESSION:
            flags.add(QualityFlag.MISSING_OFFICIAL_SESSION)
        # If calendar is UNKNOWN, we do NOT infer missing_session - it stays UNKNOWN
        # If calendar is a specific status (SESSION, HOLIDAY, etc.), missing_session is already handled above
        
        # Calendar status - UNKNOWN is less severe than verified missing
        if cal_status == CAL_UNKNOWN:
            flags.add(QualityFlag.UNKNOWN_CALENDAR)
        # Note: verified missing sessions (holiday/suspension/outage) handled via has_missing_session above
        # But only if cal_status is not UNKNOWN
        
        # Raw prices availability
        if adj_status == "LEGACY_ADJUSTED":
            flags.add(QualityFlag.LEGACY_ADJUSTED_ONLY)
        
        # Non-finite prices (Phase 1.1-C3)
        if has_non_finite_price:
            flags.add(QualityFlag.NON_FINITE_PRICE)
        
        # Invalid adj_factor (Phase 1.1-C3)
        if has_invalid_adj_factor:
            flags.add(QualityFlag.INVALID_ADJ_FACTOR)

        row_qualities.append(RowQuality(
            index=i,
            date=date_val,
            flags=frozenset(flags),
            is_suspect=is_suspect,
            is_abnormal_jump=is_abnormal_jump or extreme_jump,
            is_zero_volume=is_zero_volume,
            is_invalid_ohlc=is_invalid_ohlc or has_non_finite_price,
            adjustment_status=adj_status,
            volume_basis=vol_basis,
            calendar_status=cal_status,
            rejection_code=rejection_code,
            volume_issue=volume_issue,
            envelope_violation_pct=envelope_viol,
            close_jump_pct=close_jump,
            has_raw_prices=has_raw_prices,
            has_adj_factor=adj_factor_valid,
            has_missing_session=has_missing_session,
            extreme_jump_pct=extreme_jump_pct,
            has_non_finite_price=has_non_finite_price,
            has_invalid_adj_factor=has_invalid_adj_factor,
            adj_factor=adj_factor_parsed,
        ))

    # Build eligibility masks (forward-looking: each row uses only past/present info)
    masks = _build_eligibility_masks(row_qualities, df)

    # Summary statistics
    summary = _build_summary(row_qualities, df, symbol, masks, _compute_fingerprint(df, calendar_lookup, symbol))

    return HistoricalQualityResult(
        rows=row_qualities,
        masks=masks,
        summary=summary,
        input_preserved=True,
    )


def _build_eligibility_masks(
    row_qualities: list[RowQuality],
    df: pd.DataFrame,
) -> EligibilityMasks:
    """Build per-row eligibility masks for each research purpose."""
    n = len(row_qualities)

    price_return = [Eligibility.ELIGIBLE] * n
    ohlc_atr = [Eligibility.ELIGIBLE] * n
    volume_screen = [Eligibility.ELIGIBLE] * n
    execution_label = [Eligibility.ELIGIBLE] * n

    price_return_reasons = [[] for _ in range(n)]
    ohlc_atr_reasons = [[] for _ in range(n)]
    volume_screen_reasons = [[] for _ in range(n)]
    execution_label_reasons = [[] for _ in range(n)]

    # Track rolling windows for context-aware decisions
    suspect_window_60: list[bool] = []
    jump_window_20: list[bool] = []
    zero_vol_window_20: list[int] = []
    invalid_ohlc_window_20: list[bool] = []
    extreme_jump_window_20: list[bool] = []

    for i, rq in enumerate(row_qualities):
        # Rolling suspect count (past 60 rows including current)
        suspect_window_60.append(rq.is_suspect)
        if len(suspect_window_60) > 60:
            suspect_window_60.pop(0)
        recent_suspects = sum(suspect_window_60)

        # Rolling abnormal jump count (past 20 rows)
        jump_window_20.append(rq.is_abnormal_jump)
        if len(jump_window_20) > 20:
            jump_window_20.pop(0)
        recent_jumps = sum(jump_window_20)

        # Rolling zero volume count (past 20 rows)
        zero_vol_window_20.append(1 if rq.is_zero_volume else 0)
        if len(zero_vol_window_20) > 20:
            zero_vol_window_20.pop(0)
        recent_zero_vol = sum(zero_vol_window_20)

        # Rolling invalid OHLC count (past 20 rows) - propagate invalid observations
        invalid_ohlc_window_20.append(rq.is_invalid_ohlc)
        if len(invalid_ohlc_window_20) > 20:
            invalid_ohlc_window_20.pop(0)
        recent_invalid_ohlc = sum(invalid_ohlc_window_20)

        # Rolling extreme jump count (past 20 rows) - independent of suspect
        extreme_jump_window_20.append(rq.extreme_jump_pct is not None and (rq.extreme_jump_pct > 50.0 or rq.extreme_jump_pct < -70.0))
        if len(extreme_jump_window_20) > 20:
            extreme_jump_window_20.pop(0)
        recent_extreme_jumps = sum(extreme_jump_window_20)

        # ---- Price-Return Research (adjusted closes) ----
        # INELIGIBLE: invalid OHOC, LEGACY_ADJUSTED with abnormal/extreme jumps in window, non-finite prices, invalid adj_factor
        # DEGRADED: suspect bars in window, abnormal/extreme jumps in window (without invalid triggers)
        if rq.is_invalid_ohlc or rq.has_non_finite_price or rq.has_invalid_adj_factor:
            price_return[i] = Eligibility.INELIGIBLE
            if rq.is_invalid_ohlc:
                price_return_reasons[i].append("invalid_ohlc")
            if rq.has_non_finite_price:
                price_return_reasons[i].append("non_finite_price")
            if rq.has_invalid_adj_factor:
                price_return_reasons[i].append("invalid_adj_factor")
        elif rq.adjustment_status == "LEGACY_ADJUSTED" and (recent_jumps > 0 or recent_extreme_jumps > 0):
            price_return[i] = Eligibility.DEGRADED
            price_return_reasons[i].append("legacy_adjusted_with_recent_suspect_jumps")
        elif recent_suspects > 0:
            price_return[i] = Eligibility.DEGRADED
            price_return_reasons[i].append("suspect_bars_in_window")
        elif recent_jumps > 0 or recent_extreme_jumps > 0:
            price_return[i] = Eligibility.DEGRADED
            price_return_reasons[i].append("abnormal_or_extreme_jumps_in_window")

        # ---- OHLC and ATR Research ----
        # INELIGIBLE: invalid OHLC, suspect envelope (range unreliable), extreme jumps, non-finite prices, invalid adj_factor
        # DEGRADED: suspect range bars, abnormal/extreme jumps (without invalid triggers)
        if rq.is_invalid_ohlc or rq.has_non_finite_price or rq.has_invalid_adj_factor:
            ohlc_atr[i] = Eligibility.INELIGIBLE
            if rq.is_invalid_ohlc:
                ohlc_atr_reasons[i].append("invalid_ohlc")
            if rq.has_non_finite_price:
                ohlc_atr_reasons[i].append("non_finite_price")
            if rq.has_invalid_adj_factor:
                ohlc_atr_reasons[i].append("invalid_adj_factor")
        elif QualityFlag.SUSPECT_ENVELOPE in rq.flags:
            ohlc_atr[i] = Eligibility.INELIGIBLE
            ohlc_atr_reasons[i].append("suspect_envelope_range_unreliable")
        elif rq.extreme_jump_pct is not None and (rq.extreme_jump_pct > 50.0 or rq.extreme_jump_pct < -70.0):
            ohlc_atr[i] = Eligibility.INELIGIBLE
            ohlc_atr_reasons[i].append("extreme_close_jump_independent_of_envelope")
        elif QualityFlag.SUSPECT_RANGE in rq.flags:
            ohlc_atr[i] = Eligibility.DEGRADED
            ohlc_atr_reasons[i].append("suspect_range_excluded_from_atr")
        elif recent_suspects > 0:
            ohlc_atr[i] = Eligibility.DEGRADED
            ohlc_atr_reasons[i].append("suspect_bars_in_atr_window")
        elif recent_jumps > 0 or recent_extreme_jumps > 0:
            ohlc_atr[i] = Eligibility.DEGRADED
            ohlc_atr_reasons[i].append("abnormal_or_extreme_jumps_in_window")

        # ---- Volume Screening (not predictive) ----
        # INELIGIBLE: invalid volume, UNKNOWN volume_basis, zero/negative volume
        # DEGRADED: zero volume sessions in window
        if rq.volume_basis == "UNKNOWN":
            volume_screen[i] = Eligibility.INELIGIBLE
            volume_screen_reasons[i].append("unknown_volume_basis")
        elif rq.is_zero_volume:
            volume_screen[i] = Eligibility.INELIGIBLE
            volume_screen_reasons[i].append("zero_volume")
        elif QualityFlag.NEGATIVE_VOLUME in rq.flags:
            volume_screen[i] = Eligibility.INELIGIBLE
            volume_screen_reasons[i].append("negative_volume")
        elif recent_zero_vol > 0:
            volume_screen[i] = Eligibility.DEGRADED
            volume_screen_reasons[i].append("zero_volume_sessions_in_window")

        # ---- Execution-Grade Trade Labels ----
        # FAIL CLOSED: INELIGIBLE if ANY of:
        # - invalid OHLC (current or recent window)
        # - no raw prices / no adj_factor (legacy adjusted)
        # - unknown calendar status
        # - unknown volume basis
        # - zero/negative volume
        # - suspect bars in window
        # - abnormal/extreme jumps in window
        # - verified missing sessions (holiday/suspension/outage) - ONLY when calendar explicitly identifies
        # - missing official session (gap in calendar, ONLY when calendar explicitly shows OFFICIAL_SESSION missing)
        # - non-finite prices
        # - invalid adj_factor
        # DEGRADED: any DEGRADED from above without INELIGIBLE triggers
        ineligible_reasons: list[str] = []
        degraded_reasons: list[str] = []

        # Current row issues
        if rq.is_invalid_ohlc:
            ineligible_reasons.append("invalid_ohlc")
        if not rq.has_raw_prices and not rq.has_adj_factor:
            ineligible_reasons.append("legacy_adjusted_no_raw_prices_or_adj_factor")
        if rq.calendar_status == CAL_UNKNOWN:
            ineligible_reasons.append("unknown_calendar_status")
        if rq.has_missing_session:
            # Only count as execution-ineligible if calendar explicitly identified it
            # If calendar is UNKNOWN, missing_session is not set (see flags section)
            ineligible_reasons.append("missing_official_session_between_observed_dates")
        if rq.volume_basis == "UNKNOWN":
            ineligible_reasons.append("unknown_volume_basis")
        if rq.is_zero_volume:
            ineligible_reasons.append("zero_volume")
        if QualityFlag.NEGATIVE_VOLUME in rq.flags:
            ineligible_reasons.append("negative_volume")
        if QualityFlag.MISSING_PROVENANCE in rq.flags:
            ineligible_reasons.append("missing_provenance")
        if QualityFlag.NON_FINITE_PRICE in rq.flags:
            ineligible_reasons.append("non_finite_price")
        if QualityFlag.INVALID_ADJ_FACTOR in rq.flags:
            ineligible_reasons.append("invalid_adj_factor")

        # Window issues (propagate invalid observations)
        if recent_invalid_ohlc > 0:
            ineligible_reasons.append("invalid_ohlc_in_recent_window")
        if recent_suspects > 0:
            ineligible_reasons.append("suspect_bars_in_window")
        if recent_jumps > 0:
            ineligible_reasons.append("abnormal_jumps_in_window")
        if recent_extreme_jumps > 0:
            ineligible_reasons.append("extreme_jumps_in_window")
        if recent_zero_vol > 0:
            ineligible_reasons.append("zero_volume_sessions_in_window")

        # Calendar status issues (only specific known statuses, not UNKNOWN)
        if rq.calendar_status == CAL_OFFICIAL_HOLIDAY:
            ineligible_reasons.append("verified_holiday")
        if rq.calendar_status == CAL_MARKET_SUSPENSION:
            ineligible_reasons.append("market_suspension")
        if rq.calendar_status == CAL_PROVIDER_OUTAGE:
            ineligible_reasons.append("provider_outage")

        # Also check price_return and ohlc_atr ineligibility
        if price_return[i] == Eligibility.INELIGIBLE:
            ineligible_reasons.extend(price_return_reasons[i])
        if ohlc_atr[i] == Eligibility.INELIGIBLE:
            ineligible_reasons.extend(ohlc_atr_reasons[i])
        if volume_screen[i] == Eligibility.INELIGIBLE:
            ineligible_reasons.extend(volume_screen_reasons[i])

        # Degraded reasons
        if price_return[i] == Eligibility.DEGRADED:
            degraded_reasons.extend(price_return_reasons[i])
        if ohlc_atr[i] == Eligibility.DEGRADED:
            degraded_reasons.extend(ohlc_atr_reasons[i])
        if volume_screen[i] == Eligibility.DEGRADED:
            degraded_reasons.extend(volume_screen_reasons[i])

        if ineligible_reasons:
            execution_label[i] = Eligibility.INELIGIBLE
            execution_label_reasons[i] = ineligible_reasons
        elif degraded_reasons:
            execution_label[i] = Eligibility.DEGRADED
            execution_label_reasons[i] = degraded_reasons

    return EligibilityMasks(
        price_return=price_return,
        ohlc_atr=ohlc_atr,
        volume_screen=volume_screen,
        execution_label=execution_label,
        price_return_reasons=price_return_reasons,
        ohlc_atr_reasons=ohlc_atr_reasons,
        volume_screen_reasons=volume_screen_reasons,
        execution_label_reasons=execution_label_reasons,
    )


def _build_summary(
    row_qualities: list[RowQuality],
    df: pd.DataFrame,
    symbol: str | None,
    masks: EligibilityMasks | None = None,
    fingerprint: str | None = None,
) -> dict[str, Any]:
    """Build summary statistics."""
    n = len(row_qualities)
    flag_counts: dict[str, int] = {}
    for rq in row_qualities:
        for flag in rq.flags:
            flag_counts[flag.value] = flag_counts.get(flag.value, 0) + 1

    # Eligibility distribution - count actual masks, not primary flags
    def count_elig(mask: list[Eligibility]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for e in mask:
            counts[e.value] = counts.get(e.value, 0) + 1
        return counts

    # Use actual masks if provided, otherwise count primary flags as fallback
    if masks is not None:
        elig_dist = {
            "price_return": count_elig(masks.price_return),
            "ohlc_atr": count_elig(masks.ohlc_atr),
            "volume_screen": count_elig(masks.volume_screen),
            "execution_label": count_elig(masks.execution_label),
        }
    else:
        elig_dist = {
            "price_return": count_elig([rq.primary_flag for rq in row_qualities]),
            "ohlc_atr": count_elig([rq.primary_flag for rq in row_qualities]),
            "volume_screen": count_elig([rq.primary_flag for rq in row_qualities]),
            "execution_label": count_elig([rq.primary_flag for rq in row_qualities]),
        }

    return {
        "symbol": symbol,
        "total_rows": n,
        "date_range": {
            "start": str(row_qualities[0].date.date()) if n > 0 else None,
            "end": str(row_qualities[-1].date.date()) if n > 0 else None,
        },
        "flag_counts": flag_counts,
        "eligibility_distribution": elig_dist,
        "provenance": {
            "adjustment_statuses": df["adjustment_status"].value_counts().to_dict()
            if "adjustment_status" in df.columns else {},
            "volume_basis": df["volume_basis"].value_counts().to_dict()
            if "volume_basis" in df.columns else {},
        },
        "fingerprint": fingerprint,
    }