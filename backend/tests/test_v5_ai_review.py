"""The optional AI review: secrets, retired models, and prices that age while a model thinks."""
import json
import logging
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.alerts.telegram import TelegramNotifier
from app.ai.research_agent import DEFAULT_GEMINI_MODEL, REQUIRED_FIELDS, evaluate_setup_with_llm
from app.autonomy import orchestrator as module
from app.autonomy.orchestrator import MAX_AI_REVIEWS, AutonomousOrchestrator
from app.models.schemas import AssetType, DataStatus, MarketDataRecord, Side
from app.portfolio.ledger_store import PersistentLedgerStore

NOW = datetime(2026, 12, 22, 10, 30, tzinfo=ZoneInfo("Asia/Kolkata"))
APPROVAL = {**dict.fromkeys(REQUIRED_FIELDS, ""), "decision": "TRADE", "proposed_risk": 500, "risk_flags": [], "reasoning": "Clean breakout"}


def client(status=200, body=None, seen=None):
    def answer(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=body or {}, request=request)
    return httpx.Client(transport=httpx.MockTransport(answer))


def test_api_key_never_appears_in_the_address_or_in_the_stored_reason():
    seen = []
    result = evaluate_setup_with_llm({"symbol": "ABC"}, "SECRET-KEY", "", client(404, seen=seen))
    assert "SECRET-KEY" not in str(seen[0].url)
    assert seen[0].headers["x-goog-api-key"] == "SECRET-KEY"
    assert (result["decision"], result["risk_flags"]) == ("NO_TRADE", ["LLM_ERROR_FAIL_SAFE"])
    assert result["reasoning"] == f"AI review failed (HTTP 404, model {DEFAULT_GEMINI_MODEL}); treated as NO_TRADE."


def test_telegram_token_stays_out_of_the_log(caplog):
    caplog.set_level(logging.INFO)  # as the worker configures it
    http = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, request=request)))
    assert TelegramNotifier("123:SECRET-TOKEN", "42", True, http).send_safe("hello")
    assert "SECRET-TOKEN" not in caplog.text


def test_keys_logged_by_earlier_releases_are_masked():
    ledger = PersistentLedgerStore()
    ledger.append_audit_log("AI_PROVIDER_FAILURE_BLOCK", {"reasoning": "404 for url 'https://x/y?key=AIza-old_KEY' page=2"})
    assert ledger.get_audit_logs()[0]["details"]["reasoning"] == "404 for url 'https://x/y?key=***' page=2"


@pytest.mark.parametrize("keys,setting,body", [
    (("k", ""), "GEMINI_MODEL", {"candidates": [{"content": {"parts": [
        {"text": "hidden", "thought": True}, {"text": json.dumps(APPROVAL)}]}}]}),
    (("", "k"), "ANTHROPIC_MODEL", {"content": [{"type": "text", "text": json.dumps(APPROVAL)}]}),
])
def test_the_model_can_be_replaced_without_a_release(monkeypatch, keys, setting, body):
    monkeypatch.setenv(setting, "newer-model")
    seen = []
    assert evaluate_setup_with_llm({"symbol": "ABC"}, *keys, client(body=body, seen=seen))["decision"] == "TRADE"
    assert "newer-model" in str(seen[0].url) + seen[0].content.decode()


@pytest.mark.parametrize("seconds,opens", [(4, True), (20, False)])
def test_an_entry_is_dropped_if_its_price_went_stale_during_the_review(monkeypatch, seconds, opens):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    clock, reviewed = [0.0], []

    def slow_review(setup):
        reviewed.append(setup["symbol"])
        clock[0] = seconds
        return APPROVAL

    monkeypatch.setattr(module, "evaluate_setup_with_llm", slow_review)
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    desk = AutonomousOrchestrator(PersistentLedgerStore())
    symbols = [f"S{i}" for i in range(8)]
    quotes = {s: MarketDataRecord(s, 100.0, "TEST", NOW, NOW, DataStatus.LIVE) for s in symbols}
    setups = [{"proposal_id": f"P-{s}", "symbol": s, "asset_type": AssetType.EQUITY_INTRADAY, "side": Side.BUY, "strategy_name": "ORB",
               "entry_price": 100.0, "stop_loss": 99.0, "target_price": 103.0, "quality_score": 85.0, "reasoning": "t"} for s in symbols]
    result = desk.run_cycle(NOW, quotes, setups, nifty_change_pct=1.0, vix=14.0)
    assert len(reviewed) == MAX_AI_REVIEWS
    assert bool(result["new_orders"]) is opens
