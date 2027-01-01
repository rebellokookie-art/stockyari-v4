"""Add optimistic locking version columns to ledger_trades and risk_states (V5.2).

Revision ID: 0006_v52_optimistic_locking
Revises: 0005_instrument_master
Create Date: 2027-01-01
"""

from alembic import op
import sqlalchemy as sa

revision = "0006_v52_optimistic_locking"
down_revision = "0005_instrument_master"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if insp.has_table("ledger_trades"):
        cols = {c["name"] for c in insp.get_columns("ledger_trades")}
        if "version" not in cols:
            op.add_column(
                "ledger_trades",
                sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            )

    if insp.has_table("risk_states"):
        cols = {c["name"] for c in insp.get_columns("risk_states")}
        if "version" not in cols:
            op.add_column(
                "risk_states",
                sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if insp.has_table("risk_states"):
        cols = {c["name"] for c in insp.get_columns("risk_states")}
        if "version" in cols:
            op.drop_column("risk_states", "version")

    if insp.has_table("ledger_trades"):
        cols = {c["name"] for c in insp.get_columns("ledger_trades")}
        if "version" in cols:
            op.drop_column("ledger_trades", "version")
