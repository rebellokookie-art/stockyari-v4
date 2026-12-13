"""Add dynamic NSE/BSE instruments and instrument_sync_logs tables.

Revision ID: 0003_dynamic_instruments
Revises: 0002_telegram_delivery_logs
Create Date: 2026-12-13
"""

from alembic import op
import sqlalchemy as sa

revision = "0003_dynamic_instruments"
down_revision = "0002_telegram_delivery_logs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "instruments",
        sa.Column("instrument_uid", sa.String(length=128), primary_key=True),
        sa.Column("exchange", sa.String(length=16), nullable=False),
        sa.Column("exchange_segment", sa.String(length=16), nullable=False),
        sa.Column("instrument_type", sa.String(length=16), nullable=False),
        sa.Column("series", sa.String(length=16), nullable=True),
        sa.Column("trading_symbol", sa.String(length=64), nullable=False),
        sa.Column("underlying_symbol", sa.String(length=64), nullable=False),
        sa.Column("company_name", sa.String(length=256), nullable=False),
        sa.Column("isin", sa.String(length=32), nullable=True),
        sa.Column("kotak_token", sa.String(length=64), nullable=True),
        sa.Column("kotak_segment", sa.String(length=16), nullable=True),
        sa.Column("upstox_instrument_key", sa.String(length=64), nullable=True),
        sa.Column("exchange_token", sa.String(length=64), nullable=True),
        sa.Column("sector", sa.String(length=64), nullable=True),
        sa.Column("market_cap_tier", sa.String(length=16), nullable=True),
        sa.Column("expiry", sa.String(length=16), nullable=True),
        sa.Column("strike", sa.Float(), nullable=True),
        sa.Column("option_type", sa.String(length=8), nullable=True),
        sa.Column("lot_size", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("tick_size", sa.Float(), nullable=False, server_default="0.05"),
        sa.Column("has_fno", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("is_newly_listed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_valid", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("source_provider", sa.String(length=32), nullable=False),
        sa.Column("first_seen_at", sa.String(length=64), nullable=False),
        sa.Column("last_seen_at", sa.String(length=64), nullable=False),
        sa.Column("delisted_at", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
    )
    op.create_index("ix_instruments_exchange", "instruments", ["exchange"])
    op.create_index("ix_instruments_exchange_segment", "instruments", ["exchange_segment"])
    op.create_index("ix_instruments_instrument_type", "instruments", ["instrument_type"])
    op.create_index("ix_instruments_trading_symbol", "instruments", ["trading_symbol"])
    op.create_index("ix_instruments_underlying_symbol", "instruments", ["underlying_symbol"])
    op.create_index("ix_instruments_company_name", "instruments", ["company_name"])
    op.create_index("ix_instruments_isin", "instruments", ["isin"])
    op.create_index("ix_instruments_kotak_token", "instruments", ["kotak_token"])
    op.create_index("ix_instruments_upstox_instrument_key", "instruments", ["upstox_instrument_key"])
    op.create_index("ix_instruments_sector", "instruments", ["sector"])
    op.create_index("ix_instruments_expiry", "instruments", ["expiry"])
    op.create_index("ix_instruments_has_fno", "instruments", ["has_fno"])
    op.create_index("ix_instruments_is_active", "instruments", ["is_active"])
    op.create_index("ix_instruments_exch_type_active", "instruments", ["exchange", "instrument_type", "is_active"])
    op.create_index("ix_instruments_underlying_expiry", "instruments", ["underlying_symbol", "expiry"])

    op.create_table(
        "instrument_sync_logs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("exchange_segment", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("total_parsed", sa.Integer(), server_default="0"),
        sa.Column("inserted_count", sa.Integer(), server_default="0"),
        sa.Column("updated_count", sa.Integer(), server_default="0"),
        sa.Column("newly_listed_count", sa.Integer(), server_default="0"),
        sa.Column("delisted_count", sa.Integer(), server_default="0"),
        sa.Column("invalid_skipped_count", sa.Integer(), server_default="0"),
        sa.Column("deduplicated_count", sa.Integer(), server_default="0"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("synced_at", sa.String(length=64), nullable=False),
    )
    op.create_index("ix_instrument_sync_logs_synced_at", "instrument_sync_logs", ["synced_at"])


def downgrade() -> None:
    op.drop_index("ix_instrument_sync_logs_synced_at", table_name="instrument_sync_logs")
    op.drop_table("instrument_sync_logs")
    for idx in (
        "ix_instruments_underlying_expiry",
        "ix_instruments_exch_type_active",
        "ix_instruments_is_active",
        "ix_instruments_has_fno",
        "ix_instruments_expiry",
        "ix_instruments_sector",
        "ix_instruments_upstox_instrument_key",
        "ix_instruments_kotak_token",
        "ix_instruments_isin",
        "ix_instruments_company_name",
        "ix_instruments_underlying_symbol",
        "ix_instruments_trading_symbol",
        "ix_instruments_instrument_type",
        "ix_instruments_exchange_segment",
        "ix_instruments_exchange",
    ):
        op.drop_index(idx, table_name="instruments")
    op.drop_table("instruments")
