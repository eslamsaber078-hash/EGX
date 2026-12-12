from __future__ import annotations

import logging
import threading
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.core.config import get_settings
from app.database.session import SessionLocal
from app.services.config_store import get_setting
from app.services.pipeline import refresh_all

logger = logging.getLogger(__name__)
CAIRO = ZoneInfo("Africa/Cairo")

# Official EGX closing holidays are announced per year; keep this configurable
# and extend it when the exchange publishes its calendar.
EGX_HOLIDAYS: set[date] = set()

# Regular session 10:00-14:30 Cairo; widen slightly for auctions and the close.
MARKET_OPEN = time(9, 45)
MARKET_CLOSE = time(15, 20)
AUTO_REFRESH_MINUTES = 10
MIN_SYNC_GAP_MINUTES = 8

_scheduler: BackgroundScheduler | None = None

# Serialize refresh jobs: the close-of-day cron and the in-session interval job
# can land on the same minute, and a double full sync would hammer the sources.
_refresh_lock = threading.Lock()


def is_trading_day(day: date) -> bool:
    return day.weekday() not in (4, 5) and day not in EGX_HOLIDAYS


def auto_refresh_window(now: datetime) -> bool:
    """True only inside an EGX session window on a trading day."""
    if not is_trading_day(now.date()):
        return False
    return MARKET_OPEN <= now.time() <= MARKET_CLOSE


def _refresh_job() -> None:
    if not is_trading_day(datetime.now(CAIRO).date()):
        logger.info("Skipping refresh: not an EGX trading day")
        return
    if not _refresh_lock.acquire(blocking=False):
        logger.info("Refresh already running; skipping scheduled close refresh")
        return
    db = SessionLocal()
    try:
        result = refresh_all(db)
        logger.info("Scheduled refresh finished: %s", result)
    except Exception:
        logger.exception("Scheduled refresh failed")
    finally:
        db.close()
        _refresh_lock.release()


def _auto_refresh_job() -> None:
    """Keep data and recommendations current during the session, not only on demand."""
    now = datetime.now(CAIRO)
    if not auto_refresh_window(now):
        return
    if not _refresh_lock.acquire(blocking=False):
        logger.info("Refresh already running; skipping auto refresh")
        return
    db = SessionLocal()
    try:
        last_raw = get_setting(db, "last_sync", {}).get("at")
        if last_raw:
            try:
                last_at = datetime.fromisoformat(last_raw)
                if last_at.tzinfo is None:
                    last_at = last_at.replace(tzinfo=timezone.utc)
                age_min = (datetime.now(timezone.utc) - last_at).total_seconds() / 60
                if age_min < MIN_SYNC_GAP_MINUTES:
                    return
            except ValueError:
                pass
        result = refresh_all(db)
        logger.info("Auto refresh finished: %s", result)
    except Exception:
        logger.exception("Auto refresh failed")
    finally:
        db.close()
        _refresh_lock.release()


def start_scheduler() -> BackgroundScheduler | None:
    global _scheduler
    settings = get_settings()
    if not settings.scheduler_enabled:
        return None
    if _scheduler is not None:
        return _scheduler
    _scheduler = BackgroundScheduler(timezone=CAIRO)
    # EGX regular session ends 14:30 Cairo; update shortly after close.
    _scheduler.add_job(
        _refresh_job,
        CronTrigger(day_of_week="sun,mon,tue,wed,thu", hour=15, minute=10, timezone=CAIRO),
        id="daily_refresh",
        coalesce=True,
        misfire_grace_time=3600,
        max_instances=1,
    )
    # During the session, sync and re-decide automatically every 10 minutes.
    _scheduler.add_job(
        _auto_refresh_job,
        IntervalTrigger(minutes=AUTO_REFRESH_MINUTES, timezone=CAIRO),
        id="auto_refresh",
        coalesce=True,
        misfire_grace_time=300,
        max_instances=1,
    )
    if auto_refresh_window(datetime.now(CAIRO)):
        _scheduler.add_job(
            _auto_refresh_job,
            "date",
            run_date=datetime.now(CAIRO) + timedelta(seconds=15),
            id="startup_refresh",
            misfire_grace_time=120,
            max_instances=1,
        )
    _scheduler.start()
    logger.info(
        "Scheduler started (session auto-refresh every %s min, daily close 15:10 Africa/Cairo)",
        AUTO_REFRESH_MINUTES,
    )
    return _scheduler


def shutdown_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
