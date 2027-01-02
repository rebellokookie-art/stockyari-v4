import json
import os
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import RISK_POLICY
from app.security import decrypt_session_payload_with_error, encrypt_session_payload
from app.db.models import (
    SCHEMA_LOCK_ID,
    AgentStateModel,
    AppSettingModel,
    AuditLogModel,
    Base,
    FiiDiiHistoryModel,
    JournalEntryModel,
    MarketNewsModel,
    RiskStateModel,
    TelegramDeliveryLogModel,
    TradeModel,
    WorkerHeartbeatModel,
)


IST = ZoneInfo("Asia/Kolkata")
_PACING_LOCK_ID = 427606


def _now_iso() -> str:
    return datetime.now(IST).isoformat()


def _normalize_db_url(db_path_or_url: str) -> str:
    if not db_path_or_url or db_path_or_url == ":memory:":
        return "sqlite:///:memory:"
    if "://" in db_path_or_url:
        if db_path_or_url.startswith("postgres://"):
            return "postgresql+psycopg2://" + db_path_or_url[len("postgres://"):]
        if db_path_or_url.startswith("postgresql://") and "+psycopg2" not in db_path_or_url:
            return "postgresql+psycopg2://" + db_path_or_url[len("postgresql://"):]
        return db_path_or_url
    return f"sqlite:///{db_path_or_url}"


class TradeConflict(ValueError):
    """A concurrent ledger change invalidated the proposed write."""


