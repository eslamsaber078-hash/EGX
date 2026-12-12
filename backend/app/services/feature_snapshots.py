"""Immutable feature snapshots (Phase 2.2).

A snapshot freezes the exact feature values that a decision could have seen
for one stock on one FINAL session, together with the hashes needed to prove
what inputs produced them.

Guarantees:
  * a PROVISIONAL candle can never be snapshotted;
  * identical inputs return the stored row (idempotent recompute);
  * changed inputs create a new row with ``revision + 1`` — existing rows are
    never updated or deleted;
  * the dataset hash covers the candle rows that fed the features, so any
    later repricing of history would be detectable.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import date

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analysis.features import FEATURE_VERSION, build_features
from app.analysis.indicators import InsufficientData
from app.models.entities import (
    CANDLE_FINAL,
    FeatureSnapshot,
    PriceDaily,
    SNAPSHOT_QUALITY_INVALID,
    Stock,
)
from app.services.market_data import prices_df

logger = logging.getLogger(__name__)


class SnapshotError(ValueError):
    pass


def _norm_date(value) -> date:
    return value.date() if isinstance(value, pd.Timestamp) else value


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_text(payload: object) -> str:
    """Deterministic JSON: stable key order, no whitespace drift."""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def dataset_hash_for(symbol: str, source: str, frame: pd.DataFrame) -> str:
    rows = [
        [
            _norm_date(r.date).isoformat(),
            round(float(r.open), 6),
            round(float(r.high), 6),
            round(float(r.low), 6),
            round(float(r.close), 6),
            int(r.volume),
        ]
        for r in frame.itertuples()
    ]
    return _sha256(canonical_text({"symbol": symbol, "source": source, "rows": rows}))


def create_snapshot(
    db: Session,
    stock_id: int,
    *,
    session_date: date | None = None,
    feature_version: str = FEATURE_VERSION,
    allow_invalid: bool = False,
    commit: bool = True,
) -> tuple[FeatureSnapshot, bool]:
    """Create or return the immutable snapshot for a stock session.

    Returns ``(snapshot, created)``. Raises :class:`SnapshotError` when the
    session candle is missing, provisional, or the features are invalid and
    ``allow_invalid`` is False.
    """
    stock = db.get(Stock, stock_id)
    if stock is None:
        raise SnapshotError(f"Unknown stock id: {stock_id}")

    if session_date is None:
        session_date = db.scalar(
            select(func.max(PriceDaily.date)).where(PriceDaily.stock_id == stock_id)
        )
    if session_date is None:
        raise SnapshotError("لا توجد شموع مخزنة لهذا السهم")

    bar = db.execute(
        select(PriceDaily.status, PriceDaily.source, PriceDaily.adjustment_status).where(
            PriceDaily.stock_id == stock_id,
            PriceDaily.date == session_date,
        )
    ).first()
    if bar is None:
        raise SnapshotError(f"لا توجد شمعة في {session_date}")
    if bar.status != CANDLE_FINAL:
        raise SnapshotError(
            f"شمعة {session_date} ما زالت {bar.status}: لا يمكن إنشاء Snapshot من شمعة غير مكتملة"
        )

    frame = prices_df(db, stock_id, final_only=True)
    if frame.empty:
        raise SnapshotError("لا توجد شموع نهائية لهذا السهم")
    frame = frame[frame["date"].map(lambda d: _norm_date(d) <= session_date)]
    if frame.empty or _norm_date(frame["date"].iloc[-1]) != session_date:
        raise SnapshotError(f"لا توجد شمعة نهائية مطابقة لتاريخ {session_date}")

    try:
        features = build_features(frame)
    except InsufficientData as exc:
        raise SnapshotError(str(exc)) from exc
    if features["quality_status"] == SNAPSHOT_QUALITY_INVALID and not allow_invalid:        raise SnapshotError(
            "جودة الميزات غير كافية (INVALID)؛ لا تُنشأ Snapshot قابلة للاستخدام"
        )

    signature = {
        "symbol": stock.symbol,
        "session_date": session_date.isoformat(),
        "feature_version": feature_version,
        "quality_status": features["quality_status"],
        "values": features["values"],
    }
    snapshot_hash = _sha256(canonical_text(signature))
    dataset_hash = dataset_hash_for(stock.symbol, bar.source or "", frame)

    existing = db.scalar(
        select(FeatureSnapshot).where(
            FeatureSnapshot.stock_id == stock_id,
            FeatureSnapshot.session_date == session_date,
            FeatureSnapshot.feature_version == feature_version,
            FeatureSnapshot.snapshot_hash == snapshot_hash,
        )
    )
    if existing is not None:
        return existing, False

    revision = (
        db.scalar(
            select(func.max(FeatureSnapshot.revision)).where(
                FeatureSnapshot.stock_id == stock_id,
                FeatureSnapshot.session_date == session_date,
                FeatureSnapshot.feature_version == feature_version,
            )
        )
        or 0
    ) + 1
    snapshot = FeatureSnapshot(
        stock_id=stock_id,
        symbol=stock.symbol,
        session_date=session_date,
        data_source=bar.source or "",
        feature_version=feature_version,
        quality_status=features["quality_status"],
        completeness=float(features["completeness"] or 0.0),
        values=features["values"],
        suspect_counts=features["suspect_counts"],
        exclusion_reasons=features["exclusion_reasons"],
        dataset_hash=dataset_hash,
        snapshot_hash=snapshot_hash,
        revision=revision,
    )
    db.add(snapshot)
    if commit:
        db.commit()
        db.refresh(snapshot)
    logger.info(
        "FeatureSnapshot %s %s rev=%d quality=%s hash=%s",
        stock.symbol,
        session_date,
        revision,
        features["quality_status"],
        snapshot_hash[:12],
    )
    return snapshot, True


def latest_snapshot(db: Session, stock_id: int, feature_version: str = FEATURE_VERSION) -> FeatureSnapshot | None:
    return db.scalar(
        select(FeatureSnapshot)
        .where(FeatureSnapshot.stock_id == stock_id, FeatureSnapshot.feature_version == feature_version)
        .order_by(FeatureSnapshot.session_date.desc(), FeatureSnapshot.revision.desc(), FeatureSnapshot.id.desc())
        .limit(1)
    )
