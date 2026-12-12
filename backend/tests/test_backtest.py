import pandas as pd
import pytest
from sqlalchemy import select

from app.database.session import SessionLocal
from app.models.entities import Stock
from app.services.backtest import (
    STRATEGY_VERSION,
    _simulate,
    daily_scores,
    run_backtest,
    technical_scores,
    total_scores,
)
from app.services.market_data import prices_df


def test_backtest_produces_stats(seeded_client):
    db = SessionLocal()
    try:
        stock = db.scalar(select(Stock).where(Stock.symbol == "COMI"))
        prices = prices_df(db, stock.id)
        result = run_backtest(
            db,
            stock,
            prices,
            {
                "capital": 100_000,
                "buy_threshold": 62,
                "sell_threshold": 40,
                "stop_atr": 2.0,
                "target_atr": 2.0,
                "max_hold_days": 20,
                "split_date": "2025-06-30",
            },
        )
        stats = result["stats"]
        for key in (
            "trades",
            "win_rate",
            "profit_factor",
            "total_return_pct",
            "max_drawdown_pct",
            "avg_hold_days",
        ):
            assert key in stats
        assert stats["trades"] > 0
        # engine starts trading at bar index 60 (indicator warm-up)
        assert len(result["equity_curve"]) == len(prices) - 60
        assert result["strategy_version"] == STRATEGY_VERSION
        assert "technical" in result["components_used"]
        assert "fundamental" in result["components_missing"]
        assert result["technical_only"] is True
        assert result["oos_enabled"] is True
        assert result["params"]["oos_enabled"] is True
        assert result["params"]["split_date"] == "2025-06-30"
        assert result["limitations_ar"]
        assert "suspect_rows" in result["data_quality"]
        assert "out_sample" in result
        assert result["id"] is not None

        detail = seeded_client.get(f"/api/backtests/{result['id']}").json()
        assert detail["strategy_version"] == STRATEGY_VERSION
        assert detail["technical_only"] is True
        assert detail["oos_enabled"] is True
        assert detail["limitations_ar"]
        assert detail["benchmark_note_ar"]
    finally:
        db.close()


def test_metadata_is_explicit_without_oos(seeded_client):
    db = SessionLocal()
    try:
        stock = db.scalar(select(Stock).where(Stock.symbol == "COMI"))
        prices = prices_df(db, stock.id)
        result = run_backtest(db, stock, prices, {"capital": 100_000})
        assert result["technical_only"] is True
        assert result["oos_enabled"] is False
        assert result["params"]["oos_enabled"] is False
        assert result["params"]["split_date"] is None
        assert set(result["components_missing"]) >= {"fundamental", "news"}
        assert result["composition"] == {
            "technical": 1.0,
            "fundamental": 0.0,
            "news": 0.0,
        }
    finally:
        db.close()


def test_post_backtest_includes_benchmark_note(seeded_client):
    r = seeded_client.post(
        "/api/backtest", json={"symbol": "COMI", "capital": 100_000}
    )
    assert r.status_code == 200, r.text
    assert r.json()["benchmark_note_ar"]


def test_backtest_split_separates_periods_and_resets_capital(seeded_client):
    db = SessionLocal()
    try:
        stock = db.scalar(select(Stock).where(Stock.symbol == "COMI"))
        prices = prices_df(db, stock.id)
        split = "2025-06-30"
        result = run_backtest(
            db, stock, prices, {"capital": 250_000, "split_date": split}
        )
        ins, outs = result["in_sample"], result["out_sample"]
        # in-sample ends on/before split, out-of-sample starts after it
        assert ins["end_date"] <= split
        assert outs["start_date"] > split
        # out-of-sample starts from a fresh, uncommitted capital base
        assert outs["capital_reset_egp"] == pytest.approx(250_000)
        assert all(t["entry_date"] > split for t in result["out_sample_trades"])
    finally:
        db.close()


def _synthetic_frame(opens, closes):
    n = len(opens)
    highs = [max(o, c) + 0.5 for o, c in zip(opens, closes)]
    lows = [min(o, c) - 0.5 for o, c in zip(opens, closes)]
    return pd.DataFrame(
        {
            "date": pd.date_range("2025-01-01", periods=n, freq="D").astype(str),
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": [1_000_000] * n,
        }
    )


