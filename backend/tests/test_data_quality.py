import math

import pandas as pd
import pytest

from app.services.data_quality import clean_frame, detect_jumps, row_problem

COLUMNS = ["date", "open", "high", "low", "close", "volume"]


def row(day: str, o=100.0, h=103.0, l=98.0, c=101.0, v=1000):
    return {"date": pd.Timestamp(day).date(), "open": o, "high": h, "low": l, "close": c, "volume": v}


def frame(rows) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=COLUMNS)


def test_valid_row_has_no_problem():
    assert row_problem(100.0, 103.0, 98.0, 101.0, 1000) == (None, None, False)


@pytest.mark.parametrize(
    "values,code",
    [
        ((0.0, 103.0, 98.0, 101.0, 1000), "invalid_open"),
        ((100.0, float("nan"), 98.0, 101.0, 1000), "invalid_high"),
        ((100.0, 103.0, -1.0, 101.0, 1000), "invalid_low"),
        ((100.0, 103.0, 98.0, float("inf"), 1000), "invalid_close"),
        ((100.0, 97.0, 98.0, 101.0, 1000), "high_below_low"),
        ((100.0, 103.0, 98.0, 101.0, -5), "invalid_volume"),
    ],
)
def test_row_problem_codes(values, code):
    result = row_problem(*values)
    assert result[0] == code


def test_clean_frame_rejects_corrupt_rows_and_keeps_the_rest():
    df = frame(
        [
            row("2026-12-01"),
            row("2026-12-02", c=0.0),
            row("2026-12-03", o=-5.0),
            row("2026-12-04", h=float("nan")),
            row("2026-12-07", h=90.0, l=95.0),
            row("2026-12-08", v=-1),
        ]
    )
    cleaned, report = clean_frame(df, symbol="TST")

    assert len(cleaned) == 1
    assert report["checked"] == 6
    assert report["accepted"] == 1
    assert report["rejected"] == 5
    assert report["reasons"] == {
        "invalid_close": 1,
        "invalid_open": 1,
        "invalid_high": 1,
        "high_below_low": 1,
        "invalid_volume": 1,
    }
    assert report["samples"]


def test_envelope_is_expanded_instead_of_rejecting():
    df = frame(
        [
            row("2026-12-01", o=100.0, h=101.0, l=99.0, c=104.0),
            row("2026-12-02", o=95.0, h=101.0, l=99.0, c=100.0),
        ]
    )
    cleaned, report = clean_frame(df)

    assert report["accepted"] == 2
    assert report["rejected"] == 0
    assert report["repaired_envelope"] == 2
    first, second = cleaned.iloc[0], cleaned.iloc[1]
    assert first["high"] == 104.0
    assert second["low"] == 95.0
    assert (cleaned["high"] >= cleaned[["open", "close"]].max(axis=1)).all()
    assert (cleaned["low"] <= cleaned[["open", "close"]].min(axis=1)).all()


def test_abnormal_jump_is_reported_but_never_rescaled():
    df = frame([row("2026-12-01", c=10.0, o=10.0, h=10.5, l=9.5), row("2026-12-02", c=20.0, o=20.0, h=21.0, l=19.0)])
    cleaned, report = clean_frame(df)

    assert report["jumps_count"] == 1
    assert report["jumps"][0]["ratio"] == 2.0
    assert cleaned["close"].tolist() == [10.0, 20.0]


def test_detect_jumps_ignores_plausible_moves():
    df = frame([row("2026-12-01", c=100.0), row("2026-12-02", c=105.0), row("2026-12-03", c=99.0)])
    assert detect_jumps(df) == []


def test_duplicates_keep_last_and_output_is_sorted():
    df = frame(
        [
            row("2026-12-02", c=102.0),
            row("2026-12-01", c=101.0),
            row("2026-12-02", c=202.0),
        ]
    )
    cleaned, _ = clean_frame(df)

    assert cleaned["date"].is_monotonic_increasing
    assert cleaned["close"].tolist() == [101.0, 202.0]


