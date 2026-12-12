from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.ws import manager
from app.database.session import SessionLocal, db_is_alive, get_db
from app.models.entities import Notification, PriceDaily, Signal, Stock
from app.schemas.requests import AlertSettingsUpdate, SignalConfigUpdate
from app.services.advisor import advisor_payload
from app.services.alerts import unread_count
from app.services.config_store import (
    get_alert_preferences,
    get_signal_config,
    save_signal_config,
)
from app.services.dashboard import dashboard_payload, meta_payload
from app.services.pipeline import refresh_all
from app.services.serializers import notification_to_dict

router = APIRouter()


@router.get("/health")
def health() -> dict:
    alive = db_is_alive()
    return {
        "status": "ok" if alive else "degraded",
        "database": "up" if alive else "down",
        "time": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/meta")
def meta(db: Session = Depends(get_db)) -> dict:
    return meta_payload(db)


@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db)) -> dict:
    return dashboard_payload(db)


@router.get("/advisor")
def advisor(
    capital: float = Query(default=100_000, ge=1000, le=100_000_000),
    risk_pct: float = Query(default=1.0, ge=0.1, le=5.0),
    db: Session = Depends(get_db),
) -> dict:
    return advisor_payload(db, capital=capital, risk_pct=risk_pct)


@router.get("/settings/config")
def get_config(db: Session = Depends(get_db)) -> dict:
    return {"config": get_signal_config(db)}


@router.put("/settings/config")
def update_config(payload: SignalConfigUpdate, db: Session = Depends(get_db)) -> dict:
    values = {k: v for k, v in payload.model_dump().items() if v is not None}
    return {"config": save_signal_config(db, values)}


@router.get("/alerts/settings")
def get_alert_settings(db: Session = Depends(get_db)) -> dict:
    p = get_alert_preferences(db)
    return {
        "enabled": p.enabled,
        "min_score": p.min_score,
        "signal_types": p.signal_types,
        "watchlist_only": p.watchlist_only,
        "in_app": p.in_app,
        "channels_note_ar": "التنبيهات داخل التطبيق مفعّلة. قنوات البريد/تليجرام جاهزة للتوسعة لاحقًا.",
    }


@router.put("/alerts/settings")
def update_alert_settings(payload: AlertSettingsUpdate, db: Session = Depends(get_db)) -> dict:
    p = get_alert_preferences(db)
    for key, value in payload.model_dump().items():
        if value is not None:
            setattr(p, key, value)
    db.commit()
    return get_alert_settings(db)


@router.get("/notifications")
def list_notifications(limit: int = 50, db: Session = Depends(get_db)) -> dict:
    rows = db.execute(
        select(Notification, Signal, Stock)
        .outerjoin(Signal, Notification.signal_id == Signal.id)
        .outerjoin(Stock, Signal.stock_id == Stock.id)
        .order_by(Notification.created_at.desc())
        .limit(min(limit, 200))
    ).all()
    return {
        "items": [notification_to_dict(n, st.symbol if st else None) for n, _, st in rows],
        "unread": unread_count(db),
    }


@router.post("/notifications/{notification_id}/read")
def read_notification(notification_id: int, db: Session = Depends(get_db)) -> dict:
    n = db.get(Notification, notification_id)
    if n:
        n.is_read = True
        db.commit()
    return {"ok": True}


@router.post("/notifications/read-all")
def read_all(db: Session = Depends(get_db)) -> dict:
    for n in db.scalars(select(Notification).where(Notification.is_read.is_(False))).all():
        n.is_read = True
    db.commit()
    return {"ok": True}


def _refresh_job() -> dict:
    db = SessionLocal()
    try:
        result = refresh_all(db)
        dash = dashboard_payload(db)
        return {"result": result, "dashboard": dash}
    finally:
        db.close()


@router.post("/admin/refresh")
async def refresh_now() -> dict:
    out = await run_in_threadpool(_refresh_job)
    await manager.broadcast({"type": "refresh", "at": datetime.now(timezone.utc).isoformat()})
    return out


