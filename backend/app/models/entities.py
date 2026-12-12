from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Stock(Base):
    __tablename__ = "stocks"

    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    name_ar: Mapped[str] = mapped_column(String(200))
    sector: Mapped[str] = mapped_column(String(100), index=True)
    sector_ar: Mapped[str] = mapped_column(String(100))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    prices = relationship("PriceDaily", back_populates="stock", cascade="all, delete-orphan")
    signals = relationship("Signal", back_populates="stock", cascade="all, delete-orphan")


# Candle lifecycle: a bar for the current Cairo session is PROVISIONAL until the
# session closes; only FINAL bars may feed signals or outcome evaluation.
CANDLE_PROVISIONAL = "PROVISIONAL"
CANDLE_FINAL = "FINAL"

# Adjustment provenance. LEGACY_ADJUSTED marks pre-Phase-2.2 rows whose true raw
# prices were never stored (Yahoo adjclose was applied at parse time).
ADJ_RAW = "RAW"
ADJ_ADJUSTED = "ADJUSTED"
ADJ_LEGACY_ADJUSTED = "LEGACY_ADJUSTED"
ADJ_UNKNOWN = "UNKNOWN"


class PriceDaily(Base):
    __tablename__ = "prices_daily"
    __table_args__ = (UniqueConstraint("stock_id", "date", name="uq_price_stock_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id", ondelete="CASCADE"), index=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    volume: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(50), default="DEMO")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    status: Mapped[str] = mapped_column(String(12), default=CANDLE_PROVISIONAL, index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    raw_open: Mapped[float | None] = mapped_column(Float, nullable=True)
    raw_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    raw_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    raw_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    adj_factor: Mapped[float | None] = mapped_column(Float, nullable=True)
    adjustment_status: Mapped[str] = mapped_column(String(20), default=ADJ_UNKNOWN)
    adjustment_method: Mapped[str] = mapped_column(String(50), default="")
    adjustment_source: Mapped[str] = mapped_column(String(50), default="")
    volume_basis: Mapped[str] = mapped_column(String(20), default="UNKNOWN")

    # Phase 2.5: data quality provenance
    volume_issue: Mapped[str | None] = mapped_column(String(30), nullable=True)  # e.g. "zero_volume", "unknown_basis", "abnormal_volume"
    envelope_issue: Mapped[str | None] = mapped_column(String(30), nullable=True)   # e.g. "suspect_envelope", "repaired"
    suspect_flag: Mapped[bool] = mapped_column(Boolean, default=False)               # corporate-action signature detected

    stock = relationship("Stock", back_populates="prices")


class IndexDaily(Base):
    __tablename__ = "indices_daily"
    __table_args__ = (UniqueConstraint("symbol", "date", name="uq_index_symbol_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), index=True)
    name_ar: Mapped[str] = mapped_column(String(100))
    date: Mapped[date] = mapped_column(Date, index=True)
    close: Mapped[float] = mapped_column(Float)
    change_pct: Mapped[float] = mapped_column(Float, default=0.0)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)


class Fundamental(Base):
    __tablename__ = "fundamentals"

    id: Mapped[int] = mapped_column(primary_key=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id", ondelete="CASCADE"), index=True)
    period: Mapped[str] = mapped_column(String(20))
    as_of: Mapped[date] = mapped_column(Date)
    revenue_growth: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_income_growth: Mapped[float | None] = mapped_column(Float, nullable=True)
    eps: Mapped[float | None] = mapped_column(Float, nullable=True)
    pe: Mapped[float | None] = mapped_column(Float, nullable=True)
    pb: Mapped[float | None] = mapped_column(Float, nullable=True)
    debt_to_equity: Mapped[float | None] = mapped_column(Float, nullable=True)
    operating_cash_flow: Mapped[float | None] = mapped_column(Float, nullable=True)
    profit_margin: Mapped[float | None] = mapped_column(Float, nullable=True)
    dividend_yield: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(100))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)


class NewsItem(Base):
    __tablename__ = "news_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    stock_id: Mapped[int | None] = mapped_column(ForeignKey("stocks.id", ondelete="SET NULL"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(300))
    summary: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(String(500), default="")
    source: Mapped[str] = mapped_column(String(100), default="")
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    sentiment: Mapped[str] = mapped_column(String(10), default="neutral")
    impact: Mapped[str] = mapped_column(String(10), default="low")
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)


