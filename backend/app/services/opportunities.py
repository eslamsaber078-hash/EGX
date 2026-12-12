"""Early-opportunity evaluation service (Phase 2.3, research-only).

Ties the pure feature calculator and the rule-based scorer to the database:

  * evaluates every active stock on the latest FINAL session, per horizon;
  * persists the outcome in ``opportunity_scores`` (idempotent per identity);
  * exposes read helpers for the API with explicit NO OPPORTUNITY states.

No probability is computed or stored. Nothing here places orders or emits
trading instructions; it only ranks research scores that a human can inspect.
"""
from __future__ import annotations

import logging
from collections import Counter
from datetime import date, datetime, timezone

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.analysis.early_opportunity import (
    HORIZONS,
    OPPORTUNITY_FEATURE_VERSION,
    compute_opportunity_features,
)
from app.analysis.features import FEATURE_VERSION
from app.analysis.indicators import InsufficientData
from app.analysis.opportunity_scoring import (
    HORIZON_PROFILES,
    SCORING_VERSION,
    STRATEGY_VERSION,
    score_opportunity,
)
from app.models.entities import (
    CANDLE_FINAL,
    FeatureSnapshot,
    IndexDaily,
    OpportunityScore,
    PriceDaily,
    Stock,
    utcnow,
)
from app.services.config_store import set_setting
from app.services.feature_snapshots import SnapshotError, create_snapshot
from app.services.market_data import prices_df
from app.services.trading_calendar import cairo_today, status_for

logger = logging.getLogger(__name__)

DISCLAIMER_AR = (
    "درجات بحثية (0-100) لترتيب الأسهم وفق مؤشرات مبكرة، وليست احتمالات صعود "
    "ولا توصيات تداول. لا تنفذ المنصة أي أوامر ولا تضمن أي نتيجة."
)
INDEX_SYMBOL = "EGX30"


def latest_final_session(db: Session) -> date | None:
    return db.scalar(
        select(func.max(PriceDaily.date)).where(PriceDaily.status == CANDLE_FINAL)
    )


def _index_frame(db: Session) -> pd.DataFrame | None:
    rows = db.execute(
        select(IndexDaily.date, IndexDaily.close)
        .where(IndexDaily.symbol == INDEX_SYMBOL)
        .order_by(IndexDaily.date)
    ).all()
    if not rows:
        return None
    return pd.DataFrame([{"date": d, "close": float(c)} for d, c in rows])


def _resolve_snapshot(
    db: Session, stock_id: int, session_date: date
) -> tuple[FeatureSnapshot | None, str | None]:
    snapshot = db.scalar(
        select(FeatureSnapshot)
        .where(
            FeatureSnapshot.stock_id == stock_id,
            FeatureSnapshot.session_date == session_date,
            FeatureSnapshot.feature_version == FEATURE_VERSION,
        )
        .order_by(FeatureSnapshot.revision.desc(), FeatureSnapshot.id.desc())
        .limit(1)
    )
    if snapshot is not None:
        return snapshot, None
    try:
        snapshot, _created = create_snapshot(db, stock_id, session_date=session_date)
        return snapshot, None
    except SnapshotError as exc:
        return None, str(exc)


def _insufficient_row(horizon: int, message: str) -> dict:
    return {
        "strategy_version": STRATEGY_VERSION,
        "scoring_version": SCORING_VERSION,
        "horizon": horizon,
        "horizon_label_ar": HORIZON_PROFILES[horizon]["label_ar"],
        "eligible": False,
        "listed": False,
        "exclusion_reasons": [{"code": "insufficient_history", "reason_ar": message}],
        "scores": {
            "opportunity": None,
            "momentum": None,
            "volume": None,
            "trend": None,
            "liquidity": None,
            "risk": None,
        },
        "signal_strength": "NONE",
        "data_quality_status": "",
        "contributing_factors": [],
        "warning_factors": [],
        "invalidation_conditions": [],
    }


