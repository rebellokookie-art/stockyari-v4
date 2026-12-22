"""Add telegram_delivery_logs table for persistent duplicate protection and delivery audit.

Revision ID: 0002_telegram_delivery_logs
Revises: 0001_initial_schema
Create Date: 2026-12-11
"""

from alembic import op
import sqlalchemy as sa

revision = "0002_telegram_delivery_logs"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("telegram_delivery_logs"):
        return  # already created by the worker
    op.create_table(
        "telegram_delivery_logs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("dedup_key", sa.String(length=128), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("symbol", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.String(length=64), nullable=False),
    )
    op.create_index("ix_telegram_delivery_logs_dedup_key", "telegram_delivery_logs", ["dedup_key"])


def downgrade() -> None:
    op.drop_index("ix_telegram_delivery_logs_dedup_key", table_name="telegram_delivery_logs")
    op.drop_table("telegram_delivery_logs")
