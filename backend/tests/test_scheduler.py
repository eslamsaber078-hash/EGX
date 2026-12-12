from datetime import datetime

from app.tasks.scheduler import MARKET_CLOSE, MARKET_OPEN, auto_refresh_window, is_trading_day

# 2026-12-06 is a Sunday (EGX trading day); 2026-12-05 is a Saturday.
SUNDAY = datetime(2026, 12, 6, 10, 30)
SATURDAY = datetime(2026, 12, 5, 10, 30)


def test_window_open_inside_session():
    assert auto_refresh_window(SUNDAY) is True


def test_window_boundaries_are_inclusive():
    assert auto_refresh_window(SUNDAY.replace(hour=9, minute=45)) is True
    assert auto_refresh_window(SUNDAY.replace(hour=15, minute=20)) is True


def test_window_closed_outside_session():
    assert auto_refresh_window(SUNDAY.replace(hour=9, minute=44)) is False
    assert auto_refresh_window(SUNDAY.replace(hour=15, minute=21)) is False


def test_window_closed_on_weekend():
    assert auto_refresh_window(SATURDAY) is False


def test_trading_day_rules():
    assert is_trading_day(SUNDAY.date()) is True
    assert is_trading_day(SATURDAY.date()) is False
    assert MARKET_OPEN < MARKET_CLOSE