def _evaluate_one(
    frame: pd.DataFrame,
    *,
    horizon: int,
    today: date,
    index_df: pd.DataFrame | None,
    calendar_status: str,
    snapshot: FeatureSnapshot | None,
    snapshot_error: str | None,
) -> tuple[dict, dict]:
    """Return (scored, feature_payload). ``feature_payload`` may be empty."""
    try:
        payload = compute_opportunity_features(
            frame, horizon=horizon, today=today, index_df=index_df
        )
    except InsufficientData as exc:
        return _insufficient_row(horizon, str(exc)), {}
    scored = score_opportunity(
        payload,
        horizon=horizon,
        calendar_status=calendar_status,
        snapshot_quality=(snapshot.quality_status if snapshot is not None else "INVALID"),
        snapshot_available=snapshot is not None,
    )
    if snapshot_error and not scored["eligible"]:
        scored["exclusion_reasons"].append(
            {"code": "snapshot_unavailable", "reason_ar": snapshot_error[:300]}
        )
    return scored, payload


def _row_values(
    stock: Stock,
    session_date: date,
    horizon: int,
    scored: dict,
    payload: dict,
    *,
    snapshot_id: int | None,
    calendar_status: str,
) -> dict:
    scores = scored["scores"]
    return {
        "stock_id": stock.id,
        "symbol": stock.symbol,
        "session_date": session_date,
        "horizon": horizon,
        "strategy_version": scored["strategy_version"],
        "scoring_version": scored["scoring_version"],
        "feature_version": payload.get("feature_version", OPPORTUNITY_FEATURE_VERSION),
        "snapshot_id": snapshot_id,
        "eligible": bool(scored["eligible"]),
        "listed": bool(scored["listed"]),
        "exclusion_reasons": scored["exclusion_reasons"],
        "opportunity_score": scores["opportunity"],
        "momentum_score": scores["momentum"],
        "volume_score": scores["volume"],
        "trend_score": scores["trend"],
        "liquidity_score": scores["liquidity"],
        "risk_score": scores["risk"],
        "signal_strength": scored["signal_strength"],
        "data_quality_status": scored["data_quality_status"],
        "calendar_status": calendar_status,
        "features": payload.get("features", {}),
        "contributing_factors": scored["contributing_factors"],
        "warning_factors": scored["warning_factors"],
        "invalidation_conditions": scored["invalidation_conditions"],
    }


def _upsert(db: Session, values: dict) -> OpportunityScore:
    existing = db.scalar(
        select(OpportunityScore).where(
            OpportunityScore.stock_id == values["stock_id"],
            OpportunityScore.session_date == values["session_date"],
            OpportunityScore.horizon == values["horizon"],
            OpportunityScore.strategy_version == values["strategy_version"],
        )
    )
    if existing is None:
        try:
            with db.begin_nested():
                row = OpportunityScore(**values)
                db.add(row)
                db.flush()
            return row
        except IntegrityError:
            # Another process inserted the same identity between our lookup
            # and flush; fall through and update that row instead.
            existing = db.scalar(
                select(OpportunityScore).where(
                    OpportunityScore.stock_id == values["stock_id"],
                    OpportunityScore.session_date == values["session_date"],
                    OpportunityScore.horizon == values["horizon"],
                    OpportunityScore.strategy_version == values["strategy_version"],
                )
            )
    if existing is None:
        raise RuntimeError("OpportunityScore upsert lost its identity row")
    for key, value in values.items():
        setattr(existing, key, value)
    existing.updated_at = utcnow()
    return existing


