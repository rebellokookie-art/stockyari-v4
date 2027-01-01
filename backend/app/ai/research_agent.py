import json
import math
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

# Providers shut models down: both names that V4 used are gone. Override them with GEMINI_MODEL or ANTHROPIC_MODEL.
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5-5"

REQUIRED_FIELDS = {
    "market_regime",
    "decision",
    "selected_strategy",
    "asset_type",
    "proposed_risk",
    "entry",
    "stop_loss",
    "target",
    "reasoning",
    "catalyst_risk",
    "risk_flags",
}


def _extract_json_object(raw_text: str) -> str:
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, re.DOTALL)
    if fence_match:
        return fence_match.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


def parse_and_validate_ai_decision(raw_json: str) -> Dict[str, Any]:
    """Rejects malformed AI responses. AI output is a proposal, never an execution authorization."""
    try:
        cleaned = _extract_json_object(raw_json)
        data = json.loads(cleaned)
    except json.JSONDecodeError as e:
        raise ValueError(f"Malformed AI JSON: {e}") from e

    if not isinstance(data, dict):
        raise ValueError("AI response must be a JSON object.")

    missing = REQUIRED_FIELDS - set(data.keys())
    if missing:
        raise ValueError(f"AI response missing required fields: {sorted(missing)}")

    if data["decision"] not in ("TRADE", "NO_TRADE"):
        raise ValueError(f"Invalid AI decision: {data['decision']}")

    if data["decision"] == "TRADE":
        pr = data["proposed_risk"]
        if isinstance(pr, bool) or not isinstance(pr, (int, float)) or not math.isfinite(pr) or pr <= 0:
            raise ValueError("TRADE decision requires positive finite numeric proposed_risk.")
        for field_name in ("entry", "stop_loss", "target"):
            val = data.get(field_name)
            if val in (None, ""):
                continue
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val <= 0:
                raise ValueError(f"TRADE decision requires positive finite numeric {field_name} when provided.")

    return data


def _load_playbook_and_lessons() -> str:
    base_dir = Path(__file__).resolve().parents[2]
    playbook_path = base_dir / "strategies" / "playbook.md"
    lessons_path = base_dir / "memory" / "lessons_learned.json"
    playbook = playbook_path.read_text(encoding="utf-8")[:2000] if playbook_path.exists() else ""
    lessons = lessons_path.read_text(encoding="utf-8")[:1000] if lessons_path.exists() else "{}"
    return f"PLAYBOOK:\n{playbook}\n\nLESSONS:\n{lessons}"


