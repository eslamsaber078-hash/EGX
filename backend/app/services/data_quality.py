"""OHLCV integrity checks shared by ingestion, repair and analysis reads.

The Yahoo EGX feed occasionally returns non-positive or non-finite prices, and
its open/close fields can fall slightly outside the reported high/low because
the provider mixes auction and intraday fields.  Rows with corrupt values are
rejected; envelope inconsistencies are repaired by expanding high/low to cover
open/close (a price that traded cannot be outside the day's range).  Large
close-to-close jumps are reported for review but are never rescaled here: a
jump is not, by itself, evidence of a corporate action.
"""
from __future__ import annotations

import logging
import math
from collections import Counter

import pandas as pd

logger = logging.getLogger(__name__)

OHLC = ("open", "high", "low", "close")
REQUIRED = ("date", *OHLC, "volume")
OUTPUT_COLUMNS = [*REQUIRED, "suspect"]
# Provenance columns are optional: when a provider supplies them they are
# carried through untouched so the raw print and the adjustment factor stay
# auditable next to the adjusted OHLC that analysis consumes.
OPTIONAL_COLUMNS = ("raw_open", "raw_high", "raw_low", "raw_close", "adj_factor", "adjustment_method")
JUMP_LOW = 0.70
JUMP_HIGH = 1.43

# Open/close are supposed to sit inside high/low.  A violation above 10% of
# the close is not a plausible intraday print: it is the signature of a
# corporate action (e.g. a split) mixed into one bar.  Such bars are flagged,
# never rewritten.
SUSPECT_ENVELOPE_PCT = 10.0
# Fallback for bars already envelope-repaired at ingestion (the violation is
# gone).  A whole bar quoted on a different price basis keeps a large range
# together with a large open/close gap; both are required to avoid flagging a
# merely volatile session.  A range above 100% is impossible on its own.
SUSPECT_RANGE_PCT = 40.0
SUSPECT_OPEN_CLOSE_PCT = 10.0
# A suspicious close jump is an abnormal close-to-close move on a bar that is
# already classified as suspect (corporate-action signature).  A large move on
# a normal bar is a real session move (e.g. an EGX limit move) and is not a
# data-integrity event, so it is never counted here.
SUSPECT_CLOSE_JUMP_PCT = 10.0


def envelope_violation_pct(open_: object, high: object, low: object, close: object) -> float:
    """How far open/close fall *outside* high/low, as a percentage of the close."""
    ref = max(abs(float(close)), 1e-9)
    open_, high, low, close = float(open_), float(high), float(low), float(close)
    violation = max(open_ - high, low - open_, close - high, low - close, 0.0)
    return violation / ref * 100.0


def is_suspect_row(open_: object, high: object, low: object, close: object) -> bool:
    """True when the bar looks like a corporate action mixed into one print."""
    close_f = float(close)
    ref = max(abs(close_f), 1e-9)
    violation = envelope_violation_pct(open_, high, low, close)
    if violation > SUSPECT_ENVELOPE_PCT:
        return True
    open_close_gap = abs(float(open_) / ref - 1.0) * 100.0
    span = (float(high) - float(low)) / ref * 100.0
    return (span > SUSPECT_RANGE_PCT and open_close_gap > SUSPECT_OPEN_CLOSE_PCT) or span > 100.0


def _finite(value) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def row_problem(open_: object, high: object, low: object, close: object, volume: object) -> tuple[str | None, str | None, bool]:
    """Return (rejection_code, volume_issue, suspect_flag) for a corrupt/flagged row, or (None, None, False) when usable."""
    suspect = False
    for name, value in (("open", open_), ("high", high), ("low", low), ("close", close)):
        if not _finite(value) or float(value) <= 0:
            return f"invalid_{name}", None, False
    if float(high) < float(low):
        return "high_below_low", None, False
    if not _finite(volume) or float(volume) < 0:
        return "invalid_volume", "zero_volume", False
    # Suspect envelope detection (corporate action signature)
    close_f = float(close)
    ref = max(abs(close_f), 1e-9)
    open_, high, low, close = float(open_), float(high), float(low), float(close)
    violation = envelope_violation_pct(open_, high, low, close)
    open_close_gap = abs(float(open_) / ref - 1.0) * 100.0
    span = (float(high) - float(low)) / ref * 100.0
    if violation > SUSPECT_ENVELOPE_PCT:
        suspect = True
    if (span > SUSPECT_RANGE_PCT and open_close_gap > SUSPECT_OPEN_CLOSE_PCT) or span > 100.0:
        suspect = True
    return None, None, suspect


