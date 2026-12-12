from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models.entities import BacktestRun, Stock
from app.schemas.requests import BacktestRequest
from app.services.backtest import LIMITATIONS, STRATEGY_VERSION, run_backtest
from app.services.market_data import prices_df

router = APIRouter()

LEGACY_LABEL_AR = "استراتيجية قديمة — غير قابلة لإعادة الإنتاج بعد توحيد المحرك"
LEGACY_LIMITATIONS_AR = [
    "هذه النتيجة أُنشئت قبل توحيد المحرك ولا يمكن إعادة إنتاج أرقامها بنفس الطريقة.",
    "لا تُستخدم كدليل على أداء الاستراتيجية الحالية.",
]
BENCHMARK_NOTE_AR = (
    "مقارنة EGX30 غير متاحة تاريخيًا: فهرس المؤشر يُحفظ يوميًا من المصدر الثاني منذ بدء المزامنة فقط، "
    "ولا تُختلق بيانات تاريخية غير موجودة."
)


def _version_of(params: dict | None) -> str:
    return str((params or {}).get("strategy_version") or "legacy")


def _label_of(version: str) -> str:
    return "متوافقة مع الاستراتيجية الحالية" if version != "legacy" else LEGACY_LABEL_AR


def _limitations_of(version: str) -> list[str]:
    return LIMITATIONS if version == STRATEGY_VERSION else LEGACY_LIMITATIONS_AR


def _oos_enabled(params: dict | None) -> bool:
    return bool((params or {}).get("oos_enabled"))


@router.post("/backtest")
def backtest(payload: BacktestRequest, db: Session = Depends(get_db)) -> dict:
    stock = db.scalar(select(Stock).where(Stock.symbol == payload.symbol.upper()))
    if stock is None:
        raise HTTPException(status_code=404, detail="السهم غير موجود")
    df = prices_df(db, stock.id)
    try:
        result = run_backtest(db, stock, df, payload.model_dump())
        result["benchmark_note_ar"] = BENCHMARK_NOTE_AR
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/backtests")
def list_backtests(limit: int = 20, db: Session = Depends(get_db)) -> dict:
    rows = db.execute(
        select(BacktestRun, Stock)
        .join(Stock, BacktestRun.stock_id == Stock.id)
        .order_by(BacktestRun.created_at.desc())
        .limit(min(limit, 100))
    ).all()
    return {
        "items": [
            {
                "id": r.id,
                "symbol": st.symbol,
                "name_ar": st.name_ar,
                "stats": r.stats,
                "params": r.params,
                "strategy_version": _version_of(r.params),
                "strategy_label_ar": _label_of(_version_of(r.params)),
                "reproducible": _version_of(r.params) != "legacy",
                "technical_only": _version_of(r.params) != "legacy",
                "oos_enabled": _oos_enabled(r.params),
                "limitations_ar": _limitations_of(_version_of(r.params)),
                "created_at": r.created_at.isoformat(),
            }
            for r, st in rows
        ]
    }


@router.get("/backtests/{run_id}")
def get_backtest(run_id: int, db: Session = Depends(get_db)) -> dict:
    row = db.get(BacktestRun, run_id)
    if row is None:
        raise HTTPException(status_code=404, detail="نتيجة الاختبار غير موجودة")
    stock = db.get(Stock, row.stock_id)
    version = _version_of(row.params)
    current = version == STRATEGY_VERSION
    return {
        "id": row.id,
        "symbol": stock.symbol,
        "name_ar": stock.name_ar,
        "stats": row.stats,
        "params": row.params,
        "strategy_version": version,
        "strategy_label_ar": _label_of(version),
        "reproducible": version != "legacy",
        "technical_only": version != "legacy",
        "oos_enabled": _oos_enabled(row.params),
        "components_used": ["technical"] if current else [],
        "components_missing": ["fundamental", "news", "verification"] if current else [],
        "limitations_ar": _limitations_of(version),
        "benchmark_note_ar": BENCHMARK_NOTE_AR,
        "equity_curve": row.equity_curve,
        "trades": row.trades,
        "created_at": row.created_at.isoformat(),
        "disclaimer_ar": "الأداء التاريخي لا يضمن النتائج المستقبلية، والنتائج ليست وعدًا بالربح.",
    }
