"""Early-opportunity research endpoints (Phase 2.3).

Read-only by design: they expose rule-based research scores, never
probabilities and never trade instructions. Authentication is inherited from
the application-level API key middleware.
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.analysis.early_opportunity import HORIZONS
from app.database.session import get_db
from app.services import forward_evaluation, opportunities

router = APIRouter()


def _check_horizon(horizon: int) -> None:
    if horizon not in HORIZONS:
        raise HTTPException(status_code=400, detail="الأفق المدعوم: 5 أو 10 أو 20 جلسة فقط")


@router.get("/opportunities")
def list_opportunities(
    horizon: int = Query(default=5),
    limit: int = Query(default=50, ge=1, le=178),
    db: Session = Depends(get_db),
) -> dict:
    _check_horizon(horizon)
    return opportunities.current_payload(db, horizon, limit=limit)


@router.get("/opportunities/history")
def opportunity_history(
    day: date = Query(alias="date"),
    horizon: int = Query(default=5),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> dict:
    _check_horizon(horizon)
    return opportunities.history_payload(db, day, horizon, limit=limit)


@router.get("/opportunities/forward/status")
def opportunity_forward_status(db: Session = Depends(get_db)) -> dict:
    return forward_evaluation.status_payload(db)


@router.get("/opportunities/forward/report")
def opportunity_forward_report(
    horizon: int = Query(default=5),
    db: Session = Depends(get_db),
) -> dict:
    _check_horizon(horizon)
    return forward_evaluation.forward_report(db, horizon)


@router.get("/opportunities/forward/ranking")
def opportunity_forward_ranking(
    horizon: int = Query(default=5),
    day: date | None = Query(default=None, alias="date"),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> dict:
    _check_horizon(horizon)
    return forward_evaluation.ranking_payload(
        db, horizon, evaluation_date=day, limit=limit
    )


@router.get("/opportunities/forward/{symbol}")
def opportunity_forward_symbol(symbol: str, db: Session = Depends(get_db)) -> dict:
    payload = forward_evaluation.symbol_payload(db, symbol)
    if payload is None:
        raise HTTPException(status_code=404, detail="السهم غير موجود")
    return payload


@router.get("/opportunities/{symbol}")
def opportunity_detail(symbol: str, db: Session = Depends(get_db)) -> dict:
    payload = opportunities.symbol_payload(db, symbol)
    if payload is None:
        raise HTTPException(status_code=404, detail="السهم غير موجود")
    return payload
