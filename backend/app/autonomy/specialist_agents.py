"""Multi-Agent Quantitative Intelligence Architecture for StockYari V5.

Implements the 10 independent specialist agents and the central StockYariAIOrchestrator:
A. TechnicalAnalysisAgent
B. OptionsIntelligenceAgent
C. OrderFlowAgent
D. InstitutionalIntelligenceAgent
E. MacroIntelligenceAgent
F. NewsSentimentAgent
G. MarketRegimeAgent
H. SpecialistStrategySelectionAgent
I. IndependentRiskAuditorAgent
J. TradeReviewAgent

Key invariants:
- Agents may disagree; consensus is NEVER manufactured.
- UNAVAILABLE data is strictly distinguished from NEUTRAL signals.
- Timeouts, retries, concurrency limits, circuit breakers, and failure isolation.
- A failed AI/specialist agent NEVER bypasses DeterministicRiskEngine.
"""
from __future__ import annotations

import concurrent.futures
import logging
import math
import re
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.config import FII_DII_MAX_AGE_DAYS, RISK_POLICY
from app.models.schemas import MarketRegime

IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger("stockyari.multi_agent")


def _finite_float(val: Any) -> Optional[float]:
    """Safely parse numeric value rejecting bool, None, strings, NaN, and Inf."""
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


