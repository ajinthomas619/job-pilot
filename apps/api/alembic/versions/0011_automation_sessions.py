"""add automation_sessions table

Revision ID: 0011_automation_sessions
Revises: 0010_gmail_oauth_tokens
Create Date: 2026-12-31 14:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0011_automation_sessions"
down_revision: str | None = "0010_gmail_oauth_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ACTIVE_STATE_SQL = (
    "state IN ('pending', 'running', 'waiting_for_captcha', 'verifying', 'resuming')"
)


def upgrade() -> None:
    op.create_table(
        "automation_sessions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "application_id",
            sa.String(length=36),
            sa.ForeignKey("applications.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("state", sa.String(length=40), nullable=False, server_default="pending"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("provider", sa.String(length=40), nullable=False, server_default="unknown"),
        sa.Column("owner_instance_id", sa.String(length=36), nullable=False),
        sa.Column("checkpoint", sa.JSON(), nullable=False),
        sa.Column("screenshot_key", sa.String(length=500), nullable=True),
        sa.Column("verification_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failure_category", sa.String(length=60), nullable=True),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_automation_sessions_user_id", "automation_sessions", ["user_id"], unique=False
    )
    op.create_index(
        "ix_automation_sessions_application_id",
        "automation_sessions",
        ["application_id"],
        unique=False,
    )
    op.create_index(
        "ix_automation_sessions_state", "automation_sessions", ["state"], unique=False
    )
    op.create_index(
        "ix_automation_sessions_owner_instance_id",
        "automation_sessions",
        ["owner_instance_id"],
        unique=False,
    )
    op.create_index(
        "uq_automation_sessions_active_application",
        "automation_sessions",
        ["application_id"],
        unique=True,
        postgresql_where=sa.text(_ACTIVE_STATE_SQL),
        sqlite_where=sa.text(_ACTIVE_STATE_SQL),
    )
    op.create_index(
        "ix_automation_sessions_user_state",
        "automation_sessions",
        ["user_id", "state"],
        unique=False,
    )
    op.create_index(
        "ix_automation_sessions_expires_at",
        "automation_sessions",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_automation_sessions_expires_at", table_name="automation_sessions"
    )
    op.drop_index("ix_automation_sessions_user_state", table_name="automation_sessions")
    op.drop_index(
        "uq_automation_sessions_active_application", table_name="automation_sessions"
    )
    op.drop_index(
        "ix_automation_sessions_owner_instance_id", table_name="automation_sessions"
    )
    op.drop_index("ix_automation_sessions_state", table_name="automation_sessions")
    op.drop_index(
        "ix_automation_sessions_application_id", table_name="automation_sessions"
    )
    op.drop_index("ix_automation_sessions_user_id", table_name="automation_sessions")
    op.drop_table("automation_sessions")
