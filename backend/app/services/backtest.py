"""Historical simulation aligned with the live technical strategy.

Live signals combine technical, fundamental and news scores.  Historical
fundamental/news snapshots do not exist, so the backtest renormalises to the
technical component exactly as the live engine does when those inputs are
missing; current fundamentals/news are never injected into past decisions.
The technical score, conviction stretch, thresholds, liquidity gate, ATR plan
and risk sizing mirror the live engine.  Independent close verification
(TradingView) is not available historically and is reported as a limitation.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
from sqlalchemy.orm import Session

from app.analysis.indicators import compute_indicators
from app.models.entities import BacktestRun, Stock
from app.services.config_store import get_signal_config
from app.services.data_quality import clean_frame

STRATEGY_VERSION = "live-tech-v1"

DISCLAIMER = (
    "نتائج الاختبار التاريخي محاكاة على بيانات تاريخية ولا تضمن أي نتائج مستقبلية. "
    "لا تتضمن النتائج تنفيذ أوامر حقيقية."
)

LIMITATIONS = [
    "الدرجة التاريخية فنية فقط: لا تتوفر لقطات تاريخية للأساسيات والأخبار، ولم تُستخدم بيانات اليوم في قرارات الماضي.",
    "التحقق المستقل من الإغلاق (TradingView) غير متاح تاريخيًا؛ شرط المطابقة لا يُطبّق داخل الاختبار.",
    "الدخول يحدث على افتتاح الجلسة التالية للإشارة، مع رسوم 0.15% وانزلاق 0.05% لكل تنفيذ.",
    "حد الحداثة (عدد الأيام) لا ينطبق داخل الفترة التاريخية؛ جودة الصفوف تُفحص قبل الحساب.",
    "الصفوف المشتبهة (أثر تجزئة مختلط في الفتح/الإغلاق) تُستبعد نطاقات أعلى/أدنى سعر فيها من حساب ATR والدعوم والمقاومات، بينما يظل مدى الإغلاق إلى الإغلاق السابق ضمن المدى الحقيقي (TR) بقصد؛ ويُحتفظ بالسعر الأصلي كما هو.",
]


def technical_scores(ind: pd.DataFrame) -> pd.Series:
    """Vectorised replica of analyze_technical's component scoring (cap 96)."""
    close, ema20, ema50, ema200 = ind["close"], ind["ema20"], ind["ema50"], ind["ema200"]
    macd_line, macd_signal, macd_hist = ind["macd"], ind["macd_signal"], ind["macd_hist"]
    rsi = ind["rsi14"]
    bb_lower, bb_upper = ind["bb_lower"], ind["bb_upper"]
    vol_ratio = ind["volume_ratio"]
    change = close.pct_change()

    has_200 = ema200.notna()
    has_50 = ema50.notna()
    up_200 = has_200 & (close > ema50) & (ema50 > ema200)
    down_200 = has_200 & (close < ema50) & (ema50 < ema200)
    up_50 = ~has_200 & has_50 & (close > ema50)
    down_50 = ~has_200 & has_50 & (close < ema50)

    # Trend label and delta exactly as the live analyzer.
    trend = pd.Series("sideways", index=ind.index, dtype=object)
    trend[up_200 | up_50] = "up"
    trend[down_200 | down_50] = "down"
    trend_delta = pd.Series(0.0, index=ind.index)
    trend_delta[up_200] = 18.0
    trend_delta[up_200 & (ema20.notna()) & (close > ema20) & (ema20 > ema50)] = 22.0
    trend_delta[down_200] = -18.0
    trend_delta[has_200 & ~up_200 & ~down_200 & (close > ema200)] = 4.0
    trend_delta[has_200 & ~up_200 & ~down_200 & (close <= ema200)] = -4.0
    trend_delta[up_50] = 10.0
    trend_delta[down_50] = -10.0

    macd_delta = pd.Series(0.0, index=ind.index)
    macd_delta[(macd_hist > 0) & (macd_line > macd_signal)] = 12.0
    macd_delta[(macd_hist > 0) & ~(macd_line > macd_signal)] = 6.0
    macd_delta[macd_hist < 0] = -12.0

    up, down = trend == "up", trend == "down"
    rsi_delta = pd.Series(0.0, index=ind.index)
    rsi_delta[rsi > 78] = -8.0
    rsi_delta[(rsi > 65) & (rsi <= 78) & up] = 2.0
    rsi_delta[(rsi > 65) & (rsi <= 78) & ~up] = -2.0
    rsi_delta[(rsi >= 45) & (rsi <= 65) & up] = 8.0
    rsi_delta[(rsi >= 45) & (rsi <= 65) & down] = -2.0
    rsi_delta[(rsi >= 30) & (rsi < 45) & up] = 4.0
    rsi_delta[(rsi >= 30) & (rsi < 45) & down] = -4.0
    rsi_delta[(rsi < 30) & down] = -6.0
    rsi_delta[(rsi < 30) & up] = 2.0
    rsi_delta[(rsi < 30) & ~up & ~down] = 5.0

    bb_delta = pd.Series(0.0, index=ind.index)
    at_lower = close <= bb_lower
    at_upper = close >= bb_upper
    inside = ~at_lower & ~at_upper
    bb_delta[at_lower & down] = -3.0
    bb_delta[at_lower & ~down] = 4.0
    bb_delta[at_upper & up] = 2.0
    bb_delta[at_upper & ~up] = -3.0
    bb_delta[inside & ~down] = 4.0
    bb_delta[inside & down] = 1.0

    vol_delta = pd.Series(0.0, index=ind.index)
    confirmed = change > 0
    vol_delta[(vol_ratio >= 1.5) & confirmed] = 8.0
    vol_delta[(vol_ratio >= 1.2) & (vol_ratio < 1.5) & confirmed] = 4.0
    vol_delta[vol_ratio < 0.7] = -4.0

    support, resistance = ind["low_60"], ind["high_60"]
    span = (resistance - support).replace(0, np.nan)
    pos = (close - support) / span
    level_delta = pd.Series(0.0, index=ind.index)
    valid = span.notna() & (resistance > support)
    level_delta[valid & (pos >= 0.93)] = -5.0
    level_delta[valid & (pos <= 0.2) & down] = -3.0
    level_delta[valid & (pos <= 0.2) & ~down] = 3.0
    level_delta[valid & (pos > 0.2) & (pos < 0.93) & ~down] = 2.0

    total = 50.0 + trend_delta + macd_delta + rsi_delta + bb_delta + vol_delta + level_delta
    return total.clip(0.0, 96.0)


