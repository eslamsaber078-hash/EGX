from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Fundamental, Signal, Stock
from app.services import alerts
from app.services.config_store import get_setting, get_signal_config, set_setting
from app.services.execution import latest_final_candle_grade
from app.services.feature_snapshots import SnapshotError, create_snapshot
from app.services.forward_evaluation import run_forward_evaluation
from app.services.market_data import prices_df, sync_market_data
from app.services.news import score_news
from app.services.opportunities import evaluate_all as evaluate_opportunities
from app.services.signal_tracking import evaluate_due_outcomes, track_signal
from app.services.verification import (
    STATE_AR,
    VERIFIED,
    consumption_state,
)
from app.signals.engine import build_signal

logger = logging.getLogger(__name__)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _verification_problem(verification: dict, symbol: str, reference_date=None) -> dict | None:
    """Return the blocking verification entry, or None when execution-verified.

    Fail closed: the stored verdict is revalidated at consumption time
    (freshness, legacy records, session alignment).  Only a revalidated
    ``VERIFIED`` reference passes.
    """
    consumed = consumption_state(verification, symbol, reference_date=reference_date)
    if consumed["state"] == VERIFIED:
        return None
    entry = dict((verification.get("symbols") or {}).get(symbol) or {})
    entry.update(
        {
            "state": consumed["state"],
            "reason": consumed.get("reason") or consumed["state"].lower(),
            "state_ar": consumed.get("state_ar"),
            "reference_verified": consumed.get("reference_verified", False),
            "report_age_minutes": consumed.get("report_age_minutes"),
        }
    )
    return entry


def _execution_block_note(state: str, grade_reasons: list[str] | None = None) -> str:
    reason = STATE_AR.get(state, "تعذّر التحقق من سعر الإغلاق الأخير.")
    note = f"صلاحية التنفيذ موقوفة: تحقق المرجع — {reason}"
    if grade_reasons:
        note += " بيانات التنفيذ — " + "؛ ".join(grade_reasons) + "."
    return note + " الإشارة البحثية محفوظة كما هي."


def _apply_execution_gate(
    payload: dict,
    state: str,
    execution_grade: bool,
    execution_block_reasons: list[str] | None = None,
) -> None:
    """Annotate research vs execution eligibility; never alter the research call.

    Reference verification alone never authorises execution.  Execution also
    requires an execution-grade candle.  The research action (BUY/SELL/HOLD)
    and its plan are preserved, and missing evidence is never rewritten into an
    artificial HOLD.
    """
    action = (payload.get("action") or "").upper()
    reasons = list(execution_block_reasons or [])
    eligible = (
        action in ("BUY", "SELL")
        and state == VERIFIED
        and execution_grade is True
    )
    payload["verification_state"] = state
    payload["reference_verified"] = state == VERIFIED
    payload["execution_grade"] = execution_grade is True
    payload["execution_block_reasons"] = reasons
    payload["execution_eligible"] = eligible
    if action in ("BUY", "SELL") and not eligible:
        payload["risks"] = ([_execution_block_note(state, reasons)] + list(payload.get("risks") or []))[:6]


def _apply(row: Signal, payload: dict, stock: Stock, now: datetime) -> None:
    row.action = payload["action"]
    row.total_score = payload["total_score"]
    row.technical_score = payload["technical_score"]
    row.fundamental_score = payload["fundamental_score"]
    row.news_score = payload["news_score"]
    row.price = payload["price"]
    row.reasons = payload["reasons"]
    row.risks = payload["risks"]
    row.entry_low = payload["entry_low"]
    row.entry_high = payload["entry_high"]
    row.stop_loss = payload["stop_loss"]
    row.target1 = payload["target1"]
    row.target2 = payload["target2"]
    row.risk_reward = payload["risk_reward"]
    row.data_freshness = payload["data_freshness"]
    row.trend = payload.get("trend", "sideways")
    row.is_demo = stock.is_demo


def _track_row(db: Session, row: Signal, stock: Stock, summary: dict) -> None:
    """Attach Phase 2.2 tracking; never let bookkeeping break signal storage."""
    snapshot = None
    if row.action in ("BUY", "SELL"):
        try:
            snapshot, _created = create_snapshot(db, stock.id)
        except SnapshotError as exc:
            logger.info("Snapshot skipped for %s: %s", stock.symbol, exc)
    try:
        created = track_signal(db, row, stock, snapshot=snapshot)
        summary["tracked"] = summary.get("tracked", 0) + len(created)
    except Exception:  # tracking must not break the signal cycle
        db.rollback()
        logger.exception("Signal tracking failed for %s", stock.symbol)


