from typing import Optional

from sqlalchemy import (
    Boolean,
    Index,
    Float,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass

# PostgreSQL advisory lock shared by the migrations and the start-up table check.
SCHEMA_LOCK_ID = 427605


class TradeModel(Base):
    __tablename__ = "ledger_trades"

    order_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    proposal_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    asset_type: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    strategy_name: Mapped[str] = mapped_column(String(128), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    stop_loss: Mapped[float] = mapped_column(Float, nullable=False)
    original_stop_loss: Mapped[float] = mapped_column(Float, nullable=False)
    target_price: Mapped[float] = mapped_column(Float, nullable=False)
    target_2: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    exit_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    allocated_risk: Mapped[float] = mapped_column(Float, nullable=False)
    gross_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    charges: Mapped[float] = mapped_column(Float, default=0.0)
    net_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    opened_at: Mapped[str] = mapped_column(String(64), nullable=False)
    closed_at: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    reasoning: Mapped[str] = mapped_column(Text, default="")
    trade_context_json: Mapped[str] = mapped_column(Text, default="{}")
    trailing_sl_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    highest_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    lowest_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    data_status: Mapped[str] = mapped_column(String(32), default="LIVE")
    data_provider: Mapped[str] = mapped_column(String(64), default="")
    mistake_tag: Mapped[str] = mapped_column(String(64), default="")
    journal_notes: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class AgentStateModel(Base):
    __tablename__ = "agent_state"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(String(64), nullable=False)


class RiskStateModel(Base):
    __tablename__ = "risk_states"

    trade_date: Mapped[str] = mapped_column(String(16), primary_key=True)
    realized_loss: Mapped[float] = mapped_column(Float, default=0.0)
    reserved_risk: Mapped[float] = mapped_column(Float, default=0.0)
    swing_open_exposure: Mapped[float] = mapped_column(Float, default=0.0)
    open_reservations_json: Mapped[str] = mapped_column(Text, default="{}")
    seen_order_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    audit_json: Mapped[str] = mapped_column(Text, default="[]")
    updated_at: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class AuditLogModel(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    details_json: Mapped[str] = mapped_column(Text, default="{}")


class JournalEntryModel(Base):
    __tablename__ = "journal_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_name: Mapped[str] = mapped_column(String(128), default="")
    mistake_tag: Mapped[str] = mapped_column(String(64), default="NONE")
    notes: Mapped[str] = mapped_column(Text, default="")
    net_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[str] = mapped_column(String(64), nullable=False)


class WorkerHeartbeatModel(Base):
    __tablename__ = "worker_heartbeats"

    worker_name: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    last_heartbeat: Mapped[str] = mapped_column(String(64), nullable=False)
    last_cycle_summary: Mapped[str] = mapped_column(Text, default="{}")


class AppSettingModel(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(String(64), nullable=False)


class TelegramDeliveryLogModel(Base):
    __tablename__ = "telegram_delivery_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dedup_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[str] = mapped_column(String(64), nullable=False)


class FiiDiiHistoryModel(Base):
    __tablename__ = "fii_dii_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    date: Mapped[str] = mapped_column(String(16), unique=True, nullable=False, index=True)
    fii_cash_net: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    fii_fno_net: Mapped[Optional[float]] = mapped_column(Float, nullable=True, default=0.0)
    dii_cash_net: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    total_net: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    raw_source: Mapped[str] = mapped_column(String(128), default="NSE_FII_DII")
    fetched_at: Mapped[str] = mapped_column(String(64), nullable=False)


class MarketNewsModel(Base):
    __tablename__ = "market_news"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    announcement_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(64), default="CORPORATE_ACTION")
    headline: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="")
    impact_level: Mapped[str] = mapped_column(String(16), default="MEDIUM")
    source: Mapped[str] = mapped_column(String(64), default="NSE_ANNOUNCEMENTS")
    published_at: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    fetched_at: Mapped[str] = mapped_column(String(64), nullable=False)
    url: Mapped[str] = mapped_column(Text, default="")


class InstrumentModel(Base):
    __tablename__ = "instruments"

    instrument_uid: Mapped[str] = mapped_column(String(128), primary_key=True)
    exchange: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    exchange_segment: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    instrument_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    series: Mapped[str] = mapped_column(String(16), default="")
    trading_symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    underlying_symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    company_name: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    isin: Mapped[Optional[str]] = mapped_column(String(32), nullable=True, index=True)
    kotak_token: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    kotak_segment: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    upstox_instrument_key: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    exchange_token: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    sector: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    market_cap_tier: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    expiry: Mapped[Optional[str]] = mapped_column(String(16), nullable=True, index=True)
    strike: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    option_type: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    lot_size: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    tick_size: Mapped[float] = mapped_column(Float, nullable=False, default=0.05)
    has_fno: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    is_newly_listed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source_provider: Mapped[str] = mapped_column(String(32), nullable=False, default="KOTAK_NEO_API")
    first_seen_at: Mapped[str] = mapped_column(String(64), nullable=False)
    last_seen_at: Mapped[str] = mapped_column(String(64), nullable=False)
    delisted_at: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        Index("ix_instruments_exch_type_active", "exchange", "instrument_type", "is_active"),
        Index("ix_instruments_underlying_expiry", "underlying_symbol", "expiry"),
    )


class InstrumentSyncLogModel(Base):
    __tablename__ = "instrument_sync_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    exchange_segment: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    total_parsed: Mapped[int] = mapped_column(Integer, default=0)
    inserted_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, default=0)
    newly_listed_count: Mapped[int] = mapped_column(Integer, default=0)
    delisted_count: Mapped[int] = mapped_column(Integer, default=0)
    invalid_skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    deduplicated_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    synced_at: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
