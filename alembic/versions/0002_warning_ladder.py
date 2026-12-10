"""Add optional warning-to-timeout ladder settings."""

import sqlalchemy as sa
from sqlalchemy import inspect

from alembic import op

revision = "0002_warning_ladder"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in inspect(bind).get_columns("guild_settings")}
    if "warning_timeout_threshold" not in columns:
        op.add_column(
            "guild_settings",
            sa.Column("warning_timeout_threshold", sa.Integer(), nullable=False, server_default="0"),
        )
    if "warning_timeout_seconds" not in columns:
        op.add_column(
            "guild_settings",
            sa.Column("warning_timeout_seconds", sa.Integer(), nullable=False, server_default="3600"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in inspect(bind).get_columns("guild_settings")}
    if "warning_timeout_seconds" in columns:
        op.drop_column("guild_settings", "warning_timeout_seconds")
    if "warning_timeout_threshold" in columns:
        op.drop_column("guild_settings", "warning_timeout_threshold")