def generate_signals(db: Session, symbols: list[str] | None = None) -> dict:
    config = get_signal_config(db)
    now = datetime.now(timezone.utc)
    stocks = db.scalars(select(Stock).where(Stock.is_active.is_(True))).all()
    if symbols:
        stocks = [s for s in stocks if s.symbol in set(symbols)]

    summary = {"created": 0, "updated": 0, "skipped": 0, "gated": 0, "notified": 0, "errors": []}
    pref = alerts.get_alert_preferences(db)
    verification = get_setting(db, "tv_stock_verification", {})

    for stock in stocks:
        try:
            prices = prices_df(db, stock.id, limit=420)
            fund = db.scalar(
                select(Fundamental)
                .where(Fundamental.stock_id == stock.id)
                .order_by(Fundamental.as_of.desc())
                .limit(1)
            )
            news_score, news_briefs, _ = score_news(db, stock.id)
            payload = build_signal(stock, prices, fund, news_score, news_briefs, config)
            if payload is None:
                summary["skipped"] += 1
                continue

            reference_date = None
            if prices is not None and not prices.empty:
                reference_date = prices.iloc[-1]["date"]
            problem = _verification_problem(verification, stock.symbol, reference_date=reference_date)
            verification_state = problem["state"] if problem is not None else VERIFIED
            grade = latest_final_candle_grade(db, stock.id)
            _apply_execution_gate(
                payload,
                verification_state,
                grade["execution_grade"],
                grade["execution_block_reasons"],
            )
            if payload["action"] != "HOLD" and not payload.get("execution_eligible", False):
                summary["gated"] += 1

            latest = db.scalar(
                select(Signal)
                .where(Signal.stock_id == stock.id)
                .order_by(Signal.created_at.desc(), Signal.id.desc())
                .limit(1)
            )

            if latest is not None:
                age_h = (now - _aware(latest.created_at)).total_seconds() / 3600
                if latest.action == payload["action"] and age_h < float(config["cooldown_hours"]):
                    # Same view inside cooldown: refresh in place, no duplicate row.
                    _apply(latest, payload, stock, now)
                    latest.created_at = now
                    latest.status = "CONTINUING"
                    db.commit()
                    summary["updated"] += 1
                    continue
                payload["prev_signal_id"] = latest.id
                if latest.action != payload["action"]:
                    latest.status = "INVALIDATED"
                    payload["status"] = "NEW"
                else:
                    payload["status"] = "CONTINUING"
            else:
                payload["status"] = "NEW"

            row = Signal(
                stock_id=stock.id,
                created_at=now,
                status=payload["status"],
                prev_signal_id=payload.get("prev_signal_id"),
                **{
                    k: payload[k]
                    for k in (
                        "action",
                        "total_score",
                        "technical_score",
                        "fundamental_score",
                        "news_score",
                        "price",
                        "reasons",
                        "risks",
                        "entry_low",
                        "entry_high",
                        "stop_loss",
                        "target1",
                        "target2",
                        "risk_reward",
                        "data_freshness",
                        "trend",
                    )
                },
                is_demo=stock.is_demo,
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            summary["created"] += 1
            _track_row(db, row, stock, summary)
            if (
                row.status == "NEW"
                and row.action in ("BUY", "SELL")
                and payload.get("execution_eligible", False)
            ):
                if alerts.notify_for_signal(db, row, stock, pref) is not None:
                    summary["notified"] += 1
        except Exception as exc:  # pragma: no cover - defensive
            db.rollback()
            logger.exception("Signal generation failed for %s", stock.symbol)
            summary["errors"].append(f"{stock.symbol}: {exc}")

    set_setting(
        db,
        "signals_last_run",
        {"at": now.isoformat(), "summary": summary},
    )
    return summary


# The scheduler and a manual refresh can land on the same minute; a second
# full cycle must not start while the first is mid-write.
_refresh_lock = threading.Lock()


def refresh_all(db: Session) -> dict:
    if not _refresh_lock.acquire(blocking=False):
        logger.info("Refresh cycle already running; concurrent request skipped")
        return {
            "ok": False,
            "busy": True,
            "reason_ar": "دورة تحديث أخرى قيد التشغيل؛ لم تبدأ دورة جديدة.",
        }
    try:
        sync_stats = sync_market_data(db)
        signal_stats = generate_signals(db)
        try:
            outcomes = evaluate_due_outcomes(db)
        except Exception as exc:  # outcome bookkeeping must not fail the cycle
            logger.warning("Outcome evaluation failed: %s", exc)
            outcomes = {"error": str(exc)[:200]}
        try:
            opportunity_stats = evaluate_opportunities(db)
        except Exception as exc:  # research layer must not fail the signal cycle
            db.rollback()
            logger.exception("Opportunity evaluation failed")
            opportunity_stats = {"available": False, "error": str(exc)[:200]}
        try:
            forward_stats = run_forward_evaluation(db)
        except Exception as exc:  # forward evaluation must not fail the signal cycle
            db.rollback()
            logger.exception("Forward evaluation failed")
            forward_stats = {"available": False, "error": str(exc)[:200]}
        result = {
            "ok": True,
            "sync": sync_stats,
            "signals": signal_stats,
            "outcomes": outcomes,
            "opportunities": opportunity_stats,
            "forward_evaluation": forward_stats,
        }
        set_setting(
            db,
            "last_cycle",
            {"at": datetime.now(timezone.utc).isoformat(), "ok": True, "result": result},
        )
        return result
    except Exception as exc:
        db.rollback()
        logger.exception("Refresh cycle failed")
        set_setting(
            db,
            "last_cycle",
            {"at": datetime.now(timezone.utc).isoformat(), "ok": False, "error": str(exc)},
        )
        raise
    finally:
        _refresh_lock.release()
