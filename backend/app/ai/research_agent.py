import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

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
        "against the playbook and lessons. Respond ONLY with a valid JSON object containing keys: "
        "market_regime, decision ('TRADE' or 'NO_TRADE'), selected_strategy, asset_type, proposed_risk, "
        "entry, stop_loss, target, reasoning, catalyst_risk, risk_flags (array).\n\n"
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
