"""phase 2.3 early opportunity scores

Adds ``opportunity_scores``: one rule-based research score per stock,
session and horizon, linked to the immutable feature snapshot that fed it.
No probability column exists by design.

Revision ID: b8c4d2e6f901
Revises: 7c9f2a4b6d10
Create Date: 2026-12-06
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b8c4d2e6f901"
down_revision: Union[str, Sequence[str], None] = "7c9f2a4b6d10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "opportunity_scores",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("stock_id", sa.Integer(), nullable=False),
        sa.Column("symbol", sa.String(length=20), nullable=False),
        sa.Column("session_date", sa.Date(), nullable=False),
        sa.Column("horizon", sa.Integer(), nullable=False),
        sa.Column("strategy_version", sa.String(length=20), nullable=False, server_default="v1"),
        sa.Column("scoring_version", sa.String(length=20), nullable=False, server_default="v1"),
        sa.Column("feature_version", sa.String(length=20), nullable=False, server_default="v1"),
        sa.Column("snapshot_id", sa.Integer(), nullable=True),
        sa.Column("eligible", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("listed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("exclusion_reasons", sa.JSON(), nullable=False),
        sa.Column("opportunity_score", sa.Float(), nullable=True),
        sa.Column("momentum_score", sa.Float(), nullable=True),
        sa.Column("volume_score", sa.Float(), nullable=True),
        sa.Column("trend_score", sa.Float(), nullable=True),
        sa.Column("liquidity_score", sa.Float(), nullable=True),
        sa.Column("risk_score", sa.Float(), nullable=True),
        sa.Column("signal_strength", sa.String(length=16), nullable=False, server_default="NONE"),
        sa.Column("data_quality_status", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("calendar_status", sa.String(length=24), nullable=False, server_default="UNKNOWN"),
        sa.Column("features", sa.JSON(), nullable=False),
        sa.Column("contributing_factors", sa.JSON(), nullable=False),
        sa.Column("warning_factors", sa.JSON(), nullable=False),
        sa.Column("invalidation_conditions", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["stock_id"], ["stocks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["feature_snapshots.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "stock_id", "session_date", "horizon", "strategy_version",
            name="uq_opportunity_identity",
        ),
    )
    op.create_index("ix_opportunity_scores_stock_id", "opportunity_scores", ["stock_id"], unique=False)
    op.create_index("ix_opportunity_scores_symbol", "opportunity_scores", ["symbol"], unique=False)
    op.create_index(
        "ix_opportunity_scores_session_date", "opportunity_scores", ["session_date"], unique=False
    )
    op.create_index(
        "ix_opportunity_scores_snapshot_id", "opportunity_scores", ["snapshot_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_opportunity_scores_snapshot_id", table_name="opportunity_scores")
    op.drop_index("ix_opportunity_scores_session_date", table_name="opportunity_scores")
    op.drop_index("ix_opportunity_scores_symbol", table_name="opportunity_scores")
    op.drop_index("ix_opportunity_scores_stock_id", table_name="opportunity_scores")
    op.drop_table("opportunity_scores")
