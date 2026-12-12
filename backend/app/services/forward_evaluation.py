"""Prospective forward evaluation of opportunity scores (Phase 2.4).

Research only: this module measures what happened *after* a persisted
opportunity score, never what should happen next. It never changes the Phase
2.3 scoring, never rebuilds past scores, and never emits probabilities,
expected returns or trade instructions.

Method (documented and fixed):
  * evaluation date T is the session of the persisted ``opportunity_scores``;
  * the session sequence is the distinct dates that actually have FINAL bars
    (an observed-session sequence, *not* an official exchange calendar);
  * entry = close of the first observed session strictly after T;
  * horizon N counts observed sessions after T, entry session = session 1,
    exit = close of the N-th observed session;
  * a missing or suspect entry/exit bar makes the row INVALID — no price is
    invented and no forward fill is applied;
  * rows stay PENDING until N observed sessions exist; once terminal they are
    never updated again.

The return uses the stored adjusted close (all historical rows are
LEGACY_ADJUSTED) and is *not* an executable portfolio return.
"""
from __future__ import annotations

import logging
import statistics
from datetime import date, datetime, timezone
from typing import Iterable

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.analysis.early_opportunity import HORIZONS
from app.analysis.opportunity_scoring import HORIZON_PROFILES, STRATEGY_VERSION
from app.models.entities import (
    CANDLE_FINAL,
    FORWARD_COMPLETED,
    FORWARD_INVALID,
    FORWARD_PENDING,
    FORWARD_QUALITY_GAPPED_WINDOW,
    FORWARD_QUALITY_OK,
    FORWARD_QUALITY_SUSPECT_WINDOW,
    IndexDaily,
    OpportunityForward,
    OpportunityScore,
    PriceDaily,
    Stock,
    utcnow,
)
from app.services.config_store import get_setting, set_setting
from app.services.data_quality import is_suspect_row

logger = logging.getLogger(__name__)

DISCLAIMER_AR = (
    "تقييم مستقبلي بحثي لعوائد ما بعد الدرجات المحفوظة. النتائج وصفية لعينة "
    "محدودة وليست توصيات استثمارية ولا احتمالات ربح، والعائد المحسوب من "
    "الإغلاق المعدّل ليس عائد محفظة قابلة للتنفيذ."
)

MIN_CORRELATION_SAMPLE = 30
MIN_GROUP_SAMPLE = 5
BENCHMARK_REASON_AR = (
    "مقارنة EGX30 غير متاحة: تاريخ المؤشر المخزّن غير كافٍ/غير موثوق، ولم تُخترع "
    "سلسلة مؤشر بديلة."
)
HISTORICAL_REASON_AR = (
    "التقييم التاريخي الاستكشافي غير متاح: لا توجد درجات محفوظة وقت حدوثها، "
    "ولا يُعاد بناء درجات الماضي من بيانات اليوم."
)

SCORE_BUCKETS = (
    (50.0, 60.0, "50–59.99"),
    (60.0, 70.0, "60–69.99"),
    (70.0, 80.0, "70–79.99"),
    (80.0, 90.0, "80–89.99"),
    (90.0, 100.0001, "90–100"),
)


def observed_sessions(db: Session) -> list[date]:
    """Dates that actually have at least one FINAL bar, ascending.

    This is an observed sequence, not an official trading calendar; dates
    classified UNKNOWN are not treated as official sessions.
    """
    return list(
        db.scalars(
            select(PriceDaily.date)
            .where(PriceDaily.status == CANDLE_FINAL)
            .distinct()
            .order_by(PriceDaily.date)
        ).all()
    )


