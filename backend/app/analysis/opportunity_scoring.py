"""Rule-based opportunity scoring (Phase 2.3, research-only).

A deterministic, fully documented score — not a probability and not a
recommendation. Weights are fixed constants tied to ``SCORING_VERSION`` and
were chosen before any outcome data existed; they must never be tuned on
historical results and then presented as evidence of success.

Every sub-score is a 0-100 research scale. ``risk_score`` is inverted for
readability: 100 means *lower* risk. The final Opportunity Score is a weighted
blend of five sub-scores using the horizon profile below.

Eligibility is separate from scoring: a stock can have a high raw score and
still be excluded because its data is stale, thin, or tainted by suspect
candles. Excluded rows keep their sub-scores for auditability but never enter
the ranking.
"""
from __future__ import annotations

from app.analysis.early_opportunity import HORIZONS
from app.models.entities import (
    CAL_MARKET_SUSPENSION,
    CAL_OFFICIAL_HOLIDAY,
    CAL_OFFICIAL_SESSION,
    SNAPSHOT_QUALITY_INVALID,
)

STRATEGY_VERSION = "v1"
SCORING_VERSION = "v1"

STRONG = "STRONG"
MODERATE = "MODERATE"
WEAK = "WEAK"
NONE = "NONE"

# Versioned horizon profiles. Turnover floors follow the existing platform
# policy (5M EGP/day) with a relaxed short horizon; freshness is in calendar
# days and is deliberately wider than the 4-day signal policy because a
# weekly horizon tolerates one missing session.
HORIZON_PROFILES = {
    5: {
        "label_ar": "أفق 5 جلسات",
        "weights": {"momentum": 35, "volume": 25, "trend": 15, "liquidity": 10, "risk": 15},
        "min_avg_turnover": 3_000_000.0,
        "max_stale_days": 5,
        "max_suspect_recent15": 1,
        "max_zero_volume_days_20": 2,
        "min_list_score": 60.0,
    },
    10: {
        "label_ar": "أفق 10 جلسات",
        "weights": {"momentum": 30, "volume": 20, "trend": 25, "liquidity": 10, "risk": 15},
        "min_avg_turnover": 5_000_000.0,
        "max_stale_days": 7,
        "max_suspect_recent15": 1,
        "max_zero_volume_days_20": 2,
        "min_list_score": 60.0,
    },
    20: {
        "label_ar": "أفق 20 جلسة",
        "weights": {"momentum": 20, "volume": 15, "trend": 35, "liquidity": 10, "risk": 20},
        "min_avg_turnover": 5_000_000.0,
        "max_stale_days": 10,
        "max_suspect_recent15": 2,
        "max_zero_volume_days_20": 3,
        "min_list_score": 60.0,
    },
}

CORE_FEATURES = (
    "rsi14",
    "macd_hist",
    "volume_ratio",
    "avg_turnover_20",
    "return_h_pct",
    "atr_pct",
    "invalidation_level",
)


def _clip(value: float) -> float:
    return max(0.0, min(100.0, float(value)))


def _lin(value, src_lo: float, src_hi: float, dst_lo: float, dst_hi: float) -> float | None:
    if value is None:
        return None
    if src_hi <= src_lo:
        return float(dst_lo)
    t = (float(value) - src_lo) / (src_hi - src_lo)
    t = max(0.0, min(1.0, t))
    return dst_lo + t * (dst_hi - dst_lo)


def _piece(value, points: list[tuple[float, float]]) -> float | None:
    if value is None:
        return None
    pts = sorted(points)
    if value <= pts[0][0]:
        return float(pts[0][1])
    if value >= pts[-1][0]:
        return float(pts[-1][1])
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= value <= x1:
            t = 0.0 if x1 == x0 else (float(value) - x0) / (x1 - x0)
            return y0 + t * (y1 - y0)
    return None


def _blend(parts: list[tuple[float | None, float]]) -> float | None:
    available = [(s, w) for s, w in parts if s is not None and w > 0]
    if not available:
        return None
    total = sum(w for _, w in available)
    return _clip(sum(s * w for s, w in available) / total)