class Signal(Base):
    __tablename__ = "signals"

    id: Mapped[int] = mapped_column(primary_key=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    action: Mapped[str] = mapped_column(String(10), index=True)
    total_score: Mapped[float] = mapped_column(Float)
    technical_score: Mapped[float] = mapped_column(Float)
    fundamental_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    news_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    price: Mapped[float] = mapped_column(Float)
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    risks: Mapped[list] = mapped_column(JSON, default=list)
    entry_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    target1: Mapped[float | None] = mapped_column(Float, nullable=True)
    target2: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_reward: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="NEW")
    trend: Mapped[str] = mapped_column(String(10), default="sideways")
    data_freshness: Mapped[str] = mapped_column(String(50), default="")
    prev_signal_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)

    stock = relationship("Stock", back_populates="signals")


class WatchlistItem(Base):
    __tablename__ = "watchlist"

    id: Mapped[int] = mapped_column(primary_key=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id", ondelete="CASCADE"), unique=True)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Position(Base):
    __tablename__ = "positions"

    id: Mapped[int] = mapped_column(primary_key=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id", ondelete="CASCADE"), unique=True)
    quantity: Mapped[float] = mapped_column(Float)
    avg_price: Mapped[float] = mapped_column(Float)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(primary_key=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id", ondelete="CASCADE"), index=True)
    side: Mapped[str] = mapped_column(String(5))
    quantity: Mapped[float] = mapped_column(Float)
    price: Mapped[float] = mapped_column(Float)
    fee: Mapped[float] = mapped_column(Float, default=0.0)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AlertPreference(Base):
    __tablename__ = "alert_preferences"

    id: Mapped[int] = mapped_column(primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    min_score: Mapped[float] = mapped_column(Float, default=65.0)
    signal_types: Mapped[list] = mapped_column(JSON, default=lambda: ["BUY"])
    watchlist_only: Mapped[bool] = mapped_column(Boolean, default=False)
    in_app: Mapped[bool] = mapped_column(Boolean, default=True)


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    signal_id: Mapped[int | None] = mapped_column(ForeignKey("signals.id", ondelete="SET NULL"), nullable=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)


class BacktestRun(Base):
    __tablename__ = "backtest_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id", ondelete="CASCADE"), index=True)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    equity_curve: Mapped[list] = mapped_column(JSON, default=list)
    trades: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------------------------------------------------------------------------
# Phase 2.2 — Data Integrity Foundation
# ---------------------------------------------------------------------------

CAL_OFFICIAL_SESSION = "OFFICIAL_SESSION"
CAL_OFFICIAL_HOLIDAY = "OFFICIAL_HOLIDAY"
CAL_MARKET_SUSPENSION = "MARKET_SUSPENSION"
CAL_PROVIDER_OUTAGE = "PROVIDER_OUTAGE"
CAL_UNKNOWN = "UNKNOWN"


class TradingCalendar(Base):
    """One row per market date.

    Status is only ever set from an official source or an explicit operator
    decision. ``observed_price_rows`` records evidence from stored prices but
    never upgrades an UNKNOWN date on its own — absence of bars is not proof
    of a holiday and a flat bar is not proof of a session.
    """

    __tablename__ = "trading_calendar"
    __table_args__ = (UniqueConstraint("date", name="uq_trading_calendar_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(24), default=CAL_UNKNOWN, index=True)
    source: Mapped[str] = mapped_column(String(100), default="")
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    observed_price_rows: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CorporateAction(Base):
    """Confirmed corporate actions only. Never populated by inference."""

    __tablename__ = "corporate_actions"
    __table_args__ = (
        UniqueConstraint("stock_id", "ex_date", "action_type", name="uq_corporate_action"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id", ondelete="CASCADE"), index=True)
    ex_date: Mapped[date] = mapped_column(Date, index=True)
    action_type: Mapped[str] = mapped_column(String(30))
    ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    factor: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(100), default="")
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


SNAPSHOT_QUALITY_OK = "OK"
SNAPSHOT_QUALITY_DEGRADED = "DEGRADED"
SNAPSHOT_QUALITY_INVALID = "INVALID"


class FeatureSnapshot(Base):
    """Immutable feature set for one stock on one finalized session.

    ``snapshot_hash`` is a canonical hash over (stock symbol, session date,
    feature version, quality, sorted values). Recomputing identical inputs
    returns the existing row; changed inputs create a new row with an
    incremented ``revision`` — old rows are never mutated or deleted.
    """

    __tablename__ = "feature_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "stock_id", "session_date", "feature_version", "snapshot_hash",
            name="uq_feature_snapshot_identity",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id", ondelete="CASCADE"), index=True)
    symbol: Mapped[str] = mapped_column(String(20), index=True)
    session_date: Mapped[date] = mapped_column(Date, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    data_source: Mapped[str] = mapped_column(String(50), default="")
    feature_version: Mapped[str] = mapped_column(String(20), default="v1")
    quality_status: Mapped[str] = mapped_column(String(16), default=SNAPSHOT_QUALITY_OK)
    completeness: Mapped[float] = mapped_column(Float, default=0.0)
    values: Mapped[dict] = mapped_column(JSON, default=dict)
    suspect_counts: Mapped[dict] = mapped_column(JSON, default=dict)
    exclusion_reasons: Mapped[list] = mapped_column(JSON, default=list)
    dataset_hash: Mapped[str] = mapped_column(String(64), default="")
    snapshot_hash: Mapped[str] = mapped_column(String(64), index=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)


SIGNAL_TRACK_ACTIVE = "ACTIVE"
SIGNAL_TRACK_INVALIDATED = "INVALIDATED"
SIGNAL_TRACK_EXPIRED = "EXPIRED"

OUTCOME_PENDING = "PENDING"
OUTCOME_COMPLETED = "COMPLETED"
OUTCOME_INVALID = "INVALID"


class SignalTracking(Base):
    """Forward-tracking record for a signal at a fixed horizon.

    No probability or expected-return field exists by design; the only
    factual outcome is stored in :class:`SignalOutcome` once the horizon has
    actually elapsed in finalized sessions.
    """

    __tablename__ = "signal_tracking"
    __table_args__ = (
        UniqueConstraint(
            "stock_id", "signal_date", "signal_type", "horizon", "strategy_version",
            name="uq_signal_tracking_identity",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id", ondelete="CASCADE"), index=True)
    symbol: Mapped[str] = mapped_column(String(20), index=True)
    signal_id: Mapped[int | None] = mapped_column(
        ForeignKey("signals.id", ondelete="SET NULL"), nullable=True, index=True
    )
    snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("feature_snapshots.id", ondelete="SET NULL"), nullable=True
    )
    signal_date: Mapped[date] = mapped_column(Date, index=True)
    signal_type: Mapped[str] = mapped_column(String(10))
    horizon: Mapped[int] = mapped_column(Integer)
    strategy_version: Mapped[str] = mapped_column(String(20), default="v1")
    entry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    quality_status: Mapped[str] = mapped_column(String(16), default=SNAPSHOT_QUALITY_OK)
    invalidation_conditions: Mapped[list] = mapped_column(JSON, default=list)
    invalidation_state: Mapped[str] = mapped_column(String(16), default=SIGNAL_TRACK_ACTIVE)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    outcome = relationship(
        "SignalOutcome", back_populates="tracking", uselist=False, cascade="all, delete-orphan"
    )


class SignalOutcome(Base):
    __tablename__ = "signal_outcomes"
    __table_args__ = (UniqueConstraint("tracking_id", name="uq_signal_outcome_tracking"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tracking_id: Mapped[int] = mapped_column(
        ForeignKey("signal_tracking.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(16), default=OUTCOME_PENDING)
    sessions_elapsed: Mapped[int] = mapped_column(Integer, default=0)
    entry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_adverse_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_favorable_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outcome_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    data_quality: Mapped[str] = mapped_column(String(16), default="")
    notes: Mapped[str] = mapped_column(Text, default="")

    tracking = relationship("SignalTracking", back_populates="outcome")


class OpportunityScore(Base):
    """One rule-based research score per stock, session and horizon.

    Research only: ``opportunity_score`` is a 0-100 scale, never a
    probability and never a recommendation. ``eligible``/``listed`` record the
    policy decision; excluded rows keep their sub-scores so the exclusion can
    be audited. The identity is unique per (stock, session, horizon, strategy
    version), so recomputing the same day in place is safe.
    """

    __tablename__ = "opportunity_scores"
    __table_args__ = (
        UniqueConstraint(
            "stock_id", "session_date", "horizon", "strategy_version",
            name="uq_opportunity_identity",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id", ondelete="CASCADE"), index=True)
    symbol: Mapped[str] = mapped_column(String(20), index=True)
    session_date: Mapped[date] = mapped_column(Date, index=True)
    horizon: Mapped[int] = mapped_column(Integer)
    strategy_version: Mapped[str] = mapped_column(String(20), default="v1")
    scoring_version: Mapped[str] = mapped_column(String(20), default="v1")
    feature_version: Mapped[str] = mapped_column(String(20), default="v1")
    snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("feature_snapshots.id", ondelete="SET NULL"), nullable=True, index=True
    )
    eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    listed: Mapped[bool] = mapped_column(Boolean, default=False)
    exclusion_reasons: Mapped[list] = mapped_column(JSON, default=list)
    opportunity_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    momentum_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    trend_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    liquidity_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    signal_strength: Mapped[str] = mapped_column(String(16), default="NONE")
    data_quality_status: Mapped[str] = mapped_column(String(16), default="")
    calendar_status: Mapped[str] = mapped_column(String(24), default="UNKNOWN")
    features: Mapped[dict] = mapped_column(JSON, default=dict)
    contributing_factors: Mapped[list] = mapped_column(JSON, default=list)
    warning_factors: Mapped[list] = mapped_column(JSON, default=list)
    invalidation_conditions: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


FORWARD_PENDING = "PENDING"
FORWARD_COMPLETED = "COMPLETED"
FORWARD_INVALID = "INVALID"

FORWARD_QUALITY_OK = "FINAL_OK"
FORWARD_QUALITY_SUSPECT_WINDOW = "FINAL_SUSPECT_WINDOW"
FORWARD_QUALITY_GAPPED_WINDOW = "FINAL_GAPPED_WINDOW"


class OpportunityForward(Base):
    """Prospective outcome of one persisted opportunity score (Phase 2.4).

    The score-side fields are copied from :class:`OpportunityScore` at row
    creation, so later score recomputation cannot rewrite the evaluation.
    ``entry_date`` is the first observed FINAL session strictly after the
    evaluation date; the horizon counts observed sessions after that date with
    the entry session as session 1. Rows become terminal once
    ``outcome_status`` leaves ``PENDING`` and are never updated afterwards.
    """

    __tablename__ = "opportunity_forward"
    __table_args__ = (
        UniqueConstraint("opportunity_score_id", name="uq_forward_opportunity_score"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    opportunity_score_id: Mapped[int] = mapped_column(
        ForeignKey("opportunity_scores.id", ondelete="CASCADE"), index=True
    )
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id", ondelete="CASCADE"), index=True)
    symbol: Mapped[str] = mapped_column(String(20), index=True)
    evaluation_date: Mapped[date] = mapped_column(Date, index=True)
    horizon: Mapped[int] = mapped_column(Integer, index=True)
    opportunity_score: Mapped[float] = mapped_column(Float)
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    listed: Mapped[bool] = mapped_column(Boolean, default=False)
    strategy_version: Mapped[str] = mapped_column(String(20), default="v1")
    scoring_version: Mapped[str] = mapped_column(String(20), default="v1")
    feature_version: Mapped[str] = mapped_column(String(20), default="v1")
    snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("feature_snapshots.id", ondelete="SET NULL"), nullable=True
    )
    calendar_status: Mapped[str] = mapped_column(String(24), default="UNKNOWN")
    entry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    entry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    forward_return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_adverse_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_favorable_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    sessions_elapsed: Mapped[int] = mapped_column(Integer, default=0)
    outcome_status: Mapped[str] = mapped_column(String(16), default=FORWARD_PENDING, index=True)
    data_quality: Mapped[str] = mapped_column(String(32), default="")
    reason_ar: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
