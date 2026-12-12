from __future__ import annotations

import logging

from sqlalchemy import select

from app.database.session import SessionLocal
from app.models.entities import AlertPreference, Stock, WatchlistItem
from app.services.config_store import get_alert_preferences
from app.services.market_data import sync_market_data
from app.services.pipeline import generate_signals

logger = logging.getLogger(__name__)


def seed_if_needed() -> None:
    db = SessionLocal()
    try:
        has_stocks = db.scalar(select(Stock.id).limit(1)) is not None
        if not has_stocks:
            logger.info("Seeding database with market data from the active provider...")
            sync_market_data(db)
            generate_signals(db)
            for symbol in ("COMI", "TMGH", "SWDY"):
                stock = db.scalar(select(Stock).where(Stock.symbol == symbol))
                if stock and db.scalar(select(WatchlistItem).where(WatchlistItem.stock_id == stock.id)) is None:
                    db.add(WatchlistItem(stock_id=stock.id))
            db.commit()
            logger.info("Seed complete.")
        else:
            get_alert_preferences(db)
            if db.scalar(select(AlertPreference.id).limit(1)) is None:
                db.add(AlertPreference(id=1))
                db.commit()
            if db.scalar(select(WatchlistItem.id).limit(1)) is None:
                for symbol in ("COMI", "TMGH", "SWDY"):
                    stock = db.scalar(select(Stock).where(Stock.symbol == symbol))
                    if stock:
                        db.add(WatchlistItem(stock_id=stock.id))
                db.commit()
    finally:
        db.close()