def evaluate_stock(
    db: Session,
    stock: Stock,
    *,
    session_date: date,
    calendar_status: str,
    index_df: pd.DataFrame | None,
    today: date,
    persist: bool = True,
) -> dict[int, dict]:
    """Evaluate one stock on all horizons; returns horizon -> scored dict."""
    frame = prices_df(db, stock.id, final_only=True)
    if frame.empty:
        if persist:
            message = "لا توجد شموع نهائية كافية لهذا السهم."
            for horizon in HORIZONS:
                scored = _insufficient_row(horizon, message)
                _upsert(db, _row_values(
                    stock, session_date, horizon, scored, {},
                    snapshot_id=None, calendar_status=calendar_status,
                ))
            db.commit()
        return {
            h: _insufficient_row(h, "لا توجد شموع نهائية كافية لهذا السهم.") for h in HORIZONS
        }

    snapshot, snapshot_error = _resolve_snapshot(db, stock.id, session_date)
    results: dict[int, dict] = {}
    for horizon in HORIZONS:
        scored, payload = _evaluate_one(
            frame,
            horizon=horizon,
            today=today,
            index_df=index_df,
            calendar_status=calendar_status,
            snapshot=snapshot,
            snapshot_error=snapshot_error,
        )
        results[horizon] = scored
        if persist:
            _upsert(db, _row_values(
                stock,
                session_date,
                horizon,
                scored,
                payload,
                snapshot_id=(snapshot.id if snapshot is not None else None),
                calendar_status=calendar_status,
            ))
    if persist:
        db.commit()
    return results


def evaluate_all(
    db: Session,
    *,
    session_date: date | None = None,
    horizons: tuple[int, ...] = HORIZONS,
    persist: bool = True,
) -> dict:
    """Evaluate every active stock for the session and persist the outcomes."""
    session = session_date or latest_final_session(db)
    if session is None:
        return {
            "available": False,
            "reason_ar": "لا توجد جلسة نهائية مخزنة بعد؛ لا يمكن تقييم فرص.",
        }
    if session >= cairo_today():
        return {
            "available": False,
            "reason_ar": "آخر شمعة ما زالت غير نهائية؛ لا تُستخدم في تقييم الفرص.",
        }

    calendar_status = status_for(db, session)
    index_df = _index_frame(db)
    today = cairo_today()
    stocks = db.scalars(
        select(Stock).where(Stock.is_active.is_(True)).order_by(Stock.symbol)
    ).all()

    summary = {
        "available": True,
        "session_date": session.isoformat(),
        "calendar_status": calendar_status,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "stocks": len(stocks),
        "horizons": {
            h: {"evaluated": 0, "eligible": 0, "listed": 0, "exclusions": Counter(), "errors": []}
            for h in horizons
        },
    }

    for stock in stocks:
        try:
            frame = prices_df(db, stock.id, final_only=True)
            if frame.empty:
                message = "لا توجد شموع نهائية كافية لهذا السهم."
                for horizon in horizons:
                    scored = _insufficient_row(horizon, message)
                    bucket = summary["horizons"][horizon]
                    bucket["evaluated"] += 1
                    bucket["exclusions"]["insufficient_history"] += 1
                    if persist:
                        _upsert(db, _row_values(
                            stock, session, horizon, scored, {},
                            snapshot_id=None, calendar_status=calendar_status,
                        ))
                if persist:
                    db.commit()
                continue

            snapshot, snapshot_error = _resolve_snapshot(db, stock.id, session)
            for horizon in horizons:
                scored, payload = _evaluate_one(
                    frame,
                    horizon=horizon,
                    today=today,
                    index_df=index_df,
                    calendar_status=calendar_status,
                    snapshot=snapshot,
                    snapshot_error=snapshot_error,
                )
                bucket = summary["horizons"][horizon]
                bucket["evaluated"] += 1
                if scored["eligible"]:
                    bucket["eligible"] += 1
                if scored["listed"]:
                    bucket["listed"] += 1
                for reason in scored["exclusion_reasons"]:
                    bucket["exclusions"][reason["code"]] += 1
                if persist:
                    _upsert(db, _row_values(
                        stock,
                        session,
                        horizon,
                        scored,
                        payload,
                        snapshot_id=(snapshot.id if snapshot is not None else None),
                        calendar_status=calendar_status,
                    ))
            if persist:
                db.commit()
        except Exception as exc:  # one stock must not abort the whole run
            db.rollback()
            logger.exception("Opportunity evaluation failed for %s", stock.symbol)
            for horizon in horizons:
                summary["horizons"][horizon]["errors"].append(f"{stock.symbol}: {exc}")

    for horizon in horizons:
        summary["horizons"][horizon]["exclusions"] = dict(
            sorted(summary["horizons"][horizon]["exclusions"].items(), key=lambda kv: -kv[1])
        )
    summary["finished_at"] = datetime.now(timezone.utc).isoformat()
    if persist:
        set_setting(db, "opportunities_last_run", summary)
    return summary


