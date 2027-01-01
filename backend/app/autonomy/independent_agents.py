"""Ten Independent Autonomous AI Paper-Trading Agents for StockYari V5.

Each of the 10 agents operates its own independent cycle:
1. technical_analysis        - Multi-timeframe EMA/RSI/MACD/VWAP/ADX/Supertrend momentum & breakouts
2. options_intelligence      - Option-chain PCR, IV, OI buildup & defined-risk spread evaluation
3. order_flow                - L2 bid/ask imbalance, spread tightness & RVOL absorption
4. institutional_intelligence - FII/DII net cash/derivatives flow + daily trend alignment
5. macro_intelligence        - India VIX & market breadth regime-guided allocation
6. news_sentiment            - Corporate announcements polarity & event-risk filtering
7. market_regime             - Regime-adaptive trend following (blocks in UNCERTAIN/HIGH_VOLATILITY)
8. strategy_selection        - Multi-strategy suite ranking & strict R:R selection
9. independent_risk_auditor  - Central risk audit across all agents + defensive capital preservation
10. trade_review             - Post-trade 7-dimension review, expectancy attribution & weight tuning

Every agent scans rotating pages of the validated instrument master; no symbol is hard-coded.

Invariants:
- Agents never spend another agent's allocated virtual capital.
- Every trade executes ONLY in PAPER_ONLY mode via AutonomousOrchestrator -> DeterministicRiskEngine.
- Stale, invalid, SAMPLE, or UNAVAILABLE market data blocks new entries.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from app.autonomy.specialist_agents import (
    AgentInput,
    IndependentRiskAuditorAgent,
    InstitutionalIntelligenceAgent,
    MacroIntelligenceAgent,
    MarketRegimeAgent,
    NewsSentimentAgent,
    OptionsIntelligenceAgent,
    OrderFlowAgent,
    SignalDirection,
    SpecialistStrategySelectionAgent,
    TechnicalAnalysisAgent,
    TradeReviewAgent,
)
from app.config import NEWS_MAX_AGE_HOURS, RISK_POLICY
from app.data.nse_calendar import is_nse_trading_day
from app.models.schemas import AssetType, MarketDataRecord, MarketRegime, Side, TradeProposal
from app.portfolio.demo_account import TEN_AGENT_IDS
from app.portfolio.ledger_store import TradeConflict
from app.strategies.indicators import market_features
from app.strategies.options_engine import generate_options_candidates
from app.strategies.strategy_suite import run_strategy_suite

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("stockyari.independent_agents")

# Bounds provider load per agent and cycle; repeated cycles still cover every active instrument.
SCAN_PAGE_SIZE = 6


@dataclass
class AgentProfile:
    agent_id: str
    agent_name: str
    strategy_scope: str
    eligible_asset_types: List[AssetType]
    min_rr: float = 1.5
    min_confidence: float = 0.55
    risk_per_trade_cap: float = 1500.0


AGENT_PROFILES: Dict[str, AgentProfile] = {
    "technical_analysis": AgentProfile(
        agent_id="technical_analysis",
        agent_name="Technical Analysis Agent",
        strategy_scope="EMA20/50 + RSI14 + MACD + VWAP + Supertrend + ADX confluence",
        eligible_asset_types=[AssetType.EQUITY_INTRADAY, AssetType.EQUITY_SWING],
        min_rr=1.8,
        min_confidence=0.58,
    ),
    "options_intelligence": AgentProfile(
        agent_id="options_intelligence",
        agent_name="Options Intelligence Agent",
        strategy_scope="Option chain PCR, IV, OI buildup, Max Pain & defined-risk spreads",
        eligible_asset_types=[AssetType.OPTIONS],
        min_rr=1.5,
        min_confidence=0.55,
    ),
    "order_flow": AgentProfile(
        agent_id="order_flow",
        agent_name="Order Flow Agent",
        strategy_scope="L2 bid/ask depth imbalance, spread bps & RVOL absorption",
        eligible_asset_types=[AssetType.EQUITY_INTRADAY],
        min_rr=1.6,
        min_confidence=0.55,
    ),
    "institutional_intelligence": AgentProfile(
        agent_id="institutional_intelligence",
        agent_name="Institutional Intelligence Agent",
        strategy_scope="FII/DII net institutional flows + daily trend alignment",
        eligible_asset_types=[AssetType.EQUITY_SWING],
        min_rr=2.0,
        min_confidence=0.55,
        risk_per_trade_cap=3000.0,
    ),
    "macro_intelligence": AgentProfile(
        agent_id="macro_intelligence",
        agent_name="Macro Intelligence Agent",
        strategy_scope="India VIX volatility regime + advance/decline market breadth",
        eligible_asset_types=[AssetType.EQUITY_INTRADAY],
        min_rr=1.7,
        min_confidence=0.55,
    ),
    "news_sentiment": AgentProfile(
        agent_id="news_sentiment",
        agent_name="News and Sentiment Agent",
        strategy_scope="Corporate announcements polarity & event-risk filtered momentum",
        eligible_asset_types=[AssetType.EQUITY_INTRADAY],
        min_rr=1.6,
        min_confidence=0.55,
    ),
    "market_regime": AgentProfile(
        agent_id="market_regime",
        agent_name="Market Regime Agent",
        strategy_scope="Regime-adaptive trend following (blocks in UNCERTAIN/HIGH_VOLATILITY)",
        eligible_asset_types=[AssetType.EQUITY_INTRADAY],
        min_rr=1.7,
        min_confidence=0.60,
    ),
    "strategy_selection": AgentProfile(
        agent_id="strategy_selection",
        agent_name="Strategy Selection Agent",
        strategy_scope="Multi-strategy suite ranking, regime fit & strict R:R gatekeeper",
        eligible_asset_types=[AssetType.EQUITY_INTRADAY, AssetType.EQUITY_SWING],
        min_rr=1.8,
        min_confidence=0.65,
    ),
    "independent_risk_auditor": AgentProfile(
        agent_id="independent_risk_auditor",
        agent_name="Independent Risk Auditor",
        strategy_scope="Immutable ₹3,000 intraday/options & ₹3,000 swing auditor + defensive hedge",
        eligible_asset_types=[AssetType.EQUITY_INTRADAY],
        min_rr=2.0,
        min_confidence=0.70,
        risk_per_trade_cap=750.0,
    ),
    "trade_review": AgentProfile(
        agent_id="trade_review",
        agent_name="Trade Review and Learning Agent",
        strategy_scope="Post-trade 7-dimension review, mistake attribution & expectancy-gated entries",
        eligible_asset_types=[AssetType.EQUITY_INTRADAY],
        min_rr=1.8,
        min_confidence=0.62,
    ),
}


class IndependentAgentManager:
    """Runs independent per-agent analysis, position management, and simulated execution cycles."""

    STATE_PREFIX = "agent_runtime:"

    def __init__(self, orchestrator: Any):
        self.orchestrator = orchestrator
        self.ledger = orchestrator.ledger
        self.demo_account = orchestrator.demo_account
        self.specialists = {
            "technical_analysis": TechnicalAnalysisAgent(),
            "options_intelligence": OptionsIntelligenceAgent(),
            "order_flow": OrderFlowAgent(),
            "institutional_intelligence": InstitutionalIntelligenceAgent(),
            "macro_intelligence": MacroIntelligenceAgent(),
            "news_sentiment": NewsSentimentAgent(),
            "market_regime": MarketRegimeAgent(),
            "strategy_selection": SpecialistStrategySelectionAgent(),
            "independent_risk_auditor": IndependentRiskAuditorAgent(),
            "trade_review": TradeReviewAgent(),
        }

    def _symbols_for_cycle(self, profile: AgentProfile, failover: Any, runtime: Dict[str, Any]) -> List[str]:
        """Next page of the instrument master: listed equities, or underlyings that have live options."""
        options_only = profile.eligible_asset_types == [AssetType.OPTIONS]
        fetch_page = failover.get_option_underlyings if options_only else failover.get_active_universe
        # Equity agents start on different pages so that one tick covers different companies.
        first_offset = 0 if options_only else TEN_AGENT_IDS.index(profile.agent_id) * SCAN_PAGE_SIZE
        offset = int(runtime.get("universe_offset", first_offset))
        page = fetch_page(limit=SCAN_PAGE_SIZE, offset=offset)
        if not page and offset:
            offset = 0
            page = fetch_page(limit=SCAN_PAGE_SIZE, offset=offset)
        runtime["universe_offset"] = offset + SCAN_PAGE_SIZE if len(page) >= SCAN_PAGE_SIZE else 0
        symbols = list(dict.fromkeys(str(symbol).strip().upper() for symbol in page if str(symbol).strip()))
        runtime["scan_symbols"] = symbols
        runtime["scan_universe_source"] = "DYNAMIC_INSTRUMENT_MASTER" if symbols else "UNAVAILABLE"
        return symbols

    def _load_runtime(self, agent_id: str) -> Dict[str, Any]:
        key = f"{self.STATE_PREFIX}{agent_id}"
        saved = self.ledger.load_state(key) if self.ledger.check_health() else None
        if isinstance(saved, dict):
            return saved
        return {
            "agent_id": agent_id,
            "cycles_run": 0,
            "last_cycle_at": None,
            "last_regime": MarketRegime.UNCERTAIN.value,
            "last_status": "IDLE",
            "decision_logs": [],
            "signals": [],
        }

    def _save_runtime(self, agent_id: str, state: Dict[str, Any]) -> None:
        if self.ledger.check_health():
            state["decision_logs"] = list(state.get("decision_logs") or [])[:30]
            state["signals"] = list(state.get("signals") or [])[:15]
            self.ledger.save_state(f"{self.STATE_PREFIX}{agent_id}", state)

    @staticmethod
    def _record_decision(
        state: Dict[str, Any],
        now_iso: str,
        symbol: str,
        action: str,
        reason: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        logs = list(state.get("decision_logs") or [])
        logs.insert(
            0,
            {
                "ts": now_iso,
                "symbol": symbol,
                "action": action,
                "reason": reason,
                **(details or {}),
            },
        )
        state["decision_logs"] = logs[:30]

    def _manage_agent_open_positions(
        self,
        agent_id: str,
        failover: Any,
        clock: Callable[[], datetime],
        runtime: Dict[str, Any],
    ) -> Tuple[List[str], List[str]]:
        """Manage only the open positions owned by `agent_id` (trailing SL & deterministic exits)."""
        closed_ids: List[str] = []
        trailed_ids: List[str] = []
        open_trades = [
            t
            for t in self.ledger.get_open_trades()
            if self.demo_account._trade_agent_id(t) == agent_id
        ]
        quotes = failover.get_quotes_batch([t["symbol"] for t in open_trades]) if open_trades else {}
        for t in open_trades:
            sym = t["symbol"]
            q = quotes.get(sym.upper()) or quotes.get(sym)
            if q is None:
                continue
            now_ist = clock()
            if not q.executable_at(sym, now_ist, RISK_POLICY.MAX_DATA_STALENESS_SECONDS):
                self._record_decision(
                    runtime,
                    now_ist.isoformat(),
                    sym,
                    "HOLD_UNPRICED_DATA",
                    f"Skipped exit check: quote {q.status.value} / stale ({q.delay_seconds:.1f}s).",
                )
                continue
            if self.orchestrator._apply_trailing_sl(t, q.ltp):
                try:
                    self.ledger.save_trade(t, expected_version=t.get("version"))
                except TradeConflict:
                    continue  # the position monitor closed it a moment ago
                trailed_ids.append(t["order_id"])
                self._record_decision(
                    runtime,
                    now_ist.isoformat(),
                    sym,
                    "TRAILING_SL_UPDATED",
                    f"Tightened SL to ₹{t['stop_loss']:.2f} at LTP ₹{q.ltp:.2f}.",
                )
            hit = self.orchestrator.portfolio_agent.check_deterministic_exit(t, q.ltp)
            if hit:
                closed = self.orchestrator.close_trade_by_id(t["order_id"], q.ltp, reason=hit, now_ist=now_ist)
                if closed:
                    closed_ids.append(t["order_id"])
                    self._record_decision(
                        runtime,
                        now_ist.isoformat(),
                        sym,
                        f"CLOSED_{hit}",
                        f"Closed at ₹{q.ltp:.2f}; Net P&L ₹{closed['net_pnl']:+.2f}.",
                        {"order_id": t["order_id"], "net_pnl": closed["net_pnl"]},
                    )
        return closed_ids, trailed_ids

    def _assess_regime(
        self, failover: Any, clock: Callable[[], datetime]
    ) -> Tuple[MarketRegime, bool, str, Dict[str, Any]]:
        quotes = failover.get_quotes_batch(["INDIAVIX", "NIFTY"])
        vix_q, nifty_q = quotes.get("INDIAVIX"), quotes.get("NIFTY")
        now_ist = clock()
        vix_val = (
            vix_q.ltp
            if vix_q is not None and vix_q.executable_at("INDIAVIX", now_ist, RISK_POLICY.MAX_DATA_STALENESS_SECONDS)
            else None
        )
        nifty_ok = nifty_q is not None and nifty_q.executable_at("NIFTY", now_ist, RISK_POLICY.MAX_DATA_STALENESS_SECONDS)
        nifty_chg = nifty_q.change_pct if nifty_ok else None
        macro = {
            "india_vix": vix_val,
            "nifty_change_pct": nifty_chg,
            "advance_decline_ratio": self.orchestrator.advance_decline_ratio,
            "data_status": nifty_q.status.value if nifty_ok else "UNAVAILABLE",
        }
        regime_rep = self.specialists["market_regime"].execute(
            AgentInput(symbol="NIFTY", macro=macro, now_ist=now_ist)
        )
        regime_str = str(regime_rep.metrics.get("regime") or MarketRegime.UNCERTAIN.value)
        try:
            regime = MarketRegime(regime_str)
        except ValueError:
            regime = MarketRegime.UNCERTAIN
        tradable = regime != MarketRegime.UNCERTAIN and vix_val is not None and nifty_ok
        reason = (
            regime_rep.supporting_evidence[0]
            if regime_rep.supporting_evidence
            else (regime_rep.risk_observations[0] if regime_rep.risk_observations else "Market regime uncertain.")
        )
        return regime, tradable, reason, macro

    @staticmethod
    def _fetch_analysis_data(profile: AgentProfile, sym: str, failover: Any) -> Dict[str, Any]:
        """Option chain, daily candles for the swing agent, or 15-minute candles for the others."""
        if profile.agent_id == "options_intelligence":
            return failover.get_option_chain(sym) or {}
        if profile.agent_id == "institutional_intelligence":
            return failover.get_historical_candles(sym, interval="1d", days=60)
        return failover.get_historical_candles(sym, interval="15m", days=10)

    def _build_proposal_for_symbol(
        self,
        profile: AgentProfile,
        sym: str,
        q: MarketDataRecord,
        data: Dict[str, Any],
        regime: MarketRegime,
        macro: Dict[str, Any],
        now_ist: datetime,
        available_capital: float,
    ) -> Tuple[Optional[TradeProposal], Optional[MarketDataRecord], Dict[str, Any]]:
        """Evaluate `sym` using `profile`'s own specialist logic; return (proposal, quote, signal_meta)."""
        if not q.executable_at(sym, now_ist, RISK_POLICY.MAX_DATA_STALENESS_SECONDS):
            return None, q, {
                "symbol": sym,
                "direction": SignalDirection.UNAVAILABLE.value,
                "confidence": 0.0,
                "status": "BLOCKED_STALE_DATA",
                "data_status": q.status.value,
                "evidence": [f"Quote {q.status.value} / stale ({q.delay_seconds:.1f}s) for {sym}."],
            }

        aid = profile.agent_id
        # Options Intelligence evaluates live option chain directly
        if aid == "options_intelligence":
            oc = data
            rep = self.specialists[aid].execute(AgentInput(symbol=sym, option_chain=oc, macro=macro, now_ist=now_ist))
            sig = {
                "symbol": sym,
                "direction": rep.direction.value,
                "confidence": rep.confidence,
                "status": rep.status,
                "data_status": rep.data_status,
                "evidence": rep.supporting_evidence[:2],
            }
            cands = generate_options_candidates(
                symbol=sym,
                raw_chain=oc,
                regime=regime,
                now_ist=now_ist,
                remaining_daily_budget=min(available_capital, self.orchestrator.risk.remaining_intraday_options_risk),
            )
            if not cands:
                return None, q, sig
            c = cands[0]
            prop = TradeProposal(
                proposal_id=f"AGT-{aid}-{sym}-{now_ist.strftime('%Y%m%d%H%M%S%f')}",
                symbol=sym,
                asset_type=AssetType.OPTIONS,
                side=Side(c["side"]),
                strategy_name=c["strategy_name"],
                entry_price=float(c["entry_price"]),
                stop_loss=float(c["stop_loss"]),
                target_price=float(c["target_price"]),
                proposed_risk=float(c.get("max_theoretical_loss") or c.get("proposed_risk") or 1000.0),
                market_regime=regime,
                reasoning=f"[{profile.agent_name}] {c.get('reasoning', 'Options intelligence spread')}",
                option_legs=c.get("option_legs", []),
                max_theoretical_loss=c.get("max_theoretical_loss"),
                lot_size=int(c.get("lot_size") or 1),
                trade_context={"agent_id": aid, "signal": sig},
            )
            return prop, q, sig

        use_swing = AssetType.EQUITY_SWING in profile.eligible_asset_types and aid == "institutional_intelligence"
        tf = "1d" if use_swing else "15m"
        hist = data
        candles = hist.get("candles") or []
        hist_status = str(hist.get("data_status") or "UNAVAILABLE")
        if hist_status not in ("LIVE", "DELAYED") or hist.get("interval", tf) != tf or len(candles) < 20:
            return None, q, {
                "symbol": sym,
                "direction": SignalDirection.UNAVAILABLE.value,
                "confidence": 0.0,
                "status": "UNAVAILABLE",
                "data_status": hist_status,
                "evidence": [f"Insufficient fresh {tf} candles for {sym}."],
            }

        features = market_features(candles, q.ltp, hist_status, tf)
        if not features:
            return None, q, {
                "symbol": sym,
                "direction": SignalDirection.UNAVAILABLE.value,
                "confidence": 0.0,
                "status": "UNAVAILABLE",
                "data_status": hist_status,
                "evidence": [f"Unable to compute indicators for {sym}."],
            }

        fii_hist = self.ledger.get_fii_dii_history(days=1) if self.ledger.check_health() else []
        news_items = self.ledger.get_market_news(symbol=sym, limit=10, max_age_hours=NEWS_MAX_AGE_HOURS) if self.ledger.check_health() else []
        quote_dict = {
            "ltp": q.ltp,
            "bid": q.bid,
            "ask": q.ask,
            "bid_qty": q.bid_qty,
            "ask_qty": q.ask_qty,
            "depth_bids": q.depth_bids,
            "depth_asks": q.depth_asks,
            "source": q.source,
            "status": q.status.value,
        }
        suite = run_strategy_suite(sym, features, regime)
        selected_setup = suite.get("selected")

        inp = AgentInput(
            symbol=sym,
            timeframe=tf,
            quote=quote_dict,
            candles=candles,
            indicators=features,
            fii_dii=fii_hist[0] if fii_hist else None,
            news=news_items,
            macro=macro,
            proposal=selected_setup,
            risk_state={
                "daily_loss_locked": self.orchestrator.risk.daily_loss_locked,
                "remaining_intraday_options_risk": self.orchestrator.risk.remaining_intraday_options_risk,
            },
            now_ist=now_ist,
        )
        rep = self.specialists[aid].execute(inp)
        sig = {
            "symbol": sym,
            "direction": rep.direction.value,
            "confidence": rep.confidence,
            "status": rep.status,
            "data_status": rep.data_status,
            "evidence": (rep.supporting_evidence or rep.risk_observations)[:2],
        }

        # Trade Review Agent checks historical expectancy before entering
        if aid == "trade_review":
            all_closed = [t for t in self.ledger.get_all_trades() if t.get("status") != "OPEN"]
            if all_closed:
                wins = sum(1 for t in all_closed if float(t.get("net_pnl") or 0.0) > 0)
                if (wins / len(all_closed)) < 0.35 and len(all_closed) >= 4:
                    sig["evidence"] = ["TradeReview paused new entries: recent win rate < 35%."]
                    return None, q, sig
            if not selected_setup:
                return None, q, sig
            direction = SignalDirection.BULLISH if selected_setup["side"] == "BUY" else SignalDirection.BEARISH
            conf = float(selected_setup.get("quality_score", 70)) / 100.0
        elif aid == "independent_risk_auditor":
            # Defensive capital preservation: only enters on very strong suite setup + clean risk headroom
            if not selected_setup or self.orchestrator.risk.remaining_intraday_options_risk < 1500.0:
                return None, q, sig
            direction = SignalDirection.BULLISH if selected_setup["side"] == "BUY" else SignalDirection.BEARISH
            conf = float(selected_setup.get("quality_score", 70)) / 100.0
        else:
            direction = rep.direction
            conf = rep.confidence

        if direction not in (SignalDirection.BULLISH, SignalDirection.BEARISH) or conf < profile.min_confidence:
            return None, q, sig

        # Verify symbol price alignment with EMA20 for market-wide / regime / institutional agents
        if aid in ("macro_intelligence", "institutional_intelligence", "market_regime"):
            ema20 = float(features.get("ema20") or q.ltp)
            if direction == SignalDirection.BULLISH and q.ltp < ema20:
                return None, q, sig
            if direction == SignalDirection.BEARISH and q.ltp > ema20:
                return None, q, sig

        side = Side.BUY if direction == SignalDirection.BULLISH else Side.SELL
        atr = max(float(features.get("atr14") or (q.ltp * 0.008)), q.ltp * 0.004)
        sl_dist = round(atr * (1.8 if use_swing else 1.2), 2)
        if sl_dist <= 0:
            return None, q, sig
        sl = round(q.ltp - sl_dist, 2) if side == Side.BUY else round(q.ltp + sl_dist, 2)
        rr = max(profile.min_rr, 2.0 if use_swing else 1.8)
        tgt = round(q.ltp + sl_dist * rr, 2) if side == Side.BUY else round(q.ltp - sl_dist * rr, 2)
        tgt2 = round(q.ltp + sl_dist * (rr + 1.0), 2) if side == Side.BUY else round(q.ltp - sl_dist * (rr + 1.0), 2)

        # Position sizing bounded by BOTH agent's isolated capital and risk cap
        asset_type = AssetType.EQUITY_SWING if use_swing else AssetType.EQUITY_INTRADAY
        max_notional = available_capital * 0.85
        max_qty_by_cap = int(max_notional // max(0.01, q.ltp))
        if max_qty_by_cap <= 0:
            return None, q, sig
        risk_cap = min(profile.risk_per_trade_cap, max_qty_by_cap * sl_dist)
        if risk_cap < 10.0:
            return None, q, sig

        ev_raw = sig.get("evidence")
        ev_items = [str(x) for x in ev_raw] if isinstance(ev_raw, list) and ev_raw else [f"{side.value} confluence"]
        prop = TradeProposal(
            proposal_id=f"AGT-{aid}-{sym}-{now_ist.strftime('%Y%m%d%H%M%S%f')}",
            symbol=sym,
            asset_type=asset_type,
            side=side,
            strategy_name=f"{aid.upper()}_{'SWING' if use_swing else 'INTRADAY'}",
            entry_price=q.ltp,
            stop_loss=sl,
            target_price=tgt,
            target_2=tgt2,
            proposed_risk=round(risk_cap, 2),
            market_regime=regime,
            reasoning=f"[{profile.agent_name}] " + "; ".join(ev_items),
            trade_context={
                "agent_id": aid,
                "agent_name": profile.agent_name,
                "indicators": features,
                "signal": sig,
                "rr_ratio": rr,
            },
        )
        return prop, q, sig

    def run_agent_cycle(
        self,
        agent_id: str,
        failover: Any,
        now_ist: Optional[datetime] = None,
        allow_new_entries: bool = True,
    ) -> Dict[str, Any]:
        """Execute a completely independent operating cycle for a single agent.

        `now_ist` pins the time for replays and tests. Live callers leave it unset, because quotes
        arrive during the cycle and each must be checked against the time at which it is used.
        """
        if agent_id not in AGENT_PROFILES:
            raise ValueError(f"Unknown agent_id: {agent_id}")

        def clock() -> datetime:
            return (now_ist or datetime.now(IST)).astimezone(IST)

        now = clock()
        profile = AGENT_PROFILES[agent_id]
        runtime = self._load_runtime(agent_id)
        runtime["cycles_run"] = int(runtime.get("cycles_run") or 0) + 1
        runtime["last_cycle_at"] = now.isoformat()

        self.orchestrator.refresh_risk(now)
        closed_ids, trailed_ids = self._manage_agent_open_positions(agent_id, failover, clock, runtime)

        # Trade Review Agent runs post-trade attribution across closed trades in every cycle
        if agent_id == "trade_review":
            closed_all = [t for t in self.ledger.get_all_trades() if t.get("status") != "OPEN"]
            if closed_all:
                last_closed = closed_all[-1]
                rev = self.specialists["trade_review"].execute(
                    AgentInput(symbol=last_closed["symbol"], closed_trade=last_closed, now_ist=now)
                )
                self._record_decision(
                    runtime,
                    now.isoformat(),
                    last_closed["symbol"],
                    "POST_TRADE_REVIEW",
                    "; ".join(rev.supporting_evidence or ["Reviewed closed trade."]),
                    {"order_id": last_closed["order_id"], "net_pnl": last_closed.get("net_pnl")},
                )

        def finish_without_scan(action: str, symbol: str, reason: str, **extra: Any) -> Dict[str, Any]:
            self._record_decision(runtime, clock().isoformat(), symbol, action, reason)
            self._save_runtime(agent_id, runtime)
            return {
                "agent_id": agent_id,
                "status": runtime["last_status"],
                "cycles_run": runtime["cycles_run"],
                "closed_positions": closed_ids,
                "trailed_positions": trailed_ids,
                "opened_trade": None,
                "reason": reason,
                **extra,
            }

        failsafe = self.orchestrator.check_fail_safes()
        blocked = failsafe or self.orchestrator.risk.check_session_window(now)
        if blocked or not allow_new_entries:
            runtime["last_status"] = "PAUSED" if failsafe else "ONLINE"
            return finish_without_scan("CYCLE_NO_NEW_ENTRIES", "-", blocked or "Managed open positions only.")

        runtime["last_status"] = "ONLINE"
        regime, tradable, regime_reason, macro = self._assess_regime(failover, clock)
        runtime["last_regime"] = regime.value
        if not tradable:
            return finish_without_scan("BLOCKED_STALE_OR_UNCERTAIN", "NIFTY", regime_reason, regime=regime.value)

        scan_symbols = self._symbols_for_cycle(profile, failover, runtime)
        if not scan_symbols:
            return finish_without_scan(
                "NO_INSTRUMENT_UNIVERSE",
                "-",
                "The instrument master lists nothing for this agent to scan. Check the instrument sync.",
                regime=regime.value,
                scan_symbols=[],
                scan_universe_source=runtime["scan_universe_source"],
            )

        wallet = self.demo_account.reconcile()["agent_wallets"].get(agent_id, {})
        avail_cap = float(wallet.get("available_capital") or 0.0)
        is_trading_day, _ = is_nse_trading_day(now)
        signals: List[Dict[str, Any]] = []
        opened_trade: Optional[Dict[str, Any]] = None

        # Only symbols that traded in the last few seconds are worth a candle or option-chain request.
        # Those requests take time, so the survivors are priced again right before the decision.
        quotes = failover.get_quotes_batch(scan_symbols)
        if self.orchestrator.advance_decline_ratio is None and len(quotes) >= 10:
            self.orchestrator.update_market_breadth(quotes)
        priced_at = clock()
        active = [
            sym
            for sym in scan_symbols
            if quotes.get(sym) is not None
            and quotes[sym].executable_at(sym, priced_at, RISK_POLICY.MAX_DATA_STALENESS_SECONDS)
        ]
        analysis_data = {sym: self._fetch_analysis_data(profile, sym, failover) for sym in active}
        if active:
            quotes.update(failover.get_quotes_batch(active))

        for sym in scan_symbols:
            now = clock()
            quote = quotes.get(sym)
            if quote is None:
                continue
            prop, q, sig = self._build_proposal_for_symbol(
                profile, sym, quote, analysis_data.get(sym) or {}, regime, macro, now, avail_cap
            )
            signals.append(sig)
            if prop is None or opened_trade is not None:
                continue

            if agent_id == "options_intelligence" or prop.asset_type == AssetType.OPTIONS:
                self._record_decision(
                    runtime,
                    now.isoformat(),
                    sym,
                    "ANALYSIS_ONLY_LOCKED",
                    "Options analysis active; paper execution locked until leg-level MTM and safe exit valuation are implemented.",
                )
                continue

            risk_unit = abs(prop.entry_price - prop.stop_loss)
            reward_unit = abs(prop.target_price - prop.entry_price)
            est_qty_sig = max(1, int(prop.proposed_risk / max(0.01, risk_unit)))
            self.orchestrator.notifier.send_agent_signal_alert(
                agent_id=agent_id,
                agent_name=profile.agent_name,
                symbol=sym,
                action=prop.side.value,
                entry_price=prop.entry_price,
                stop_loss=prop.stop_loss,
                target_price=prop.target_price,
                risk_amount=round(risk_unit * est_qty_sig, 2),
                reward_amount=round(reward_unit * est_qty_sig, 2),
                confidence=float(sig.get("confidence") or profile.min_confidence),
                reasoning=prop.reasoning,
                trade_date_hour=now.strftime("%Y%m%d%H"),
            )

            # Independent Risk Auditor inspection
            audit_rep = self.specialists["independent_risk_auditor"].execute(
                AgentInput(
                    symbol=sym,
                    proposal={"asset_type": prop.asset_type.value, "proposed_risk": prop.proposed_risk},
                    risk_state={
                        "daily_loss_locked": self.orchestrator.risk.daily_loss_locked,
                        "remaining_intraday_options_risk": self.orchestrator.risk.remaining_intraday_options_risk,
                    },
                    now_ist=now,
                )
            )
            if not audit_rep.metrics.get("approved", False):
                reason = "; ".join(audit_rep.risk_observations or ["Rejected by Independent Risk Auditor"])
                self._record_decision(runtime, now.isoformat(), sym, "REJECTED_BY_RISK_AUDITOR", reason)
                continue

            # Per-agent isolated capital check
            est_qty = max(1, int(prop.proposed_risk / max(0.01, abs(prop.entry_price - prop.stop_loss))))
            required_cap = round(prop.entry_price * est_qty, 2)
            can_afford, _, cap_reason = self.demo_account.can_agent_afford(agent_id, required_cap)
            if not can_afford:
                self._record_decision(runtime, now.isoformat(), sym, "REJECTED_CAPITAL_ISOLATION", cap_reason)
                continue

            res = self.orchestrator.execute_validated_proposal(prop, q, now, is_holiday=not is_trading_day)
            if res.get("approved"):
                opened_trade = res.get("order")
                self._record_decision(
                    runtime,
                    now.isoformat(),
                    sym,
                    "OPENED_PAPER_TRADE",
                    f"Opened {prop.side.value} qty={opened_trade['quantity']} @ ₹{opened_trade['entry_price']:.2f}",
                    {"order_id": opened_trade["order_id"], "allocated_risk": opened_trade["allocated_risk"]},
                )
            else:
                self._record_decision(
                    runtime,
                    now.isoformat(),
                    sym,
                    "REJECTED_BY_RISK_ENGINE",
                    str(res.get("reason") or "Risk engine rejected proposal"),
                )

        if opened_trade is None:
            self._record_decision(
                runtime,
                now.isoformat(),
                scan_symbols[0],
                "WAIT",
                "No qualifying high-conviction setup passed entry & risk filters.",
            )

        runtime["signals"] = signals
        runtime["last_status"] = "ONLINE"
        self._save_runtime(agent_id, runtime)
        return {
            "agent_id": agent_id,
            "status": "ONLINE",
            "regime": regime.value,
            "cycles_run": runtime["cycles_run"],
            "closed_positions": closed_ids,
            "trailed_positions": trailed_ids,
            "opened_trade": opened_trade,
            "scan_symbols": scan_symbols,
            "scan_universe_source": runtime["scan_universe_source"],
            "signals": signals,
        }

    def run_all_independent_cycles(
        self,
        failover: Any,
        now_ist: Optional[datetime] = None,
        allow_new_entries: bool = True,
    ) -> Dict[str, Any]:
        started_at = (now_ist or datetime.now(IST)).astimezone(IST)
        results: Dict[str, Any] = {}
        for aid in TEN_AGENT_IDS:
            try:
                results[aid] = self.run_agent_cycle(
                    aid, failover=failover, now_ist=now_ist, allow_new_entries=allow_new_entries
                )
            except Exception as exc:
                log.warning("Independent agent %s cycle failed: %s", aid, exc)
                results[aid] = {"agent_id": aid, "status": "ERROR", "error": str(exc)}
        return {"timestamp": started_at.isoformat(), "results": results}

    def get_agent_detail(self, agent_id: str, quotes: Optional[Dict[str, MarketDataRecord]] = None) -> Dict[str, Any]:
        if agent_id not in AGENT_PROFILES:
            raise ValueError(f"Unknown agent_id: {agent_id}")
        profile = AGENT_PROFILES[agent_id]
        runtime = self._load_runtime(agent_id)
        demo_snap = self.demo_account.reconcile(quotes=quotes)
        wallet = demo_snap["agent_wallets"].get(agent_id, {})
        all_trades = self.ledger.get_all_trades() if self.ledger.check_health() else []
        agent_trades = [t for t in all_trades if self.demo_account._trade_agent_id(t) == agent_id]
        open_trades = [t for t in agent_trades if t.get("status") == "OPEN"]
        closed_trades = [t for t in agent_trades if t.get("status") != "OPEN"]
        return {
            "agent_id": agent_id,
            "agent_name": profile.agent_name,
            "strategy_scope": profile.strategy_scope,
            "watchlist": runtime.get("scan_symbols") or [],
            "eligible_asset_types": [a.value for a in profile.eligible_asset_types],
            "min_rr": profile.min_rr,
            "min_confidence": profile.min_confidence,
            "status": runtime.get("last_status", "IDLE"),
            "cycles_run": int(runtime.get("cycles_run") or 0),
            "last_cycle_at": runtime.get("last_cycle_at"),
            "current_market_regime": runtime.get("last_regime", "UNCERTAIN"),
            "wallet": wallet,
            "open_trades": open_trades,
            "closed_trades": closed_trades,
            "signals": runtime.get("signals") or [],
            "decision_logs": runtime.get("decision_logs") or [],
        }
