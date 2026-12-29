"""add work_experiences, educations, and current_salary to profiles

Revision ID: 0007_profile_exp_edu_salary
Revises: 0006_profile_rich_fields
Create Date: 2026-12-29 18:52:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_profile_exp_edu_salary"
down_revision: str | None = "0006_profile_rich_fields"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "profiles",
        sa.Column("current_salary", sa.Integer(), nullable=True),
    )
    op.add_column(
        "profiles",
        sa.Column("work_experiences", sa.JSON(), nullable=False, server_default="[]"),
    )
    op.add_column(
        "profiles",
        sa.Column("educations", sa.JSON(), nullable=False, server_default="[]"),
    )


def downgrade() -> None:
    op.drop_column("profiles", "educations")
    op.drop_column("profiles", "work_experiences")
    op.drop_column("profiles", "current_salary")
