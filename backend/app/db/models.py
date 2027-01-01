from datetime import datetime
from sqlalchemy import (
    Boolean,
    Column,
    Index,
    Float,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import declarative_base

Base = declarative_base()

# PostgreSQL advisory lock shared by the migrations and the start-up table check.
SCHEMA_LOCK_ID = 427605


class TradeModel(Base):
    __tablename__ = "ledger_trades"

    order_id = Column(String(64), primary_key=True)
    proposal_id = Column(String(128), unique=True, nullable=False, index=True)
    symbol = Column(String(64), nullable=False, index=True)
    asset_type = Column(String(32), nullable=False)
    side = Column(String(8), nullable=False)
    strategy_name = Column(String(128), nullable=False)
    quantity = Column(Integer, nullable=False)
    entry_price = Column(Float, nullable=False)
    stop_loss = Column(Float, nullable=False)
    original_stop_loss = Column(Float, nullable=False)
    target_price = Column(Float, nullable=False)
    target_2 = Column(Float, nullable=True)
    exit_price = Column(Float, nullable=True)
    allocated_risk = Column(Float, nullable=False)
    gross_pnl = Column(Float, default=0.0)
    charges = Column(Float, default=0.0)
    net_pnl = Column(Float, default=0.0)
    status = Column(String(32), nullable=False, index=True)
    opened_at = Column(String(64), nullable=False)
    closed_at = Column(String(64), nullable=True)
    reasoning = Column(Text, default="")
    trade_context_json = Column(Text, default="{}")
    trailing_sl_enabled = Column(Boolean, default=True)
    highest_price = Column(Float, nullable=True)
    lowest_price = Column(Float, nullable=True)
    data_status = Column(String(32), default="LIVE")
    data_provider = Column(String(64), default="")
    mistake_tag = Column(String(64), default="")
    journal_notes = Column(Text, default="")
    version = Column(Integer, nullable=False, default=1)


class AgentStateModel(Base):
    __tablename__ = "agent_state"

    key = Column(String(128), primary_key=True)
    value = Column(Text, nullable=False)
    updated_at = Column(String(64), nullable=False)


class RiskStateModel(Base):
    __tablename__ = "risk_states"

    trade_date = Column(String(16), primary_key=True)
    realized_loss = Column(Float, default=0.0)
    reserved_risk = Column(Float, default=0.0)
    swing_open_exposure = Column(Float, default=0.0)
    open_reservations_json = Column(Text, default="{}")
    seen_order_ids_json = Column(Text, default="[]")
    locked = Column(Boolean, default=False)
    audit_json = Column(Text, default="[]")
    updated_at = Column(String(64), nullable=False)
    version = Column(Integer, nullable=False, default=1)


class AuditLogModel(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ts = Column(String(64), nullable=False, index=True)
    action = Column(String(64), nullable=False, index=True)
    details_json = Column(Text, default="{}")


class JournalEntryModel(Base):
    __tablename__ = "journal_entries"

    id = Column(Integer, primary_key=True, autoincrement=True)
    order_id = Column(String(64), nullable=True, index=True)
    symbol = Column(String(64), nullable=False)
    strategy_name = Column(String(128), default="")
    mistake_tag = Column(String(64), default="NONE")
    notes = Column(Text, default="")
    net_pnl = Column(Float, default=0.0)
    created_at = Column(String(64), nullable=False)


class WorkerHeartbeatModel(Base):
    __tablename__ = "worker_heartbeats"

    worker_name = Column(String(64), primary_key=True)
    status = Column(String(32), nullable=False)
    last_heartbeat = Column(String(64), nullable=False)
    last_cycle_summary = Column(Text, default="{}")


class AppSettingModel(Base):
    __tablename__ = "app_settings"

    key = Column(String(128), primary_key=True)
    value = Column(Text, nullable=False)
    updated_at = Column(String(64), nullable=False)


class TelegramDeliveryLogModel(Base):
    __tablename__ = "telegram_delivery_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    dedup_key = Column(String(128), nullable=False, index=True)
    event_type = Column(String(64), nullable=False)
    symbol = Column(String(64), default="")
    status = Column(String(32), nullable=False)
    attempts = Column(Integer, default=1)
    error = Column(Text, default="")
    created_at = Column(String(64), nullable=False)


class FiiDiiHistoryModel(Base):
    __tablename__ = "fii_dii_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    date = Column(String(16), unique=True, nullable=False, index=True)
    fii_cash_net = Column(Float, nullable=False, default=0.0)
    fii_fno_net = Column(Float, nullable=True, default=0.0)
    dii_cash_net = Column(Float, nullable=False, default=0.0)
    total_net = Column(Float, nullable=False, default=0.0)
    raw_source = Column(String(128), default="NSE_FII_DII")
    fetched_at = Column(String(64), nullable=False)


class MarketNewsModel(Base):
    __tablename__ = "market_news"

    id = Column(Integer, primary_key=True, autoincrement=True)
    announcement_id = Column(String(128), unique=True, nullable=False, index=True)
    symbol = Column(String(64), nullable=False, index=True)
    category = Column(String(64), default="CORPORATE_ACTION")
    headline = Column(Text, nullable=False)
    summary = Column(Text, default="")
    impact_level = Column(String(16), default="MEDIUM")
    source = Column(String(64), default="NSE_ANNOUNCEMENTS")
    published_at = Column(String(64), nullable=False, index=True)
    fetched_at = Column(String(64), nullable=False)
    url = Column(Text, default="")


class InstrumentModel(Base):
    __tablename__ = "instruments"

    instrument_uid = Column(String(128), primary_key=True)
    exchange = Column(String(16), nullable=False, index=True)
    exchange_segment = Column(String(16), nullable=False, index=True)
    instrument_type = Column(String(16), nullable=False, index=True)
    series = Column(String(16), default="")
    trading_symbol = Column(String(64), nullable=False, index=True)
    underlying_symbol = Column(String(64), nullable=False, index=True)
    company_name = Column(String(256), nullable=False, index=True)
    isin = Column(String(32), nullable=True, index=True)
    kotak_token = Column(String(64), nullable=True, index=True)
    kotak_segment = Column(String(16), nullable=True)
    upstox_instrument_key = Column(String(64), nullable=True, index=True)
    exchange_token = Column(String(64), nullable=True)
    sector = Column(String(64), nullable=True, index=True)
    market_cap_tier = Column(String(16), default="UNKNOWN")
    expiry = Column(String(16), nullable=True, index=True)
    strike = Column(Float, nullable=True)
    option_type = Column(String(8), nullable=True)
    lot_size = Column(Integer, nullable=False, default=1)
    tick_size = Column(Float, nullable=False, default=0.05)
    has_fno = Column(Boolean, nullable=False, default=False, index=True)
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    is_newly_listed = Column(Boolean, nullable=False, default=False)
    is_valid = Column(Boolean, nullable=False, default=True)
    source_provider = Column(String(32), nullable=False, default="KOTAK_NEO_API")
    first_seen_at = Column(String(64), nullable=False)
    last_seen_at = Column(String(64), nullable=False)
    delisted_at = Column(String(64), nullable=True)
    updated_at = Column(String(64), nullable=False)

    __table_args__ = (
        Index("ix_instruments_exch_type_active", "exchange", "instrument_type", "is_active"),
        Index("ix_instruments_underlying_expiry", "underlying_symbol", "expiry"),
    )


class InstrumentSyncLogModel(Base):
    __tablename__ = "instrument_sync_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    provider = Column(String(32), nullable=False)
    exchange_segment = Column(String(16), nullable=False)
    status = Column(String(32), nullable=False)
    total_parsed = Column(Integer, default=0)
    inserted_count = Column(Integer, default=0)
    updated_count = Column(Integer, default=0)
    newly_listed_count = Column(Integer, default=0)
    delisted_count = Column(Integer, default=0)
    invalid_skipped_count = Column(Integer, default=0)
    deduplicated_count = Column(Integer, default=0)
    error = Column(Text, default="")
    synced_at = Column(String(64), nullable=False, index=True)