def _momentum(f: dict) -> list[dict]:
    atr = f.get("atr14")
    hist_change = f.get("macd_hist_change_5")
    macd_norm = (hist_change / atr) if hist_change is not None and atr and atr > 0 else None
    turns = f.get("macd_hist_turns_up_10")
    turns_score = None if turns is None else ({0: 30.0, 1: 65.0, 2: 85.0}.get(int(turns), 95.0))
    return [
        {"code": "rsi_zone", "label_ar": "منطقة RSI", "weight": 20,
         "score": _piece(f.get("rsi14"), [(30, 35), (40, 45), (50, 55), (60, 72), (68, 82), (75, 85), (82, 55), (100, 35)])},
        {"code": "rsi_slope", "label_ar": "تحسّن RSI", "weight": 10,
         "score": _lin(f.get("rsi_slope_3"), -2.0, 2.0, 15.0, 85.0)},
        {"code": "macd_momentum", "label_ar": "زخم MACD", "weight": 20,
         "score": _lin(macd_norm, -0.6, 0.6, 10.0, 90.0)},
        {"code": "macd_turns", "label_ar": "انعطاف MACD صعودًا", "weight": 10,
         "score": turns_score},
        {"code": "return_h", "label_ar": "عائد الأفق", "weight": 20,
         "score": _piece(f.get("return_h_pct"), [(-10, 10), (-5, 25), (0, 50), (3, 65), (7, 80), (12, 92)])},
        {"code": "acceleration", "label_ar": "تسارع الزخم", "weight": 20,
         "score": _lin(f.get("momentum_acceleration_pct"), -5.0, 5.0, 10.0, 90.0)},
    ]


def _volume(f: dict) -> list[dict]:
    return [
        {"code": "volume_ratio", "label_ar": "نسبية الحجم", "weight": 35,
         "score": _piece(f.get("volume_ratio"), [(0.5, 25), (0.8, 40), (1.0, 50), (1.3, 62), (1.8, 78), (2.5, 90), (4.0, 95)])},
        {"code": "turnover_change", "label_ar": "اتجاه قيمة التداول", "weight": 25,
         "score": _piece(f.get("turnover_change_pct"), [(-50, 30), (0, 50), (50, 65), (100, 78), (200, 88)])},
        {"code": "up_volume", "label_ar": "حجم أيام الصعود", "weight": 25,
         "score": _piece(f.get("up_volume_share_20"), [(0.35, 30), (0.45, 45), (0.55, 60), (0.65, 75), (0.8, 88)])},
        {"code": "volume_regularity", "label_ar": "انتظام الحجم", "weight": 15,
         "score": _lin(f.get("nonzero_volume_ratio_20"), 0.85, 1.0, 40.0, 100.0)},
    ]


def _trend(f: dict) -> list[dict]:
    stack = f.get("ema_stack_bullish")
    breakout = f.get("early_breakout")
    if breakout is True:
        breakout_score = 92.0
    else:
        breakout_score = _piece(f.get("distance_to_breakout_pct"), [(-5, 92), (0, 85), (2, 75), (5, 60), (10, 45), (25, 25)])
    return [
        {"code": "ema_stack", "label_ar": "ترتيب المتوسطات", "weight": 20,
         "score": None if stack is None else (90.0 if stack else 30.0)},
        {"code": "golden_cross", "label_ar": "تقاطع صاعد حديث", "weight": 10,
         "score": None if f.get("golden_cross_recent") is None else (90.0 if f.get("golden_cross_recent") else 45.0)},
        {"code": "trend_quality", "label_ar": "جودة الاتجاه", "weight": 25,
         "score": _lin(f.get("trend_quality_20"), 0.0, 1.0, 10.0, 95.0)},
        {"code": "sma50_slope", "label_ar": "ميل المتوسط 50", "weight": 15,
         "score": _lin(f.get("sma50_slope"), -0.05, 0.05, 10.0, 90.0)},
        {"code": "higher_lows", "label_ar": "قيعان صاعدة", "weight": 15,
         "score": None if f.get("higher_lows") is None else (90.0 if f.get("higher_lows") else 35.0)},
        {"code": "breakout_state", "label_ar": "قرب مستوى الاختراق", "weight": 15,
         "score": breakout_score},
    ]


