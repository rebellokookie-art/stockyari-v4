"""Add target_2 and trade_context_json columns to ledger_trades for V4.3 trade explainability.

Revision ID: 0003_trade_context_and_v4_3
Revises: 0002_telegram_delivery_logs
Create Date: 2026-12-13
"""

from alembic import op
import sqlalchemy as sa

revision = "0003_trade_context_and_v4_3"
down_revision = "0002_telegram_delivery_logs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table("ledger_trades"):
        cols = {c["name"] for c in insp.get_columns("ledger_trades")}
        if "target_2" not in cols:
            op.add_column("ledger_trades", sa.Column("target_2", sa.Float(), nullable=True))
        if "trade_context_json" not in cols:
            op.add_column("ledger_trades", sa.Column("trade_context_json", sa.Text(), nullable=True, server_default="{}"))


def downgrade() -> None:
    op.drop_column("ledger_trades", "trade_context_json")
    op.drop_column("ledger_trades", "target_2")