def _rank_map(db: Session) -> dict[int, int]:
    """score id -> published rank, computed per (session, horizon)."""
    ranks: dict[int, int] = {}
    groups: dict[tuple[date, int], list[OpportunityScore]] = {}
    rows = db.scalars(
        select(OpportunityScore).where(
            OpportunityScore.listed.is_(True),
            OpportunityScore.strategy_version == STRATEGY_VERSION,
        )
    ).all()
    for row in rows:
        groups.setdefault((row.session_date, row.horizon), []).append(row)
    for group in groups.values():
        group.sort(key=lambda r: (-(r.opportunity_score or 0.0), r.symbol))
        for index, row in enumerate(group, start=1):
            ranks[row.id] = index
    return ranks


def ensure_tracking(
    db: Session,
    *,
    evaluation_date: date | None = None,
    horizons: tuple[int, ...] = HORIZONS,
    commit: bool = True,
) -> dict:
    """Create PENDING rows for persisted scores that have no forward row yet."""
    query = (
        select(OpportunityScore)
        .outerjoin(
            OpportunityForward,
            OpportunityForward.opportunity_score_id == OpportunityScore.id,
        )
        .where(
            OpportunityForward.id.is_(None),
            OpportunityScore.strategy_version == STRATEGY_VERSION,
            OpportunityScore.opportunity_score.is_not(None),
        )
    )
    if evaluation_date is not None:
        query = query.where(OpportunityScore.session_date == evaluation_date)
    scores = [row for row in db.scalars(query).all() if row.horizon in horizons]
    ranks = _rank_map(db)

    created = 0
    skipped_no_score = 0
    for score in scores:
        if score.opportunity_score is None:
            skipped_no_score += 1
            continue
        row = OpportunityForward(
            opportunity_score_id=score.id,
            stock_id=score.stock_id,
            symbol=score.symbol,
            evaluation_date=score.session_date,
            horizon=score.horizon,
            opportunity_score=float(score.opportunity_score),
            rank=ranks.get(score.id),
            eligible=bool(score.eligible),
            listed=bool(score.listed),
            strategy_version=score.strategy_version,
            scoring_version=score.scoring_version,
            feature_version=score.feature_version,
            snapshot_id=score.snapshot_id,
            calendar_status=score.calendar_status,
        )
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
        except IntegrityError:
            logger.info("Forward row already exists for score %s", score.id)
            continue
        created += 1
    if commit:
        try:
            db.commit()
        except Exception:
            db.rollback()
            raise
    return {
        "created": created,
        "skipped_without_score": skipped_no_score,
        "candidates": len(scores),
    }


def _final_bar(db: Session, stock_id: int, day: date) -> PriceDaily | None:
    return db.scalar(
        select(PriceDaily).where(
            PriceDaily.stock_id == stock_id,
            PriceDaily.date == day,
            PriceDaily.status == CANDLE_FINAL,
        )
    )


def _window_bars(db: Session, stock_id: int, start: date, end: date) -> list[PriceDaily]:
    return list(
        db.scalars(
            select(PriceDaily)
            .where(
                PriceDaily.stock_id == stock_id,
                PriceDaily.status == CANDLE_FINAL,
                PriceDaily.date >= start,
                PriceDaily.date <= end,
            )
            .order_by(PriceDaily.date)
        ).all()
    )


def _mark_invalid(row: OpportunityForward, reason_ar: str) -> None:
    row.outcome_status = FORWARD_INVALID
    row.reason_ar = reason_ar
    row.evaluated_at = utcnow()
    row.locked_at = utcnow()