class PersistentLedgerStore:
    """
    SQLAlchemy-backed persistent store for PostgreSQL (production) and SQLite (local/tests).
    Supports restart recovery, risk state persistence, audit logs, journal, and worker heartbeats.
    """

    def __init__(self, db_path: str = ":memory:"):
        env_url = os.getenv("DATABASE_URL", "").strip()
        target = env_url if (env_url and db_path != ":memory:") else db_path
        self.db_url = _normalize_db_url(target)
        self.db_path = db_path
        self.db_available = True
        self._lock = threading.RLock()
        self.last_session_errors: Dict[str, Optional[str]] = {}

        engine_kwargs: Dict[str, Any] = {"future": True, "pool_pre_ping": True}
        if self.db_url == "sqlite:///:memory:":
            engine_kwargs["connect_args"] = {"check_same_thread": False}
            engine_kwargs["poolclass"] = StaticPool
        elif self.db_url.startswith("sqlite:///"):
            engine_kwargs["connect_args"] = {"check_same_thread": False, "timeout": 15}

        self.engine = create_engine(self.db_url, **engine_kwargs)
        if self.db_url.startswith("sqlite:///") and self.db_url != "sqlite:///:memory:":
            @event.listens_for(self.engine, "connect")
            def _set_sqlite_pragmas(dbapi_conn, _conn_record):
                cursor = dbapi_conn.cursor()
                cursor.execute("PRAGMA journal_mode=WAL;")
                cursor.execute("PRAGMA busy_timeout=5000;")
                cursor.execute("PRAGMA synchronous=NORMAL;")
                cursor.close()

        self.SessionLocal = sessionmaker(bind=self.engine, autoflush=False, autocommit=False, expire_on_commit=False)
        self._init_schema()

    def _init_schema(self):
        with self.engine.begin() as conn:
            if conn.dialect.name == "postgresql":  # the web service may be migrating at this moment
                conn.execute(text(f"SELECT pg_advisory_xact_lock({SCHEMA_LOCK_ID})"))
            Base.metadata.create_all(bind=conn)
        # Safely migrate pre-existing SQLite/Postgres tables missing V4.3 / V5.2 columns
        try:
            insp = inspect(self.engine)
            if insp.has_table("ledger_trades"):
                cols = {c["name"] for c in insp.get_columns("ledger_trades")}
                with self.engine.begin() as conn:
                    if "target_2" not in cols:
                        conn.execute(text("ALTER TABLE ledger_trades ADD COLUMN target_2 FLOAT"))
                    if "trade_context_json" not in cols:
                        conn.execute(text("ALTER TABLE ledger_trades ADD COLUMN trade_context_json TEXT DEFAULT '{}'"))
                    if "version" not in cols:
                        conn.execute(text("ALTER TABLE ledger_trades ADD COLUMN version INTEGER NOT NULL DEFAULT 1"))
            if insp.has_table("risk_states"):
                rcols = {c["name"] for c in insp.get_columns("risk_states")}
                with self.engine.begin() as conn:
                    if "version" not in rcols:
                        conn.execute(text("ALTER TABLE risk_states ADD COLUMN version INTEGER NOT NULL DEFAULT 1"))
        except Exception:
            pass

    def check_health(self) -> bool:
        if not self.db_available:
            return False
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    @staticmethod
    def _trade_to_dict(row: TradeModel) -> Dict[str, Any]:
        try:
            ctx = json.loads(row.trade_context_json or "{}")
            if not isinstance(ctx, dict):
                ctx = {}
        except Exception:
            ctx = {}
        return {
            "order_id": row.order_id,
            "proposal_id": row.proposal_id,
            "symbol": row.symbol,
            "asset_type": row.asset_type,
            "side": row.side,
            "strategy_name": row.strategy_name,
            "quantity": row.quantity,
            "entry_price": row.entry_price,
            "stop_loss": row.stop_loss,
            "original_stop_loss": row.original_stop_loss,
            "target_price": row.target_price,
            "target_2": row.target_2,
            "exit_price": row.exit_price,
            "allocated_risk": row.allocated_risk,
            "gross_pnl": row.gross_pnl or 0.0,
            "charges": row.charges or 0.0,
            "net_pnl": row.net_pnl or 0.0,
            "status": row.status,
            "opened_at": row.opened_at,
            "closed_at": row.closed_at,
            "reasoning": row.reasoning or "",
            "trade_context": ctx,
            "trailing_sl_enabled": bool(row.trailing_sl_enabled),
            "highest_price": row.highest_price,
            "lowest_price": row.lowest_price,
            "data_status": row.data_status or "LIVE",
            "data_provider": row.data_provider or "",
            "mistake_tag": row.mistake_tag or "",
            "journal_notes": row.journal_notes or "",
            "version": int(getattr(row, "version", 1) or 1),
        }

    @staticmethod
    def _check_entry(session, trade):
        stop = session.get(AgentStateModel, "emergency_stop_state")
        if stop and json.loads(stop.value).get("active"):
            raise TradeConflict("Emergency stop active.")
        day = trade["opened_at"][:10]
        swing = trade["asset_type"] == "EQUITY_SWING"
        rows = session.query(TradeModel).filter(
            (TradeModel.status == "OPEN") | TradeModel.closed_at.startswith(day)
        ).all()
        if any(t.status == "OPEN" and t.symbol.upper() == trade["symbol"].upper() for t in rows):
            raise TradeConflict("Position already open for symbol.")
        daily = [t for t in rows if t.asset_type in ("EQUITY_INTRADAY", "OPTIONS")]
        if swing:
            used = sum(t.allocated_risk for t in rows if t.asset_type == "EQUITY_SWING" and t.status == "OPEN")
            cap = RISK_POLICY.DEFAULT_MAX_AGGREGATE_SWING_RISK
        else:
            used = sum(t.allocated_risk for t in daily)
            cap = RISK_POLICY.COMBINED_INTRADAY_OPTIONS_DAILY_RISK
            if sum(t.net_pnl or 0 for t in daily) <= -cap:  # open trades carry the P&L of partial exits
                raise TradeConflict("Daily loss lock active.")
            if session.get(AgentStateModel, f"loss_lock:{day}"):
                raise TradeConflict("Daily loss lock active.")
        if used + trade["allocated_risk"] > cap:
            raise TradeConflict("Insufficient shared ledger risk budget.")

    def save_trade(self, trade: Dict[str, Any], *, opening=False, expected_version: Optional[int] = None):
        if not self.db_available:
            raise RuntimeError("Database unavailable.")
        with self._lock:
            with self.SessionLocal() as session:
                try:
                    # Serialize validation and persistence across API and worker processes.
                    if self.engine.dialect.name == "sqlite":
                        session.execute(text("BEGIN IMMEDIATE"))
                    elif self.engine.dialect.name == "postgresql":
                        session.execute(text("SELECT pg_advisory_xact_lock(427604)"))
                    existing = session.get(TradeModel, trade["order_id"])
                    if existing is None:
                        existing = session.query(TradeModel).filter_by(proposal_id=trade["proposal_id"]).first()
                    if existing is not None:
                        if opening or existing.order_id != trade["order_id"] or existing.proposal_id != trade["proposal_id"]:
                            raise TradeConflict("Duplicate order or proposal.")
                        if existing.status != "OPEN":
                            raise TradeConflict("Trade already closed.")
                        current_ver = int(getattr(existing, "version", 1) or 1)
                        req_ver = expected_version if expected_version is not None else trade.get("version")
                        if req_ver is not None and int(req_ver) != current_ver:
                            raise TradeConflict(
                                f"Concurrent trade update conflict for {existing.order_id} "
                                f"(expected v{req_ver}, current v{current_ver})."
                            )
                        try:
                            existing_partials = len((json.loads(existing.trade_context_json or "{}") or {}).get("partial_exits") or [])
                        except Exception:
                            existing_partials = 0
                        incoming_partials = len(((trade.get("trade_context") or {}) if isinstance(trade.get("trade_context"), dict) else {}).get("partial_exits") or [])
                        if incoming_partials < existing_partials:
                            raise TradeConflict(
                                f"Stale trade snapshot for {existing.order_id}: cannot overwrite {existing_partials} partial exit(s)."
                            )
                        if trade["status"] == "OPEN":
                            tighter = max if existing.side == "BUY" else min
                            trade["stop_loss"] = tighter(existing.stop_loss, trade["stop_loss"])
                        existing.version = current_ver + 1
                    elif opening:
                        self._check_entry(session, trade)
                    if existing is None:
                        existing = TradeModel(
                            order_id=trade["order_id"],
                            proposal_id=trade["proposal_id"],
                            version=1,
                        )
                        session.add(existing)
                    existing.symbol = trade["symbol"]
                    existing.asset_type = trade["asset_type"]
                    existing.side = trade["side"]
                    existing.strategy_name = trade["strategy_name"]
                    existing.quantity = int(trade["quantity"])
                    existing.entry_price = float(trade["entry_price"])
                    existing.stop_loss = float(trade["stop_loss"])
                    existing.original_stop_loss = float(trade.get("original_stop_loss", trade["stop_loss"]))
                    existing.target_price = float(trade["target_price"])
                    existing.target_2 = float(trade["target_2"]) if trade.get("target_2") is not None else None
                    existing.exit_price = float(trade["exit_price"]) if trade.get("exit_price") is not None else None
                    existing.allocated_risk = float(trade["allocated_risk"])
                    existing.gross_pnl = float(trade.get("gross_pnl", 0.0) or 0.0)
                    existing.charges = float(trade.get("charges", 0.0) or 0.0)
                    existing.net_pnl = float(trade.get("net_pnl", 0.0) or 0.0)
                    existing.status = trade["status"]
                    existing.opened_at = trade["opened_at"]
                    existing.closed_at = trade.get("closed_at")
                    existing.reasoning = trade.get("reasoning", "")
                    if "trade_context" in trade and isinstance(trade["trade_context"], dict):
                        existing.trade_context_json = json.dumps(trade["trade_context"])
                    elif existing.trade_context_json is None:
                        existing.trade_context_json = "{}"
                    existing.trailing_sl_enabled = bool(trade.get("trailing_sl_enabled", True))
                    existing.highest_price = trade.get("highest_price")
                    existing.lowest_price = trade.get("lowest_price")
                    existing.data_status = trade.get("data_status", "LIVE")
                    existing.data_provider = trade.get("data_provider", "")
                    existing.mistake_tag = trade.get("mistake_tag", "")
                    existing.journal_notes = trade.get("journal_notes", "")
                    session.commit()
                    trade["version"] = int(existing.version)
                except Exception:
                    session.rollback()
                    raise

    def get_open_trades(self) -> List[Dict[str, Any]]:
        if not self.db_available:
            raise RuntimeError("Database unavailable.")
        with self.SessionLocal() as session:
            rows = session.query(TradeModel).filter(TradeModel.status == "OPEN").order_by(TradeModel.opened_at.asc()).all()
            return [self._trade_to_dict(r) for r in rows]

    def get_all_trades(self) -> List[Dict[str, Any]]:
        if not self.db_available:
            raise RuntimeError("Database unavailable.")
        with self.SessionLocal() as session:
            rows = session.query(TradeModel).order_by(TradeModel.opened_at.asc()).all()
            return [self._trade_to_dict(r) for r in rows]

    def get_trade(self, order_id: str) -> Optional[Dict[str, Any]]:
        if not self.db_available:
            raise RuntimeError("Database unavailable.")
        with self.SessionLocal() as session:
            row = session.get(TradeModel, order_id)
            return self._trade_to_dict(row) if row else None

    def save_state(self, key: str, value: Dict[str, Any]):
        if not self.db_available:
            raise RuntimeError("Database unavailable.")
        with self._lock:
            with self.SessionLocal() as session:
                try:
                    row = session.get(AgentStateModel, key)
                    now_str = _now_iso()
                    payload = json.dumps(value)
                    if row is None:
                        row = AgentStateModel(key=key, value=payload, updated_at=now_str)
                        session.add(row)
                    else:
                        row.value = payload
                        row.updated_at = now_str
                    session.commit()
                except Exception:
                    session.rollback()
                    raise

    def save_shared_broker_session(self, provider: str, payload: Dict[str, Any]) -> None:
        """Persist encrypted broker session state across API and worker processes."""
        if not self.db_available:
            return
        key = provider.lower()
        token = encrypt_session_payload({**payload, "saved_at": _now_iso()})
        self.save_state(f"shared_broker_session:{key}", {"enc": token, "updated_at": _now_iso()})
        self.last_session_errors[key] = None

    def load_shared_broker_session(self, provider: str) -> Optional[Dict[str, Any]]:
        if not self.db_available:
            return None
        key = provider.lower()
        raw = self.load_state(f"shared_broker_session:{key}")
        if not isinstance(raw, dict) or not raw.get("enc"):
            self.last_session_errors[key] = None
            return None
        payload, err = decrypt_session_payload_with_error(str(raw["enc"]))
        self.last_session_errors[key] = err
        return payload

    def try_acquire_worker_lease(self, worker_name: str, instance_id: str, ttl_seconds: int = 90) -> bool:
        """Acquire or renew an atomic DB lease preventing duplicate worker instances."""
        if not self.db_available:
            return False
        key = f"worker_lease:{worker_name}"
        now_epoch = time.time()
        with self._lock:
            with self.SessionLocal() as session:
                try:
                    if self.engine.dialect.name == "sqlite":
                        session.execute(text("BEGIN IMMEDIATE"))
                    elif self.engine.dialect.name == "postgresql":
                        session.execute(text("SELECT pg_advisory_xact_lock(427607)"))
                    row = session.get(AgentStateModel, key)
                    if row is not None:
                        current = json.loads(row.value or "{}")
                        owner = current.get("instance_id")
                        expires_at = float(current.get("expires_at") or 0.0)
                        if owner and owner != instance_id and expires_at > now_epoch:
                            session.rollback()
                            return False
                    payload = json.dumps({
                        "instance_id": instance_id,
                        "expires_at": now_epoch + max(15, int(ttl_seconds)),
                        "pid": os.getpid(),
                        "updated_at": _now_iso(),
                    })
                    if row is None:
                        session.add(AgentStateModel(key=key, value=payload, updated_at=_now_iso()))
                    else:
                        row.value = payload
                        row.updated_at = _now_iso()
                    session.commit()
                    return True
                except Exception:
                    session.rollback()
                    raise

    def release_worker_lease(self, worker_name: str, instance_id: str) -> None:
        if not self.db_available:
            return
        key = f"worker_lease:{worker_name}"
        with self._lock:
            with self.SessionLocal() as session:
                try:
                    if self.engine.dialect.name == "sqlite":
                        session.execute(text("BEGIN IMMEDIATE"))
                    elif self.engine.dialect.name == "postgresql":
                        session.execute(text("SELECT pg_advisory_xact_lock(427607)"))
                    row = session.get(AgentStateModel, key)
                    if row is not None:
                        current = json.loads(row.value or "{}")
                        if current.get("instance_id") == instance_id:
                            session.delete(row)
                            session.commit()
                            return
                    session.rollback()
                except Exception:
                    session.rollback()

    def reserve_slot(self, name: str, interval: float, max_wait: float) -> Optional[float]:
        """Reserve the next use of something the API and worker processes share, one use per `interval` seconds.

        Returns the seconds to wait for the slot, or None (reserving nothing) if that exceeds `max_wait`.
        """
        with self._lock, self.SessionLocal() as session:
            try:
                if self.engine.dialect.name == "sqlite":
                    session.execute(text("BEGIN IMMEDIATE"))
                elif self.engine.dialect.name == "postgresql":
                    session.execute(text(f"SELECT pg_advisory_xact_lock({_PACING_LOCK_ID})"))
                row = session.get(AgentStateModel, f"pacing:{name}")
                now = time.time()
                # A slot far ahead can only come from a clock that was wrong; ignore it.
                next_free = json.loads(row.value)["next_free"] if row else now
                slot = max(now, next_free) if next_free < now + 60 else now
                if slot - now > max_wait:
                    session.rollback()
                    return None
                value = json.dumps({"next_free": slot + interval})
                if row is None:
                    session.add(AgentStateModel(key=f"pacing:{name}", value=value, updated_at=_now_iso()))
                else:
                    row.value, row.updated_at = value, _now_iso()
                session.commit()
                return slot - now
            except Exception:
                session.rollback()
                raise

    def reset_demo_trades(self) -> int:
        """Clear all simulated trades and daily risk lock states for a fresh demo account."""
        if not self.db_available:
            raise RuntimeError("Database unavailable.")
        with self._lock:
            with self.SessionLocal() as session:
                try:
                    cleared = session.query(TradeModel).delete()
                    session.query(RiskStateModel).delete()
                    session.query(AgentStateModel).filter(AgentStateModel.key.like("loss_lock:%")).delete(synchronize_session=False)
                    session.commit()
                    return int(cleared or 0)
                except Exception:
                    session.rollback()
                    raise

    def load_state(self, key: str) -> Optional[Dict[str, Any]]:
        if not self.db_available:
            raise RuntimeError("Database unavailable.")
        with self.SessionLocal() as session:
            row = session.get(AgentStateModel, key)
            return json.loads(row.value) if row else None

    # --- V4 RiskState persistence ---
    def save_risk_state(self, trade_date: str, state_dict: Dict[str, Any]):
        if not self.db_available:
            raise RuntimeError("Database unavailable.")
        with self._lock:
            with self.SessionLocal() as session:
                try:
                    row = session.get(RiskStateModel, trade_date)
                    now_str = _now_iso()
                    if row is None:
                        row = RiskStateModel(trade_date=trade_date, updated_at=now_str, version=1)
                        session.add(row)
                    else:
                        row.version = int(getattr(row, "version", 1) or 1) + 1
                    row.realized_loss = float(state_dict.get("realized_loss", 0.0))
                    row.reserved_risk = float(state_dict.get("reserved_risk", 0.0))
                    row.swing_open_exposure = float(state_dict.get("swing_open_exposure", 0.0))
                    row.open_reservations_json = json.dumps(state_dict.get("open_reservations", {}))
                    row.seen_order_ids_json = json.dumps(state_dict.get("seen_order_ids", []))
                    row.locked = bool(state_dict.get("locked", False))
                    row.audit_json = json.dumps(state_dict.get("audit", [])[-200:])
                    row.updated_at = now_str
                    session.commit()
                except Exception:
                    session.rollback()
                    raise

    def load_risk_state(self, trade_date: str) -> Optional[Dict[str, Any]]:
        if not self.db_available:
            raise RuntimeError("Database unavailable.")
        with self.SessionLocal() as session:
            row = session.get(RiskStateModel, trade_date)
            if not row:
                return None
            return {
                "trade_date": row.trade_date,
                "realized_loss": row.realized_loss,
                "reserved_risk": row.reserved_risk,
                "swing_open_exposure": row.swing_open_exposure,
                "open_reservations": json.loads(row.open_reservations_json or "{}"),
                "seen_order_ids": json.loads(row.seen_order_ids_json or "[]"),
                "locked": bool(row.locked),
                "audit": json.loads(row.audit_json or "[]"),
            }

    # --- V4 Audit Logs ---
    def append_audit_log(self, action: str, details: Optional[Dict[str, Any]] = None):
        if not self.db_available:
            return
        with self._lock:
            with self.SessionLocal() as session:
                session.add(
                    AuditLogModel(
                        ts=_now_iso(),
                        action=action,
                        details_json=json.dumps(details or {}),
                    )
                )
                session.commit()

    def get_audit_logs(self, limit: int = 100) -> List[Dict[str, Any]]:
        if not self.db_available:
            return []
        with self.SessionLocal() as session:
            rows = session.query(AuditLogModel).order_by(AuditLogModel.id.desc()).limit(limit).all()
            return [
                # Releases before V5 could log request addresses that contained an API key.
                {"id": r.id, "ts": r.ts, "action": r.action,
                 "details": json.loads(re.sub(r"([?&]key=)[\w-]+", r"\1***", r.details_json or "{}"))}
                for r in reversed(rows)
            ]

    # --- V4 Journal ---
    def add_journal_entry(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            with self.SessionLocal() as session:
                row = JournalEntryModel(
                    order_id=entry.get("order_id"),
                    symbol=entry.get("symbol", ""),
                    strategy_name=entry.get("strategy_name", ""),
                    mistake_tag=entry.get("mistake_tag", "NONE"),
                    notes=entry.get("notes", ""),
                    net_pnl=float(entry.get("net_pnl", 0.0)),
                    created_at=entry.get("created_at") or _now_iso(),
                )
                session.add(row)
                session.commit()
                session.refresh(row)
                return {
                    "id": row.id,
                    "order_id": row.order_id,
                    "symbol": row.symbol,
                    "strategy_name": row.strategy_name,
                    "mistake_tag": row.mistake_tag,
                    "notes": row.notes,
                    "net_pnl": row.net_pnl,
                    "created_at": row.created_at,
                }

    def get_journal_entries(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self.SessionLocal() as session:
            rows = session.query(JournalEntryModel).order_by(JournalEntryModel.id.desc()).limit(limit).all()
            return [
                {
                    "id": r.id,
                    "order_id": r.order_id,
                    "symbol": r.symbol,
                    "strategy_name": r.strategy_name,
                    "mistake_tag": r.mistake_tag,
                    "notes": r.notes,
                    "net_pnl": r.net_pnl,
                    "created_at": r.created_at,
                }
                for r in rows
            ]

    # --- V4 Worker Heartbeat & App Settings ---
    def record_worker_heartbeat(self, worker_name: str, status: str, summary: Optional[Dict[str, Any]] = None):
        with self._lock:
            with self.SessionLocal() as session:
                row = session.get(WorkerHeartbeatModel, worker_name)
                now_str = _now_iso()
                if row is None:
                    row = WorkerHeartbeatModel(
                        worker_name=worker_name,
                        status=status,
                        last_heartbeat=now_str,
                        last_cycle_summary=json.dumps(summary or {}),
                    )
                    session.add(row)
                else:
                    row.status = status
                    row.last_heartbeat = now_str
                    row.last_cycle_summary = json.dumps(summary or {})
                session.commit()

    def get_worker_heartbeat(self, worker_name: str = "stockyari-worker") -> Optional[Dict[str, Any]]:
        with self.SessionLocal() as session:
            row = session.get(WorkerHeartbeatModel, worker_name)
            if not row:
                return None
            return {
                "worker_name": row.worker_name,
                "status": row.status,
                "last_heartbeat": row.last_heartbeat,
                "last_cycle_summary": json.loads(row.last_cycle_summary or "{}"),
            }

    def save_setting(self, key: str, value: Any):
        with self._lock:
            with self.SessionLocal() as session:
                row = session.get(AppSettingModel, key)
                now_str = _now_iso()
                payload = json.dumps(value)
                if row is None:
                    row = AppSettingModel(key=key, value=payload, updated_at=now_str)
                    session.add(row)
                else:
                    row.value = payload
                    row.updated_at = now_str
                session.commit()

    def get_settings(self) -> Dict[str, Any]:
        with self.SessionLocal() as session:
            rows = session.query(AppSettingModel).all()
            return {r.key: json.loads(r.value) for r in rows}

    # --- V4.1 Persistent Telegram Notification Deduplication & Delivery Logs ---
    def has_sent_telegram_notification(self, dedup_key: str) -> bool:
        if not self.db_available or not dedup_key:
            return False
        with self.SessionLocal() as session:
            row = (
                session.query(TelegramDeliveryLogModel)
                .filter(TelegramDeliveryLogModel.dedup_key == dedup_key, TelegramDeliveryLogModel.status == "SENT")
                .first()
            )
            return row is not None

    def record_telegram_delivery(
        self,
        dedup_key: str,
        event_type: str,
        symbol: str,
        status: str,
        attempts: int = 1,
        error: str = "",
    ):
        if not self.db_available:
            return
        with self._lock:
            with self.SessionLocal() as session:
                session.add(
                    TelegramDeliveryLogModel(
                        dedup_key=dedup_key or f"{event_type}:{_now_iso()}",
                        event_type=event_type,
                        symbol=symbol,
                        status=status,
                        attempts=int(attempts),
                        error=error[:500] if error else "",
                        created_at=_now_iso(),
                    )
                )
                session.commit()

    def get_telegram_delivery_logs(self, limit: int = 100) -> List[Dict[str, Any]]:
        if not self.db_available:
            return []
        with self.SessionLocal() as session:
            rows = (
                session.query(TelegramDeliveryLogModel)
                .order_by(TelegramDeliveryLogModel.id.desc())
                .limit(limit)
                .all()
            )
            return [
                {
                    "id": r.id,
                    "dedup_key": r.dedup_key,
                    "event_type": r.event_type,
                    "symbol": r.symbol,
                    "status": r.status,
                    "attempts": r.attempts,
                    "error": r.error,
                    "created_at": r.created_at,
                }
                for r in rows
            ]

    # --- V4.3 FII/DII History & Market News Persistence ---
    def upsert_fii_dii_history(
        self,
        trade_date: str,
        fii_cash_net: float,
        dii_cash_net: float,
        fii_fno_net: float = 0.0,
        total_net: Optional[float] = None,
        raw_source: str = "NSE_FII_DII",
        fetched_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        tot = round(float(total_net if total_net is not None else (fii_cash_net + dii_cash_net)), 2)
        ts = fetched_at or _now_iso()
        if not self.db_available:
            return {
                "date": trade_date,
                "fii_cash_net": round(float(fii_cash_net), 2),
                "fii_fno_net": round(float(fii_fno_net), 2),
                "dii_cash_net": round(float(dii_cash_net), 2),
                "total_net": tot,
                "raw_source": raw_source,
                "fetched_at": ts,
            }
        with self._lock:
            with self.SessionLocal() as session:
                row = session.query(FiiDiiHistoryModel).filter(FiiDiiHistoryModel.date == trade_date).first()
                if row is None:
                    row = FiiDiiHistoryModel(
                        date=trade_date,
                        fii_cash_net=round(float(fii_cash_net), 2),
                        fii_fno_net=round(float(fii_fno_net), 2),
                        dii_cash_net=round(float(dii_cash_net), 2),
                        total_net=tot,
                        raw_source=raw_source,
                        fetched_at=ts,
                    )
                    session.add(row)
                else:
                    row.fii_cash_net = round(float(fii_cash_net), 2)
                    row.fii_fno_net = round(float(fii_fno_net), 2)
                    row.dii_cash_net = round(float(dii_cash_net), 2)
                    row.total_net = tot
                    row.raw_source = raw_source
                    row.fetched_at = ts
                session.commit()
                return {
                    "date": row.date,
                    "fii_cash_net": row.fii_cash_net,
                    "fii_fno_net": row.fii_fno_net,
                    "dii_cash_net": row.dii_cash_net,
                    "total_net": row.total_net,
                    "raw_source": row.raw_source,
                    "fetched_at": row.fetched_at,
                }

    def get_fii_dii_history(self, days: int = 30) -> List[Dict[str, Any]]:
        if not self.db_available:
            return []
        limit = max(1, min(int(days), 365))
        with self.SessionLocal() as session:
            rows = (
                session.query(FiiDiiHistoryModel)
                .order_by(FiiDiiHistoryModel.date.desc())
                .limit(limit)
                .all()
            )
            return [
                {
                    "date": r.date,
                    "fii_cash_net": r.fii_cash_net,
                    "fii_fno_net": r.fii_fno_net or 0.0,
                    "dii_cash_net": r.dii_cash_net,
                    "total_net": r.total_net,
                    "raw_source": r.raw_source,
                    "fetched_at": r.fetched_at,
                }
                for r in rows
            ]

    def upsert_market_news(self, items: List[Dict[str, Any]]) -> int:
        if not self.db_available or not items:
            return 0
        inserted = 0
        now_ts = _now_iso()
        with self._lock:
            with self.SessionLocal() as session:
                for item in items:
                    ann_id = str(item.get("announcement_id") or "").strip()
                    if not ann_id:
                        continue
                    existing = (
                        session.query(MarketNewsModel)
                        .filter(MarketNewsModel.announcement_id == ann_id)
                        .first()
                    )
                    if existing is None:
                        session.add(
                            MarketNewsModel(
                                announcement_id=ann_id,
                                symbol=str(item.get("symbol") or "MARKET").upper(),
                                category=str(item.get("category") or "CORPORATE_ACTION"),
                                headline=str(item.get("headline") or ""),
                                summary=str(item.get("summary") or ""),
                                impact_level=str(item.get("impact_level") or "MEDIUM").upper(),
                                source=str(item.get("source") or "NSE_ANNOUNCEMENTS"),
                                published_at=str(item.get("published_at") or now_ts),
                                fetched_at=str(item.get("fetched_at") or now_ts),
                                url=str(item.get("url") or ""),
                            )
                        )
                        inserted += 1
                session.commit()
        return inserted

    def get_market_news(
        self, symbol: Optional[str] = None, limit: int = 50, max_age_hours: Optional[float] = None
    ) -> List[Dict[str, Any]]:
        """Newest announcements first, optionally only those that arrived within `max_age_hours`."""
        if not self.db_available:
            return []
        cap = max(1, min(int(limit), 200))
        with self.SessionLocal() as session:
            q = session.query(MarketNewsModel)
            if symbol:
                q = q.filter(MarketNewsModel.symbol == symbol.strip().upper())
            if max_age_hours is not None:
                q = q.filter(MarketNewsModel.fetched_at >= (datetime.now(IST) - timedelta(hours=max_age_hours)).isoformat())
            # Arrival time comes first: releases before V5 stored publication dates as text that does not sort.
            rows = q.order_by(
                MarketNewsModel.fetched_at.desc(), MarketNewsModel.published_at.desc(), MarketNewsModel.id.desc()
            ).limit(cap).all()
            return [
                {
                    "announcement_id": r.announcement_id,
                    "symbol": r.symbol,
                    "category": r.category,
                    "headline": r.headline,
                    "summary": r.summary,
                    "impact_level": r.impact_level,
                    "source": r.source,
                    "published_at": r.published_at,
                    "fetched_at": r.fetched_at,
                    "url": r.url,
                }
                for r in rows
            ]

    def check_read_write_persistence(self) -> Dict[str, Any]:
        if not self.db_available:
            return {"ok": False, "backend": "unavailable", "error": "db_available is False"}
        probe_key = "__health_persistence_probe__"
        probe_val = {"ts": _now_iso()}
        try:
            self.save_setting(probe_key, probe_val)
            loaded = self.get_settings().get(probe_key)
            ok = isinstance(loaded, dict) and loaded.get("ts") == probe_val["ts"]
            backend = "postgresql" if self.db_url.startswith("postgresql") else "sqlite"
            return {"ok": ok, "backend": backend}
        except Exception as exc:
            return {"ok": False, "backend": "error", "error": str(exc)}
