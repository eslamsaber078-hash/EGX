from __future__ import annotations

import pandas as pd

from app.analysis.indicators import compute_indicators, latest_snapshot


def _fmt(value: float | None, suffix: str = "", digits: int = 2) -> str:
    if value is None:
        return "غير متاح"
    return f"{value:,.{digits}f}{suffix}"


def analyze_technical(df: pd.DataFrame) -> dict:
    ind = compute_indicators(df)
    snap = latest_snapshot(df)
    close = snap["close"]
    ema20, ema50, ema200 = snap["ema20"], snap["ema50"], snap["ema200"]
    rsi = snap["rsi14"]
    hist = snap["macd_hist"]
    vol_ratio = snap["volume_ratio"]
    change = snap["change_pct"]
    components: list[dict] = []
    risks: list[str] = []

    # ---- trend -------------------------------------------------------------
    trend = "sideways"
    trend_ar = "عرضي"
    delta = 0.0
    if ema50 is not None and ema200 is not None:
        if close > ema50 > ema200:
            trend, trend_ar, delta = "up", "صاعد", 18.0
            if ema20 is not None and close > ema20 > ema50:
                delta += 4.0
                comp = "السعر فوق المتوسطات 20 و50 و200 بترتيب صاعد."
            else:
                comp = "السعر فوق المتوسطين 50 و200، وهو هيكل صاعد."
        elif close < ema50 < ema200:
            trend, trend_ar, delta = "down", "هابط", -18.0
            comp = "السعر أسفل المتوسطين 50 و200، وهو هيكل هابط."
        elif close > ema200:
            trend, trend_ar, delta = "sideways", "عرضي", 4.0
            comp = "السعر فوق المتوسط 200 لكن ترتيب المتوسطات غير صاعد بوضوح."
        else:
            trend, trend_ar, delta = "sideways", "عرضي", -4.0
            comp = "السعر أسفل المتوسط 200، والاتجاه يحتاج تأكيدًا."
    elif ema50 is not None:
        if close > ema50:
            trend, trend_ar, delta = "up", "صاعد", 10.0
            comp = "السعر فوق المتوسط 50 (تاريخ السهم أقصر من 200 يوم)."
        else:
            trend, trend_ar, delta = "down", "هابط", -10.0
            comp = "السعر أسفل المتوسط 50 (تاريخ السهم أقصر من 200 يوم)."
    else:
        comp = "لا توجد بيانات كافية لحساب المتوسطات الطويلة."
        risks.append("قلة البيانات التاريخية تقلل موثوقية الاتجاه.")
    components.append({"key": "trend", "label_ar": "الاتجاه العام", "delta": round(delta, 1), "explanation_ar": comp})

    # ---- MACD --------------------------------------------------------------
    delta = 0.0
    if hist is not None and snap["macd"] is not None:
        if hist > 0 and snap["macd"] > snap["macd_signal"]:
            delta = 12.0
            comp = "MACD فوق خط الإشارة، والزخم إيجابي."
        elif hist > 0:
            delta = 6.0
            comp = "هيستوجرام MACD موجب، لكن التقاطع لم يتأكد بعد."
        elif hist < 0:
            delta = -12.0
            comp = "MACD أسفل خط الإشارة، والزخم سلبي."
        else:
            comp = "MACD متعادل قرب خط الإشارة."
    else:
        comp = "MACD غير متاح بسبب قلة البيانات."
    components.append({"key": "macd", "label_ar": "زخم MACD", "delta": round(delta, 1), "explanation_ar": comp})

    # ---- RSI ---------------------------------------------------------------
    delta = 0.0
    if rsi is not None:
        if rsi > 78:
            delta = -8.0
            comp = f"مؤشر RSI عند {_fmt(rsi, '', 1)} (تشبع شرائي) واحتمال تصحيح مرتفع."
            risks.append("RSI في منطقة تشبع شرائي.")
        elif rsi > 65:
            if trend == "up":
                delta = 2.0
                comp = f"RSI عند {_fmt(rsi, '', 1)}؛ زخم قوي يدعم الاتجاه الصاعد."
            else:
                delta = -2.0
                comp = f"RSI عند {_fmt(rsi, '', 1)}؛ قوة نسبية دون تأكيد اتجاه صاعد."
        elif rsi >= 45:
            if trend == "up":
                delta = 8.0
                comp = f"RSI عند {_fmt(rsi, '', 1)}؛ زخم صحي داخل اتجاه صاعد."
            elif trend == "down":
                delta = -2.0
                comp = f"RSI عند {_fmt(rsi, '', 1)}؛ لا يعكس تحسنًا في اتجاه هابط."
            else:
                comp = f"RSI عند {_fmt(rsi, '', 1)}؛ زخم متوازن."
        elif rsi >= 30:
            if trend == "up":
                delta = 4.0
                comp = f"RSI عند {_fmt(rsi, '', 1)}؛ تصحيح داخل اتجاه صاعد."
            elif trend == "down":
                delta = -4.0
                comp = f"RSI عند {_fmt(rsi, '', 1)}؛ ضعف مستمر داخل اتجاه هابط."
            else:
                comp = f"RSI عند {_fmt(rsi, '', 1)}؛ ضعف نسبي بلا اتجاه واضح."
        else:
            if trend == "down":
                delta = -6.0
                comp = f"RSI عند {_fmt(rsi, '', 1)} (تشبع بيعي) لكن الاتجاه هابط؛ لا دليل على ارتداد."
                risks.append("تشبع بيعي داخل اتجاه هابط؛ قد يستمر الهبوط.")
            elif trend == "up":
                delta = 2.0
                comp = f"RSI عند {_fmt(rsi, '', 1)} (تشبع بيعي) داخل اتجاه صاعد؛ احتمال ارتداد."
            else:
                delta = 5.0
                comp = f"RSI عند {_fmt(rsi, '', 1)} (تشبع بيعي) وقد يبدأ ارتداد."
                risks.append("RSI في منطقة تشبع بيعي؛ الارتداد غير مضمون.")
    else:
        comp = "RSI غير متاح."
    components.append({"key": "rsi", "label_ar": "قوة RSI", "delta": round(delta, 1), "explanation_ar": comp})

    # ---- Bollinger ---------------------------------------------------------
    delta = 0.0
    if snap["bb_lower"] is not None and snap["bb_upper"] is not None:
        if close <= snap["bb_lower"]:
            if trend == "down":
                delta = -3.0
                comp = "السعر عند الحد السفلي لبولينجر داخل اتجاه هابط؛ قد يمتد الكسر."
                risks.append("كسر الحد السفلي لبولينجر داخل اتجاه هابط.")
            else:
                delta = 4.0
                comp = "السعر عند الحد السفلي لبولينجر مع اتجاه غير هابط؛ احتمال ارتداد."
        elif close >= snap["bb_upper"]:
            if trend == "up":
                delta = 2.0
                comp = "السعر يختبر الحد العلوي لبولينجر مع زخم صاعد."
            else:
                delta = -3.0
                comp = "السعر عند الحد العلوي لبولينجر دون زخم صاعد؛ التمدد قد يسبق تصحيحًا."
                risks.append("السعر عند الحد العلوي لبولينجر.")
        else:
            delta = 4.0 if trend != "down" else 1.0
            comp = "السعر داخل نطاق بولينجر بعيدًا عن الحدود المتطرفة."
    else:
        comp = "بولينجر غير متاح."
    components.append({"key": "bollinger", "label_ar": "نطاق بولينجر", "delta": round(delta, 1), "explanation_ar": comp})

    # ---- Volume ------------------------------------------------------------
    delta = 0.0
    if vol_ratio is not None:
        confirmed = change > 0
        if vol_ratio >= 1.5 and confirmed:
            delta = 8.0
            comp = f"حجم التداول {_fmt(vol_ratio, '×', 2)} من المتوسط مع ارتفاع السعر؛ تأكيد قوي."
        elif vol_ratio >= 1.2 and confirmed:
            delta = 4.0
            comp = f"حجم التداول أعلى من المتوسط ({_fmt(vol_ratio, '×', 2)}) مع صعود السعر."
        elif vol_ratio < 0.7:
            delta = -4.0
            comp = "حجم التداول منخفض؛ الحركة السعرية أقل موثوقية."
            risks.append("سيولة/حجم تداول ضعيف.")
        else:
            comp = f"حجم التداول قريب من المتوسط ({_fmt(vol_ratio, '×', 2)})."
    else:
        comp = "بيانات الحجم غير كافية."
    components.append({"key": "volume", "label_ar": "تأكيد الحجم", "delta": round(delta, 1), "explanation_ar": comp})

    # ---- Support / resistance ---------------------------------------------
    delta = 0.0
    support, resistance = snap["support"], snap["resistance"]
    if support and resistance and resistance > support:
        pos = (close - support) / (resistance - support)
        if pos >= 0.93:
            delta = -5.0
            comp = "السعر قريب من المقاومة؛ اختراقها يحتاج حجمًا قويًا."
            risks.append("مقاومة قريبة قد تحد من الصعود.")
        elif pos <= 0.2 and trend == "down":
            delta = -3.0
            comp = "السعر قريب من الدعم داخل اتجاه هابط؛ احتمال كسر الدعم."
            risks.append("اختبار دعم داخل اتجاه هابط.")
        elif pos <= 0.2:
            delta = 3.0
            comp = "السعر قريب من الدعم؛ المخاطرة إلى الربح أفضل نسبيًا."
        else:
            delta = 2.0 if trend != "down" else 0.0
            comp = "السعر داخل نطاق التداول بين الدعم والمقاومة."
    else:
        comp = "مستويات الدعم والمقاومة غير متاحة."
    components.append({"key": "levels", "label_ar": "الدعم والمقاومة", "delta": round(delta, 1), "explanation_ar": comp})

    score = float(max(0.0, min(96.0, 50.0 + sum(c["delta"] for c in components))))

    if trend == "up" and rsi and rsi > 70:
        risks.append("الاتجاه صاعد لكن السهم متمدّد؛ انتظر تصحيحًا قبل الدخول.")
    if snap["history_days"] < 200:
        risks.append("التاريخ المتاح أقل من 200 يوم؛ دقة المؤشرات الطويلة محدودة.")

    positives = [c["explanation_ar"] for c in components if c["delta"] > 0]
    negatives = [c["explanation_ar"] for c in components if c["delta"] < 0]
    summary = " ".join((positives or negatives)[:2]) if (positives or negatives) else "المؤشرات متعادلة."

    return {
        "score": round(score, 1),
        "trend": trend,
        "trend_ar": trend_ar,
        "components": components,
        "risks": risks,
        "summary_ar": summary,
        "indicators": snap,
        "history_days": snap["history_days"],
    }
