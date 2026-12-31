"""add submit attempt guard to applications

Revision ID: 0012_submit_attempt_guard
Revises: 0011_automation_sessions
Create Date: 2026-12-31 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0012_submit_attempt_guard"
down_revision: str | None = "0011_automation_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "applications",
        sa.Column(
            "submit_attempted",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "applications",
        sa.Column("submit_attempted_at", sa.DateTime(timezone=True), nullable=True),
    )

    # Legacy rows already marked with post_submit_verification_required were post-click
    # unverified submissions; carry them into the explicit guard so reruns stay blocked.
    applications = sa.table(
        "applications",
        sa.column("submit_attempted", sa.Boolean),
        sa.column("submit_attempted_at", sa.DateTime(timezone=True)),
        sa.column("status", sa.String),
        sa.column("submitted_at", sa.DateTime),
        sa.column("missing_fields", sa.JSON),
    )
    op.execute(
        applications.update()
        .where(applications.c.submitted_at.is_(None))
        .where(applications.c.status != "submitted")
        .where(
            sa.cast(applications.c.missing_fields, sa.String).like(
                "%post_submit_verification_required%"
            )
        )
        .values(
            submit_attempted=sa.true(),
            submit_attempted_at=sa.func.now(),
            status="needs_verification",
        )
    )


def downgrade() -> None:
    applications = sa.table(
        "applications",
        sa.column("status", sa.String),
    )
    op.execute(
        applications.update()
        .where(applications.c.status == "needs_verification")
        .values(status="needs_input")
    )
    op.drop_column("applications", "submit_attempted_at")
    op.drop_column("applications", "submit_attempted")