def detect_jumps(df: pd.DataFrame, low: float = JUMP_LOW, high: float = JUMP_HIGH) -> list[dict]:
    """Return close-to-close moves outside the plausible daily range."""
    jumps: list[dict] = []
    closes = df["close"].astype(float).tolist()
    dates = df["date"].tolist()
    for i in range(1, len(closes)):
        prev = closes[i - 1]
        if prev <= 0:
            continue
        ratio = closes[i] / prev
        if ratio < low or ratio > high:
            jumps.append(
                {
                    "date": str(dates[i]),
                    "prev_close": round(prev, 4),
                    "close": round(closes[i], 4),
                    "ratio": round(ratio, 4),
                }
            )
    return jumps


def clean_frame(df: pd.DataFrame, *, symbol: str | None = None) -> tuple[pd.DataFrame, dict]:
    """Validate an OHLCV frame, reject corrupt rows and repair the OHLC envelope."""
    if df is None or len(df) == 0:
        return (
            pd.DataFrame(columns=OUTPUT_COLUMNS),
            {
                "symbol": symbol,
                "checked": 0,
                "accepted": 0,
                "rejected": 0,
                "repaired_envelope": 0,
                "suspect_rows": 0,
                "volume_issue": None,
                "reasons": {},
                "samples": [],
                "suspect_samples": [],
                "jumps": [],
                "jumps_count": 0,
            },
        )
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        raise ValueError(f"Missing OHLCV columns: {missing}")

    reasons: Counter[str] = Counter()
    samples: list[dict] = []
    suspect_samples: list[dict] = []
    rows: list[dict] = []
    repaired = 0
    checked = 0
    suspect_rows = 0
    passthrough = [c for c in OPTIONAL_COLUMNS if c in df.columns]
    volume_issue: str | None = None

    for record in df.to_dict("records"):
        checked += 1
        problem, vol_issue, suspect = row_problem(record["open"], record["high"], record["low"], record["close"], record["volume"])
        if problem is not None:
            reasons[problem] += 1
            if len(samples) < 10:
                samples.append({"date": str(record["date"]), "reason": problem})
            if vol_issue:
                volume_issue = vol_issue
            continue

        open_ = float(record["open"])
        high = float(record["high"])
        low = float(record["low"])
        close = float(record["close"])
        # Classify before repairing so the original inconsistency is preserved.
        violation = envelope_violation_pct(open_, high, low, close)
        incoming = record.get("suspect", False)
        already_suspect = False if pd.isna(incoming) else bool(incoming)
        suspect = already_suspect or is_suspect_row(open_, high, low, close)
        if suspect:
            suspect_rows += 1
            if len(suspect_samples) < 10:
                suspect_samples.append({"date": str(record["date"]), "deviation_pct": round(violation, 2)})

        floor = min(open_, close)
        ceiling = max(open_, close)
        if high < ceiling or low > floor:
            high = max(high, ceiling)
            low = min(low, floor)
            repaired += 1

        row = {
            "date": record["date"],
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": int(float(record["volume"])),
            "suspect": suspect,
        }
        for column in passthrough:
            extra = record.get(column)
            if extra is None or (isinstance(extra, float) and math.isnan(extra)):
                row[column] = None
            elif column == "adjustment_method":
                row[column] = str(extra)
            else:
                row[column] = float(extra)
        rows.append(row)

    out = pd.DataFrame(rows, columns=[*OUTPUT_COLUMNS, *passthrough])
    if not out.empty:
        out = out.drop_duplicates(subset="date", keep="last").sort_values("date").reset_index(drop=True)

    jumps = detect_jumps(out) if not out.empty else []
    report = {
        "symbol": symbol,
        "checked": checked,
        "accepted": len(out),
        "rejected": checked - len(out),
        "repaired_envelope": repaired,
        "suspect_rows": suspect_rows,
        "volume_issue": volume_issue,
        "reasons": dict(reasons),
        "samples": samples,
        "suspect_samples": suspect_samples,
        "jumps": jumps[:10],
        "jumps_count": len(jumps),
    }
    if report["rejected"]:
        logger.warning(
            "%s: rejected %d/%d invalid price rows %s",
            symbol or "prices",
            report["rejected"],
            checked,
            report["reasons"],
        )
    if repaired:
        logger.info("%s: repaired OHLC envelope on %d rows", symbol or "prices", repaired)
    if suspect_rows:
        logger.warning(
            "%s: %d suspicious bars (corporate-action signature): high/low excluded from ATR/levels, close-to-close move kept, prices kept",
            symbol or "prices",
            suspect_rows,
        )
    if jumps:
        logger.warning(
            "%s: %d abnormal close jumps (left unrescaled) latest=%s",
            symbol or "prices",
            len(jumps),
            jumps[-1],
        )
    return out, report
