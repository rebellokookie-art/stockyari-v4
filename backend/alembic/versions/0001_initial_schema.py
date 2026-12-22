"""Initial StockYari V4 schema

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-11 00:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The worker creates missing tables when it starts, which can happen before the web service migrates.
    existing = set(sa.inspect(op.get_bind()).get_table_names())

    def create(name: str, *columns) -> None:
        if name not in existing:
            op.create_table(name, *columns)

    create(
        "ledger_trades",
        sa.Column("order_id", sa.String(64), primary_key=True),
        sa.Column("proposal_id", sa.String(128), unique=True, nullable=False),
        sa.Column("symbol", sa.String(64), nullable=False),
        sa.Column("asset_type", sa.String(32), nullable=False),
        sa.Column("side", sa.String(8), nullable=False),
        sa.Column("strategy_name", sa.String(128), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("entry_price", sa.Float(), nullable=False),
        sa.Column("stop_loss", sa.Float(), nullable=False),
        sa.Column("original_stop_loss", sa.Float(), nullable=False),
        sa.Column("target_price", sa.Float(), nullable=False),
        sa.Column("exit_price", sa.Float(), nullable=True),
        sa.Column("allocated_risk", sa.Float(), nullable=False),
        sa.Column("gross_pnl", sa.Float(), default=0.0),
        sa.Column("charges", sa.Float(), default=0.0),
        sa.Column("net_pnl", sa.Float(), default=0.0),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("opened_at", sa.String(64), nullable=False),
        sa.Column("closed_at", sa.String(64), nullable=True),
        sa.Column("reasoning", sa.Text(), default=""),
        sa.Column("trailing_sl_enabled", sa.Boolean(), default=True),
        sa.Column("highest_price", sa.Float(), nullable=True),
        sa.Column("lowest_price", sa.Float(), nullable=True),
        sa.Column("data_status", sa.String(32), default="LIVE"),
        sa.Column("data_provider", sa.String(64), default=""),
        sa.Column("mistake_tag", sa.String(64), default=""),
        sa.Column("journal_notes", sa.Text(), default=""),
    )
    create(
        "agent_state",
        sa.Column("key", sa.String(128), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.String(64), nullable=False),
    )
    create(
        "risk_states",
        sa.Column("trade_date", sa.String(16), primary_key=True),
        sa.Column("realized_loss", sa.Float(), default=0.0),
        sa.Column("reserved_risk", sa.Float(), default=0.0),
        sa.Column("swing_open_exposure", sa.Float(), default=0.0),
        sa.Column("open_reservations_json", sa.Text(), default="{}"),
        sa.Column("seen_order_ids_json", sa.Text(), default="[]"),
        sa.Column("locked", sa.Boolean(), default=False),
        sa.Column("audit_json", sa.Text(), default="[]"),
        sa.Column("updated_at", sa.String(64), nullable=False),
    )
    create(
        "audit_logs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ts", sa.String(64), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("details_json", sa.Text(), default="{}"),
    )
    create(
        "journal_entries",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("order_id", sa.String(64), nullable=True),
        sa.Column("symbol", sa.String(64), nullable=False),
        sa.Column("strategy_name", sa.String(128), default=""),
        sa.Column("mistake_tag", sa.String(64), default="NONE"),
        sa.Column("notes", sa.Text(), default=""),
        sa.Column("net_pnl", sa.Float(), default=0.0),
        sa.Column("created_at", sa.String(64), nullable=False),
    )
    create(
        "worker_heartbeats",
        sa.Column("worker_name", sa.String(64), primary_key=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("last_heartbeat", sa.String(64), nullable=False),
        sa.Column("last_cycle_summary", sa.Text(), default="{}"),
    )
    create(
        "app_settings",
        sa.Column("key", sa.String(128), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.String(64), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("app_settings")
    op.drop_table("worker_heartbeats")
    op.drop_table("journal_entries")
    op.drop_table("audit_logs")
    op.drop_table("risk_states")
    op.drop_table("agent_state")
    op.drop_table("ledger_trades")
