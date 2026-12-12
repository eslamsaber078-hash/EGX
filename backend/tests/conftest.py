import os
import tempfile
from pathlib import Path

import pytest

TEST_DB = Path(tempfile.gettempdir()) / "egx_test.db"
if TEST_DB.exists():
    TEST_DB.unlink()

os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB.as_posix()}"
os.environ["SEED_ON_STARTUP"] = "false"
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["DEMO_MODE"] = "true"
os.environ["MARKET_DATA_PROVIDER"] = "demo"
os.environ["NEWS_PROVIDER"] = "none"
os.environ["API_AUTH_TOKEN"] = "test-secret-key"

TEST_API_KEY = "test-secret-key"


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        c.headers.update({"X-API-Key": TEST_API_KEY})
        yield c


@pytest.fixture(scope="session")
def seeded_client(client):
    from app.database.session import SessionLocal
    from app.services.market_data import sync_market_data
    from app.services.pipeline import generate_signals

    db = SessionLocal()
    try:
        sync_market_data(db)
        generate_signals(db)
    finally:
        db.close()
    return client
