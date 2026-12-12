from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field, field_validator


class TradeRequest(BaseModel):
    symbol: str
    side: str
    quantity: float = Field(gt=0)
    price: float | None = Field(default=None, gt=0)

    @field_validator("side")
    @classmethod
    def validate_side(cls, v: str) -> str:
        v = v.upper()
        if v not in ("BUY", "SELL"):
            raise ValueError("side must be BUY or SELL")
        return v


class BacktestRequest(BaseModel):
    symbol: str
    capital: float = Field(default=100_000, gt=0)
    buy_threshold: float = Field(default=62, ge=0, le=100)
    sell_threshold: float = Field(default=40, ge=0, le=100)
    stop_atr: float = Field(default=2.0, gt=0, le=10)
    target_atr: float = Field(default=2.0, gt=0, le=20)
    max_hold_days: int = Field(default=20, ge=1, le=120)
    fee_rate: float = Field(default=0.0015, ge=0, le=0.02)
    slippage: float = Field(default=0.0005, ge=0, le=0.02)
    risk_pct: float = Field(default=1.0, ge=0.1, le=5)
    max_weight: float = Field(default=0.20, ge=0.05, le=1)
    start_date: date | None = None
    end_date: date | None = None
    split_date: date | None = None


class AlertSettingsUpdate(BaseModel):
    enabled: bool | None = None
    min_score: float | None = Field(default=None, ge=0, le=100)
    signal_types: list[str] | None = None
    watchlist_only: bool | None = None
    in_app: bool | None = None

    @field_validator("signal_types")
    @classmethod
    def validate_types(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return v
        allowed = {"BUY", "SELL", "HOLD"}
        cleaned = [x.upper() for x in v if x.upper() in allowed]
        return cleaned or ["BUY"]


class SignalConfigUpdate(BaseModel):
    weight_technical: float | None = Field(default=None, ge=0, le=1)
    weight_fundamental: float | None = Field(default=None, ge=0, le=1)
    weight_news: float | None = Field(default=None, ge=0, le=1)
    buy_threshold: float | None = Field(default=None, ge=50, le=100)
    sell_threshold: float | None = Field(default=None, ge=0, le=50)
    conviction_stretch: float | None = Field(default=None, ge=1, le=3)
    cooldown_hours: int | None = Field(default=None, ge=1, le=240)
    min_avg_turnover: float | None = Field(default=None, ge=0)
