"""add auto_apply_role_domains and auto_apply_role_categories to users

Revision ID: 0009_auto_apply_role_filters
Revises: 0008_job_role_classification
Create Date: 2026-12-29 19:38:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_auto_apply_role_filters"
down_revision: str | None = "0008_job_role_classification"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "auto_apply_role_domains",
            sa.JSON(),
            nullable=False,
            server_default='["tech"]',
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "auto_apply_role_categories",
            sa.JSON(),
            nullable=False,
            server_default="[]",
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "auto_apply_role_categories")
    op.drop_column("users", "auto_apply_role_domains")