def _ind(frame, atr_value=2.0):
    return pd.DataFrame({"atr14": [atr_value] * len(frame)})


def test_entry_uses_next_open_no_lookahead():
    opens = [10.0, 20.0, 20.0, 20.0, 20.0, 20.0, 20.0]
    closes = [11.0, 20.0, 20.0, 20.0, 20.0, 20.0, 20.0]
    df = _synthetic_frame(opens, closes)
    buy = pd.Series([False] * len(df))
    buy.iat[0] = True  # signal on bar 0 -> must fill at bar 1's open
    sell = pd.Series([False] * len(df))
    liquid = pd.Series([True] * len(df))
    slippage = 0.001
    run = _simulate(
        df,
        _ind(df),
        buy,
        sell,
        liquid,
        start_idx=0,
        end_idx=len(df) - 1,
        capital=100_000,
        stop_atr=2.0,
        target_atr=2.0,
        max_hold=20,
        fee_rate=0.0,
        slippage=slippage,
        risk_pct=1.0,
        max_weight=1.0,
    )
    assert run["trades"], "expected a trade"
    trade = run["trades"][0]
    # filled from the NEXT bar's open, not the signal bar's close
    assert trade["entry_price"] == pytest.approx(round(20.0 * (1 + slippage), 2))


def test_costs_and_slippage_reduce_pnl():
    # identical path and signals; adding fees/slippage must lower net PnL
    opens = [10.0, 10.0, 10.0, 10.0, 10.0, 10.0]
    closes = [10.0, 10.0, 30.0, 30.0, 30.0, 30.0]
    df = _synthetic_frame(opens, closes)
    buy = pd.Series([False] * len(df))
    buy.iat[0] = True
    sell = pd.Series([False] * len(df))
    liquid = pd.Series([True] * len(df))

    def run(fee, slip):
        return _simulate(
            df,
            _ind(df, atr_value=2.0),
            buy,
            sell,
            liquid,
            start_idx=0,
            end_idx=len(df) - 1,
            capital=100_000,
            stop_atr=2.0,
            target_atr=2.0,
            max_hold=20,
            fee_rate=fee,
            slippage=slip,
            risk_pct=100.0,
            max_weight=1.0,
        )

    free = run(0.0, 0.0)
    costly = run(0.0015, 0.001)
    assert free["trades"] and costly["trades"]
    assert costly["trades"][0]["pnl"] < free["trades"][0]["pnl"]
    # the exit came from the target being reached, not an error path
    assert free["trades"][0]["exit_reason"] in {
        "تحقيق الهدف",
        "تحقيق الهدف (فتحة)",
    }


def test_strategy_scores_match_live_structure():
    # synthetic uptrend produces a bounded 0-96 technical score
    closes = [10 + i * 0.1 for i in range(240)]
    df = pd.DataFrame(
        {
            "date": pd.date_range("2024-01-01", periods=240, freq="D").astype(str),
            "open": closes,
            "high": [c + 0.2 for c in closes],
            "low": [c - 0.2 for c in closes],
            "close": closes,
            "volume": [1_000_000] * 240,
        }
    )
    from app.analysis.indicators import compute_indicators

    ind = compute_indicators(df)
    tech = technical_scores(ind)
    total = total_scores(tech, 1.9)
    assert tech.max() <= 96.0 and tech.min() >= 0.0
    assert total.max() <= 97.0 and total.min() >= 0.0
    # daily_scores is exactly the documented composition
    pd.testing.assert_series_equal(daily_scores(ind, 1.9), total, check_names=False)


def test_backtest_rejects_short_history(seeded_client):
    db = SessionLocal()
    try:
        stock = db.scalar(select(Stock).where(Stock.symbol == "COMI"))
        prices = prices_df(db, stock.id, limit=60)
        with pytest.raises(ValueError):
            run_backtest(db, stock, prices, {})
    finally:
        db.close()


def test_legacy_runs_are_labelled():
    from app.api.routes_backtest import _label_of, _version_of

    assert _version_of({"strategy_version": STRATEGY_VERSION}) == STRATEGY_VERSION
    assert _version_of({}) == "legacy"
    assert _label_of("legacy") != _label_of(STRATEGY_VERSION)
    assert "قديمة" in _label_of("legacy")
