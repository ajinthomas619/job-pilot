"""add gmail_oauth_tokens table

Revision ID: 0010_gmail_oauth_tokens
Revises: 0009_auto_apply_role_filters
Create Date: 2026-12-30 16:40:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_gmail_oauth_tokens"
down_revision: str | None = "0009_auto_apply_role_filters"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "gmail_oauth_tokens",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("gmail_email", sa.String(length=320), nullable=False),
        sa.Column("encrypted_access_token", sa.Text(), nullable=False),
        sa.Column("encrypted_refresh_token", sa.Text(), nullable=False, server_default=""),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scopes", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_gmail_oauth_tokens_user_id", "gmail_oauth_tokens", ["user_id"], unique=True
    )


def downgrade() -> None:
    op.drop_index("ix_gmail_oauth_tokens_user_id", table_name="gmail_oauth_tokens")
    op.drop_table("gmail_oauth_tokens")
