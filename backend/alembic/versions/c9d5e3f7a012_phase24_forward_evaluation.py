"""phase 2.4 prospective forward evaluation

Adds ``opportunity_forward``: one outcome row per persisted opportunity
score, linked by a unique foreign key. Score-side fields are copied at
creation; terminal rows are never rewritten. No probability or expected
return column exists by design.

Revision ID: c9d5e3f7a012
Revises: b8c4d2e6f901
Create Date: 2026-12-06
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c9d5e3f7a012"
down_revision: Union[str, Sequence[str], None] = "b8c4d2e6f901"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "opportunity_forward",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("opportunity_score_id", sa.Integer(), nullable=False),
        sa.Column("stock_id", sa.Integer(), nullable=False),
        sa.Column("symbol", sa.String(length=20), nullable=False),
        sa.Column("evaluation_date", sa.Date(), nullable=False),
        sa.Column("horizon", sa.Integer(), nullable=False),
        sa.Column("opportunity_score", sa.Float(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=True),
        sa.Column("eligible", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("listed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("strategy_version", sa.String(length=20), nullable=False, server_default="v1"),
        sa.Column("scoring_version", sa.String(length=20), nullable=False, server_default="v1"),
        sa.Column("feature_version", sa.String(length=20), nullable=False, server_default="v1"),
        sa.Column("snapshot_id", sa.Integer(), nullable=True),
        sa.Column("calendar_status", sa.String(length=24), nullable=False, server_default="UNKNOWN"),
        sa.Column("entry_date", sa.Date(), nullable=True),
        sa.Column("entry_price", sa.Float(), nullable=True),
        sa.Column("exit_date", sa.Date(), nullable=True),
        sa.Column("exit_price", sa.Float(), nullable=True),
        sa.Column("forward_return_pct", sa.Float(), nullable=True),
        sa.Column("max_adverse_pct", sa.Float(), nullable=True),
        sa.Column("max_favorable_pct", sa.Float(), nullable=True),
        sa.Column("sessions_elapsed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("outcome_status", sa.String(length=16), nullable=False, server_default="PENDING"),
        sa.Column("data_quality", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("reason_ar", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["opportunity_score_id"], ["opportunity_scores.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["stock_id"], ["stocks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["feature_snapshots.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("opportunity_score_id", name="uq_forward_opportunity_score"),
    )
    op.create_index(
        "ix_opportunity_forward_opportunity_score_id",
        "opportunity_forward",
        ["opportunity_score_id"],
        unique=False,
    )
    op.create_index("ix_opportunity_forward_stock_id", "opportunity_forward", ["stock_id"], unique=False)
    op.create_index("ix_opportunity_forward_symbol", "opportunity_forward", ["symbol"], unique=False)
    op.create_index(
        "ix_opportunity_forward_evaluation_date",
        "opportunity_forward",
        ["evaluation_date"],
        unique=False,
    )
    op.create_index("ix_opportunity_forward_horizon", "opportunity_forward", ["horizon"], unique=False)
    op.create_index(
        "ix_opportunity_forward_outcome_status",
        "opportunity_forward",
        ["outcome_status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_opportunity_forward_outcome_status", table_name="opportunity_forward")
    op.drop_index("ix_opportunity_forward_horizon", table_name="opportunity_forward")
    op.drop_index("ix_opportunity_forward_evaluation_date", table_name="opportunity_forward")
    op.drop_index("ix_opportunity_forward_symbol", table_name="opportunity_forward")
    op.drop_index("ix_opportunity_forward_stock_id", table_name="opportunity_forward")
    op.drop_index(
        "ix_opportunity_forward_opportunity_score_id",
        table_name="opportunity_forward",
    )
    op.drop_table("opportunity_forward")