def _liquidity(f: dict) -> list[dict]:
    return [
        {"code": "turnover_level", "label_ar": "مستوى قيمة التداول", "weight": 50,
         "score": _piece(f.get("avg_turnover_20"), [(3e6, 40), (5e6, 55), (10e6, 70), (25e6, 85), (50e6, 95), (200e6, 100)])},
        {"code": "turnover_stability", "label_ar": "استقرار قيمة التداول", "weight": 30,
         "score": _piece(f.get("turnover_cv_20"), [(0.3, 95), (0.6, 80), (1.0, 60), (1.5, 40), (2.5, 20)])},
        {"code": "session_regularity", "label_ar": "انتظام الجلسات", "weight": 20,
         "score": _lin(f.get("nonzero_volume_ratio_20"), 0.85, 1.0, 40.0, 100.0)},
    ]


def _risk(f: dict) -> list[dict]:
    suspects = f.get("suspect_bars_recent15")
    suspect_score = None if suspects is None else {0: 100.0, 1: 55.0, 2: 25.0}.get(int(suspects), 5.0)
    return [
        {"code": "atr_level", "label_ar": "مستوى التقلب", "weight": 30,
         "score": _piece(f.get("atr_pct"), [(1, 92), (2, 80), (3, 68), (4.5, 52), (6, 38), (9, 18), (15, 5)])},
        {"code": "atr_regime", "label_ar": "نظام التقلب", "weight": 20,
         "score": _piece(f.get("atr_pct_ratio_60"), [(0.6, 90), (0.9, 75), (1.2, 60), (1.6, 40), (2.2, 20)])},
        {"code": "suspect", "label_ar": "التعرض لشموع مشتبهة", "weight": 20, "score": suspect_score},
        {"code": "staleness", "label_ar": "حداثة البيانات", "weight": 15,
         "score": _piece(f.get("stale_days"), [(0, 100), (3, 85), (5, 70), (10, 45), (20, 20)])},
        {"code": "invalidation_distance", "label_ar": "مسافة مستوى الإبطال", "weight": 15,
         "score": _piece(f.get("distance_to_invalidation_atr"), [(0.2, 30), (0.5, 50), (1.0, 70), (1.5, 85), (2.5, 95)])},
    ]


def _strength(score: float | None) -> str:
    if score is None:
        return NONE
    if score >= 70:
        return STRONG
    if score >= 60:
        return MODERATE
    if score >= 50:
        return WEAK
    return NONE


def _exclusion(code: str, reason_ar: str) -> dict:
    return {"code": code, "reason_ar": reason_ar}


def _eligibility(
    payload: dict,
    profile: dict,
    *,
    calendar_status: str,
    snapshot_quality: str,
    snapshot_available: bool,
) -> list[dict]:
    features = payload["features"]
    reasons: list[dict] = []
    if not snapshot_available:
        reasons.append(_exclusion("snapshot_unavailable", "تعذّر تثبيت Feature Snapshot لهذه الجلسة."))
    elif snapshot_quality == SNAPSHOT_QUALITY_INVALID:
        reasons.append(_exclusion("invalid_quality", "جودة الميزات غير كافية (INVALID)؛ لا تُرشَّح الفرصة."))

    if calendar_status in (CAL_OFFICIAL_HOLIDAY, CAL_MARKET_SUSPENSION):
        reasons.append(_exclusion("calendar_not_session", "التقويم يصف تاريخ الجلسة كعطلة أو إيقاف تداول."))

    stale = features.get("stale_days")
    if stale is None or stale > profile["max_stale_days"]:
        reasons.append(
            _exclusion("stale_data", f"آخر جلسة نهائية أقدم من {profile['max_stale_days']} يومًا لهذا الأفق.")
        )

    turnover = features.get("avg_turnover_20")
    if turnover is None or turnover < profile["min_avg_turnover"]:
        reasons.append(
            _exclusion(
                "low_liquidity",
                f"متوسط قيمة التداول أقل من {profile['min_avg_turnover'] / 1e6:.1f} مليون ج.م لهذا الأفق.",
            )
        )

    zero_days = features.get("zero_volume_days_20")
    if zero_days is not None and zero_days > profile["max_zero_volume_days_20"]:
        reasons.append(
            _exclusion("irregular_trading", "جلسات بلا تداول متكررة خلال آخر 20 جلسة تمنع قياس السيولة بثقة.")
        )

    suspects = features.get("suspect_bars_recent15")
    if suspects is not None and suspects > profile["max_suspect_recent15"]:
        reasons.append(
            _exclusion("suspect_exposure", "تأثر جوهري بشموع مشتبهة خلال آخر 15 جلسة.")
        )

    jumps = features.get("suspect_jumps_recent20")
    if jumps is not None and jumps >= 1:
        reasons.append(
            _exclusion("suspect_close_jump", "قفزة إغلاق مشتبهة خلال آخر 20 جلسة تستوجب الاستبعاد.")
        )

    missing = [name for name in CORE_FEATURES if features.get(name) is None]
    if missing:
        reasons.append(
            _exclusion("missing_core_feature", "تعذّر حساب عناصر أساسية من ميزات الفرصة: " + ", ".join(missing))
        )
    return reasons


