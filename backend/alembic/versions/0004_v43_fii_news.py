"""Add fii_dii_history and market_news tables for V4.3 final release.

Revision ID: 0004_v43_fii_news
Revises: 0003_trade_context_and_v4_3
Create Date: 2026-12-13
"""

from alembic import op
import sqlalchemy as sa

revision = "0004_v43_fii_news"
down_revision = "0003_trade_context_and_v4_3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if not insp.has_table("fii_dii_history"):
        op.create_table(
            "fii_dii_history",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("date", sa.String(16), nullable=False, unique=True),
            sa.Column("fii_cash_net", sa.Float(), nullable=False, server_default="0"),
            sa.Column("fii_fno_net", sa.Float(), nullable=True, server_default="0"),
            sa.Column("dii_cash_net", sa.Float(), nullable=False, server_default="0"),
            sa.Column("total_net", sa.Float(), nullable=False, server_default="0"),
            sa.Column("raw_source", sa.String(128), nullable=True, server_default="NSE_FII_DII"),
            sa.Column("fetched_at", sa.String(64), nullable=False),
        )
        op.create_index("ix_fii_dii_history_date", "fii_dii_history", ["date"], unique=True)

    if not insp.has_table("market_news"):
        op.create_table(
            "market_news",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("announcement_id", sa.String(128), nullable=False, unique=True),
            sa.Column("symbol", sa.String(64), nullable=False),
            sa.Column("category", sa.String(64), nullable=True, server_default="CORPORATE_ACTION"),
            sa.Column("headline", sa.Text(), nullable=False),
            sa.Column("summary", sa.Text(), nullable=True, server_default=""),
            sa.Column("impact_level", sa.String(16), nullable=True, server_default="MEDIUM"),
            sa.Column("source", sa.String(64), nullable=True, server_default="NSE_ANNOUNCEMENTS"),
            sa.Column("published_at", sa.String(64), nullable=False),
            sa.Column("fetched_at", sa.String(64), nullable=False),
            sa.Column("url", sa.Text(), nullable=True, server_default=""),
        )
        op.create_index("ix_market_news_announcement_id", "market_news", ["announcement_id"], unique=True)
        op.create_index("ix_market_news_symbol", "market_news", ["symbol"])
        op.create_index("ix_market_news_published_at", "market_news", ["published_at"])


def downgrade() -> None:
    op.drop_table("market_news")
    op.drop_table("fii_dii_history")
