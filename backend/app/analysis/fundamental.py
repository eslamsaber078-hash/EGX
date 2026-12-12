from __future__ import annotations

from app.models.entities import Fundamental


def _score_pe(v: float | None) -> tuple[float | None, str]:
    if v is None or v <= 0:
        return None, "غير متاح"
    if v < 10:
        return 82, "تقييم منخفض مقارنة بالسوق"
    if v < 15:
        return 70, "تقييم معقول"
    if v < 20:
        return 56, "تقييم متوسط"
    if v < 30:
        return 40, "تقييم مرتفع نسبيًا"
    return 25, "تقييم مرتفع"


def _score_pb(v: float | None) -> tuple[float | None, str]:
    if v is None or v <= 0:
        return None, "غير متاح"
    if v < 1:
        return 80, "أقل من القيمة الدفترية"
    if v < 2:
        return 66, "قريب من القيمة الدفترية"
    if v < 3.5:
        return 50, "أعلى من القيمة الدفترية"
    return 32, "مضاعف مرتفع على القيمة الدفترية"


def _score_growth(v: float | None) -> tuple[float | None, str]:
    if v is None:
        return None, "غير متاح"
    pct = v * 100
    if pct > 20:
        return 82, f"نمو قوي {pct:.1f}%"
    if pct > 10:
        return 70, f"نمو جيد {pct:.1f}%"
    if pct > 0:
        return 56, f"نمو محدود {pct:.1f}%"
    return 30, f"تراجع {pct:.1f}%"


def _score_margin(v: float | None) -> tuple[float | None, str]:
    if v is None:
        return None, "غير متاح"
    pct = v * 100
    if pct > 25:
        return 80, f"هامش مرتفع {pct:.1f}%"
    if pct > 15:
        return 66, f"هامش جيد {pct:.1f}%"
    if pct > 5:
        return 52, f"هامش متوسط {pct:.1f}%"
    return 34, f"هامش ضعيف {pct:.1f}%"


def _score_debt(v: float | None) -> tuple[float | None, str]:
    if v is None:
        return None, "غير متاح"
    if v < 0.5:
        return 76, "مديونية منخفضة"
    if v < 1:
        return 62, "مديونية معقولة"
    if v < 1.5:
        return 46, "مديونية مرتفعة نسبيًا"
    return 26, "مديونية مرتفعة"


def _score_dividend(v: float | None) -> tuple[float | None, str]:
    if v is None:
        return None, "غير متاح"
    pct = v * 100
    if pct >= 5:
        return 74, f"عائد توزيعات {pct:.1f}%"
    if pct >= 2:
        return 60, f"عائد توزيعات {pct:.1f}%"
    if pct > 0:
        return 50, f"عائد توزيعات محدود {pct:.1f}%"
    return 44, "لا توجد توزيعات معلنة"


def analyze_fundamental(row: Fundamental | None) -> dict:
    if row is None:
        return {
            "score": None,
            "available": False,
            "metrics": [],
            "unavailable": ["لا توجد بيانات مالية متاحة لهذا السهم."],
            "period": None,
            "source": None,
        }

    specs = [
        ("pe", "مكرر الربحية P/E", row.pe, _score_pe, "×"),
        ("pb", "مكرر القيمة الدفترية P/B", row.pb, _score_pb, "×"),
        ("revenue_growth", "نمو الإيرادات", row.revenue_growth, _score_growth, "%"),
        ("net_income_growth", "نمو صافي الربح", row.net_income_growth, _score_growth, "%"),
        ("profit_margin", "هامش الربح", row.profit_margin, _score_margin, "%"),
        ("debt_to_equity", "المديونية/حقوق الملكية", row.debt_to_equity, _score_debt, "×"),
        ("dividend_yield", "عائد التوزيعات", row.dividend_yield, _score_dividend, "%"),
        ("eps", "ربحية السهم EPS", row.eps, lambda v: (None, "لا يدخل في التقييم") if v is not None else (None, "غير متاح"), "ج.م"),
    ]

    metrics = []
    scores: list[float] = []
    unavailable: list[str] = []
    for key, label, value, scorer, unit in specs:
        score, assessment = scorer(value)
        display = None
        if value is not None:
            display = round(value * 100, 2) if unit == "%" else round(value, 2)
        metrics.append(
            {
                "key": key,
                "label_ar": label,
                "value": display,
                "unit": unit,
                "score": score,
                "assessment_ar": assessment,
                "available": value is not None,
            }
        )
        if score is not None:
            scores.append(score)
        elif value is None:
            unavailable.append(label)

    score = round(sum(scores) / len(scores), 1) if scores else None
    if unavailable:
        note = "بعض المؤشرات المالية غير متاحة وتم استبعادها من التقييم: " + "، ".join(unavailable)
    else:
        note = "جميع المؤشرات المالية الأساسية متاحة."

    return {
        "score": score,
        "available": score is not None,
        "metrics": metrics,
        "unavailable": unavailable,
        "note_ar": note,
        "period": row.period,
        "as_of": row.as_of.isoformat() if row.as_of else None,
        "source": row.source,
        "is_demo": row.is_demo,
    }
