"""add rich profile fields and avatar

Revision ID: 0006_profile_rich_fields
Revises: 0005_refresh_tokens
Create Date: 2026-12-29 17:32:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_profile_rich_fields"
down_revision: str | None = "0005_refresh_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "profiles",
        sa.Column("headline", sa.String(length=200), nullable=False, server_default=""),
    )
    op.add_column(
        "profiles",
        sa.Column("years_of_experience", sa.Float(), nullable=True),
    )
    op.add_column(
        "profiles",
        sa.Column("avatar_data_url", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("profiles", "avatar_data_url")
    op.drop_column("profiles", "years_of_experience")
    op.drop_column("profiles", "headline")
