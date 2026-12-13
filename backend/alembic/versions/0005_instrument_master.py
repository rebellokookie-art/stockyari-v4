"""Add instruments table for full NSE/BSE/F&O instrument master.

Revision ID: 0005_instrument_master
Revises: 0004_v43_fii_news
Create Date: 2026-12-13
"""

from alembic import op
import sqlalchemy as sa

revision = "0005_instrument_master"
down_revision = "0004_v43_fii_news"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if not insp.has_table("instruments"):
        op.create_table(
            "instruments",
            sa.Column("instrument_id", sa.String(128), primary_key=True),
            sa.Column("symbol", sa.String(64), nullable=False),
            sa.Column("company_name", sa.String(256), nullable=True, server_default=""),
            sa.Column("exchange", sa.String(16), nullable=False),
            sa.Column("segment", sa.String(16), nullable=False),
            sa.Column("isin", sa.String(32), nullable=True, server_default=""),
            sa.Column("kotak_token", sa.String(64), nullable=True, server_default=""),
            sa.Column("upstox_key", sa.String(128), nullable=True, server_default=""),
            sa.Column("underlying", sa.String(64), nullable=True, server_default=""),
            sa.Column("expiry", sa.String(16), nullable=True, server_default=""),
            sa.Column("strike", sa.Float(), nullable=True),
            sa.Column("option_type", sa.String(8), nullable=True, server_default=""),
            sa.Column("tick_size", sa.Float(), nullable=True, server_default="0.05"),
            sa.Column("lot_size", sa.Integer(), nullable=True, server_default="1"),
            sa.Column("is_fo_eligible", sa.Boolean(), nullable=True, server_default=sa.text("0")),
            sa.Column("is_active", sa.Boolean(), nullable=True, server_default=sa.text("1")),
            sa.Column("sector", sa.String(64), nullable=True, server_default="UNKNOWN"),
            sa.Column("avg_daily_turnover", sa.Float(), nullable=True, server_default="0"),
            sa.Column("source", sa.String(64), nullable=True, server_default="EXCHANGE_REF"),
            sa.Column("updated_at", sa.String(64), nullable=False),
        )
        op.create_index("ix_instruments_symbol", "instruments", ["symbol"])
        op.create_index("ix_instruments_exchange", "instruments", ["exchange"])
        op.create_index("ix_instruments_segment", "instruments", ["segment"])
        op.create_index("ix_instruments_kotak_token", "instruments", ["kotak_token"])
        op.create_index("ix_instruments_upstox_key", "instruments", ["upstox_key"])
        op.create_index("ix_instruments_underlying", "instruments", ["underlying"])
        op.create_index("ix_instruments_active", "instruments", ["is_active"])


def downgrade() -> None:
    op.drop_table("instruments")