def _load_rows(db: Session, session: date, horizon: int) -> list[OpportunityScore]:
    return list(
        db.scalars(
            select(OpportunityScore).where(
                OpportunityScore.session_date == session,
                OpportunityScore.horizon == horizon,
                OpportunityScore.strategy_version == STRATEGY_VERSION,
            )
        ).all()
    )


def _stock_map(db: Session, stock_ids: list[int]) -> dict[int, Stock]:
    if not stock_ids:
        return {}
    return {
        s.id: s
        for s in db.scalars(select(Stock).where(Stock.id.in_(set(stock_ids)))).all()
    }


def _item(row: OpportunityScore, stock: Stock | None) -> dict:
    return {
        "symbol": row.symbol,
        "name_ar": stock.name_ar if stock else row.symbol,
        "sector_ar": stock.sector_ar if stock else "",
        "session_date": row.session_date.isoformat(),
        "horizon": row.horizon,
        "eligible": row.eligible,
        "listed": row.listed,
        "scores": {
            "opportunity": row.opportunity_score,
            "momentum": row.momentum_score,
            "volume": row.volume_score,
            "trend": row.trend_score,
            "liquidity": row.liquidity_score,
            "risk": row.risk_score,
        },
        "signal_strength": row.signal_strength,
        "data_quality_status": row.data_quality_status,
        "calendar_status": row.calendar_status,
        "exclusion_reasons": row.exclusion_reasons or [],
        "contributing_factors": row.contributing_factors or [],
        "warning_factors": row.warning_factors or [],
        "invalidation_conditions": row.invalidation_conditions or [],
        "snapshot_id": row.snapshot_id,
        "feature_version": row.feature_version,
        "strategy_version": row.strategy_version,
        "scoring_version": row.scoring_version,
        "features": row.features or {},
    }


def current_payload(db: Session, horizon: int, *, limit: int = 50) -> dict:
    """Ranked research list for one horizon on the latest FINAL session."""
    session = latest_final_session(db)
    if session is None:
        return {
            "available": False,
            "horizon": horizon,
            "no_opportunity": True,
            "reason_ar": "لا توجد جلسة نهائية مخزنة بعد.",
        }

    rows = _load_rows(db, session, horizon)
    if not rows:
        evaluate_all(db, session_date=session, horizons=(horizon,), persist=True)
        rows = _load_rows(db, session, horizon)

    eligible_rows = [r for r in rows if r.eligible]
    listed_rows = sorted(
        [r for r in rows if r.listed],
        key=lambda r: (-(r.opportunity_score or 0.0), r.symbol),
    )
    stocks = _stock_map(db, [r.stock_id for r in listed_rows[:limit]])

    exclusion_counts = Counter()
    for row in rows:
        for reason in row.exclusion_reasons or []:
            exclusion_counts[reason.get("code", "unknown")] += 1
    reasons_by_code = {
        reason.get("code"): reason.get("reason_ar", "")
        for row in rows
        for reason in (row.exclusion_reasons or [])
    }

    excluded_total = len(rows) - len(eligible_rows)
    no_opportunity = len(listed_rows) == 0
    if no_opportunity:
        if eligible_rows:
            reason_ar = (
                f"يوجد {len(eligible_rows)} سهمًا مؤهلًا لكن درجاتهم دون حد العرض "
                f"لهذا الأفق؛ لا ترشيحات اليوم."
            )
        else:
            reason_ar = "لا توجد أسهم مستوفية لشروط الأهلية لهذا الأفق في هذه الجلسة."

    return {
        "available": True,
        "session_date": session.isoformat(),
        "calendar_status": status_for(db, session),
        "horizon": horizon,
        "horizon_label_ar": HORIZON_PROFILES[horizon]["label_ar"],
        "strategy_version": STRATEGY_VERSION,
        "scoring_version": SCORING_VERSION,
        "feature_version": OPPORTUNITY_FEATURE_VERSION,
        "min_list_score": HORIZON_PROFILES[horizon]["min_list_score"],
        "weights": HORIZON_PROFILES[horizon]["weights"],
        "disclaimer_ar": DISCLAIMER_AR,
        "counts": {
            "evaluated": len(rows),
            "eligible": len(eligible_rows),
            "listed": len(listed_rows),
            "excluded": excluded_total,
            "eligible_below_min_score": len(eligible_rows) - len(listed_rows),
            "excluded_by_reason": [
                {"code": code, "count": count, "reason_ar": reasons_by_code.get(code, "")}
                for code, count in exclusion_counts.most_common()
            ],
        },
        "no_opportunity": no_opportunity,
        "no_opportunity_reason_ar": reason_ar if no_opportunity else None,
        "items": [_item(row, stocks.get(row.stock_id)) for row in listed_rows[:limit]],
    }


