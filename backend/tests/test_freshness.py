from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from app.services.freshness import ACTIVE, EXPIRED, HOLD, INVALIDATED, is_actionable, signal_state


def sig(action="BUY", status="NEW", data_freshness="حديث", created_at=None):
    return SimpleNamespace(
        action=action,
        status=status,
        data_freshness=data_freshness,
        created_at=created_at or datetime.now(timezone.utc),
    )


def test_fresh_buy_is_active_and_actionable():
    state = signal_state(sig(), reference_date=date.today())
    assert state["state"] == ACTIVE
    assert state["actionable"] is True
    assert state["state_ar"] == "سارية"


def test_fresh_sell_is_actionable():
    assert is_actionable(sig(action="SELL"), reference_date=date.today()) is True


def test_fresh_hold_is_not_actionable():
    state = signal_state(sig(action="HOLD"), reference_date=date.today())
    assert state["state"] == HOLD
    assert state["actionable"] is False


def test_stale_buy_expires_and_is_not_actionable():
    state = signal_state(sig(), reference_date=date.today() - timedelta(days=10))
    assert state["state"] == EXPIRED
    assert state["actionable"] is False
    assert state["age_days"] >= 10


def test_signal_without_reference_falls_back_to_its_own_timestamp():
    old = datetime.now(timezone.utc) - timedelta(days=30)
    state = signal_state(sig(created_at=old))
    assert state["state"] == EXPIRED
    assert state["actionable"] is False


def test_flagged_stale_data_expires_even_if_recent():
    state = signal_state(sig(data_freshness="قديمة — آخر بيانات موثوقة منذ 9 أيام"), reference_date=date.today())
    assert state["state"] == EXPIRED
    assert state["actionable"] is False


def test_invalidated_status_wins_over_fresh_data():
    state = signal_state(sig(status="INVALIDATED"), reference_date=date.today())
    assert state["state"] == INVALIDATED
    assert state["actionable"] is False
    assert state["state_ar"] == "ملغاة"


def test_custom_max_stale_days_is_respected():
    ref = date.today() - timedelta(days=3)
    assert signal_state(sig(), reference_date=ref, max_stale_days=5)["state"] == ACTIVE
    assert signal_state(sig(), reference_date=ref, max_stale_days=2)["state"] == EXPIRED


def test_unknown_action_is_not_actionable_even_when_fresh():
    state = signal_state(sig(action=""), reference_date=date.today())
    assert state["state"] == ACTIVE
    assert state["actionable"] is False