class SignalDirection(str, Enum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"
    WAIT = "WAIT"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass
class AgentInput:
    symbol: str
    timeframe: str = "15m"
    quote: Optional[Dict[str, Any]] = None
    candles: List[Dict[str, Any]] = field(default_factory=list)
    indicators: Dict[str, Any] = field(default_factory=dict)
    option_chain: Optional[Dict[str, Any]] = None
    fii_dii: Optional[Dict[str, Any]] = None
    news: List[Dict[str, Any]] = field(default_factory=list)
    macro: Dict[str, Any] = field(default_factory=dict)
    proposal: Optional[Dict[str, Any]] = None
    risk_state: Optional[Dict[str, Any]] = None
    closed_trade: Optional[Dict[str, Any]] = None
    now_ist: Optional[datetime] = None


@dataclass
class AgentReport:
    agent_id: str
    agent_name: str
    responsibility: str
    timestamp: str
    direction: SignalDirection
    confidence: float  # 0.0 to 1.0 (0.0 when UNAVAILABLE/ERROR)
    confidence_methodology: str
    data_sources: List[str] = field(default_factory=list)
    data_status: str = "UNAVAILABLE"
    supporting_evidence: List[str] = field(default_factory=list)
    contradicting_evidence: List[str] = field(default_factory=list)
    risk_observations: List[str] = field(default_factory=list)
    metrics: Dict[str, Any] = field(default_factory=dict)
    status: str = "OK"  # OK, UNAVAILABLE, TIMEOUT, ERROR, CIRCUIT_OPEN
    error: Optional[str] = None
    latency_ms: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["direction"] = self.direction.value
        return d


class AgentCircuitBreaker:
    """Trips after `failure_threshold` consecutive errors and recovers after `cooldown_seconds`."""

    def __init__(self, failure_threshold: int = 3, cooldown_seconds: float = 60.0):
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self.consecutive_failures = 0
        self.opened_at: Optional[float] = None

    def is_open(self) -> bool:
        if self.opened_at is None:
            return False
        if (time.monotonic() - self.opened_at) >= self.cooldown_seconds:
            # Half-open: allow next attempt
            self.opened_at = None
            self.consecutive_failures = 0
            return False
        return True

    def record_success(self) -> None:
        self.consecutive_failures = 0
        self.opened_at = None

    def record_failure(self) -> None:
        self.consecutive_failures += 1
        if self.consecutive_failures >= self.failure_threshold:
            self.opened_at = time.monotonic()


class BaseSpecialistAgent:
    agent_id: str = "base"
    agent_name: str = "Base Agent"
    responsibility: str = ""
    confidence_methodology: str = ""

    def __init__(self, timeout_sec: float = 2.5, max_retries: int = 1):
        self.timeout_sec = timeout_sec
        self.max_retries = max_retries
        self.breaker = AgentCircuitBreaker()
        self.stats: Dict[str, Any] = {
            "executions": 0,
            "successes": 0,
            "timeouts": 0,
            "errors": 0,
            "total_latency_ms": 0.0,
        }

    def _now_iso(self, inp: AgentInput) -> str:
        return (inp.now_ist or datetime.now(IST)).astimezone(IST).isoformat()

    def _unavailable(self, inp: AgentInput, reason: str, sources: Optional[List[str]] = None) -> AgentReport:
        return AgentReport(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            responsibility=self.responsibility,
            timestamp=self._now_iso(inp),
            direction=SignalDirection.UNAVAILABLE,
            confidence=0.0,
            confidence_methodology=self.confidence_methodology,
            data_sources=sources or [],
            data_status="UNAVAILABLE",
            risk_observations=[reason],
            status="UNAVAILABLE",
        )

    def analyze(self, inp: AgentInput) -> AgentReport:
        raise NotImplementedError

    def execute(self, inp: AgentInput) -> AgentReport:
        self.stats["executions"] += 1
        if self.breaker.is_open():
            return AgentReport(
                agent_id=self.agent_id,
                agent_name=self.agent_name,
                responsibility=self.responsibility,
                timestamp=self._now_iso(inp),
                direction=SignalDirection.UNAVAILABLE,
                confidence=0.0,
                confidence_methodology=self.confidence_methodology,
                risk_observations=["Circuit breaker open due to repeated agent failures."],
                status="CIRCUIT_OPEN",
                error="Circuit breaker open",
            )

        last_err = ""
        t0 = time.monotonic()
        for attempt in range(self.max_retries + 1):
            # Never use `with ThreadPoolExecutor(...)` here: its __exit__ forces shutdown(wait=True),
            # which blocks the caller until a hung worker exits and defeats timeout_sec.
            pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            try:
                fut = pool.submit(self.analyze, inp)
                rep = fut.result(timeout=self.timeout_sec)
                rep.latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
                self.stats["successes"] += 1
                self.stats["total_latency_ms"] += rep.latency_ms
                self.breaker.record_success()
                return rep
            except concurrent.futures.TimeoutError:
                last_err = f"Timeout after {self.timeout_sec}s (attempt {attempt + 1})"
                self.stats["timeouts"] += 1
                self.breaker.record_failure()
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                self.stats["errors"] += 1
                self.breaker.record_failure()
            finally:
                pool.shutdown(wait=False, cancel_futures=True)

        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
        self.stats["total_latency_ms"] += elapsed_ms
        return AgentReport(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            responsibility=self.responsibility,
            timestamp=self._now_iso(inp),
            direction=SignalDirection.UNAVAILABLE,
            confidence=0.0,
            confidence_methodology=self.confidence_methodology,
            risk_observations=[f"Agent failure isolated: {last_err}"],
            status="TIMEOUT" if "Timeout" in last_err else "ERROR",
            error=last_err,
            latency_ms=elapsed_ms,
        )


# ---------------------------------------------------------------------------
# A. Technical Analysis Agent
# ---------------------------------------------------------------------------
class TechnicalAnalysisAgent(BaseSpecialistAgent):
    agent_id = "technical_analysis"
    agent_name = "Technical Analysis Agent"
    responsibility = "Price action, candlestick structure, EMA, RSI, MACD, VWAP, Supertrend, ADX, ATR, Bollinger Bands, S/R, and false-breakout detection."
    confidence_methodology = "Weighted confluence across trend (EMA/Supertrend/ADX), momentum (RSI/MACD), volume (RVOL), and VWAP alignment."

    def analyze(self, inp: AgentInput) -> AgentReport:
        ind = inp.indicators
        if not ind or not all(k in ind for k in ("ema20", "ema50", "rsi14")) or ind.get("data_status") in ("UNAVAILABLE", "CACHED", "SAMPLE", "DEMO_SAMPLE"):
            return self._unavailable(inp, "No technical indicators or candles supplied.", ["OHLCV_CANDLES"])

        ltp = _finite_float(ind.get("ltp") if ind.get("ltp") is not None else (inp.quote or {}).get("ltp"))
        if ltp is None or ltp <= 0:
            return self._unavailable(inp, "Missing valid LTP for technical analysis.", ["MARKET_QUOTE"])

        ema20 = _finite_float(ind.get("ema20"))
        ema50 = _finite_float(ind.get("ema50"))
        rsi14 = _finite_float(ind.get("rsi14"))
        if ema20 is None or ema50 is None or rsi14 is None:
            return self._unavailable(inp, "Non-finite or corrupt technical indicator values.", ["OHLCV_CANDLES"])

        vwap = _finite_float(ind.get("vwap")) or ltp
        adx = _finite_float(ind.get("adx14")) or 18.0
        rvol = _finite_float(ind.get("rvol")) or 1.0
        supertrend_dir = str(ind.get("supertrend_direction") or "NEUTRAL").upper()
        macd_hist = _finite_float(ind.get("macd_hist")) or 0.0
        false_breakout = bool(ind.get("false_breakout", False))

        bull_pts = 0
        bear_pts = 0
        supporting: List[str] = []
        contradicting: List[str] = []
        risks: List[str] = []

        if ltp > ema20 > ema50:
            bull_pts += 2
            supporting.append(f"Price ₹{ltp:.2f} > EMA20 ₹{ema20:.2f} > EMA50 ₹{ema50:.2f}")
        elif ltp < ema20 < ema50:
            bear_pts += 2
            supporting.append(f"Price ₹{ltp:.2f} < EMA20 ₹{ema20:.2f} < EMA50 ₹{ema50:.2f}")
        else:
            contradicting.append("Moving averages EMA20/EMA50 are tangled.")

        if supertrend_dir == "BULLISH":
            bull_pts += 1
            supporting.append("Supertrend is BULLISH")
        elif supertrend_dir == "BEARISH":
            bear_pts += 1
            supporting.append("Supertrend is BEARISH")

        if rsi14 >= 58:
            bull_pts += 1
            supporting.append(f"RSI(14)={rsi14:.1f} bullish momentum")
        elif rsi14 <= 42:
            bear_pts += 1
            supporting.append(f"RSI(14)={rsi14:.1f} bearish momentum")
        if rsi14 >= 75:
            contradicting.append(f"RSI(14)={rsi14:.1f} overbought exhaustion risk")
            risks.append("Overbought RSI")
        elif rsi14 <= 25:
            contradicting.append(f"RSI(14)={rsi14:.1f} oversold bounce risk")
            risks.append("Oversold RSI")

        if macd_hist > 0:
            bull_pts += 1
        elif macd_hist < 0:
            bear_pts += 1

        if ltp > vwap:
            bull_pts += 1
            supporting.append(f"Trading above VWAP ₹{vwap:.2f}")
        elif ltp < vwap:
            bear_pts += 1
            supporting.append(f"Trading below VWAP ₹{vwap:.2f}")

        if adx < 16:
            risks.append(f"Low ADX ({adx:.1f}) indicates weak/choppy trend.")
        if rvol < 0.8:
            contradicting.append(f"Weak relative volume (RVOL={rvol:.2f})")
        if false_breakout:
            contradicting.append("Recent false breakout detected near key level.")
            risks.append("False breakout trap risk")

        net = bull_pts - bear_pts
        if net >= 2:
            direction = SignalDirection.BULLISH
        elif net <= -2:
            direction = SignalDirection.BEARISH
        else:
            direction = SignalDirection.NEUTRAL

        conf = min(0.95, round(0.35 + abs(net) * 0.10 + (0.10 if rvol >= 1.3 else 0.0) + (0.08 if adx >= 22 else 0.0), 2))
        if direction == SignalDirection.NEUTRAL:
            conf = min(conf, 0.55)

        return AgentReport(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            responsibility=self.responsibility,
            timestamp=self._now_iso(inp),
            direction=direction,
            confidence=conf,
            confidence_methodology=self.confidence_methodology,
            data_sources=["OHLCV_CANDLES", "TECHNICAL_INDICATORS"],
            data_status=str(ind.get("data_status") or (inp.quote or {}).get("status") or "UNKNOWN"),
            supporting_evidence=supporting,
            contradicting_evidence=contradicting,
            risk_observations=risks,
            metrics={"rsi14": rsi14, "adx14": adx, "rvol": rvol, "vwap": vwap, "supertrend": supertrend_dir, "timeframe": inp.timeframe},
        )


# ---------------------------------------------------------------------------
# B. Options Intelligence Agent
# ---------------------------------------------------------------------------
class OptionsIntelligenceAgent(BaseSpecialistAgent):
    agent_id = "options_intelligence"
    agent_name = "Options Intelligence Agent"
    responsibility = "Option chain OI, change in OI, PCR, IV/IV percentile, Greeks, max pain, futures basis, and defined-risk spread viability."
    confidence_methodology = "PCR skew, net OI build-up, IV percentile regime, and chain liquidity depth."

    def analyze(self, inp: AgentInput) -> AgentReport:
        oc = inp.option_chain
        if not oc or not oc.get("chain") or not isinstance(oc.get("chain"), list):
            return self._unavailable(inp, "Option chain data unavailable for this instrument.", ["OPTION_CHAIN"])

        status_str = str(oc.get("data_status") or "UNAVAILABLE").upper()
        if status_str not in ("LIVE", "DELAYED"):
            return self._unavailable(inp, "Fresh option chain required.", ["OPTION_CHAIN"])
        chain = oc["chain"]
        total_ce_oi = sum(_finite_float(r.get("ce_oi")) or 0.0 for r in chain if isinstance(r, dict))
        total_pe_oi = sum(_finite_float(r.get("pe_oi")) or 0.0 for r in chain if isinstance(r, dict))
        if total_ce_oi <= 0:
            return self._unavailable(inp, "Missing call open interest.", ["OPTION_CHAIN"])
        pcr = round(total_pe_oi / total_ce_oi, 3)
        ivs = [
            v for r in chain if isinstance(r, dict)
            for v in (_finite_float(r.get("ce_iv")), _finite_float(r.get("pe_iv")))
            if v is not None and v > 0
        ]
        avg_iv = round(sum(ivs) / max(1, len(ivs)), 2) if ivs else 0.0

        supporting: List[str] = []
        contradicting: List[str] = []
        risks: List[str] = []

        if pcr >= 1.2:
            direction = SignalDirection.BULLISH
            supporting.append(f"Put-Call Ratio PCR={pcr:.2f} shows strong put writing support.")
        elif pcr <= 0.78:
            direction = SignalDirection.BEARISH
            supporting.append(f"Put-Call Ratio PCR={pcr:.2f} shows heavy call writing resistance.")
        else:
            direction = SignalDirection.NEUTRAL
            supporting.append(f"Balanced PCR={pcr:.2f} (neutral positioning).")

        if avg_iv > 22.0:
            risks.append(f"Elevated option IV ({avg_iv:.1f}%): prefer defined-risk spreads over naked buying.")

        conf = min(0.90, round(0.45 + abs(pcr - 1.0) * 0.6, 2))
        return AgentReport(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            responsibility=self.responsibility,
            timestamp=self._now_iso(inp),
            direction=direction,
            confidence=conf if direction != SignalDirection.NEUTRAL else 0.5,
            confidence_methodology=self.confidence_methodology,
            data_sources=[str(oc.get("provider") or "OPTION_CHAIN")],
            data_status=status_str,
            supporting_evidence=supporting,
            contradicting_evidence=contradicting,
            risk_observations=risks,
            metrics={"pcr": pcr, "avg_iv": avg_iv, "strikes_analyzed": len(chain)},
        )


# ---------------------------------------------------------------------------
# C. Order Flow Agent
# ---------------------------------------------------------------------------
class OrderFlowAgent(BaseSpecialistAgent):
    agent_id = "order_flow"
    agent_name = "Order Flow Agent"
    responsibility = "L2 bid/ask book imbalance, spread width (bps), absorption, and volume pressure."
    confidence_methodology = "Bid/ask depth imbalance ratio gated by spread tightness."

    EXTREME_SPREAD_BPS = 100.0  # >1% spread is untradable illiquidity

    def analyze(self, inp: AgentInput) -> AgentReport:
        q = inp.quote or {}
        bid_qty = _finite_float(q.get("bid_qty")) or 0.0
        ask_qty = _finite_float(q.get("ask_qty")) or 0.0
        bid = _finite_float(q.get("bid")) or 0.0
        ask = _finite_float(q.get("ask")) or 0.0
        ltp = _finite_float(q.get("ltp")) or 0.0

        if q.get("depth_bids") and q.get("depth_asks"):
            bid_qty = sum(_finite_float(d.get("qty")) or 0.0 for d in q["depth_bids"][:5] if isinstance(d, dict))
            ask_qty = sum(_finite_float(d.get("qty")) or 0.0 for d in q["depth_asks"][:5] if isinstance(d, dict))
        if min(bid_qty, ask_qty, bid, ask, ltp) <= 0 or bid > ask:
            return self._unavailable(inp, "L2 order-book depth unavailable from current feed.", ["L2_ORDER_BOOK"])

        total_qty = bid_qty + ask_qty
        imbalance = (bid_qty - ask_qty) / total_qty if total_qty > 0 else 0.0
        spread_bps = ((ask - bid) / ltp * 10000.0) if (bid > 0 and ask > 0 and ltp > 0) else 0.0

        supporting: List[str] = []
        risks: List[str] = []
        if spread_bps > self.EXTREME_SPREAD_BPS:
            risks.append(f"Extreme bid-ask spread ({spread_bps:.1f} bps > {self.EXTREME_SPREAD_BPS:.0f} bps): entry blocked.")
            return AgentReport(
                agent_id=self.agent_id,
                agent_name=self.agent_name,
                responsibility=self.responsibility,
                timestamp=self._now_iso(inp),
                direction=SignalDirection.WAIT,
                confidence=0.25,
                confidence_methodology=self.confidence_methodology,
                data_sources=[str(q.get("source") or "L2_ORDER_BOOK")],
                data_status=str(q.get("status") or "UNKNOWN"),
                supporting_evidence=[],
                risk_observations=risks,
                metrics={"imbalance": round(imbalance, 4), "spread_bps": round(spread_bps, 2)},
            )

        spread_penalty = 0.0
        if spread_bps > 25.0:
            risks.append(f"Wide bid-ask spread ({spread_bps:.1f} bps) increases slippage.")
            spread_penalty = min(0.35, (spread_bps - 25.0) / 200.0)

        if imbalance >= 0.18:
            direction = SignalDirection.BULLISH
            supporting.append(f"Positive bid imbalance (+{imbalance*100:.1f}%): buyer absorption.")
        elif imbalance <= -0.18:
            direction = SignalDirection.BEARISH
            supporting.append(f"Negative ask imbalance ({imbalance*100:.1f}%): seller pressure.")
        else:
            direction = SignalDirection.NEUTRAL
            supporting.append(f"Balanced book (imbalance {imbalance*100:.1f}%).")

        conf = max(0.30, min(0.88, round(0.42 + abs(imbalance) * 0.7 - spread_penalty, 2)))
        return AgentReport(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            responsibility=self.responsibility,
            timestamp=self._now_iso(inp),
            direction=direction,
            confidence=conf,
            confidence_methodology=self.confidence_methodology,
            data_sources=[str(q.get("source") or "L2_ORDER_BOOK")],
            data_status=str(q.get("status") or "UNKNOWN"),
            supporting_evidence=supporting,
            risk_observations=risks,
            metrics={"imbalance": round(imbalance, 4), "spread_bps": round(spread_bps, 2)},
        )


# ---------------------------------------------------------------------------
# D. Institutional Intelligence Agent
# ---------------------------------------------------------------------------
class InstitutionalIntelligenceAgent(BaseSpecialistAgent):
    agent_id = "institutional_intelligence"
    agent_name = "Institutional Intelligence Agent"
    responsibility = "FII/DII cash & derivatives net activity, respecting actual publication timestamps (never labeled live)."
    confidence_methodology = "Magnitude and alignment of FII + DII net institutional flows."

    def analyze(self, inp: AgentInput) -> AgentReport:
        fii = inp.fii_dii
        if not fii or any(fii.get(k) is None for k in ("fii_cash_net", "dii_cash_net")):
            return self._unavailable(inp, "FII/DII institutional flow data not available.", ["NSE_FII_DII"])

        pub_date_raw = str(fii.get("date") or "").strip()
        try:
            pub_dt = datetime.strptime(pub_date_raw[:10], "%Y-%m-%d").date()
        except ValueError:
            return self._unavailable(inp, f"Malformed FII/DII publication date ({pub_date_raw!r}).", ["NSE_FII_DII"])

        now_dt = (inp.now_ist or datetime.now(IST)).astimezone(IST).date()
        oldest_dt = now_dt - timedelta(days=FII_DII_MAX_AGE_DAYS)
        if pub_dt < oldest_dt or pub_dt > (now_dt + timedelta(days=1)):
            return self._unavailable(inp, f"Latest FII/DII data is from {pub_dt.isoformat()}: out of valid range.", ["NSE_FII_DII"])

        fii_net = _finite_float(fii.get("fii_cash_net"))
        dii_net = _finite_float(fii.get("dii_cash_net"))
        if fii_net is None or dii_net is None:
            return self._unavailable(inp, "Non-finite FII/DII flow values.", ["NSE_FII_DII"])
        net_total = fii_net + dii_net

        supporting: List[str] = []
        contradicting: List[str] = []
        if fii_net > 500 and net_total > 500:
            direction = SignalDirection.BULLISH
            supporting.append(f"Strong institutional inflow on {pub_dt.isoformat()}: FII ₹{fii_net:.0f}Cr, DII ₹{dii_net:.0f}Cr.")
        elif fii_net < -500 and net_total < -500:
            direction = SignalDirection.BEARISH
            supporting.append(f"Net institutional outflow on {pub_dt.isoformat()}: FII ₹{fii_net:.0f}Cr, DII ₹{dii_net:.0f}Cr.")
        else:
            direction = SignalDirection.NEUTRAL
            if (fii_net > 0 > dii_net) or (dii_net > 0 > fii_net):
                contradicting.append(f"FII (₹{fii_net:.0f}Cr) and DII (₹{dii_net:.0f}Cr) flows diverge.")
            else:
                supporting.append(f"Muted institutional flow (Net ₹{net_total:.0f}Cr).")

        return AgentReport(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            responsibility=self.responsibility,
            timestamp=self._now_iso(inp),
            direction=direction,
            confidence=min(0.85, round(0.45 + min(0.4, abs(net_total) / 5000.0), 2)),
            confidence_methodology=self.confidence_methodology,
            data_sources=[str(fii.get("raw_source") or "NSE_FII_DII")],
            data_status="DELAYED",  # FII/DII is always EOD/delayed publication, never live tick
            supporting_evidence=supporting,
            contradicting_evidence=contradicting,
            risk_observations=["FII/DII is end-of-day delayed data; use as context, not intraday trigger."],
            metrics={"fii_cash_net": fii_net, "dii_cash_net": dii_net, "total_net": net_total, "date": pub_dt.isoformat()},
        )


# ---------------------------------------------------------------------------
# E. Macro Intelligence Agent
# ---------------------------------------------------------------------------
class MacroIntelligenceAgent(BaseSpecialistAgent):
    agent_id = "macro_intelligence"
    agent_name = "Macro Intelligence Agent"
    responsibility = "India VIX, NIFTY breadth, sector rotation, and global macro cues."
    confidence_methodology = "India VIX volatility regime combined with advance/decline market breadth."

    def analyze(self, inp: AgentInput) -> AgentReport:
        macro = inp.macro or {}
        vix_val = _finite_float(macro.get("india_vix"))
        breadth_val = _finite_float(macro.get("advance_decline_ratio"))
        if vix_val is not None and vix_val <= 0:
            vix_val = None
        if vix_val is None and breadth_val is None:
            return self._unavailable(inp, "Macro breadth and India VIX unavailable or invalid.", ["INDIA_VIX", "MARKET_BREADTH"])

        supporting: List[str] = []
        risks: List[str] = []

        if vix_val is not None and vix_val > 22.0:
            risks.append(f"Elevated India VIX ({vix_val:.2f} > 22): tighten size & prefer hedged trades.")
        if breadth_val is None:
            direction = SignalDirection.NEUTRAL
            supporting.append("Advance/decline data unavailable; reporting volatility only.")
        elif breadth_val >= 1.35:
            direction = SignalDirection.BULLISH
            supporting.append(f"Broad market strength (A/D ratio {breadth_val:.2f}).")
        elif breadth_val <= 0.72:
            direction = SignalDirection.BEARISH
            supporting.append(f"Broad market weakness (A/D ratio {breadth_val:.2f}).")
        else:
            direction = SignalDirection.NEUTRAL
            supporting.append(f"Mixed market breadth (A/D ratio {breadth_val:.2f}).")

        return AgentReport(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            responsibility=self.responsibility,
            timestamp=self._now_iso(inp),
            direction=direction,
            confidence=0.65 if vix_val is not None else 0.45,
            confidence_methodology=self.confidence_methodology,
            data_sources=["INDIA_VIX", "NSE_BREADTH"],
            data_status=str(macro.get("data_status") or "DELAYED"),
            supporting_evidence=supporting,
            risk_observations=risks,
            metrics={"india_vix": vix_val, "advance_decline_ratio": breadth_val},
        )


# ---------------------------------------------------------------------------
# F. News and Sentiment Agent
# ---------------------------------------------------------------------------
class NewsSentimentAgent(BaseSpecialistAgent):
    agent_id = "news_sentiment"
    agent_name = "News and Sentiment Agent"
    responsibility = "Corporate announcements, earnings/results, and headline sentiment with event-risk detection."
    confidence_methodology = "Keyword polarity with negation-awareness and impact-level weighting."

    POS_WORDS = ("surge", "profit", "beat", "order win", "dividend", "expansion", "upgrade", "approval", "clearance")
    NEG_WORDS = ("loss", "penalty", "fraud", "downgrade", "delay", "default", "probe", "resign", "warning")
    _NEGATION_PREFIX = r"(?:no|not|non|zero|without|never|free of|cleared of|no sign of|dropped)\W+(?:\w+\W+){0,2}"

    @classmethod
    def _has_unnegated_term(cls, text: str, term: str) -> bool:
        neg_pattern = re.compile(rf"\b{cls._NEGATION_PREFIX}{re.escape(term)}\b")
        cleaned = neg_pattern.sub(" ", text)
        return re.search(rf"\b{re.escape(term)}\b", cleaned) is not None

    def analyze(self, inp: AgentInput) -> AgentReport:
        news_items = list({(n.get("symbol"), str(n.get("headline") or "").strip().casefold()): n
                           for n in inp.news if isinstance(n, dict) and n.get("headline")}.values())
        if not news_items:
            return self._unavailable(inp, "No corporate announcements or news retrieved for symbol.", ["NSE_ANNOUNCEMENTS"])

        pos = 0
        neg = 0
        high_impact = 0
        supporting: List[str] = []
        risks: List[str] = []
        for n in news_items[:15]:
            text = f"{n.get('headline', '')} {n.get('summary', '')}".lower().replace("-", " ")
            if any(self._has_unnegated_term(text, w) for w in self.POS_WORDS):
                pos += 1
            if any(self._has_unnegated_term(text, w) for w in self.NEG_WORDS):
                neg += 1
            if str(n.get("impact_level") or "").upper() == "HIGH":
                high_impact += 1

        if high_impact > 0:
            risks.append(f"{high_impact} high-impact corporate announcement(s) active; gap/event volatility risk.")

        if pos > neg:
            direction = SignalDirection.BULLISH
            supporting.append(f"Positive announcement skew ({pos} positive vs {neg} negative).")
        elif neg > pos:
            direction = SignalDirection.BEARISH
            supporting.append(f"Negative announcement skew ({neg} negative vs {pos} positive).")
        else:
            direction = SignalDirection.NEUTRAL
            supporting.append("Neutral corporate news flow.")

        return AgentReport(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            responsibility=self.responsibility,
            timestamp=self._now_iso(inp),
            direction=direction,
            confidence=min(0.85, round(0.45 + abs(pos - neg) * 0.1, 2)),
            confidence_methodology=self.confidence_methodology,
            data_sources=["NSE_ANNOUNCEMENTS"],
            data_status="DELAYED",
            supporting_evidence=supporting,
            risk_observations=risks,
            metrics={"articles": len(news_items), "positive": pos, "negative": neg, "high_impact": high_impact},
        )


# ---------------------------------------------------------------------------
# G. Market Regime Agent
# ---------------------------------------------------------------------------
class MarketRegimeAgent(BaseSpecialistAgent):
    agent_id = "market_regime"
    agent_name = "Market Regime Agent"
    responsibility = "Classifies prevailing MarketRegime without assuming neutral when live VIX is missing."
    confidence_methodology = "Live India VIX, NIFTY % change, and ADX trend strength."

    def analyze(self, inp: AgentInput) -> AgentReport:
        macro = inp.macro or {}
        vix_val = _finite_float(macro.get("india_vix"))
        chg = _finite_float(macro.get("nifty_change_pct"))
        if vix_val is None or vix_val <= 0 or chg is None:
            return self._unavailable(inp, "India VIX or NIFTY change unavailable/invalid; regime UNCERTAIN.", ["INDIA_VIX"])

        if vix_val > 22.0:
            regime = MarketRegime.HIGH_VOLATILITY
            direction = SignalDirection.WAIT
        elif chg >= 0.8:
            regime = MarketRegime.STRONG_BULLISH
            direction = SignalDirection.BULLISH
        elif chg >= 0.2:
            regime = MarketRegime.WEAK_BULLISH
            direction = SignalDirection.BULLISH
        elif chg <= -0.8:
            regime = MarketRegime.STRONG_BEARISH
            direction = SignalDirection.BEARISH
        elif chg <= -0.2:
            regime = MarketRegime.WEAK_BEARISH
            direction = SignalDirection.BEARISH
        elif vix_val < 12.0:
            regime = MarketRegime.LOW_VOLATILITY
            direction = SignalDirection.NEUTRAL
        else:
            regime = MarketRegime.SIDEWAYS
            direction = SignalDirection.NEUTRAL

        return AgentReport(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            responsibility=self.responsibility,
            timestamp=self._now_iso(inp),
            direction=direction,
            confidence=0.80,
            confidence_methodology=self.confidence_methodology,
            data_sources=["INDIA_VIX", "NIFTY_SPOT"],
            data_status=str(macro.get("data_status") or "LIVE"),
            supporting_evidence=[f"Classified regime={regime.value} (VIX={vix_val:.2f}, NIFTY={chg:+.2f}%)."],
            metrics={"regime": regime.value, "india_vix": vix_val, "nifty_change_pct": chg},
        )


# ---------------------------------------------------------------------------
# H. Strategy Selection Agent
# ---------------------------------------------------------------------------
class SpecialistStrategySelectionAgent(BaseSpecialistAgent):
    agent_id = "strategy_selection"
    agent_name = "Strategy Selection Agent"
    responsibility = "Selects regime-compatible strategy or outputs explicit WAIT / NO_TRADE when edge is absent."
    confidence_methodology = "Regime compatibility + technical quality score + R:R validation."

    def analyze(self, inp: AgentInput) -> AgentReport:
        prop = inp.proposal
        if not prop or not isinstance(prop, dict):
            return AgentReport(
                agent_id=self.agent_id,
                agent_name=self.agent_name,
                responsibility=self.responsibility,
                timestamp=self._now_iso(inp),
                direction=SignalDirection.WAIT,
                confidence=0.70,
                confidence_methodology=self.confidence_methodology,
                data_sources=["STRATEGY_ENGINE"],
                data_status="OK",
                supporting_evidence=["No qualifying setup met regime & liquidity criteria -> WAIT / NO_TRADE."],
                metrics={"decision": "NO_TRADE"},
            )

        side = str(prop.get("side") or "WAIT").strip().upper()
        if side in ("HOLD", "WAIT", "NO_TRADE", "NEUTRAL", ""):
            return AgentReport(
                agent_id=self.agent_id,
                agent_name=self.agent_name,
                responsibility=self.responsibility,
                timestamp=self._now_iso(inp),
                direction=SignalDirection.WAIT if side != "NEUTRAL" else SignalDirection.NEUTRAL,
                confidence=0.60,
                confidence_methodology=self.confidence_methodology,
                data_sources=["STRATEGY_ENGINE"],
                data_status="OK",
                supporting_evidence=[f"Strategy returned {side or 'HOLD'} -> no directional entry."],
                metrics={"decision": "NO_TRADE", "strategy_name": prop.get("strategy_name")},
            )
        if side == "BUY":
            direction = SignalDirection.BULLISH
        elif side == "SELL":
            direction = SignalDirection.BEARISH
        else:
            return self._unavailable(inp, f"Unrecognized proposal side {side!r}.", ["STRATEGY_ENGINE"])

        score = _finite_float(prop.get("quality_score"))
        if score is None:
            return self._unavailable(inp, "Proposal has invalid/non-numeric quality_score.", ["STRATEGY_ENGINE"])
        score = max(0.0, min(100.0, score))
        return AgentReport(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            responsibility=self.responsibility,
            timestamp=self._now_iso(inp),
            direction=direction,
            confidence=min(0.95, round(score / 100.0, 2)),
            confidence_methodology=self.confidence_methodology,
            data_sources=["STRATEGY_ENGINE"],
            data_status="OK",
            supporting_evidence=[f"Selected {prop.get('strategy_name')} ({side}) with quality score {score:.1f}."],
            metrics={"strategy_name": prop.get("strategy_name"), "quality_score": score},
        )


# ---------------------------------------------------------------------------
# I. Independent Risk Auditor
# ---------------------------------------------------------------------------
class IndependentRiskAuditorAgent(BaseSpecialistAgent):
    agent_id = "independent_risk_auditor"
    agent_name = "Independent Risk Auditor"
    responsibility = "Audits proposals against immutable ₹3,000 intraday/options & ₹3,000 swing limits and PAPER_ONLY guard."
    confidence_methodology = "Deterministic binary compliance against ImmutableRiskPolicy."

    def analyze(self, inp: AgentInput) -> AgentReport:
        if RISK_POLICY.EXECUTION_MODE != "PAPER_ONLY":
            return AgentReport(
                agent_id=self.agent_id,
                agent_name=self.agent_name,
                responsibility=self.responsibility,
                timestamp=self._now_iso(inp),
                direction=SignalDirection.WAIT,
                confidence=1.0,
                confidence_methodology=self.confidence_methodology,
                data_sources=["IMMUTABLE_RISK_POLICY"],
                data_status="OK",
                risk_observations=["CRITICAL: EXECUTION_MODE is not PAPER_ONLY."],
                metrics={"approved": False},
            )

        rs = inp.risk_state or {}
        locked = bool(rs.get("daily_loss_locked", False))
        emergency_stop = bool(rs.get("emergency_stop_active", False))
        consec_losses = int(_finite_float(rs.get("consecutive_losses")) or 0)
        rem_daily = _finite_float(rs.get("remaining_intraday_options_risk"))
        if rem_daily is None:
            rem_daily = RISK_POLICY.COMBINED_INTRADAY_OPTIONS_DAILY_RISK
        prop = inp.proposal or {}
        raw_risk = prop.get("proposed_risk")
        req_risk = _finite_float(raw_risk)
        risks: List[str] = []

        if emergency_stop:
            risks.append("Emergency stop active — all new trades blocked.")
            return AgentReport(
                agent_id=self.agent_id,
                agent_name=self.agent_name,
                responsibility=self.responsibility,
                timestamp=self._now_iso(inp),
                direction=SignalDirection.WAIT,
                confidence=1.0,
                confidence_methodology=self.confidence_methodology,
                data_sources=["DETERMINISTIC_RISK_ENGINE"],
                data_status="OK",
                risk_observations=risks,
                metrics={"approved": False, "remaining_daily_risk": rem_daily},
            )

        if locked or consec_losses >= 3:
            risks.append("Daily ₹3,000 loss lock or 3-consecutive-loss lock active — all new entries blocked.")
            return AgentReport(
                agent_id=self.agent_id,
                agent_name=self.agent_name,
                responsibility=self.responsibility,
                timestamp=self._now_iso(inp),
                direction=SignalDirection.WAIT,
                confidence=1.0,
                confidence_methodology=self.confidence_methodology,
                data_sources=["DETERMINISTIC_RISK_ENGINE"],
                data_status="OK",
                risk_observations=risks,
                metrics={"approved": False, "remaining_daily_risk": rem_daily},
            )

        if prop and (req_risk is None or req_risk <= 0):
            risks.append(f"Invalid non-positive or non-finite proposed_risk ({raw_risk!r}) rejected.")
            return AgentReport(
                agent_id=self.agent_id,
                agent_name=self.agent_name,
                responsibility=self.responsibility,
                timestamp=self._now_iso(inp),
                direction=SignalDirection.WAIT,
                confidence=1.0,
                confidence_methodology=self.confidence_methodology,
                data_sources=["DETERMINISTIC_RISK_ENGINE"],
                data_status="OK",
                risk_observations=risks,
                metrics={"approved": False, "remaining_daily_risk": rem_daily},
            )

        req_risk_val = req_risk or 0.0
        if prop.get("asset_type") == "EQUITY_SWING":
            if req_risk_val > RISK_POLICY.SWING_MAX_RISK_PER_TRADE:
                risks.append(f"Requested swing risk ₹{req_risk_val:.2f} exceeds ₹{RISK_POLICY.SWING_MAX_RISK_PER_TRADE:.2f}.")
                return AgentReport(
                    agent_id=self.agent_id,
                    agent_name=self.agent_name,
                    responsibility=self.responsibility,
                    timestamp=self._now_iso(inp),
                    direction=SignalDirection.WAIT,
                    confidence=1.0,
                    confidence_methodology=self.confidence_methodology,
                    data_sources=["DETERMINISTIC_RISK_ENGINE"],
                    data_status="OK",
                    risk_observations=risks,
                    metrics={"approved": False, "remaining_daily_risk": rem_daily},
                )
        elif req_risk_val > rem_daily:
            risks.append(f"Requested risk ₹{req_risk_val:.2f} exceeds remaining daily ₹{rem_daily:.2f}.")
            return AgentReport(
                agent_id=self.agent_id,
                agent_name=self.agent_name,
                responsibility=self.responsibility,
                timestamp=self._now_iso(inp),
                direction=SignalDirection.WAIT,
                confidence=1.0,
                confidence_methodology=self.confidence_methodology,
                data_sources=["DETERMINISTIC_RISK_ENGINE"],
                data_status="OK",
                risk_observations=risks,
                metrics={"approved": False, "remaining_daily_risk": rem_daily},
            )

        if rem_daily <= (RISK_POLICY.COMBINED_INTRADAY_OPTIONS_DAILY_RISK - RISK_POLICY.DAILY_LOSS_WARNING_THRESHOLD):
            risks.append("Warning threshold ₹2,400 reached.")

        return AgentReport(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            responsibility=self.responsibility,
            timestamp=self._now_iso(inp),
            direction=SignalDirection.NEUTRAL,
            confidence=1.0,
            confidence_methodology=self.confidence_methodology,
            data_sources=["DETERMINISTIC_RISK_ENGINE"],
            data_status="OK",
            supporting_evidence=[f"PAPER_ONLY verified; remaining daily budget ₹{rem_daily:.2f}."],
            risk_observations=risks,
            metrics={"approved": True, "remaining_daily_risk": rem_daily},
        )


# ---------------------------------------------------------------------------
# J. Trade Review Agent
# ---------------------------------------------------------------------------
class TradeReviewAgent(BaseSpecialistAgent):
    agent_id = "trade_review"
    agent_name = "Trade Review Agent"
    responsibility = "Post-trade review diagnosing failed breakouts, regime mismatch, poor entries, weak confirmation, slippage, and exits."
    confidence_methodology = "Rule-based post-trade telemetry attribution."

    def analyze(self, inp: AgentInput) -> AgentReport:
        t = inp.closed_trade
        if not t or not isinstance(t, dict):
            return self._unavailable(inp, "No closed trade supplied for post-trade review.", ["TRADE_LEDGER"])

        net_pnl = _finite_float(t.get("net_pnl"))
        if net_pnl is None:
            return self._unavailable(inp, "Corrupt/non-numeric net_pnl in closed trade.", ["TRADE_LEDGER"])
        charges = _finite_float(t.get("charges")) or 0.0
        gross_pnl = _finite_float(t.get("gross_pnl")) or 0.0
        raw_ctx = t.get("trade_context")
        ctx: Dict[str, Any] = raw_ctx if isinstance(raw_ctx, dict) else {}
        rvol = _finite_float(ctx.get("rvol")) or 1.0
        findings: List[str] = []
        if net_pnl < 0:
            if rvol < 1.0:
                findings.append("WEAK_CONFIRMATION: Entered on below-average relative volume.")
            if "BREAKOUT" in str(t.get("strategy_name") or "").upper():
                findings.append("FAILED_BREAKOUT: Breakout failed to follow through.")
            if abs(charges) > abs(gross_pnl) * 0.4 and gross_pnl != 0:
                findings.append("EXCESSIVE_SLIPPAGE_OR_COST: Statutory costs/slippage eroded trade.")
            if not findings:
                findings.append("STOP_LOSS_EXECUTION: Controlled risk stop-out.")
        else:
            findings.append("CLEAN_EXECUTION: Trade closed profitable within risk plan.")

        return AgentReport(
            agent_id=self.agent_id,
            agent_name=self.agent_name,
            responsibility=self.responsibility,
            timestamp=self._now_iso(inp),
            direction=SignalDirection.NEUTRAL,
            confidence=0.85,
            confidence_methodology=self.confidence_methodology,
            data_sources=["TRADE_LEDGER"],
            data_status="OK",
            supporting_evidence=findings,
            metrics={"net_pnl": net_pnl, "charges": charges, "rvol": rvol},
        )


# ---------------------------------------------------------------------------
# Central StockYari AI Orchestrator
# ---------------------------------------------------------------------------
class StockYariAIOrchestrator:
    """Runs all 10 specialist agents with bounded concurrency, preserving disagreements."""

    def __init__(self, max_workers: int = 4):
        self.max_workers = max_workers
        self.agents: List[BaseSpecialistAgent] = [
            TechnicalAnalysisAgent(),
            OptionsIntelligenceAgent(),
            OrderFlowAgent(),
            InstitutionalIntelligenceAgent(),
            MacroIntelligenceAgent(),
            NewsSentimentAgent(),
            MarketRegimeAgent(),
            SpecialistStrategySelectionAgent(),
            IndependentRiskAuditorAgent(),
            TradeReviewAgent(),
        ]

    def evaluate(self, inp: AgentInput) -> Dict[str, Any]:
        reports: List[AgentReport] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            futs = {pool.submit(ag.execute, inp): ag.agent_id for ag in self.agents}
            for fut in concurrent.futures.as_completed(futs):
                reports.append(fut.result())

        # Preserve deterministic agent order
        order = {ag.agent_id: i for i, ag in enumerate(self.agents)}
        reports.sort(key=lambda r: order.get(r.agent_id, 99))

        bullish_agents = [r.agent_id for r in reports if r.direction == SignalDirection.BULLISH]
        bearish_agents = [r.agent_id for r in reports if r.direction == SignalDirection.BEARISH]
        neutral_agents = [r.agent_id for r in reports if r.direction == SignalDirection.NEUTRAL]
        wait_agents = [r.agent_id for r in reports if r.direction == SignalDirection.WAIT]
        unavailable_agents = [r.agent_id for r in reports if r.direction == SignalDirection.UNAVAILABLE]

        conflicts: List[str] = []
        if bullish_agents and bearish_agents:
            conflicts.append(
                f"Agent disagreement: {bullish_agents} BULLISH vs {bearish_agents} BEARISH (preserved without forced consensus)."
            )

        failed_agents = [r.agent_id for r in reports if r.status in ("ERROR", "TIMEOUT", "CIRCUIT_OPEN")]
        risk_rep = next((r for r in reports if r.agent_id == "independent_risk_auditor"), None)
        risk_approved = bool(risk_rep and risk_rep.metrics.get("approved", False))
        regime_rep = next((r for r in reports if r.agent_id == "market_regime"), None)
        regime_name = str((regime_rep.metrics if regime_rep else {}).get("regime") or MarketRegime.UNCERTAIN.value)

        return {
            "symbol": inp.symbol,
            "timeframe": inp.timeframe,
            "timestamp": (inp.now_ist or datetime.now(IST)).astimezone(IST).isoformat(),
            "paper_only": RISK_POLICY.EXECUTION_MODE == "PAPER_ONLY",
            "market_regime": regime_name,
            "risk_auditor_approved": risk_approved,
            "bullish_agents": bullish_agents,
            "bearish_agents": bearish_agents,
            "neutral_agents": neutral_agents,
            "wait_agents": wait_agents,
            "unavailable_agents": unavailable_agents,
            "failed_agents": failed_agents,
            "disagreement_detected": len(conflicts) > 0,
            "conflicts": conflicts,
            "agent_stats": {ag.agent_id: dict(ag.stats) for ag in self.agents},
            "reports": [r.to_dict() for r in reports],
        }