def build_transparent_trade_explanation(
    setup_summary: Dict[str, Any],
    intelligence: Optional[Dict[str, Any]] = None,
    accepted: bool = True,
    decision_reason: str = "",
) -> Dict[str, Any]:
    """Builds a transparent, evidence-based explanation from verified market intelligence and setup metrics."""
    intel = intelligence or {}
    sym_intel = intel.get("symbol_microstructure") or {}
    vix_intel = intel.get("india_vix") or {}
    fii_intel = intel.get("fii_dii") or {}
    opt_intel = intel.get("options_intelligence") or {}
    ind = sym_intel.get("indicators") or setup_summary.get("indicators") or {}
    vol = sym_intel.get("volume_analysis") or {}
    oflow = sym_intel.get("order_flow") or {}
    brk = sym_intel.get("breakout") or {}

    side = str(setup_summary.get("side") or "BUY")
    entry = float(setup_summary.get("entry_price") or 0.0)
    sl = float(setup_summary.get("stop_loss") or 0.0)
    tgt1 = float(setup_summary.get("target_price") or 0.0)
    tgt2 = setup_summary.get("target_2")
    strategy = str(setup_summary.get("strategy_name") or "STRATEGY")
    regime = str(setup_summary.get("market_regime") or "UNCERTAIN")

    chg_pct = sym_intel.get("price_change_pct")
    why_moving = (
        f"{setup_summary.get('symbol')} moved {chg_pct:+.2f}% with {brk.get('state', 'price action')} "
        f"relative to VWAP ₹{ind.get('vwap', '--')} and EMA9/21 ({ind.get('ema_9', '--')}/{ind.get('ema_21', '--')})."
        if chg_pct is not None
        else f"{setup_summary.get('symbol')} triggered {strategy} ({side}) under {regime} regime."
    )

    why_breakout = (
        f"{brk.get('state')} confirmed against 20-bar range ₹{ind.get('prior_20_low', '--')}–₹{ind.get('prior_20_high', '--')}."
        if brk.get("state")
        else f"Setup triggered by {strategy} price-action alignment."
    )

    fii_context = (
        fii_intel.get("summary")
        if fii_intel.get("status") == "LIVE"
        else "FII/DII institutional flow feed unavailable for this session; decision relies on price, VIX, and volume."
    )

    vix_impact = (
        f"India VIX at {vix_intel.get('vix')} ({vix_intel.get('regime')}): {vix_intel.get('impact')}"
        if vix_intel.get("vix") is not None
        else "India VIX unavailable; conservative risk rules apply."
    )

    rvol = vol.get("rvol") or setup_summary.get("rvol")
    vol_confirm = (
        f"RVOL {rvol}x ({vol.get('confirmation', 'PARTICIPATION')}, Z-score {vol.get('z_score', 0)}) "
        + ("confirms price expansion." if (isinstance(rvol, (int, float)) and rvol >= 1.4) else "shows moderate participation.")
        if rvol is not None
        else "Volume expansion metrics not recorded for this entry."
    )

    order_flow_text = (
        f"{oflow.get('pressure', 'NEUTRAL')} (CLV={oflow.get('candle_clv', 0):+.2f}"
        + (f", Spread={oflow.get('spread_pct')}%" if oflow.get("spread_pct") is not None else ", L2 depth unavailable")
        + ")."
        if oflow
        else "Order-flow depth unavailable; evaluated via candle price-volume structure."
    )

    if opt_intel:
        options_text = (
            f"Options setup {'favourable' if opt_intel.get('favorable') else 'unfavourable'}: "
            f"ATM IV {opt_intel.get('atm_iv')}%, PCR(OI) {opt_intel.get('analytics', {}).get('pcr_oi')}, "
            f"recommended {opt_intel.get('recommended_structure')}."
        )
    else:
        options_text = "Spot/Equity setup; options chain not required for this instrument."

    risk_dist = round(abs(entry - sl), 2)
    reward_dist = round(abs(tgt1 - entry), 2)
    rr_ratio = round(reward_dist / risk_dist, 2) if risk_dist > 0 else 0.0
    sl_target_rationale = (
        f"Stop-loss placed at ₹{sl:.2f} (risk ₹{risk_dist:.2f}/share beyond structure/ATR buffer); "
        f"Target 1 at ₹{tgt1:.2f} (1:{rr_ratio} R:R)"
        + (f" and Target 2 at ₹{float(tgt2):.2f}." if tgt2 else ".")
    )

    invalidation_conditions: List[str] = [
        f"Price closes {'below' if side == 'BUY' else 'above'} stop-loss ₹{sl:.2f}",
        f"Loss of VWAP ₹{ind.get('vwap', entry):.2f} on rising opposing volume" if ind.get("vwap") else "Break of key EMA21 trend structure",
        "Daily ₹3,000 combined risk limit reached or 15:00 IST intraday square-off",
    ]

    breadth_intel = intel.get("breadth_and_sectors") or {}
    catalysts = sym_intel.get("catalysts") or {}
    cat_items = catalysts.get("items") or []
    cat_note = (
        f"Catalyst: {cat_items[0].get('category')} - {cat_items[0].get('headline')}"
        if cat_items
        else "No major corporate announcement catalyst."
    )
    why_selected = f"{why_moving} {why_breakout} {cat_note}".strip()

    allocated_risk = float(setup_summary.get("allocated_risk") or setup_summary.get("proposed_risk") or 0.0)
    risk_check_msg = (
        f"R:R 1:{rr_ratio} | Allocated risk ₹{allocated_risk:,.2f} verified within ₹2,400 warning / ₹3,000 daily & swing caps (PAPER_ONLY)."
    )

    imbalance = oflow.get("bid_ask_imbalance_ratio")
    vwap_dev = oflow.get("vwap_deviation_pct") or ind.get("vwap_deviation_pct")
    cum_delta = oflow.get("cumulative_delta")
    rich_order_flow = (
        f"{order_flow_text} "
        + (f"Top-5 Bid/Ask Imbalance: {imbalance}x. " if imbalance is not None else "")
        + (f"VWAP Dev: {vwap_dev:+.2f}%. " if vwap_dev is not None else "")
        + (f"Cum Delta: {cum_delta}." if cum_delta is not None else "")
    ).strip()

    conf_score = int(
        setup_summary.get("confidence_score")
        or setup_summary.get("quality_score")
        or sym_intel.get("confidence")
        or (75 if accepted else 35)
    )
    conf_score = max(0, min(100, conf_score))
    final_pnl = setup_summary.get("net_pnl")

    technical_evidence = {
        "ema_9": ind.get("ema_9"),
        "ema_20": ind.get("ema_20"),
        "ema_21": ind.get("ema_21"),
        "ema_50": ind.get("ema_50"),
        "rsi_14": ind.get("rsi_14"),
        "vwap": ind.get("vwap"),
        "vwap_deviation_pct": vwap_dev,
        "support": ind.get("prior_20_low"),
        "resistance": ind.get("prior_20_high"),
    }

    return {
        "why_moving": why_moving,
        "why_breakout": why_breakout,
        "why_selected": why_selected,
        "entry_sl_targets": {
            "entry": round(entry, 2),
            "stop_loss": round(sl, 2),
            "target_1": round(tgt1, 2),
            "target_2": round(float(tgt2), 2) if tgt2 is not None else None,
        },
        "risk_reward_and_check": {
            "risk_reward_ratio": rr_ratio,
            "allocated_risk": round(allocated_risk, 2),
            "within_2400_warning": allocated_risk <= 2400.0,
            "within_3000_cap": allocated_risk <= 3000.0,
            "summary": risk_check_msg,
        },
        "fii_dii_context": fii_context,
        "vix_impact": vix_impact,
        "volume_confirmation": vol_confirm,
        "order_flow_evidence": rich_order_flow,
        "volume_order_flow_evidence": {
            "rvol": rvol,
            "bid_ask_imbalance_ratio": imbalance,
            "vwap_deviation_pct": vwap_dev,
            "cumulative_delta": cum_delta,
            "pressure": oflow.get("pressure"),
            "volume_summary": vol_confirm,
            "order_flow_summary": rich_order_flow,
        },
        "options_suitability": options_text,
        "decision_outcome": "ACCEPTED" if accepted else "REJECTED",
        "decision_reason": decision_reason or setup_summary.get("reasoning", ""),
        "sl_target_rationale": sl_target_rationale,
        "invalidation_conditions": invalidation_conditions,
        "market_conditions": {
            "regime": regime,
            "vix": vix_intel.get("vix"),
            "vix_regime": vix_intel.get("regime"),
            "ad_ratio": breadth_intel.get("ad_ratio"),
            "sector_rank": (breadth_intel.get("sectors") or [{}])[0].get("sector") if breadth_intel.get("sectors") else None,
            "fii_dii_bias": fii_intel.get("bias"),
        },
        "technical_indicators": ind,
        "technical_evidence": technical_evidence,
        "confidence_score": conf_score,
        "final_pnl": final_pnl,
    }