def score_opportunity(
    payload: dict,
    *,
    horizon: int,
    calendar_status: str,
    snapshot_quality: str,
    snapshot_available: bool = True,
) -> dict:
    """Score one horizon payload and decide eligibility.

    ``payload`` is the output of
    :func:`app.analysis.early_opportunity.compute_opportunity_features`.
    """
    if horizon not in HORIZONS:
        raise ValueError(f"Unsupported horizon: {horizon}")
    profile = HORIZON_PROFILES[horizon]
    features = payload["features"]
    weights = profile["weights"]

    groups = {
        "momentum": _momentum(features),
        "volume": _volume(features),
        "trend": _trend(features),
        "liquidity": _liquidity(features),
        "risk": _risk(features),
    }
    group_scores = {
        name: _blend([(c["score"], c["weight"]) for c in components])
        for name, components in groups.items()
    }

    reasons = _eligibility(
        payload,
        profile,
        calendar_status=calendar_status,
        snapshot_quality=snapshot_quality,
        snapshot_available=snapshot_available,
    )
    if any(s is None for s in group_scores.values()):
        reasons.append(_exclusion("missing_core_feature", "تعذّر حساب أحد المكونات الخمسة للدرجة بثقة."))
    seen_codes: set[str] = set()
    deduped = []
    for reason in reasons:
        if reason["code"] in seen_codes:
            continue
        seen_codes.add(reason["code"])
        deduped.append(reason)
    reasons = deduped
    eligible = not reasons

    opportunity = None
    if all(s is not None for s in group_scores.values()):
        opportunity = round(
            sum(group_scores[name] * weights[name] / 100.0 for name in group_scores), 1
        )
    listed = bool(eligible and opportunity is not None and opportunity >= profile["min_list_score"])

    contributing: list[dict] = []
    warnings: list[dict] = []
    for name, components in groups.items():
        group_weight = weights[name] / 100.0
        for component in components:
            if component["score"] is None:
                continue
            points = (component["score"] - 50.0) * group_weight * component["weight"] / 100.0
            entry = {
                "code": component["code"],
                "group": name,
                "label_ar": component["label_ar"],
                "score": round(component["score"], 1),
                "points": round(points, 2),
            }
            if component["score"] >= 60 and points > 0:
                contributing.append(entry)
            elif component["score"] <= 40:
                warnings.append({**entry, "detail_ar": f"درجة المكوّن {component['score']:.0f}/100."})
    contributing.sort(key=lambda e: e["points"], reverse=True)
    warnings.sort(key=lambda e: e["points"])

    name_by_code = {
        c["code"]: c["label_ar"] for components in groups.values() for c in components
    }
    extra_warnings: list[dict] = []
    if (features.get("range_position") or 0) >= 0.9:
        extra_warnings.append({
            "code": "near_resistance", "group": "structure", "label_ar": "القرب من المقاومة",
            "detail_ar": "السعر قريب من أعلى نطاق 60 جلسة؛ قد يعمل هذا النطاق كمقاومة.",
        })
    if (features.get("volume_ratio") or 0) >= 2.0:
        extra_warnings.append({
            "code": "unusual_volume", "group": "volume", "label_ar": "نشاط حجم غير معتاد",
            "detail_ar": "ارتفاع الحجم وصف للبيانات وليس دليلًا على تجميع مؤسسي.",
        })
    if (features.get("atr_pct_ratio_60") or 0) >= 1.5:
        extra_warnings.append({
            "code": "volatility_expansion", "group": "risk", "label_ar": "توسّع التقلب",
            "detail_ar": "التقلب الحالي أعلى بوضوح من وسيط آخر 60 جلسة.",
        })
    if features.get("distance_to_invalidation_atr") is not None and features["distance_to_invalidation_atr"] < 0.5:
        extra_warnings.append({
            "code": "tight_invalidation", "group": "risk", "label_ar": "مستوى إبطال قريب",
            "detail_ar": "المسافة إلى مستوى الإبطال أقل من نصف ATR.",
        })
    if (features.get("suspect_bars_recent15") or 0) > 0 or (features.get("suspect_jumps_recent20") or 0) > 0:
        extra_warnings.append({
            "code": "suspect_note", "group": "risk", "label_ar": "شموع مشتبهة حديثة",
            "detail_ar": "توجد شموع مشتبهة في النافذة القريبة؛ خُفّضت جودة القياس.",
        })
    if not payload["unavailable"].get("relative_strength_h_pct", {}).get("available", True):
        extra_warnings.append({
            "code": "relative_strength_unavailable", "group": "momentum",
            "label_ar": "القوة النسبية غير متاحة",
            "detail_ar": payload["unavailable"]["relative_strength_h_pct"]["reason_ar"],
        })
    if calendar_status != CAL_OFFICIAL_SESSION:
        extra_warnings.append({
            "code": "calendar_not_official", "group": "data",
            "label_ar": "الجلسة غير مصنفة رسميًا",
            "detail_ar": "التقويم الرسمي غير متاح لهذا التاريخ؛ الجلسة نهائية لكنها ليست جلسة موثقة رسميًا.",
        })
    if snapshot_quality != "OK":
        extra_warnings.append({
            "code": "quality_degraded", "group": "data", "label_ar": "جودة بيانات منخفضة",
            "detail_ar": "جودة بيانات الجلسة DEGRADED وليست INVALID؛ راجع ملاحظات الميزات.",
        })

    warning_factors = (warnings[:4] + extra_warnings)[:8]

    invalidation: list[dict] = []
    invalidation_level = features.get("invalidation_level")
    if invalidation_level is not None:
        invalidation.append({
            "code": "close_below_invalidation",
            "level": round(float(invalidation_level), 4),
            "detail_ar": f"إغلاق نهائي دون {float(invalidation_level):.2f} يلغي سيناريو الصعود البحثي.",
        })
    low_60 = features.get("low_60")
    if low_60 is not None:
        invalidation.append({
            "code": "close_below_60_low",
            "level": round(float(low_60), 4),
            "detail_ar": f"كسر أدنى مستوى خلال 60 جلسة ({float(low_60):.2f}) يضعف البنية السعرية.",
        })
    invalidation.append({
        "code": "new_suspect_bar",
        "detail_ar": "ظهور شمعة مشتبهة جديدة خلال آخر 15 جلسة يستوجب إعادة التقييم قبل أي قرار.",
    })
    invalidation.append({
        "code": "liquidity_below_floor",
        "level": profile["min_avg_turnover"],
        "detail_ar": (
            f"انخفاض متوسط قيمة التداول دون {profile['min_avg_turnover'] / 1e6:.1f} مليون ج.م "
            "يُخرج السهم من الأهلية لهذا الأفق."
        ),
    })

    return {
        "strategy_version": STRATEGY_VERSION,
        "scoring_version": SCORING_VERSION,
        "horizon": horizon,
        "horizon_label_ar": profile["label_ar"],
        "eligible": eligible,
        "listed": listed,
        "exclusion_reasons": reasons,
        "scores": {
            "opportunity": opportunity,
            "momentum": None if group_scores["momentum"] is None else round(group_scores["momentum"], 1),
            "volume": None if group_scores["volume"] is None else round(group_scores["volume"], 1),
            "trend": None if group_scores["trend"] is None else round(group_scores["trend"], 1),
            "liquidity": None if group_scores["liquidity"] is None else round(group_scores["liquidity"], 1),
            "risk": None if group_scores["risk"] is None else round(group_scores["risk"], 1),
        },
        "signal_strength": _strength(opportunity),
        "data_quality_status": snapshot_quality,
        "contributing_factors": contributing[:6],
        "warning_factors": warning_factors,
        "invalidation_conditions": invalidation,
        "weights": weights,
        "component_labels_ar": name_by_code,
    }
