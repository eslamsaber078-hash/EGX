from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd

from app.analysis.fundamental import analyze_fundamental
from app.analysis.technical import analyze_technical
from app.models.entities import Fundamental, Stock

CAIRO = ZoneInfo("Africa/Cairo")


def _round(v: float | None, n: int = 2) -> float | None:
    return None if v is None else round(float(v), n)


def _freshness(last_date: date, max_stale_days: int) -> tuple[bool, str, int]:
    today = datetime.now(CAIRO).date()
    gap = max(0, (today - last_date).days)
    if gap <= max_stale_days:
        return True, f"حديثة — آخر جلسة {last_date.isoformat()} (منذ {gap} يوم)", gap
    return False, f"قديمة — آخر جلسة {last_date.isoformat()} (منذ {gap} يوم)", gap


def build_signal(
    stock: Stock,
    prices: pd.DataFrame,
    fundamental: Fundamental | None,
    news_score: float | None,
    news_briefs: list[dict],
    config: dict,
) -> dict | None:
    """Return a signal payload or None when data quality is insufficient."""
    if prices is None or len(prices) < 60:
        return None

    last_date = pd.Timestamp(prices.iloc[-1]["date"]).date()
    fresh, freshness_text, _ = _freshness(last_date, int(config["max_stale_days"]))
    if not fresh:
        return None

    tech = analyze_technical(prices)
    fund = analyze_fundamental(fundamental)
    ind = tech["indicators"]
    close = ind["close"]
    atr = ind["atr14"] or close * 0.02
    avg_volume = ind["avg_volume20"] or 0
    turnover = avg_volume * close
    liquid = turnover >= float(config["min_avg_turnover"])

    weights = {
        "technical": float(config["weight_technical"]),
        "fundamental": float(config["weight_fundamental"]),
        "news": float(config["weight_news"]),
    }
    parts: dict[str, float] = {"technical": tech["score"]}
    if fund["score"] is not None:
        parts["fundamental"] = fund["score"]
    if news_score is not None:
        parts["news"] = news_score
    active_w = sum(weights[k] for k in parts)
    blended = sum(parts[k] * weights[k] for k in parts) / active_w if active_w else 50.0
    # Sub-scores are centred on 50, so a weighted blend compresses conviction.
    # Stretch around neutral so strong setups reach actionable BUY/SELL bands.
    stretch = float(config.get("conviction_stretch", 1.0))
    total = round(max(0.0, min(97.0, 50.0 + (blended - 50.0) * stretch)), 1)

    buy_th = float(config["buy_threshold"])
    sell_th = float(config["sell_threshold"])
    if total >= buy_th:
        action = "BUY"
    elif total <= sell_th:
        action = "SELL"
    else:
        action = "HOLD"
    if not liquid and action != "HOLD":
        action = "HOLD"

    reasons: list[str] = []
    risks: list[str] = list(tech.get("risks", []))
    for comp in sorted(tech["components"], key=lambda c: abs(c["delta"]), reverse=True)[:3]:
        if (action == "BUY" and comp["delta"] > 0) or (action == "SELL" and comp["delta"] < 0):
            reasons.append(comp["explanation_ar"])
    if not reasons:
        reasons.append(tech["summary_ar"])
    if fund["score"] is not None:
        best = sorted(
            [m for m in fund["metrics"] if m["score"] is not None],
            key=lambda m: m["score"],
            reverse=(action != "SELL"),
        )[:2]
        for m in best:
            reasons.append(f"{m['label_ar']}: {m['assessment_ar']}.")
    if news_briefs:
        sentiment_ar = {"positive": "إيجابية", "negative": "سلبية", "neutral": "محايدة"}
        reasons.append(f"تحليل الأخبار: معنويات {sentiment_ar.get(news_briefs[0]['sentiment'], 'محايدة')} لأحدث خبر.")
    if not liquid:
        if avg_volume <= 0:
            risks.append("بيانات أحجام التداول غير متاحة من المصدر لهذا السهم؛ تعذّر التحقق من السيولة.")
        else:
            risks.append(
                f"متوسط قيمة التداول اليومي ({turnover/1e6:,.1f} مليون ج.م) أقل من الحد الأدنى "
                f"({float(config['min_avg_turnover'])/1e6:,.1f} مليون ج.م)."
            )
    if fund["score"] is None:
        risks.append("لا تتوفر بيانات مالية أساسية؛ التقييم اعتمد على التحليل الفني فقط.")

    entry_low = entry_high = stop = t1 = t2 = rr = None
    if action == "BUY":
        entry_low = close - 0.25 * atr
        entry_high = close + 0.35 * atr
        stop = close - 2.0 * atr
        t1 = close + 2.0 * atr
        t2 = close + 3.5 * atr
        mid = (entry_low + entry_high) / 2
        rr = (t1 - mid) / (mid - stop) if mid > stop else None
        risks.append("وقف الخسارة إرشادي؛ التزم بإدارة المخاطر ولا تخاطر بأكثر من 1-2% من رأس المال.")
    elif action == "SELL":
        entry_low = close - 0.35 * atr
        entry_high = close + 0.25 * atr
        stop = close + 2.0 * atr
        t1 = close - 2.0 * atr
        t2 = close - 3.5 * atr
        mid = (entry_low + entry_high) / 2
        rr = (mid - t1) / (stop - mid) if stop > mid else None
        risks.append("الإشارة البيعية تفيد بتقليل التعرض؛ لا تنفذ بيعًا قصيرًا إن لم يكن متاحًا في وسيطك.")

    return {
        "action": action,
        "total_score": total,
        "technical_score": tech["score"],
        "fundamental_score": fund["score"],
        "news_score": news_score,
        "price": close,
        "reasons": reasons[:5],
        "risks": warnings_dedup(risks)[:6],
        "entry_low": _round(entry_low),
        "entry_high": _round(entry_high),
        "stop_loss": _round(stop),
        "target1": _round(t1),
        "target2": _round(t2),
        "risk_reward": _round(rr, 2),
        "data_freshness": freshness_text,
        "trend": tech["trend"],
        "trend_ar": tech["trend_ar"],
        "technical": tech,
        "fundamental": fund,
        "news_briefs": news_briefs,
        "turnover": turnover,
        "liquid": liquid,
    }


def warnings_dedup(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out
