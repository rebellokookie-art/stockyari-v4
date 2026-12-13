import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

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


def parse_and_validate_ai_decision(raw_json: str) -> Dict[str, Any]:
    """Rejects malformed AI responses. AI output is a proposal, never an execution authorization."""
    try:
        cleaned = raw_json.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            if cleaned.startswith("json"):
                cleaned = cleaned[4:].strip()
        data = json.loads(cleaned)
    except json.JSONDecodeError as e:
        raise ValueError(f"Malformed AI JSON: {e}")

    if not isinstance(data, dict):
        raise ValueError("AI response must be a JSON object.")

    missing = REQUIRED_FIELDS - set(data.keys())
    if missing:
        raise ValueError(f"AI response missing required fields: {sorted(missing)}")

    if data["decision"] not in ("TRADE", "NO_TRADE"):
        raise ValueError(f"Invalid AI decision: {data['decision']}")

    if data["decision"] == "TRADE" and (
        not isinstance(data["proposed_risk"], (int, float)) or data["proposed_risk"] <= 0
    ):
        raise ValueError("TRADE decision requires positive numeric proposed_risk.")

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

    return {
        "why_moving": why_moving,
        "why_breakout": why_breakout,
        "fii_dii_context": fii_context,
        "vix_impact": vix_impact,
        "volume_confirmation": vol_confirm,
        "order_flow_evidence": order_flow_text,
        "options_suitability": options_text,
        "decision_outcome": "ACCEPTED" if accepted else "REJECTED",
        "decision_reason": decision_reason or setup_summary.get("reasoning", ""),
        "sl_target_rationale": sl_target_rationale,
        "invalidation_conditions": invalidation_conditions,
        "market_conditions": {
            "regime": regime,
            "vix": vix_intel.get("vix"),
            "vix_regime": vix_intel.get("regime"),
        },
        "technical_indicators": ind,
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
        "Respond ONLY with a valid JSON object containing keys: "
        "market_regime, decision ('TRADE' or 'NO_TRADE'), selected_strategy, asset_type, proposed_risk, "
        "entry, stop_loss, target, reasoning (explain why moving, volume/order-flow confirmation, VIX/FII impact, "
        "and why accepted or rejected), catalyst_risk, risk_flags (array).\n\n"
        f"{context_text}\n\nSETUP:\n{json.dumps(setup_summary)}"
    )

    client = http_client or httpx.Client(timeout=8.0)
    try:
        if g_key:
            resp = client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={g_key}",
                json={"contents": [{"parts": [{"text": prompt}]}]},
            )
            resp.raise_for_status()
            text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
            return parse_and_validate_ai_decision(text)

        if a_key:
            resp = client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": a_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": "claude-3-5-sonnet-20241022",
                    "max_tokens": 512,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            resp.raise_for_status()
            text = resp.json()["content"][0]["text"]
            return parse_and_validate_ai_decision(text)
    except Exception as exc:
        return {
            "market_regime": setup_summary.get("market_regime", "UNCERTAIN"),
            "decision": "NO_TRADE",
            "selected_strategy": setup_summary.get("strategy_name", "NONE"),
            "asset_type": setup_summary.get("asset_type", "EQUITY_INTRADAY"),
            "proposed_risk": 0.0,
            "entry": setup_summary.get("entry_price", 0.0),
            "stop_loss": setup_summary.get("stop_loss", 0.0),
            "target": setup_summary.get("target_price", 0.0),
            "reasoning": f"LLM fallback to NO_TRADE: {exc}",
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
