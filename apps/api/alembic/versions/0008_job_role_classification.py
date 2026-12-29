"""add role_domain and role_category to job_postings

Revision ID: 0008_job_role_classification
Revises: 0007_profile_exp_edu_salary
Create Date: 2026-12-29 19:26:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008_job_role_classification"
down_revision: str | None = "0007_profile_exp_edu_salary"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "job_postings",
        sa.Column("role_domain", sa.String(length=30), nullable=False, server_default="other"),
    )
    op.add_column(
        "job_postings",
        sa.Column("role_category", sa.String(length=50), nullable=False, server_default="other"),
    )
    op.create_index("ix_job_postings_role_domain", "job_postings", ["role_domain"])
    op.create_index("ix_job_postings_role_category", "job_postings", ["role_category"])


def downgrade() -> None:
    op.drop_index("ix_job_postings_role_category", table_name="job_postings")
    op.drop_index("ix_job_postings_role_domain", table_name="job_postings")
    op.drop_column("job_postings", "role_category")
    op.drop_column("job_postings", "role_domain")
