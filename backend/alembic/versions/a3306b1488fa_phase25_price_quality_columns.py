"""phase25_price_quality_columns

Adds Phase 2.5 data quality provenance columns to ``prices_daily``:
  * ``volume_issue`` (String(30), nullable)
  * ``envelope_issue`` (String(30), nullable)
  * ``suspect_flag`` (Boolean, non-null, server default False)

Historical OHLCV rows are preserved untouched; no existing columns are
modified, dropped, or renamed.

Revision ID: a3306b1488fa
Revises: c9d5e3f7a012
Create Date: 2026-12-07 11:53:24.527115
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "a3306b1488fa"
down_revision: Union[str, Sequence[str], None] = "c9d5e3f7a012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add Phase 2.5 data quality provenance columns without modifying OHLCV rows."""
    op.add_column(
        "prices_daily",
        sa.Column("volume_issue", sa.String(length=30), nullable=True),
    )
    op.add_column(
        "prices_daily",
        sa.Column("envelope_issue", sa.String(length=30), nullable=True),
    )
    op.add_column(
        "prices_daily",
        sa.Column(
            "suspect_flag",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    """Drop Phase 2.5 data quality provenance columns from prices_daily.

    All historical OHLCV values and Phase 2.2-2.4 columns remain intact.
    """
    op.drop_column("prices_daily", "suspect_flag")
    op.drop_column("prices_daily", "envelope_issue")
    op.drop_column("prices_daily", "volume_issue")
