from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    routes_backtest,
    routes_core,
    routes_opportunities,
    routes_portfolio,
    routes_signals,
    routes_stocks,
    ws,
)
from app.core.config import get_settings
from app.core.logging_config import configure_logging
from app.core.security import ApiKeyMiddleware
from app.database.session import init_db
from app.services.seed import seed_if_needed
from app.tasks.scheduler import shutdown_scheduler, start_scheduler

logger = logging.getLogger(__name__)
settings = get_settings()

# Loopback + private RFC1918 ranges only.  "*" in CORS_ORIGINS means "trusted LAN".
TRUSTED_ORIGIN_REGEX = (
    r"^https?://(localhost|127\.0\.0\.1"
    r"|10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3}"
    r"|172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})(:\d+)?$"
)


def _cors_config() -> dict:
    raw = settings.cors_origins.strip()
    if raw in ("", "*"):
        return {"allow_origin_regex": TRUSTED_ORIGIN_REGEX}
    return {"allow_origins": [o.strip() for o in raw.split(",") if o.strip()]}


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    init_db()
    if settings.seed_on_startup:
        try:
            seed_if_needed()
        except Exception:
            logger.exception("Seeding failed; the API will start with existing data (if any)")
    start_scheduler()
    yield
    shutdown_scheduler()


app = FastAPI(
    title="EGX Intelligence API",
    description="Personal Egyptian Exchange research and signal platform. No order execution.",
    version="1.0.0",
    lifespan=lifespan,
)

# Auth runs inside CORS so preflight still works and error responses carry CORS headers.
app.add_middleware(ApiKeyMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    **_cors_config(),
)

app.include_router(routes_core.router, prefix="/api", tags=["core"])
app.include_router(routes_stocks.router, prefix="/api", tags=["stocks"])
app.include_router(routes_signals.router, prefix="/api", tags=["signals"])
app.include_router(routes_portfolio.router, prefix="/api", tags=["portfolio"])
app.include_router(routes_backtest.router, prefix="/api", tags=["backtest"])
app.include_router(routes_opportunities.router, prefix="/api", tags=["opportunities"])
app.include_router(ws.router)


@app.get("/")
def root() -> dict:
    return {
        "name": "EGX Intelligence API",
        "status": "running",
        "docs": "/docs",
        "health": "/api/health",
        "mode": "DEMO" if settings.demo_mode else "LIVE",
    }