def symbol_payload(db: Session, symbol: str) -> dict | None:
    """All horizons for one stock on the latest FINAL session."""
    stock = db.scalar(select(Stock).where(Stock.symbol == symbol.upper()))
    if stock is None:
        return None
    session = latest_final_session(db)
    if session is None:
        return {
            "available": False,
            "symbol": stock.symbol,
            "name_ar": stock.name_ar,
            "reason_ar": "لا توجد جلسة نهائية مخزنة بعد.",
        }

    rows = db.scalars(
        select(OpportunityScore).where(
            OpportunityScore.stock_id == stock.id,
            OpportunityScore.session_date == session,
            OpportunityScore.strategy_version == STRATEGY_VERSION,
        )
    ).all()
    if len(rows) < len(HORIZONS):
        calendar_status = status_for(db, session)
        evaluate_stock(
            db,
            stock,
            session_date=session,
            calendar_status=calendar_status,
            index_df=_index_frame(db),
            today=cairo_today(),
            persist=True,
        )
        rows = db.scalars(
            select(OpportunityScore).where(
                OpportunityScore.stock_id == stock.id,
                OpportunityScore.session_date == session,
                OpportunityScore.strategy_version == STRATEGY_VERSION,
            )
        ).all()

    by_horizon = {row.horizon: row for row in rows}
    items = []
    for horizon in HORIZONS:
        row = by_horizon.get(horizon)
        if row is None:
            continue
        item = _item(row, stock)
        item["weights"] = HORIZON_PROFILES[horizon]["weights"]
        item["horizon_label_ar"] = HORIZON_PROFILES[horizon]["label_ar"]
        items.append(item)

    return {
        "available": bool(items),
        "symbol": stock.symbol,
        "name": stock.name,
        "name_ar": stock.name_ar,
        "sector_ar": stock.sector_ar,
        "session_date": session.isoformat(),
        "calendar_status": status_for(db, session),
        "strategy_version": STRATEGY_VERSION,
        "scoring_version": SCORING_VERSION,
        "disclaimer_ar": DISCLAIMER_AR,
        "horizons": items,
    }


def history_payload(db: Session, day: date, horizon: int, *, limit: int = 100) -> dict:
    """Persisted ranking for a specific date; historical rows are read-only."""
    rows = sorted(
        [r for r in _load_rows(db, day, horizon) if r.listed],
        key=lambda r: (-(r.opportunity_score or 0.0), r.symbol),
    )
    if not rows:
        return {
            "available": False,
            "date": day.isoformat(),
            "horizon": horizon,
            "no_opportunity": True,
            "reason_ar": "لا توجد ترشيحات محفوظة لهذا التاريخ والأفق.",
        }
    stocks = _stock_map(db, [r.stock_id for r in rows[:limit]])
    return {
        "available": True,
        "date": day.isoformat(),
        "horizon": horizon,
        "horizon_label_ar": HORIZON_PROFILES[horizon]["label_ar"],
        "strategy_version": STRATEGY_VERSION,
        "scoring_version": SCORING_VERSION,
        "disclaimer_ar": DISCLAIMER_AR,
        "count": len(rows),
        "items": [_item(row, stocks.get(row.stock_id)) for row in rows[:limit]],
    }
