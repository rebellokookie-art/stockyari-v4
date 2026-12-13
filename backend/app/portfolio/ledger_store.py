import json
import os
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import (
    AgentStateModel,
    AppSettingModel,
    AuditLogModel,
    Base,
    JournalEntryModel,
    RiskStateModel,
    TelegramDeliveryLogModel,
    TradeModel,
    WorkerHeartbeatModel,
)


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
        Base.metadata.create_all(bind=self.engine)
        # Safely migrate pre-existing SQLite/Postgres tables missing V4.3 columns
        try:
            insp = inspect(self.engine)
            if insp.has_table("ledger_trades"):
                cols = {c["name"] for c in insp.get_columns("ledger_trades")}
                with self.engine.begin() as conn:
                    if "target_2" not in cols:
                        conn.execute(text("ALTER TABLE ledger_trades ADD COLUMN target_2 FLOAT"))
                    if "trade_context_json" not in cols:
                        conn.execute(text("ALTER TABLE ledger_trades ADD COLUMN trade_context_json TEXT DEFAULT '{}'"))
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
        }

    def save_trade(self, trade: Dict[str, Any]):
        if not self.db_available:
            raise RuntimeError("Database unavailable.")
        with self._lock:
            with self.SessionLocal() as session:
                existing = session.get(TradeModel, trade["order_id"])
                if existing is None:
                    existing = session.query(TradeModel).filter_by(proposal_id=trade["proposal_id"]).first()
                if existing is None:
                    existing = TradeModel(
                        order_id=trade["order_id"],
                        proposal_id=trade["proposal_id"],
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
                row = session.get(AgentStateModel, key)
                now_str = datetime.utcnow().isoformat()
                payload = json.dumps(value)
                if row is None:
                    row = AgentStateModel(key=key, value=payload, updated_at=now_str)
                    session.add(row)
                else:
                    row.value = payload
                    row.updated_at = now_str
                session.commit()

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
                row = session.get(RiskStateModel, trade_date)
                now_str = datetime.utcnow().isoformat()
                if row is None:
                    row = RiskStateModel(trade_date=trade_date, updated_at=now_str)
                    session.add(row)
                row.realized_loss = float(state_dict.get("realized_loss", 0.0))
                row.reserved_risk = float(state_dict.get("reserved_risk", 0.0))
                row.swing_open_exposure = float(state_dict.get("swing_open_exposure", 0.0))
                row.open_reservations_json = json.dumps(state_dict.get("open_reservations", {}))
                row.seen_order_ids_json = json.dumps(state_dict.get("seen_order_ids", []))
                row.locked = bool(state_dict.get("locked", False))
                row.audit_json = json.dumps(state_dict.get("audit", [])[-200:])
                row.updated_at = now_str
                session.commit()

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
                        ts=datetime.utcnow().isoformat(),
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
                {"id": r.id, "ts": r.ts, "action": r.action, "details": json.loads(r.details_json or "{}")}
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
                    created_at=entry.get("created_at") or datetime.utcnow().isoformat(),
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
                now_str = datetime.utcnow().isoformat()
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
                now_str = datetime.utcnow().isoformat()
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
                        dedup_key=dedup_key or f"{event_type}:{datetime.utcnow().isoformat()}",
                        event_type=event_type,
                        symbol=symbol,
                        status=status,
                        attempts=int(attempts),
                        error=error[:500] if error else "",
                        created_at=datetime.utcnow().isoformat(),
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