def evaluate_pending(
    db: Session,
    *,
    sessions: Iterable[date] | None = None,
    commit: bool = True,
) -> dict:
    """Advance PENDING rows whose horizon can already be measured.

    ``sessions`` is an optional observed-session sequence used by tests; the
    production path derives it from stored FINAL dates. ``sessions_elapsed``
    tracks observed sessions inside the evaluation window ``[0, horizon]`` and
    never exceeds ``horizon``. Terminal rows (COMPLETED/INVALID or locked)
    are excluded from the query and never recalculated.
    """
    sequence = sorted(set(sessions)) if sessions is not None else observed_sessions(db)
    rows = db.scalars(
        select(OpportunityForward).where(
            OpportunityForward.outcome_status == FORWARD_PENDING,
            OpportunityForward.locked_at.is_(None),
        )
    ).all()
    summary = {"checked": len(rows), "waiting": 0, "completed": 0, "invalid": 0}
    for row in rows:
        future = [d for d in sequence if d > row.evaluation_date]
        row.sessions_elapsed = min(len(future), int(row.horizon))
        if len(future) < row.horizon:
            summary["waiting"] += 1
            continue

        window_dates = future[: row.horizon]
        entry_day, exit_day = window_dates[0], window_dates[-1]
        entry_bar = _final_bar(db, row.stock_id, entry_day)
        if entry_bar is None:
            _mark_invalid(
                row,
                f"لا توجد شمعة نهائية لسهم {row.symbol} في جلسة الدخول {entry_day.isoformat()}؛ لا يُختلق سعر.",
            )
            summary["invalid"] += 1
            continue
        exit_bar = _final_bar(db, row.stock_id, exit_day)
        if exit_bar is None:
            _mark_invalid(
                row,
                f"لا توجد شمعة نهائية لسهم {row.symbol} في جلسة الخروج {exit_day.isoformat()}.",
            )
            summary["invalid"] += 1
            continue

        entry_price = float(entry_bar.close)
        exit_price = float(exit_bar.close)
        if entry_price <= 0 or exit_price <= 0:
            _mark_invalid(row, "سعر إغلاق غير صالح في الدخول أو الخروج.")
            summary["invalid"] += 1
            continue
        if is_suspect_row(entry_bar.open, entry_bar.high, entry_bar.low, entry_bar.close):
            _mark_invalid(row, "شمعة الدخول مصنفة مشتبهة؛ لا يُحتسب عائد من شمعة غير موثوقة.")
            summary["invalid"] += 1
            continue
        if is_suspect_row(exit_bar.open, exit_bar.high, exit_bar.low, exit_bar.close):
            _mark_invalid(row, "شمعة الخروج مصنفة مشتبهة؛ لا يُحتسب عائد من شمعة غير موثوقة.")
            summary["invalid"] += 1
            continue

        bars = _window_bars(db, row.stock_id, entry_day, exit_day)
        bars_by_day = {bar.date: bar for bar in bars}
        missing = [d for d in window_dates if d not in bars_by_day]
        suspect_window = any(
            is_suspect_row(bar.open, bar.high, bar.low, bar.close) for bar in bars
        )

        row.entry_date = entry_day
        row.entry_price = round(entry_price, 6)
        row.exit_date = exit_day
        row.exit_price = round(exit_price, 6)
        row.forward_return_pct = round((exit_price / entry_price - 1.0) * 100.0, 4)
        if missing:
            row.data_quality = FORWARD_QUALITY_GAPPED_WINDOW
            row.max_adverse_pct = None
            row.max_favorable_pct = None
        elif suspect_window:
            row.data_quality = FORWARD_QUALITY_SUSPECT_WINDOW
            row.max_adverse_pct = None
            row.max_favorable_pct = None
        else:
            closes = [float(bar.close) for bar in bars]
            row.data_quality = FORWARD_QUALITY_OK
            row.max_adverse_pct = round((min(closes) / entry_price - 1.0) * 100.0, 4)
            row.max_favorable_pct = round((max(closes) / entry_price - 1.0) * 100.0, 4)
        row.outcome_status = FORWARD_COMPLETED
        row.reason_ar = ""
        row.evaluated_at = utcnow()
        row.locked_at = utcnow()
        summary["completed"] += 1

    if commit:
        try:
            db.commit()
        except Exception:
            db.rollback()
            raise
    return summary