def test_missing_columns_raise():
    with pytest.raises(ValueError):
        clean_frame(pd.DataFrame({"date": [1], "open": [1.0]}))


def test_empty_frame_returns_empty_report():
    cleaned, report = clean_frame(pd.DataFrame(columns=COLUMNS))
    assert cleaned.empty
    assert report["checked"] == 0 and report["accepted"] == 0


def test_non_finite_volume_is_rejected():
    result = row_problem(100.0, 103.0, 98.0, 101.0, math.nan)
    assert result[0] == "invalid_volume"


def test_split_artifact_is_flagged_but_prices_kept():
    df = frame(
        [
            row("2026-12-01", o=100.0, h=101.0, l=99.0, c=100.0),
            # corporate-action signature: open pre-split, H=L=C post-split
            row("2026-12-02", o=3.7002, h=0.6663, l=0.6663, c=0.6663),
        ]
    )
    cleaned, report = clean_frame(df)

    assert report["accepted"] == 2
    assert report["suspect_rows"] == 1
    assert report["suspect_samples"][0]["deviation_pct"] > 100
    broken = cleaned.iloc[1]
    assert broken["open"] == pytest.approx(3.7002)
    assert broken["close"] == pytest.approx(0.6663)
    assert bool(broken["suspect"]) is True
    # envelope expanded to cover the raw open, but the original price is kept
    assert broken["high"] == pytest.approx(3.7002)


def test_suspect_flag_is_preserved_when_recleaning():
    df = frame([row("2026-12-01", o=3.7, h=0.6663, l=0.6663, c=0.6663)])
    cleaned, _ = clean_frame(df)
    again, report = clean_frame(cleaned)
    assert bool(again.iloc[0]["suspect"]) is True
    assert report["suspect_rows"] == 1


def test_ordinary_wide_bar_is_not_suspect():
    df = frame([row("2026-12-01", o=100.0, h=106.0, l=94.0, c=104.0)])
    _, report = clean_frame(df)
    assert report["suspect_rows"] == 0


def _indicator_frame(n=120, broken_at=None):
    rows = []
    for i in range(n):
        r = row(str(pd.Timestamp("2025-01-01") + pd.Timedelta(days=i)), o=100.0, h=101.0, l=99.0, c=100.0)
        if i == broken_at:
            r = {**r, "open": 300.0, "high": 100.0, "low": 100.0, "close": 100.0}
        rows.append(r)
    return pd.DataFrame(rows, columns=COLUMNS)


def test_suspect_bar_does_not_inflate_atr_or_resistance():
    from app.analysis.indicators import compute_indicators

    clean_df = _indicator_frame()
    broken_df = _indicator_frame(broken_at=80)

    clean_ind = compute_indicators(clean_df)
    broken_ind = compute_indicators(broken_df)

    assert bool(broken_ind["suspect"].iloc[80]) is True
    # a 200% fake range must not leak into ATR (normal value is ~2)
    assert broken_ind["atr14"].iloc[80] < 5.0
    # the fake 300 high must not become resistance
    assert broken_ind["high_60"].iloc[80:].max() <= 101.5
    # closes are untouched by the neutralisation
    assert broken_ind["close"].tolist() == broken_df["close"].tolist()
    # normal bars keep the ordinary ATR
    assert broken_ind["atr14"].iloc[79] == pytest.approx(clean_ind["atr14"].iloc[79])


def _final_bar_frame(close, high=100.0, low=100.0, open_=300.0):
    rows = [
        row(str(pd.Timestamp("2025-01-01") + pd.Timedelta(days=i)), o=100.0, h=101.0, l=99.0, c=100.0)
        for i in range(39)
    ]
    rows.append(row("2025-02-09", o=open_, h=high, l=low, c=close))
    return pd.DataFrame(rows, columns=COLUMNS)