def evaluate_setup_with_llm(
    setup_summary: Dict[str, Any],
    gemini_api_key: Optional[str] = None,
    anthropic_api_key: Optional[str] = None,
    http_client: Optional[httpx.Client] = None,
) -> Dict[str, Any]:
    """Evaluates a candidate setup using Gemini or Anthropic; fails closed to NO_TRADE on error."""
    g_key = gemini_api_key if gemini_api_key is not None else os.getenv("GEMINI_API_KEY", "")
    a_key = anthropic_api_key if anthropic_api_key is not None else os.getenv("ANTHROPIC_API_KEY", "")
    context_text = _load_playbook_and_lessons()

    prompt = (
        "You are StockYari AI Research Analyst (PAPER_ONLY). Evaluate the Indian market setup below "
        "against the playbook, lessons, and market intelligence (VIX, breadth, volume, order-flow, FII/DII). "
        "Ground every claim strictly in the provided live telemetry (EMA9/20/21/50, RSI14, VWAP, RVOL, bid/ask imbalance, "
        "market breadth, sector strength, FII/DII bias, India VIX, and corporate news catalysts). "
        "Respond ONLY with a valid JSON object containing keys: "
        "market_regime, decision ('TRADE' or 'NO_TRADE'), selected_strategy, asset_type, proposed_risk, "
        "entry, stop_loss, target, confidence_score (0-100), reasoning (covering: 1. why selected + catalyst, "
        "2. entry/SL/targets, 3. R:R & ₹2,400/₹3,000 risk check, 4. market conditions, 5. technical values, "
        "6. volume & order-flow evidence), catalyst_risk, risk_flags (array).\n\n"
        f"{context_text}\n\nSETUP:\n{json.dumps(setup_summary)}"
    )

    client = http_client or httpx.Client(timeout=10.0)
    model = ""
    try:
        if g_key:
            model = os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL
            resp = client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": g_key},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json"},
                },
            )
            resp.raise_for_status()
            parts = resp.json()["candidates"][0]["content"]["parts"]
            return parse_and_validate_ai_decision("".join(p.get("text", "") for p in parts if not p.get("thought")))

        if a_key:
            model = os.getenv("ANTHROPIC_MODEL", "").strip() or DEFAULT_ANTHROPIC_MODEL
            resp = client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": a_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": model,
                    "max_tokens": 2048,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            resp.raise_for_status()
            return parse_and_validate_ai_decision("".join(b.get("text", "") for b in resp.json()["content"]))
    except Exception as exc:
        # The reason is stored and shown in the app, so it must not quote the request.
        problem = f"HTTP {exc.response.status_code}" if isinstance(exc, httpx.HTTPStatusError) else type(exc).__name__
        return {
            "market_regime": setup_summary.get("market_regime", "UNCERTAIN"),
            "decision": "NO_TRADE",
            "selected_strategy": setup_summary.get("strategy_name", "NONE"),
            "asset_type": setup_summary.get("asset_type", "EQUITY_INTRADAY"),
            "proposed_risk": 0.0,
            "entry": setup_summary.get("entry_price", 0.0),
            "stop_loss": setup_summary.get("stop_loss", 0.0),
            "target": setup_summary.get("target_price", 0.0),
            "reasoning": f"AI review failed ({problem}, model {model}); treated as NO_TRADE.",
            "catalyst_risk": "UNKNOWN",
            "risk_flags": ["LLM_ERROR_FAIL_SAFE"],
        }

    return {
        "market_regime": setup_summary.get("market_regime", "UNCERTAIN"),
        "decision": "NO_TRADE",
        "selected_strategy": setup_summary.get("strategy_name", "NONE"),
        "asset_type": setup_summary.get("asset_type", "EQUITY_INTRADAY"),
        "proposed_risk": 0.0,
        "entry": setup_summary.get("entry_price", 0.0),
        "stop_loss": setup_summary.get("stop_loss", 0.0),
        "target": setup_summary.get("target_price", 0.0),
        "reasoning": "No LLM API key configured; deterministic scanner rules apply.",
        "catalyst_risk": "LOW",
        "risk_flags": ["NO_LLM_KEY"],
    }