def run_forward_evaluation(db: Session) -> dict:
    """Idempotent pipeline step: create missing rows and advance due ones."""
    started = datetime.now(timezone.utc)
    try:
        created = ensure_tracking(db)
        evaluated = evaluate_pending(db)
        status = _counts(db)
        summary = {
            "available": True,
            "started_at": started.isoformat(),
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "tracking": created,
            "evaluation": evaluated,
            "counts": status,
        }
        set_setting(db, "forward_last_run", summary)
        return summary
    except Exception:
        db.rollback()
        raise


# ---------------------------------------------------------------------------
# Reporting


def _round(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(float(value), digits)


def _metrics(rows: list[OpportunityForward]) -> dict:
    values = [row.forward_return_pct for row in rows if row.forward_return_pct is not None]
    sample = len(values)
    if sample == 0:
        return {
            "sample_size": 0,
            "average_pct": None,
            "median_pct": None,
            "positive_rate_pct": None,
            "low_sample": True,
        }
    return {
        "sample_size": sample,
        "average_pct": _round(statistics.fmean(values)),
        "median_pct": _round(statistics.median(values)),
        "positive_rate_pct": _round(sum(1 for v in values if v > 0) / sample * 100.0, 2),
        "low_sample": sample < MIN_GROUP_SAMPLE,
    }


def _mae_metrics(rows: list[OpportunityForward]) -> dict:
    values = [row.max_adverse_pct for row in rows if row.max_adverse_pct is not None]
    if not values:
        return {"sample_size": 0, "average_pct": None, "median_pct": None}
    return {
        "sample_size": len(values),
        "average_pct": _round(statistics.fmean(values)),
        "median_pct": _round(statistics.median(values)),
    }


def _average_ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        average = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = average
        i = j + 1
    return ranks


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 2:
        return None
    mean_x = statistics.fmean(xs)
    mean_y = statistics.fmean(ys)
    dx = [x - mean_x for x in xs]
    dy = [y - mean_y for y in ys]
    denom = (sum(v * v for v in dx) ** 0.5) * (sum(v * v for v in dy) ** 0.5)
    if denom == 0:
        return None
    return sum(a * b for a, b in zip(dx, dy)) / denom


def spearman(rows: list[OpportunityForward]) -> dict:
    """Tie-aware Spearman correlation, withheld below the sample threshold."""
    pairs = [
        (float(row.opportunity_score), float(row.forward_return_pct))
        for row in rows
        if row.opportunity_score is not None and row.forward_return_pct is not None
    ]
    n = len(pairs)
    if n < MIN_CORRELATION_SAMPLE:
        return {
            "available": False,
            "sample_size": n,
            "min_sample": MIN_CORRELATION_SAMPLE,
            "reason_ar": (
                f"عدد العينات المكتملة {n} أقل من الحد الأدنى {MIN_CORRELATION_SAMPLE}؛ "
                "لا يُحسب ارتباط الرتب."
            ),
        }
    rho = _pearson(_average_ranks([p[0] for p in pairs]), _average_ranks([p[1] for p in pairs]))
    if rho is None:
        return {
            "available": False,
            "sample_size": n,
            "min_sample": MIN_CORRELATION_SAMPLE,
            "reason_ar": "لا يوجد تباين كافٍ في الدرجات أو العوائد لحساب الارتباط.",
        }
    return {
        "available": True,
        "rho": round(rho, 4),
        "sample_size": n,
        "min_sample": MIN_CORRELATION_SAMPLE,
        "interpretation_ar": (
            "ارتباط رتب وصفي لعينة واحدة؛ لا يثبت علاقة سببية ولا يكفي للحكم على "
            "فاعلية الترتيب."
        ),
    }


def _bucket_report(rows: list[OpportunityForward]) -> list[dict]:
    buckets = []
    for low, high, label in SCORE_BUCKETS:
        subset = [
            row
            for row in rows
            if row.opportunity_score is not None and low <= (row.opportunity_score or 0) < high
        ]
        metrics = _metrics(subset)
        buckets.append({"label": label, "low": low, "high": high, **metrics})
    return buckets


def _group_report(key: str, label_ar: str, rows: list[OpportunityForward]) -> dict:
    return {"key": key, "label_ar": label_ar, **_metrics(rows)}


def _forward_rows(db: Session, horizon: int) -> list[OpportunityForward]:
    return list(
        db.scalars(
            select(OpportunityForward)
            .where(
                OpportunityForward.horizon == horizon,
                OpportunityForward.strategy_version == STRATEGY_VERSION,
            )
            .order_by(OpportunityForward.evaluation_date, OpportunityForward.symbol)
        ).all()
    )


def _counts(db: Session) -> dict:
    rows = db.execute(
        select(
            OpportunityForward.horizon,
            OpportunityForward.outcome_status,
            func.count(OpportunityForward.id),
        ).group_by(OpportunityForward.horizon, OpportunityForward.outcome_status)
    ).all()
    per_horizon: dict[str, dict[str, int]] = {
        str(horizon): {"tracked": 0, "pending": 0, "completed": 0, "invalid": 0}
        for horizon in HORIZONS
    }
    for horizon, status, count in rows:
        bucket = per_horizon.setdefault(
            str(horizon), {"tracked": 0, "pending": 0, "completed": 0, "invalid": 0}
        )
        bucket["tracked"] += int(count)
        if status == FORWARD_PENDING:
            bucket["pending"] += int(count)
        elif status == FORWARD_COMPLETED:
            bucket["completed"] += int(count)
        elif status == FORWARD_INVALID:
            bucket["invalid"] += int(count)
    return per_horizon


def forward_report(db: Session, horizon: int) -> dict:
    """Independent report for one horizon; deterministic for fixed data."""
    rows = _forward_rows(db, horizon)
    completed = [row for row in rows if row.outcome_status == FORWARD_COMPLETED]
    pending = [row for row in rows if row.outcome_status == FORWARD_PENDING]
    invalid = [row for row in rows if row.outcome_status == FORWARD_INVALID]

    eligible_completed = [
        row for row in completed if row.eligible and row.opportunity_score is not None
    ]
    listed_completed = [
        row for row in eligible_completed if row.listed and row.rank is not None
    ]
    below_min = [
        row
        for row in eligible_completed
        if not row.listed
        and row.opportunity_score is not None
        and row.opportunity_score < HORIZON_PROFILES[horizon]["min_list_score"]
    ]

    top_groups = []
    for size in (5, 10, 20):
        subset = [row for row in listed_completed if (row.rank or 0) <= size]
        group = _group_report(f"top{size}", f"أعلى {size}", subset)
        group["expected_size"] = size
        group["missing_completed"] = max(0, min(size, len(listed_completed)) - len(subset))
        top_groups.append(group)

    latest_evaluation = max((row.evaluation_date for row in rows), default=None)
    last_calculated = max(
        (row.evaluated_at or row.created_at for row in rows),
        default=None,
    )
    tracked_stocks = {row.symbol for row in rows}
    completed_stocks = {row.symbol for row in completed}
    index_rows = db.scalar(select(func.count(IndexDaily.id))) or 0

    reasons = {}
    for row in invalid:
        reasons[row.reason_ar] = reasons.get(row.reason_ar, 0) + 1
    quality_counts: dict[str, int] = {}
    for row in completed:
        quality_counts[row.data_quality or "UNKNOWN"] = (
            quality_counts.get(row.data_quality or "UNKNOWN", 0) + 1
        )

    return {
        "available": bool(rows),
        "horizon": horizon,
        "horizon_label_ar": HORIZON_PROFILES[horizon]["label_ar"],
        "strategy_version": STRATEGY_VERSION,
        "mode": "PROSPECTIVE",
        "disclaimer_ar": DISCLAIMER_AR,
        "latest_evaluation_date": latest_evaluation.isoformat() if latest_evaluation else None,
        "last_calculated_at": last_calculated.isoformat() if last_calculated else None,
        "counts": {
            "tracked": len(rows),
            "completed": len(completed),
            "pending": len(pending),
            "invalid": len(invalid),
            "completion_rate_pct": _round(len(completed) / len(rows) * 100.0, 2) if rows else None,
            "invalid_rate_pct": _round(len(invalid) / len(rows) * 100.0, 2) if rows else None,
            "tracked_stocks": len(tracked_stocks),
            "completed_stocks": len(completed_stocks),
        },
        "overall": _metrics(eligible_completed),
        "top_groups": top_groups,
        "comparisons": [
            _group_report("eligible", "جميع الأسهم المؤهلة المكتملة", eligible_completed),
            _group_report("below_min", "مؤهلة دون حد العرض (60)", below_min),
        ],
        "buckets": _bucket_report(eligible_completed),
        "correlation": spearman(eligible_completed),
        "mae": _mae_metrics(eligible_completed),
        "quality": {
            "completed_quality_counts": quality_counts,
            "invalid_reasons": [
                {"reason_ar": reason, "count": count}
                for reason, count in sorted(reasons.items(), key=lambda kv: -kv[1])
            ],
            "adjusted_price_note_ar": (
                "العائد محسوب من إغلاق معدّل (LEGACY_ADJUSTED) ولا يعالج كل أحداث "
                "الشركات أو التوزيعات بشكل موثوق."
            ),
            "observed_sessions_note_ar": (
                "سلسلة الجلسات مبنية على تواريخ بها شموع FINAL فعلية وليست تقويمًا "
                "رسميًا؛ الجلسات UNKNOWN لا تُعد جلسات رسمية."
            ),
            "sample_note_ar": (
                "النتائج ذات العينات الصغيرة ليست دليلًا إحصائيًا، ولا تُعرض "
                "ارتباطات دون الحد الأدنى."
            ),
        },
        "benchmark": {
            "available": False,
            "index_rows": index_rows,
            "reason_ar": BENCHMARK_REASON_AR,
        },
        "historical_exploratory": {
            "available": False,
            "reason_ar": HISTORICAL_REASON_AR,
        },
        "prospective_started_at": min(
            (row.created_at for row in rows), default=None
        ).isoformat()
        if rows
        else None,
    }


def status_payload(db: Session) -> dict:
    counts = _counts(db)
    sessions = observed_sessions(db)
    latest_session = sessions[-1] if sessions else None
    score_sessions = db.scalars(
        select(OpportunityScore.session_date).distinct().order_by(OpportunityScore.session_date)
    ).all()
    latest_eval = max(score_sessions) if score_sessions else None
    after_latest = (
        [d for d in sessions if d > latest_eval] if latest_eval is not None else []
    )
    last_run = get_setting(db, "forward_last_run", {})
    return {
        "available": bool(score_sessions),
        "mode": "PROSPECTIVE",
        "counts": counts,
        "observed_sessions_total": len(sessions),
        "latest_observed_session": latest_session.isoformat() if latest_session else None,
        "latest_evaluation_date": latest_eval.isoformat() if latest_eval else None,
        "sessions_after_latest_evaluation": len(after_latest),
        "entry_available": bool(after_latest),
        "last_run": last_run or None,
        "disclaimer_ar": DISCLAIMER_AR,
        "historical_exploratory": {
            "available": False,
            "reason_ar": HISTORICAL_REASON_AR,
        },
    }


def ranking_payload(
    db: Session,
    horizon: int,
    *,
    evaluation_date: date | None = None,
    limit: int = 100,
) -> dict:
    """Published prospective ranking for listed and eligible scores only."""
    all_rows = _forward_rows(db, horizon)
    if evaluation_date is not None:
        all_rows = [r for r in all_rows if r.evaluation_date == evaluation_date]
    rows = [
        r for r in all_rows if r.eligible and r.listed and r.rank is not None
    ]
    rows.sort(
        key=lambda r: (
            -r.evaluation_date.toordinal(),
            r.rank if r.rank is not None else 0,
            -(r.opportunity_score or 0.0),
            r.symbol,
        )
    )
    stocks = {
        stock.id: stock
        for stock in db.scalars(
            select(Stock).where(Stock.id.in_({row.stock_id for row in rows[:limit]}))
        ).all()
    }
    items = []
    for row in rows[:limit]:
        stock = stocks.get(row.stock_id)
        items.append(
            {
                "symbol": row.symbol,
                "name_ar": stock.name_ar if stock else row.symbol,
                "sector_ar": stock.sector_ar if stock else "",
                "evaluation_date": row.evaluation_date.isoformat(),
                "horizon": row.horizon,
                "rank": row.rank,
                "opportunity_score": row.opportunity_score,
                "eligible": row.eligible,
                "listed": row.listed,
                "outcome_status": row.outcome_status,
                "sessions_elapsed": row.sessions_elapsed,
                "entry_date": row.entry_date.isoformat() if row.entry_date else None,
                "entry_price": row.entry_price,
                "exit_date": row.exit_date.isoformat() if row.exit_date else None,
                "exit_price": row.exit_price,
                "forward_return_pct": row.forward_return_pct,
                "max_adverse_pct": row.max_adverse_pct,
                "max_favorable_pct": row.max_favorable_pct,
                "data_quality": row.data_quality,
                "reason_ar": row.reason_ar,
                "scoring_version": row.scoring_version,
                "strategy_version": row.strategy_version,
                "feature_version": row.feature_version,
            }
        )
    return {
        "available": bool(rows),
        "horizon": horizon,
        "horizon_label_ar": HORIZON_PROFILES[horizon]["label_ar"],
        "strategy_version": STRATEGY_VERSION,
        "mode": "PROSPECTIVE",
        "disclaimer_ar": DISCLAIMER_AR,
        "count": len(rows),
        "tracked_count": len(all_rows),
        "excluded_or_unlisted_count": len(all_rows) - len(rows),
        "items": items,
    }


def symbol_payload(db: Session, symbol: str) -> dict | None:
    stock = db.scalar(select(Stock).where(Stock.symbol == symbol.upper()))
    if stock is None:
        return None
    rows = list(
        db.scalars(
            select(OpportunityForward)
            .where(OpportunityForward.stock_id == stock.id)
            .order_by(OpportunityForward.evaluation_date.desc(), OpportunityForward.horizon)
        ).all()
    )
    items = []
    for row in rows:
        items.append(
            {
                "evaluation_date": row.evaluation_date.isoformat(),
                "horizon": row.horizon,
                "opportunity_score": row.opportunity_score,
                "rank": row.rank,
                "eligible": row.eligible,
                "listed": row.listed,
                "outcome_status": row.outcome_status,
                "entry_date": row.entry_date.isoformat() if row.entry_date else None,
                "entry_price": row.entry_price,
                "exit_date": row.exit_date.isoformat() if row.exit_date else None,
                "exit_price": row.exit_price,
                "forward_return_pct": row.forward_return_pct,
                "max_adverse_pct": row.max_adverse_pct,
                "max_favorable_pct": row.max_favorable_pct,
                "sessions_elapsed": row.sessions_elapsed,
                "data_quality": row.data_quality,
                "reason_ar": row.reason_ar,
                "calendar_status": row.calendar_status,
                "scoring_version": row.scoring_version,
                "strategy_version": row.strategy_version,
                "feature_version": row.feature_version,
            }
        )
    return {
        "available": bool(items),
        "symbol": stock.symbol,
        "name_ar": stock.name_ar,
        "sector_ar": stock.sector_ar,
        "mode": "PROSPECTIVE",
        "disclaimer_ar": DISCLAIMER_AR,
        "rows": items,
    }
