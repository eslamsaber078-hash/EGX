"""phase 2.2 data integrity foundation

Adds candle lifecycle (PROVISIONAL/FINAL), adjustment provenance, trading
calendar, corporate actions, immutable feature snapshots and signal tracking.

Legacy rows are backfilled without touching any OHLCV value:
  * status      -> FINAL
  * received_at -> fetched_at
  * finalized_at-> fetched_at
  * raw_*        remain NULL (the original raw prices were never stored)
  * YAHOO rows   -> LEGACY_ADJUSTED / PROVIDER_ADJCLOSE_RATIO
  * volume_basis -> RAW

Revision ID: 7c9f2a4b6d10
Revises: 61e37f2b5fe3
Create Date: 2026-12-06
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "7c9f2a4b6d10"
down_revision: Union[str, Sequence[str], None] = "61e37f2b5fe3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # --- prices_daily: lifecycle + adjustment provenance -------------------
    op.add_column(
        "prices_daily",
        sa.Column("status", sa.String(length=12), nullable=False, server_default="PROVISIONAL"),
    )
    op.add_column("prices_daily", sa.Column("received_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("prices_daily", sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("prices_daily", sa.Column("raw_open", sa.Float(), nullable=True))
    op.add_column("prices_daily", sa.Column("raw_high", sa.Float(), nullable=True))
    op.add_column("prices_daily", sa.Column("raw_low", sa.Float(), nullable=True))
    op.add_column("prices_daily", sa.Column("raw_close", sa.Float(), nullable=True))
    op.add_column("prices_daily", sa.Column("adj_factor", sa.Float(), nullable=True))
    op.add_column(
        "prices_daily",
        sa.Column("adjustment_status", sa.String(length=20), nullable=False, server_default="UNKNOWN"),
    )
    op.add_column(
        "prices_daily",
        sa.Column("adjustment_method", sa.String(length=50), nullable=False, server_default=""),
    )
    op.add_column(
        "prices_daily",
        sa.Column("adjustment_source", sa.String(length=50), nullable=False, server_default=""),
    )
    op.add_column(
        "prices_daily",
        sa.Column("volume_basis", sa.String(length=20), nullable=False, server_default="UNKNOWN"),
    )

    # Backfill in place: every stored bar predates today's session and was
    # written once, so FINAL/fetched_at are the truthful values. OHLCV is not
    # referenced anywhere in these statements.
    op.execute(
        "UPDATE prices_daily SET status = 'FINAL', received_at = fetched_at, finalized_at = fetched_at"
    )
    op.execute(
        """
        UPDATE prices_daily SET
            adjustment_status = CASE WHEN source = 'YAHOO' THEN 'LEGACY_ADJUSTED' ELSE 'UNKNOWN' END,
            adjustment_method = CASE WHEN source = 'YAHOO' THEN 'PROVIDER_ADJCLOSE_RATIO' ELSE '' END,
            adjustment_source = source,
            volume_basis = 'UNKNOWN'
        """
    )
    op.alter_column("prices_daily", "received_at", nullable=False)
    op.create_index("ix_prices_daily_status", "prices_daily", ["status"], unique=False)

    # --- trading calendar ---------------------------------------------------
    op.create_table(
        "trading_calendar",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="UNKNOWN"),
        sa.Column("source", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("observed_price_rows", sa.Integer(), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("date", name="uq_trading_calendar_date"),
    )
    op.create_index("ix_trading_calendar_date", "trading_calendar", ["date"], unique=False)
    op.create_index("ix_trading_calendar_status", "trading_calendar", ["status"], unique=False)

    # Seed one UNKNOWN row per stored date with the row count as *evidence*.
    # No stored bar is allowed to promote a date to OFFICIAL_SESSION.
    op.execute(
        """
        INSERT INTO trading_calendar
            (date, status, source, confidence, observed_price_rows, evidence, created_at, updated_at)
        SELECT date, 'UNKNOWN', 'OBSERVED_PRICE_ROWS', 0.0, COUNT(*),
               'عدد الصفوف السعرية المخزنة فقط؛ لا يوجد مصدر تقويم رسمي مسجل لهذا التاريخ',
               now(), now()
        FROM prices_daily
        GROUP BY date
        ON CONFLICT (date) DO NOTHING
        """
    )

    # --- corporate actions (empty by design; no inference) -------------------
    op.create_table(
        "corporate_actions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("stock_id", sa.Integer(), nullable=False),
        sa.Column("ex_date", sa.Date(), nullable=False),
        sa.Column("action_type", sa.String(length=30), nullable=False),
        sa.Column("ratio", sa.Float(), nullable=True),
        sa.Column("factor", sa.Float(), nullable=True),
        sa.Column("source", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("confirmed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["stock_id"], ["stocks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("stock_id", "ex_date", "action_type", name="uq_corporate_action"),
    )
    op.create_index("ix_corporate_actions_stock_id", "corporate_actions", ["stock_id"], unique=False)
    op.create_index("ix_corporate_actions_ex_date", "corporate_actions", ["ex_date"], unique=False)

    # --- immutable feature snapshots ----------------------------------------
    op.create_table(
        "feature_snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("stock_id", sa.Integer(), nullable=False),
        sa.Column("symbol", sa.String(length=20), nullable=False),
        sa.Column("session_date", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data_source", sa.String(length=50), nullable=False, server_default=""),
        sa.Column("feature_version", sa.String(length=20), nullable=False, server_default="v1"),
        sa.Column("quality_status", sa.String(length=16), nullable=False, server_default="OK"),
        sa.Column("completeness", sa.Float(), nullable=False, server_default="0"),
        sa.Column("values", sa.JSON(), nullable=False),
        sa.Column("suspect_counts", sa.JSON(), nullable=False),
        sa.Column("exclusion_reasons", sa.JSON(), nullable=False),
        sa.Column("dataset_hash", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("snapshot_hash", sa.String(length=64), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.ForeignKeyConstraint(["stock_id"], ["stocks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "stock_id", "session_date", "feature_version", "snapshot_hash",
            name="uq_feature_snapshot_identity",
        ),
    )
    op.create_index("ix_feature_snapshots_stock_id", "feature_snapshots", ["stock_id"], unique=False)
    op.create_index("ix_feature_snapshots_symbol", "feature_snapshots", ["symbol"], unique=False)
    op.create_index("ix_feature_snapshots_session_date", "feature_snapshots", ["session_date"], unique=False)
    op.create_index("ix_feature_snapshots_snapshot_hash", "feature_snapshots", ["snapshot_hash"], unique=False)

    # --- signal tracking + outcomes -----------------------------------------
    op.create_table(
        "signal_tracking",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("stock_id", sa.Integer(), nullable=False),
        sa.Column("symbol", sa.String(length=20), nullable=False),
        sa.Column("signal_id", sa.Integer(), nullable=True),
        sa.Column("snapshot_id", sa.Integer(), nullable=True),
        sa.Column("signal_date", sa.Date(), nullable=False),
        sa.Column("signal_type", sa.String(length=10), nullable=False),
        sa.Column("horizon", sa.Integer(), nullable=False),
        sa.Column("strategy_version", sa.String(length=20), nullable=False, server_default="v1"),
        sa.Column("entry_price", sa.Float(), nullable=True),
        sa.Column("quality_status", sa.String(length=16), nullable=False, server_default="OK"),
        sa.Column("invalidation_conditions", sa.JSON(), nullable=False),
        sa.Column("invalidation_state", sa.String(length=16), nullable=False, server_default="ACTIVE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["stock_id"], ["stocks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["signal_id"], ["signals.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["feature_snapshots.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "stock_id", "signal_date", "signal_type", "horizon", "strategy_version",
            name="uq_signal_tracking_identity",
        ),
    )
    op.create_index("ix_signal_tracking_stock_id", "signal_tracking", ["stock_id"], unique=False)
    op.create_index("ix_signal_tracking_symbol", "signal_tracking", ["symbol"], unique=False)
    op.create_index("ix_signal_tracking_signal_id", "signal_tracking", ["signal_id"], unique=False)
    op.create_index("ix_signal_tracking_signal_date", "signal_tracking", ["signal_date"], unique=False)

    op.create_table(
        "signal_outcomes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tracking_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="PENDING"),
        sa.Column("sessions_elapsed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("entry_price", sa.Float(), nullable=True),
        sa.Column("exit_price", sa.Float(), nullable=True),
        sa.Column("return_pct", sa.Float(), nullable=True),
        sa.Column("max_adverse_pct", sa.Float(), nullable=True),
        sa.Column("max_favorable_pct", sa.Float(), nullable=True),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome_date", sa.Date(), nullable=True),
        sa.Column("data_quality", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.ForeignKeyConstraint(["tracking_id"], ["signal_tracking.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tracking_id", name="uq_signal_outcome_tracking"),
    )
    op.create_index("ix_signal_outcomes_tracking_id", "signal_outcomes", ["tracking_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_signal_outcomes_tracking_id", table_name="signal_outcomes")
    op.drop_table("signal_outcomes")
    op.drop_index("ix_signal_tracking_signal_date", table_name="signal_tracking")
    op.drop_index("ix_signal_tracking_signal_id", table_name="signal_tracking")
    op.drop_index("ix_signal_tracking_symbol", table_name="signal_tracking")
    op.drop_index("ix_signal_tracking_stock_id", table_name="signal_tracking")
    op.drop_table("signal_tracking")
    op.drop_index("ix_feature_snapshots_snapshot_hash", table_name="feature_snapshots")
    op.drop_index("ix_feature_snapshots_session_date", table_name="feature_snapshots")
    op.drop_index("ix_feature_snapshots_symbol", table_name="feature_snapshots")
    op.drop_index("ix_feature_snapshots_stock_id", table_name="feature_snapshots")
    op.drop_table("feature_snapshots")
    op.drop_index("ix_corporate_actions_ex_date", table_name="corporate_actions")
    op.drop_index("ix_corporate_actions_stock_id", table_name="corporate_actions")
    op.drop_table("corporate_actions")
    op.drop_index("ix_trading_calendar_status", table_name="trading_calendar")
    op.drop_index("ix_trading_calendar_date", table_name="trading_calendar")
    op.drop_table("trading_calendar")

    op.drop_index("ix_prices_daily_status", table_name="prices_daily")
    op.alter_column("prices_daily", "received_at", nullable=True)
    for column in (
        "volume_basis",
        "adjustment_source",
        "adjustment_method",
        "adjustment_status",
        "adj_factor",
        "raw_close",
        "raw_low",
        "raw_high",
        "raw_open",
        "finalized_at",
        "received_at",
        "status",
    ):
        op.drop_column("prices_daily", column)