def total_scores(technical: pd.Series, stretch: float) -> pd.Series:
    """Apply the live conviction stretch and final cap (0-97)."""
    return (50.0 + (technical - 50.0) * stretch).clip(0.0, 97.0)


def daily_scores(ind: pd.DataFrame, stretch: float = 1.9) -> pd.Series:
    return total_scores(technical_scores(ind), stretch)


def _stats(trades: list[dict], curve: pd.Series, capital: float) -> dict:
    if not trades:
        return {
            "trades": 0,
            "win_rate": 0.0,
            "profit_factor": 0.0,
            "total_return_pct": 0.0,
            "avg_return_pct": 0.0,
            "avg_hold_days": 0.0,
            "max_drawdown_pct": 0.0,
            "gross_profit": 0.0,
            "gross_loss": 0.0,
        }
    pnls = [t["pnl"] for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    gross_profit = float(sum(wins))
    gross_loss = float(-sum(losses))
    peak = curve.cummax()
    dd = (curve / peak - 1) * 100 if len(curve) else pd.Series([0.0])
    return {
        "trades": len(trades),
        "win_rate": round(len(wins) / len(trades) * 100, 2),
        "profit_factor": round(gross_profit / gross_loss, 2) if gross_loss > 0 else None,
        "total_return_pct": round((curve.iloc[-1] / capital - 1) * 100, 2) if len(curve) else 0.0,
        "avg_return_pct": round(float(np.mean([t["return_pct"] for t in trades])), 2),
        "avg_hold_days": round(float(np.mean([t["hold_days"] for t in trades])), 1),
        "max_drawdown_pct": round(float(dd.min()), 2),
        "gross_profit": round(gross_profit, 2),
        "gross_loss": round(gross_loss, 2),
    }


def _simulate(
    df: pd.DataFrame,
    ind: pd.DataFrame,
    buy_signals: pd.Series,
    sell_signals: pd.Series,
    liquid: pd.Series,
    *,
    start_idx: int,
    end_idx: int,
    capital: float,
    stop_atr: float,
    target_atr: float,
    max_hold: int,
    fee_rate: float,
    slippage: float,
    risk_pct: float,
    max_weight: float,
    force_exit_idx: int | None = None,
) -> dict:
    cash = float(capital)
    qty = 0.0
    entry_price = 0.0
    entry_fee = 0.0
    entry_idx = 0
    stop = target = 0.0
    trades: list[dict] = []
    equity_values: list[float] = []
    equity_dates: list[str] = []

    def close_position(price: float, day_index: int, reason: str) -> None:
        nonlocal cash, qty
        proceeds = qty * price
        fee = proceeds * fee_rate
        cash += proceeds - fee
        pnl = (price - entry_price) * qty - entry_fee - fee
        cost = qty * entry_price + entry_fee
        trades.append(
            {
                "entry_date": str(df.iloc[entry_idx]["date"]),
                "exit_date": str(df.iloc[day_index]["date"]),
                "entry_price": round(entry_price, 2),
                "exit_price": round(price, 2),
                "quantity": int(qty),
                "pnl": round(float(pnl), 2),
                "return_pct": round(float(pnl / cost * 100), 2) if cost else 0.0,
                "hold_days": int(day_index - entry_idx),
                "exit_reason": reason,
            }
        )
        qty = 0.0

    for i in range(start_idx, end_idx + 1):
        day = df.iloc[i]
        close_i = float(day["close"])
        atr_i = ind.iloc[i]["atr14"]
        atr_i = float(atr_i) if not pd.isna(atr_i) else close_i * 0.02

        if qty > 0:
            open_i, high_i, low_i = float(day["open"]), float(day["high"]), float(day["low"])
            signal_exit = (
                i > entry_idx
                and bool(sell_signals.iat[i - 1])
                and bool(liquid.iat[i - 1])
            )
            exit_price = None
            reason = None
            if open_i <= stop:
                exit_price, reason = open_i * (1 - slippage), "وقف الخسارة (فتحة)"
            elif open_i >= target:
                exit_price, reason = open_i * (1 - slippage), "تحقيق الهدف (فتحة)"
            elif signal_exit:
                exit_price, reason = open_i * (1 - slippage), "إشارة خروج"
            elif low_i <= stop:
                exit_price, reason = stop * (1 - slippage), "وقف الخسارة"
            elif high_i >= target:
                exit_price, reason = target * (1 - slippage), "تحقيق الهدف"
            elif i - entry_idx >= max_hold:
                exit_price, reason = close_i * (1 - slippage), "انتهاء مدة الاحتفاظ"
            if exit_price is not None:
                close_position(exit_price, i, reason)

        if force_exit_idx is not None and i == force_exit_idx and qty > 0:
            close_position(close_i * (1 - slippage), i, "تصفية عند حد الفترتين")

        equity_values.append(cash + qty * close_i)
        equity_dates.append(str(day["date"]))

        # Decide tomorrow's entry only after today's equity is recorded.
        if qty == 0 and i < end_idx:
            if bool(buy_signals.iat[i]) and bool(liquid.iat[i]):
                next_open = float(df.iloc[i + 1]["open"]) * (1 + slippage)
                if next_open > 0:
                    candidate_stop = next_open - stop_atr * atr_i
                    risk_per_share = next_open - candidate_stop
                    risk_budget = cash * risk_pct / 100.0
                    qty_risk = int(risk_budget // risk_per_share) if risk_per_share > 0 else 0
                    qty_weight = int(cash * max_weight // next_open) if next_open > 0 else 0
                    qty_cash = int(cash * 0.995 // (next_open * (1 + fee_rate)))
                    shares = max(0, min(qty_risk, qty_weight, qty_cash))
                    if shares > 0:
                        cost = shares * next_open
                        fee = cost * fee_rate
                        cash -= cost + fee
                        qty = float(shares)
                        entry_price = next_open
                        entry_fee = fee
                        entry_idx = i + 1
                        stop = candidate_stop
                        target = next_open + target_atr * atr_i

    if qty > 0:
        last_index = end_idx
        last_close = float(df.iloc[last_index]["close"])
        close_position(last_close * (1 - slippage), last_index, "إغلاق نهاية الفترة")
        equity_values[-1] = cash

    return {
        "cash": cash,
        "trades": trades,
        "equity_values": equity_values,
        "equity_dates": equity_dates,
    }


def run_backtest(
    db: Session,
    stock: Stock,
    prices: pd.DataFrame,
    params: dict,
) -> BacktestRun:
    live = get_signal_config(db)
    capital = float(params.get("capital", 100_000))
    buy_th = float(params.get("buy_threshold", live["buy_threshold"]))
    sell_th = float(params.get("sell_threshold", live["sell_threshold"]))
    stretch = float(params.get("conviction_stretch", live["conviction_stretch"]))
    min_turnover = float(live["min_avg_turnover"])
    stop_atr = float(params.get("stop_atr", 2.0))
    target_atr = float(params.get("target_atr", 2.0))
    max_hold = int(params.get("max_hold_days", 20))
    fee_rate = float(params.get("fee_rate", 0.0015))
    slippage = float(params.get("slippage", 0.0005))
    risk_pct = float(params.get("risk_pct", 1.0))
    max_weight = float(params.get("max_weight", 0.20))
    split_date = params.get("split_date")

    cleaned, quality = clean_frame(prices)
    df = cleaned.reset_index(drop=True).copy()
    if len(df) < 120:
        raise ValueError("تحتاج 120 جلسة على الأقل لتشغيل اختبار تاريخي موثوق")
    if params.get("start_date"):
        df = df[pd.to_datetime(df["date"]) >= pd.Timestamp(params["start_date"])].reset_index(drop=True)
    if params.get("end_date"):
        df = df[pd.to_datetime(df["date"]) <= pd.Timestamp(params["end_date"])].reset_index(drop=True)
    if len(df) < 120:
        raise ValueError("الفترة المحددة قصيرة جدًا (الحد الأدنى 120 جلسة)")

    ind = compute_indicators(df)
    score = daily_scores(ind, stretch)
    close = ind["close"]
    turnover = ind["avg_volume20"] * close
    liquid = turnover >= min_turnover
    liquid = liquid.fillna(False)

    buy_signals = (score >= buy_th) & liquid
    sell_signals = (score <= sell_th) & liquid

    start_idx = 60
    end_idx = len(df) - 1
    run = _simulate(
        df,
        ind,
        buy_signals,
        sell_signals,
        liquid,
        start_idx=start_idx,
        end_idx=end_idx,
        capital=capital,
        stop_atr=stop_atr,
        target_atr=target_atr,
        max_hold=max_hold,
        fee_rate=fee_rate,
        slippage=slippage,
        risk_pct=risk_pct,
        max_weight=max_weight,
    )
    curve = pd.Series(run["equity_values"])
    stats = _stats(run["trades"], curve, capital)
    result = {
        "strategy_version": STRATEGY_VERSION,
        "stats": stats,
        "trades": run["trades"],
        "equity_curve": [
            {"date": d, "equity": round(v, 2)}
            for d, v in zip(run["equity_dates"], run["equity_values"])
        ],
        "disclaimer_ar": DISCLAIMER,
        "limitations_ar": LIMITATIONS,
        "technical_only": True,
        "composition": {"technical": 1.0, "fundamental": 0.0, "news": 0.0},
        "oos_enabled": False,
        "components_used": ["technical"],
        "components_missing": ["fundamental", "news", "verification"],
        "data_quality": {
            "rejected_rows": quality["rejected"],
            "repaired_envelope": quality["repaired_envelope"],
            "jumps": quality["jumps_count"],
            "suspect_rows": quality["suspect_rows"],
            "suspect_samples": quality["suspect_samples"],
        },
        "params": {
            "strategy_version": STRATEGY_VERSION,
            "split_date": None,
            "oos_enabled": False,
            "capital": capital,
            "buy_threshold": buy_th,
            "sell_threshold": sell_th,
            "conviction_stretch": stretch,
            "min_avg_turnover": min_turnover,
            "stop_atr": stop_atr,
            "target_atr": target_atr,
            "max_hold_days": max_hold,
            "fee_rate": fee_rate,
            "slippage": slippage,
            "risk_pct": risk_pct,
            "max_weight": max_weight,
            "start_date": str(df.iloc[0]["date"]),
            "end_date": str(df.iloc[-1]["date"]),
        },
    }

    if split_date:
        try:
            split = pd.Timestamp(split_date).date()
            dates = [pd.Timestamp(value).date() for value in df["date"]]
            if split <= dates[0] or split >= dates[-1]:
                raise ValueError("تاريخ التقسيم خارج نطاق البيانات")
            split_idx = max(i for i, value in enumerate(dates) if value <= split)

            linked = _simulate(
                df,
                ind,
                buy_signals,
                sell_signals,
                liquid,
                start_idx=start_idx,
                end_idx=end_idx,
                capital=capital,
                stop_atr=stop_atr,
                target_atr=target_atr,
                max_hold=max_hold,
                fee_rate=fee_rate,
                slippage=slippage,
                risk_pct=risk_pct,
                max_weight=max_weight,
                force_exit_idx=split_idx,
            )
            in_trades = [
                t for t in linked["trades"] if date.fromisoformat(t["exit_date"]) <= split
            ]
            in_curve = pd.Series(linked["equity_values"][: split_idx - start_idx + 1])

            out_run = _simulate(
                df,
                ind,
                buy_signals,
                sell_signals,
                liquid,
                start_idx=split_idx + 1,
                end_idx=end_idx,
                capital=capital,
                stop_atr=stop_atr,
                target_atr=target_atr,
                max_hold=max_hold,
                fee_rate=fee_rate,
                slippage=slippage,
                risk_pct=risk_pct,
                max_weight=max_weight,
            )
            out_curve = pd.Series(out_run["equity_values"])
            result["in_sample"] = _stats(in_trades, in_curve, capital)
            result["out_sample"] = _stats(out_run["trades"], out_curve, capital)
            result["in_sample"]["start_date"] = str(dates[0])
            result["in_sample"]["end_date"] = str(dates[split_idx])
            result["out_sample"]["start_date"] = str(dates[split_idx + 1])
            result["out_sample"]["end_date"] = str(dates[-1])
            result["out_sample"]["capital_reset_egp"] = round(capital, 2)
            result["out_sample_trades"] = out_run["trades"]
            result["split_date"] = str(split)
            result["oos_enabled"] = True
            result["params"]["split_date"] = str(split)
            result["params"]["oos_enabled"] = True
        except Exception:
            result["split_error"] = "تعذر تطبيق تقسيم فترات التدريب/الاختبار."

    row = BacktestRun(
        stock_id=stock.id,
        params=result["params"],
        stats=result["stats"],
        equity_curve=result["equity_curve"],
        trades=run["trades"],
        created_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    result["id"] = row.id
    result["symbol"] = stock.symbol
    result["name_ar"] = stock.name_ar
    result["created_at"] = row.created_at.isoformat()
    return result