@router.get("/data-readiness")
def data_readiness(db: Session = Depends(get_db)) -> dict:
    """Report Phase 2.5 data trust and provider readiness status."""
    from app.services.data_quality import clean_frame
    from app.services.trading_calendar import summary as calendar_summary, record_evidence

    # Provider status
    from app.data_providers.registry import get_provider, reset_provider
    provider = get_provider()
    provider_status = provider.name if provider else "demo"
    is_demo = provider.is_demo if hasattr(provider, 'is_demo') else True

    # Price coverage
    price_rows = db.execute(select(PriceDaily).select_from(PriceDaily).join(Stock)).all()
    total_price_rows = len(price_rows) if price_rows else 0

    # Count by volume basis
    from collections import Counter
    volume_basis_counts: Counter = Counter()
    for row in price_rows:
        vol_basis = row.PriceDaily.volume_basis if hasattr(row.PriceDaily, 'volume_basis') else "UNKNOWN"
        volume_basis_counts[vol_basis] += 1

    # Adjustment status distribution
    adj_status_counts: Counter = Counter()
    for row in price_rows:
        adj_status = row.PriceDaily.adjustment_status if hasattr(row.PriceDaily, 'adjustment_status') else "UNKNOWN"
        adj_status_counts[adj_status] += 1

    # Calendar summary
    cal_summary = calendar_summary(db)

    # Corporate actions coverage
    from app.models.entities import CorporateAction
    total_corporate_actions = int(
        db.scalar(select(func.count(CorporateAction.id))) or 0
    )

    # Index coverage (EGX30, EGX70)
    from app.models.entities import IndexDaily
    egx30_count = int(
        db.scalar(select(func.count(IndexDaily.id)).where(IndexDaily.symbol == "EGX30")) or 0
    )
    egx70_count = int(
        db.scalar(select(func.count(IndexDaily.id)).where(IndexDaily.symbol == "EGX70")) or 0
    )

    # Data freshness - latest price date
    latest_price_date = None
    if price_rows:
        latest_date = max(row.PriceDaily.date for row in price_rows)
        from datetime import date
        if isinstance(latest_date, date):
            latest_price_date = latest_date.isoformat()

    # Suspicious records count
    suspicious_count = sum(
        1 for row in price_rows if getattr(row.PriceDaily, "suspect_flag", False)
    )

    # Provider-specific metadata
    provider_metadata = {
        "yahoo": {
            "source": "YAHOO",
            "is_demo": False,
            "indices_unavailable": True,
            "description": "Third-party delayed feed with explicit provider label",
        },
        "younit": {
            "source": "EFG Hermes Younit",
            "is_demo": False,
            "indices_unavailable": True,
            "description": "Pending official API documentation and credentials",
        },
        "demo": {
            "source": "DEMO",
            "is_demo": True,
            "indices_unavailable": True,
            "description": "Simulation mode - no live market data",
        },
    }

    statuses = {
        "provider": provider_status,
        "provider_demo": is_demo,
        "price_coverage_rows": total_price_rows,
        "volume_basis_distribution": dict(volume_basis_counts),
        "adjustment_status_distribution": dict(adj_status_counts),
        "calendar_summary": cal_summary,
        "corporate_actions_count": total_corporate_actions,
        "index_coverage": {"EGX30": egx30_count, "EGX70": egx70_count},
        "latest_price_date": latest_price_date,
        "suspicious_records": suspicious_count,
        "data_suitability": _determine_data_suitability(
            volume_basis_counts,
            adj_status_counts,
            cal_summary,
            suspicious_count,
            total_price_rows,
        ),
    }

    return {
        "status": "success",
        "phase": "2.5",
        "provider": provider_status,
        "is_demo": is_demo,
        "provider_metadata": provider_metadata.get(provider_status, provider_metadata["demo"]),
        "data_readiness": statuses,
    }


def _determine_data_suitability(
    volume_basis_counts,
    adj_status_counts,
    cal_summary,
    suspicious_count,
    total_price_rows: int = 0,
) -> dict:
    """Determine data suitability status based on integrity checks."""
    from app.models.entities import SNAPSHOT_QUALITY_OK, SNAPSHOT_QUALITY_DEGRADED, SNAPSHOT_QUALITY_INVALID

    # Check volume basis
    unknown_volume = volume_basis_counts.get("UNKNOWN", 0)
    zero_volume = volume_basis_counts.get("0", 0)

    # Check adjustment status
    adjusted = adj_status_counts.get("ADJUSTED", 0)
    legacy_adjusted = adj_status_counts.get("LEGACY_ADJUSTED", 0)
    raw = adj_status_counts.get("RAW", 0)
    unknown_adj = adj_status_counts.get("UNKNOWN", 0)

    # Check calendar
    unknown_sessions = cal_summary.get("UNKNOWN", 0)
    official_sessions = cal_summary.get("OFFICIAL_SESSION", 0)

    # Determine status
    reasons: list[str] = []
    suitability = "DEGRADED"

    if suspicious_count > 100:
        suitability = "BLOCKED"
        reasons.append(f"{suspicious_count} suspicious price rows detected")

    if unknown_volume > (total_price_rows or 1) * 0.5:
        reasons.append(f"More than 50% of prices have UNKNOWN volume basis ({unknown_volume})")

    if unknown_adj > (total_price_rows or 1) * 0.5:
        reasons.append(f"More than 50% of prices have UNKNOWN adjustment basis ({unknown_adj})")

    if unknown_sessions > official_sessions + 50 and official_sessions < 100:
        reasons.append(f"High number of UNKNOWN calendar sessions ({unknown_sessions}) vs official ({official_sessions})")

    if not reasons:
        suitability = "READY"

    return {
        "status": suitability,
        "reasons": reasons,
        "explanation_ar": _status_explanation_ar(suitability, reasons),
    }


def _status_explanation_ar(status: str, reasons: list[str]) -> str:
    """Arabic explanation of data readiness status."""
    if status == "READY":
        return "بيانات السوق صالحة للأبحاث والتقييم للأمام؛ جميع المكونات الأساسية متوفرة ومعتمدة."
    elif status == "DEGRADED":
        if reasons:
            reason_texts = "؛ ".join(reasons)
            return f"بيانات السوق تدهورت؛ {reason_texts}. بعض المكونات ناقصة أو غير مؤكدة."
        return "بيانات السوق تدهورت؛ أسباب غير معروفة."
    elif status == "BLOCKED":
        reason_texts = "؛ ".join(reasons)
        return f"بيانات السوق محجوبة؛ {reason_texts}. تتطلب تحقيقاً ومعالجة قبل الاستخدام."
    else:  # UNKNOWN
        return "لا يمكن تقييم أهلية البيانات؛ لا تتوفر معلومات كافية لتحديد الحالة."
