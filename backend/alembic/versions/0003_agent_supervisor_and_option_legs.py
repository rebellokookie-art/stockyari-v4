"""Add agent_name, timeframe, capital_used, option_legs_json, and exit_reasoning to ledger_trades.

Revision ID: 0003_agent_supervisor_and_option_legs
Revises: 0002_telegram_delivery_logs
Create Date: 2026-12-12
"""

from alembic import op
import sqlalchemy as sa

revision = "0003_agent_supervisor_and_option_legs"
down_revision = "0002_telegram_delivery_logs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ledger_trades", sa.Column("agent_name", sa.String(length=64), nullable=True, server_default="Strategy Agent"))
    op.add_column("ledger_trades", sa.Column("timeframe", sa.String(length=32), nullable=True, server_default="15m"))
    op.add_column("ledger_trades", sa.Column("capital_used", sa.Float(), nullable=True, server_default="0.0"))
    op.add_column("ledger_trades", sa.Column("option_legs_json", sa.Text(), nullable=True, server_default="[]"))
    op.add_column("ledger_trades", sa.Column("exit_reasoning", sa.Text(), nullable=True, server_default=""))


def downgrade() -> None:
    op.drop_column("ledger_trades", "exit_reasoning")
    op.drop_column("ledger_trades", "option_legs_json")
    op.drop_column("ledger_trades", "capital_used")
    op.drop_column("ledger_trades", "timeframe")
    op.drop_column("ledger_trades", "agent_name")
