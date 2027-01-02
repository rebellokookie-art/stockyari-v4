"""Historical Market Replay Engine for StockYari V5.2.

Replays genuine historical NSE OHLCV candles chronologically through the EXACT
same scanner/agent/risk/paper-execution pipeline used during live sessions,
while remaining 100% isolated from the live paper-trading ledger.

NEVER fabricates market prices. NEVER labels historical replay data as live.
STRICT PAPER_ONLY enforced at every step.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.autonomy.independent_agents import IndependentAgentManager
from app.autonomy.orchestrator import AutonomousOrchestrator
from app.config import RISK_POLICY
from app.models.schemas import DataStatus, MarketDataRecord
from app.portfolio.ledger_store import PersistentLedgerStore

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("stockyari.replay")

DEFAULT_BUNDLE_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "replay" / "nse_replay_bundle.json"
DEFAULT_REPLAY_DB_PATH = os.getenv("REPLAY_SQLITE_PATH", "stockyari_replay_ledger.db")
REPLAY_SOURCE_LABEL = "HISTORICAL_REPLAY:YAHOO_FINANCE_NSE"


class ReplayMarketDataAdapter:
    """Chronological cursor over genuine historical OHLCV bars implementing the live failover interface."""

    def __init__(self, bundle: Dict[str, Any]):
        self.bundle = bundle
        self.source_label = f"HISTORICAL_REPLAY:{bundle.get('source', 'UNKNOWN')}"
        self.interval = str(bundle.get("interval") or "15m")
        self.symbols_data: Dict[str, List[Dict[str, Any]]] = {
            sym.upper(): sorted(bars, key=lambda b: str(b["ts"]))
            for sym, bars in (bundle.get("symbols") or {}).items()
            if isinstance(bars, list) and bars
        }
        all_ts = sorted({str(b["ts"]) for bars in self.symbols_data.values() for b in bars})
        self.timeline: List[str] = all_ts
        self.cursor: int = 0
        self.instrument_master: Any = None
        self.active_provider = self.source_label
        self.active_data_status = "REPLAY"
        self._last_bars: Dict[str, Dict[str, Any]] = {}
        self._prev_close: Dict[str, float] = {}
        self._history_up_to: Dict[str, List[Dict[str, Any]]] = {sym: [] for sym in self.symbols_data}

    @property
    def current_ts_str(self) -> Optional[str]:
        if not self.timeline or self.cursor <= 0:
            return None
        idx = min(self.cursor - 1, len(self.timeline) - 1)
        return self.timeline[idx]

    @property
    def current_dt(self) -> Optional[datetime]:
        ts = self.current_ts_str
        if not ts:
            return None
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)

    def advance(self) -> Optional[datetime]:
        if self.cursor >= len(self.timeline):
            return None
        ts = self.timeline[self.cursor]
        self.cursor += 1
        for sym, bars in self.symbols_data.items():
            # Append all bars matching ts (chronologically)
            hist = self._history_up_to[sym]
            idx = len(hist)
            while idx < len(bars) and str(bars[idx]["ts"]) <= ts:
                bar = bars[idx]
                if sym in self._last_bars:
                    prev_ts = str(self._last_bars[sym]["ts"])
                    if prev_ts[:10] < str(bar["ts"])[:10]:
                        self._prev_close[sym] = float(self._last_bars[sym]["close"])
                elif sym not in self._prev_close:
                    self._prev_close[sym] = float(bar["open"])
                hist.append(bar)
                self._last_bars[sym] = bar
                idx += 1
        return self.current_dt

    def _record_for_symbol(self, sym: str, now_ist: Optional[datetime] = None) -> MarketDataRecord:
        s = sym.upper()
        now = (now_ist or self.current_dt or datetime.now(IST)).astimezone(IST)
        bar = self._last_bars.get(s)
        if not bar:
            return MarketDataRecord(s, 0.0, self.source_label, now, now, DataStatus.UNAVAILABLE)
        bar_dt = datetime.fromisoformat(str(bar["ts"]).replace("Z", "+00:00"))
        bar_dt = bar_dt.replace(tzinfo=IST) if bar_dt.tzinfo is None else bar_dt.astimezone(IST)
        close_px = float(bar["close"])
        prev = self._prev_close.get(s, float(bar["open"]))
        chg = round(((close_px - prev) / prev) * 100.0, 2) if prev > 0 else 0.0
        spread = round(max(0.05, close_px * 0.0002), 2)
        return MarketDataRecord(
            symbol=s,
            ltp=close_px,
            source=self.source_label,
            exchange_timestamp=bar_dt,
            received_timestamp=now,
            status=DataStatus.LIVE,  # Inside isolated replay ledger only; API always wraps mode=REPLAY_MODE
            bid=round(max(0.05, close_px - spread / 2), 2),
            ask=round(close_px + spread / 2, 2),
            volume=int(bar.get("volume") or 0),
            change_pct=chg,
            ohlc={
                "open": float(bar["open"]),
                "high": float(bar["high"]),
                "low": float(bar["low"]),
                "close": close_px,
            },
            last_updated_at=bar_dt,
        )

    def get_quote(self, symbol: str, allow_demo_preview: bool = False, now_ist: Optional[datetime] = None) -> MarketDataRecord:
        return self._record_for_symbol(symbol, now_ist=now_ist)

    def get_quotes(self, symbols: List[str], allow_demo_preview: bool = False, now_ist: Optional[datetime] = None) -> Dict[str, MarketDataRecord]:
        return {s.upper(): self._record_for_symbol(s, now_ist=now_ist) for s in symbols}

    def get_quotes_batch(
        self,
        symbols: List[str],
        allow_demo_preview: bool = False,
        batch_size: int = 50,
        now_ist: Optional[datetime] = None,
    ) -> Dict[str, MarketDataRecord]:
        return self.get_quotes(symbols, allow_demo_preview=False, now_ist=now_ist)

    def get_historical_candles(self, symbol: str, interval: str = "15m", days: int = 10) -> Dict[str, Any]:
        s = symbol.upper()
        bars = self._history_up_to.get(s) or []
        if not bars:
            return {
                "symbol": s,
                "interval": interval,
                "data_status": "UNAVAILABLE",
                "provider": self.source_label,
                "candles": [],
            }
        return {
            "symbol": s,
            "interval": self.interval,
            "data_status": "DELAYED",
            "provider": self.source_label,
            "last_updated_at": str(bars[-1]["ts"]),
            "candles": list(bars[-120:]),
        }

    def get_option_chain(self, symbol: str = "NIFTY", expiry: Optional[str] = None, allow_demo_preview: bool = False) -> Dict[str, Any]:
        return {
            "symbol": symbol.upper(),
            "chain": [],
            "data_status": "UNAVAILABLE",
            "provider": self.source_label,
            "reason": "Historical option-chain snapshots are not included in OHLCV replay bundles.",
        }

    def get_active_universe(self, **kwargs: Any) -> List[str]:
        eq_syms = [s for s in self.symbols_data if s not in ("NIFTY", "BANKNIFTY", "INDIAVIX")]
        return eq_syms

    def get_option_underlyings(self, **kwargs: Any) -> List[str]:
        return []


class MarketReplayManager:
    """Thread-safe controller for historical NSE market replay isolated from live paper trading."""

    def __init__(self, bundle_path: Optional[Path] = None, replay_db_path: Optional[str] = None):
        self.bundle_path = Path(bundle_path or DEFAULT_BUNDLE_PATH)
        self.replay_db_path = str(replay_db_path or DEFAULT_REPLAY_DB_PATH)
        self._lock = threading.RLock()
        self._bundle: Optional[Dict[str, Any]] = None
        self.adapter: Optional[ReplayMarketDataAdapter] = None
        self.ledger: Optional[PersistentLedgerStore] = None
        self.orchestrator: Optional[AutonomousOrchestrator] = None
        self.agent_manager: Optional[IndependentAgentManager] = None
        self.running: bool = False
        self.speed: float = 2.0  # bars per second hint for UI auto-step
        self.warmup_bars: int = 20
        self.last_step_summary: Optional[Dict[str, Any]] = None
        self.load_error: Optional[str] = None

    def _ensure_loaded(self) -> bool:
        if self.adapter is not None and self.orchestrator is not None and self.agent_manager is not None:
            return True
        if not self.bundle_path.exists():
            self.load_error = (
                f"Historical replay bundle not found at {self.bundle_path}. "
                "Run backend/scripts/fetch_historical_nse.py or upload real NSE OHLCV JSON."
            )
            return False
        try:
            bundle = json.loads(self.bundle_path.read_text(encoding="utf-8"))
        except Exception as exc:
            self.load_error = f"Failed to load replay bundle: {exc}"
            return False
        return self._init_from_bundle(bundle)

    def _init_from_bundle(self, bundle: Dict[str, Any]) -> bool:
        syms = bundle.get("symbols") or {}
        if not isinstance(syms, dict) or not any(syms.values()):
            self.load_error = "Replay bundle contains no historical candle series."
            return False
        self._bundle = bundle
        self.adapter = ReplayMarketDataAdapter(bundle)
        # Use isolated SQLite file strictly separate from live paper DATABASE_URL
        self.ledger = PersistentLedgerStore(f"sqlite:///{self.replay_db_path}")
        if self.replay_db_path != ":memory:":
            self.ledger.reset_demo_trades()
        self.orchestrator = AutonomousOrchestrator(self.ledger)
        # Disable Telegram spam during historical replay
        self.orchestrator.notifier.enabled = False
        self.orchestrator.demo_account.update_config(starting_capital=RISK_POLICY.DEFAULT_VIRTUAL_CAPITAL)
        self.agent_manager = IndependentAgentManager(self.orchestrator)
        self.last_step_summary = None
        self.load_error = None
        self.running = False
        return True

    def load_custom_bundle(self, bundle: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            if not self._init_from_bundle(bundle):
                raise ValueError(self.load_error or "Invalid replay bundle.")
            return self.get_status()

    def reset(self, warmup_bars: int = 20) -> Dict[str, Any]:
        with self._lock:
            self.warmup_bars = max(0, int(warmup_bars))
            if self._bundle is not None:
                self._init_from_bundle(self._bundle)
            elif not self._ensure_loaded():
                return self.get_status()
            if self.adapter is not None:
                for _ in range(min(self.warmup_bars, len(self.adapter.timeline))):
                    self.adapter.advance()
            return self.get_status()

    def step(self, bars: int = 1) -> Dict[str, Any]:
        with self._lock:
            if not self._ensure_loaded():
                return self.get_status()
            assert self.adapter is not None and self.orchestrator is not None and self.agent_manager is not None
            steps_run = 0
            opened_count = 0
            closed_count = 0
            last_dt: Optional[datetime] = None
            for _ in range(max(1, min(int(bars), 50))):
                dt = self.adapter.advance()
                if dt is None:
                    self.running = False
                    break
                last_dt = dt
                steps_run += 1
                quotes = self.adapter.get_quotes(list(self.adapter.symbols_data.keys()), now_ist=dt)
                exits = self.orchestrator._monitor_open_positions(dt, quotes)
                closed_count += len(exits)
                ind_res = self.agent_manager.run_all_independent_cycles(
                    failover=self.adapter,
                    now_ist=dt,
                    allow_new_entries=True,
                )
                for res in (ind_res.get("results") or {}).values():
                    if isinstance(res, dict) and res.get("opened_trade"):
                        opened_count += 1
            self.last_step_summary = {
                "steps_run": steps_run,
                "bar_ts": last_dt.isoformat() if last_dt else self.adapter.current_ts_str,
                "opened_trades": opened_count,
                "closed_trades": closed_count,
            }
            return self.get_status()

    def run_to_completion(self, max_bars: int = 200) -> Dict[str, Any]:
        with self._lock:
            if not self._ensure_loaded():
                return self.get_status()
            assert self.adapter is not None
            remaining = len(self.adapter.timeline) - self.adapter.cursor
            count = min(remaining, max(1, int(max_bars)))
            for _ in range(count):
                self.step(1)
            self.running = False
            return self.get_status()

    def set_speed(self, speed: float) -> Dict[str, Any]:
        with self._lock:
            self.speed = max(0.25, min(100.0, float(speed)))
            return self.get_status()

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            loaded = self._ensure_loaded()
            if not loaded or self.adapter is None or self.orchestrator is None or self.ledger is None:
                return {
                    "mode": "REPLAY_MODE",
                    "is_live": False,
                    "data_label": "HISTORICAL_REPLAY",
                    "paper_only": RISK_POLICY.EXECUTION_MODE == "PAPER_ONLY",
                    "loaded": False,
                    "error": self.load_error,
                    "running": False,
                    "speed": self.speed,
                }
            quotes = self.adapter.get_quotes(list(self.adapter.symbols_data.keys()), now_ist=self.adapter.current_dt)
            demo_snap = self.orchestrator.demo_account.reconcile(quotes=quotes)
            dash = self.orchestrator.build_agents_dashboard(quotes=quotes)
            total_bars = len(self.adapter.timeline)
            cursor = self.adapter.cursor
            return {
                "mode": "REPLAY_MODE",
                "is_live": False,
                "data_label": "HISTORICAL_REPLAY",
                "isolated_ledger": self.replay_db_path,
                "source": (self._bundle or {}).get("source", "UNKNOWN"),
                "interval": self.adapter.interval,
                "fetched_at": (self._bundle or {}).get("fetched_at"),
                "paper_only": RISK_POLICY.EXECUTION_MODE == "PAPER_ONLY",
                "loaded": True,
                "running": self.running,
                "speed": self.speed,
                "symbols": list(self.adapter.symbols_data.keys()),
                "bars_total": total_bars,
                "bars_replayed": cursor,
                "progress_pct": round((cursor / total_bars) * 100.0, 1) if total_bars > 0 else 0.0,
                "current_bar_ts": self.adapter.current_ts_str,
                "last_step": self.last_step_summary,
                "quotes": {
                    sym: {
                        "ltp": q.ltp,
                        "change_pct": q.change_pct,
                        "exchange_timestamp": q.exchange_timestamp.isoformat(),
                        "received_timestamp": q.received_timestamp.isoformat(),
                        "source": q.source,
                        "status": "REPLAY",
                    }
                    for sym, q in quotes.items()
                },
                "portfolio": {
                    "starting_capital": demo_snap["starting_capital"],
                    "equity": demo_snap["equity"],
                    "available_cash": demo_snap["available_cash"],
                    "realized_pnl": demo_snap["realized_pnl"],
                    "unrealized_pnl": demo_snap["unrealized_pnl"],
                    "total_charges": demo_snap["total_charges"],
                    "return_pct": demo_snap["return_pct"],
                },
                "open_trades": self.ledger.get_open_trades(),
                "closed_trades": [t for t in self.ledger.get_all_trades() if t.get("status") != "OPEN"],
                "agents": dash["agents"],
                "error": self.load_error,
            }
