from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import AlertPreference, AppSetting


def default_signal_config() -> dict:
    s = get_settings()
    return {
        "weight_technical": s.weight_technical,
        "weight_fundamental": s.weight_fundamental,
        "weight_news": s.weight_news,
        "buy_threshold": s.buy_threshold,
        "sell_threshold": s.sell_threshold,
        "conviction_stretch": s.conviction_stretch,
        "cooldown_hours": s.signal_cooldown_hours,
        "min_avg_turnover": s.min_avg_turnover,
        "max_stale_days": s.max_stale_days,
    }


def get_signal_config(db: Session) -> dict:
    cfg = default_signal_config()
    row = db.get(AppSetting, "signal_config")
    if row and isinstance(row.value, dict):
        cfg.update({k: v for k, v in row.value.items() if v is not None})
    weights = [cfg["weight_technical"], cfg["weight_fundamental"], cfg["weight_news"]]
    total = sum(w for w in weights if w >= 0)
    if total > 0:
        cfg["weight_technical"] = round(cfg["weight_technical"] / total, 4)
        cfg["weight_fundamental"] = round(cfg["weight_fundamental"] / total, 4)
        cfg["weight_news"] = round(cfg["weight_news"] / total, 4)
    return cfg


def save_signal_config(db: Session, payload: dict) -> dict:
    row = db.get(AppSetting, "signal_config")
    if row is None:
        row = AppSetting(key="signal_config", value={})
        db.add(row)
    merged = dict(row.value or {})
    merged.update(payload)
    row.value = merged
    db.commit()
    return get_signal_config(db)


def get_alert_preferences(db: Session) -> AlertPreference:
    pref = db.get(AlertPreference, 1)
    if pref is None:
        pref = AlertPreference(id=1)
        db.add(pref)
        db.commit()
        db.refresh(pref)
    return pref


def set_setting(db: Session, key: str, value: dict) -> None:
    row = db.get(AppSetting, key)
    if row is None:
        row = AppSetting(key=key, value=value)
        db.add(row)
    else:
        row.value = value
    db.commit()


def get_setting(db: Session, key: str, default: dict | None = None) -> dict:
    row = db.get(AppSetting, key)
    return row.value if row and row.value is not None else (default or {})