def test_suspect_bar_drops_high_low_but_keeps_close_move_in_true_range():
    from app.analysis.indicators import atr

    calm = _final_bar_frame(close=100.0)
    moved = _final_bar_frame(close=130.0)
    wide = _final_bar_frame(close=130.0, high=1000.0, low=1.0)

    calm_atr, moved_atr, wide_atr = atr(calm, 14), atr(moved, 14), atr(wide, 14)

    # high/low are collapsed to the close on a suspect bar: fake extremes do not move ATR
    assert wide_atr.iloc[39] == pytest.approx(moved_atr.iloc[39], rel=1e-9)
    # close-to-close leg stays: TR on the suspect bar is |130-100| = 30
    assert moved_atr.iloc[39] == pytest.approx((13 * moved_atr.iloc[38] + 30) / 14, rel=1e-9)
    # a flat suspect close contributes no close move, so ATR can only fall
    assert calm_atr.iloc[39] == pytest.approx((13 * calm_atr.iloc[38] + 0) / 14, rel=1e-9)
    assert moved_atr.iloc[39] > calm_atr.iloc[39]


def test_close_jump_only_counts_suspect_bars():
    from app.analysis.indicators import suspect_close_jumps

    clean_jump = _indicator_frame()
    # a normal bar with a genuine +50% move (e.g. limit move) is not a data-integrity event
    clean_jump.loc[80, ["open", "high", "low", "close"]] = [150.0, 151.0, 149.0, 150.0]
    assert not suspect_close_jumps(clean_jump).any()

    suspect_jump = _indicator_frame()
    suspect_jump.loc[80, ["open", "high", "low", "close"]] = [40.0, 20.0, 20.0, 20.0]
    flags = suspect_close_jumps(suspect_jump)
    assert int(flags.sum()) == 1
    assert bool(flags.iloc[80]) is True
    # the clean bar snapping back from 20 to 100 is not counted
    assert bool(flags.iloc[81]) is False


def test_close_jump_uses_ten_percent_threshold():
    from app.analysis.indicators import suspect_close_jumps

    df = _indicator_frame()
    df.loc[80, ["open", "high", "low", "close"]] = [200.0, 109.9, 109.9, 109.9]
    assert bool(suspect_close_jumps(df).iloc[80]) is False
    df.loc[80, ["high", "low", "close"]] = [110.1, 110.1, 110.1]
    assert bool(suspect_close_jumps(df).iloc[80]) is True


def test_latest_snapshot_close_jump_fields_use_last_60_sessions():
    from app.analysis.indicators import latest_snapshot

    df = _indicator_frame(n=120)
    for idx in (59, 100):
        df.loc[idx, ["open", "high", "low", "close"]] = [40.0, 20.0, 20.0, 20.0]

    dq = latest_snapshot(df)["data_quality"]

    assert dq["suspect_close_jumps"] == 2
    assert dq["suspect_close_jumps_recent60"] == 1
    assert dq["last_suspect_close_jump_date"] == str(df.loc[100, "date"])


def test_latest_snapshot_close_jump_fields_are_zero_without_jumps():
    from app.analysis.indicators import latest_snapshot

    dq = latest_snapshot(_indicator_frame())["data_quality"]

    assert dq["suspect_close_jumps"] == 0
    assert dq["suspect_close_jumps_recent60"] == 0
    assert dq["last_suspect_close_jump_date"] is None


def test_close_jump_helper_handles_empty_frame_and_first_bar():
    from app.analysis.indicators import suspect_close_jumps

    assert suspect_close_jumps(pd.DataFrame(columns=COLUMNS)).empty

    single = frame([row("2026-12-01", o=50.0, h=10.0, l=10.0, c=10.0)])
    flags = suspect_close_jumps(single)
    assert len(flags) == 1
    assert bool(flags.iloc[0]) is False
