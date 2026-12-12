import numpy as np
import pandas as pd
import pytest

from app.analysis.indicators import compute_indicators, rsi, sma
from app.analysis.technical import analyze_technical


def make_df(trend: float = 0.15, periods: int = 320, end=None, seed: int = 7) -> pd.DataFrame:
    rng = np.random.RandomState(seed)
    dates = pd.bdate_range(end=end or pd.Timestamp.today().normalize(), periods=periods)
    drift = np.linspace(0, trend * 100, periods)
    noise = rng.normal(0, 0.6, periods).cumsum()
    close = 100 + drift + noise
    close = np.maximum(close, 1)
    df = pd.DataFrame(
        {
            "date": [d.date() for d in dates],
            "open": close * 0.998,
            "high": close * 1.008,
            "low": close * 0.992,
            "close": close,
            "volume": rng.randint(500_000, 2_000_000, periods),
        }
    )
    return df


def test_rsi_bounds_and_shape():
    df = make_df()
    values = rsi(df["close"]).dropna()
    assert len(values) > 200
    assert values.min() >= 0 and values.max() <= 100


def test_sma_matches_manual_mean():
    s = pd.Series(range(1, 21), dtype=float)
    out = sma(s, 5)
    assert out.iloc[4] == pytest.approx(3.0)
    assert out.iloc[19] == pytest.approx(18.0)


def test_indicators_are_causal():
    df = make_df()
    full = compute_indicators(df)
    truncated = compute_indicators(df.iloc[:250])
    for col in ("ema20", "ema50", "rsi14", "macd", "atr14"):
        assert full.iloc[249][col] == pytest.approx(truncated.iloc[-1][col], rel=1e-9)


def test_uptrend_scores_higher_than_downtrend():
    up = analyze_technical(make_df(0.25))
    down = analyze_technical(make_df(-0.25))
    assert up["score"] > 60
    assert down["score"] < up["score"]
    assert up["trend"] == "up"
    assert down["trend"] == "down"
    assert len(up["components"]) == 6


def test_snapshot_has_support_resistance():
    snap = analyze_technical(make_df())["indicators"]
    assert snap["support"] < snap["resistance"]
    assert snap["history_days"] == 320
