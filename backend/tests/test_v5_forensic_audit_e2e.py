"""Deterministic end-to-end PAPER trading & forensic regression tests for StockYari V5."""
from __future__ import annotations

import os
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

os.environ.setdefault("STOCKYARI_ENV", "development")

from app.autonomy.orchestrator import AutonomousOrchestrator
from app.config import RISK_POLICY
from app.data.failover_manager import MarketDataFailoverManager
from app.data.kotak_neo_provider import KotakNeoMarketDataProvider
from app.main import app
from app.models.schemas import AssetType, DataStatus, MarketDataRecord, MarketRegime, Side, TradeProposal
from app.portfolio.ledger_store import PersistentLedgerStore
from app.security import get_api_secret

IST = ZoneInfo("Asia/Kolkata")


def _headers():
    return {"X-Stockyari-API-Key": get_api_secret()}


def test_e2e_paper_trade_lifecycle_and_restart_recovery(tmp_path):
    """Covers E2E steps 1-20: discovery, entry, price update, exit, P&L, risk, restart recovery, and idempotency."""
    db_path = str(tmp_path / "e2e_audit.db")
    ledger = PersistentLedgerStore(db_path)
    now = datetime(2026, 12, 22, 10, 30, tzinfo=IST)

    live_quote = MarketDataRecord(
        symbol="RELIANCE",
        ltp=1300.0,
        status=DataStatus.LIVE,
        source="TEST_FEED",
        exchange_timestamp=now,
        received_timestamp=now,
        volume=200000,
        bid=1299.5,
        ask=1300.5,
        bid_qty=500,
        ask_qty=500,
    )

    orch = AutonomousOrchestrator(ledger)

    # 1. Reject stale quote (>15s)
    stale_quote = replace(live_quote, exchange_timestamp=now - timedelta(seconds=25))
    prop_stale = TradeProposal(
        proposal_id="E2E-STALE-1",
        symbol="RELIANCE",
        asset_type=AssetType.EQUITY_INTRADAY,
        side=Side.BUY,
        strategy_name="TECHNICAL_ANALYSIS_INTRADAY",
        entry_price=1300.0,
        stop_loss=1285.0,
        target_price=1330.0,
        proposed_risk=1500.0,
        market_regime=MarketRegime.STRONG_BULLISH,
        reasoning="Stale quote check",
        trade_context={"agent_id": "technical_analysis", "agent_name": "Technical Analysis Agent"},
    )
    res_stale = orch.execute_validated_proposal(prop_stale, stale_quote, now)
    assert res_stale["approved"] is False

    # 2. Approve valid PAPER entry and verify agent_name attribution
    prop_ok = replace(prop_stale, proposal_id="E2E-OK-1")
    res_ok = orch.execute_validated_proposal(prop_ok, live_quote, now)
    assert res_ok["approved"] is True
    trade = ledger.get_trade(res_ok["order"]["order_id"])
    assert trade is not None
    assert trade["status"] == "OPEN"
    assert trade["trade_context"]["agent_name"] == "Technical Analysis Agent"

    # 3. Duplicate proposal_id is rejected
    res_dup = orch.execute_validated_proposal(prop_ok, live_quote, now)
    assert res_dup["approved"] is False

    # 4. Restart recovery preserves open position, risk budget, and idempotency
    orch_restarted = AutonomousOrchestrator(PersistentLedgerStore(db_path))
    orch_restarted._refresh_risk_day(now)
    assert orch_restarted.risk.intraday_options_allocated_risk > 0
    assert "RELIANCE" in orch_restarted.risk.open_positions_meta
    res_dup_after_restart = orch_restarted.execute_validated_proposal(prop_ok, live_quote, now)
    assert res_dup_after_restart["approved"] is False

    # 5. Simulate target hit -> exit -> P&L -> risk remains consumed for intraday
    exit_quote = replace(live_quote, ltp=1330.0, exchange_timestamp=now + timedelta(minutes=15))
    closed = orch_restarted.close_trade_by_id(
        res_ok["order"]["order_id"], exit_quote.ltp, "TARGET_HIT", now + timedelta(minutes=15)
    )
    assert closed["status"] == "TARGET_HIT"
    assert closed["net_pnl"] > 0
    assert orch_restarted.risk.intraday_options_allocated_risk > 0


def test_prior_day_open_intraday_fail_safe_blocks_until_closed(tmp_path):
    """Conservative fail-safe: an unclosed prior-day intraday trade still counts against active intraday risk until closed."""
    db_path = str(tmp_path / "carryover.db")
    ledger = PersistentLedgerStore(db_path)
    day1 = datetime(2026, 12, 21, 14, 0, tzinfo=IST)
    day2 = datetime(2026, 12, 22, 10, 30, tzinfo=IST)

    ledger.save_trade(
        {
            "order_id": "ORD-DAY1-1",
            "proposal_id": "PROP-DAY1-1",
            "symbol": "TCS",
            "asset_type": "EQUITY_INTRADAY",
            "side": "BUY",
            "strategy_name": "TEST",
            "agent_name": "Technical Analysis Agent",
            "quantity": 100,
            "entry_price": 4000.0,
            "stop_loss": 3970.0,
            "original_stop_loss": 3970.0,
            "target_price": 4060.0,
            "target_2": 4090.0,
            "allocated_risk": 3000.0,
            "status": "OPEN",
            "opened_at": day1.isoformat(),
            "reasoning": "Carryover",
            "trade_context": {"agent_id": "technical_analysis"},
        },
        opening=True,
    )

    orch = AutonomousOrchestrator(ledger)
    orch._refresh_risk_day(day2)
    assert orch.risk.intraday_options_allocated_risk == 3000.0

    q_day2 = MarketDataRecord(
        symbol="INFY",
        ltp=1900.0,
        status=DataStatus.LIVE,
        source="TEST_FEED",
        exchange_timestamp=day2,
        received_timestamp=day2,
        volume=100000,
        bid=1899.5,
        ask=1900.5,
        bid_qty=500,
        ask_qty=500,
    )
    prop_day2 = TradeProposal(
        proposal_id="PROP-DAY2-1",
        symbol="INFY",
        asset_type=AssetType.EQUITY_INTRADAY,
        side=Side.BUY,
        strategy_name="TECHNICAL_ANALYSIS_INTRADAY",
        entry_price=1900.0,
        stop_loss=1880.0,
        target_price=1940.0,
        proposed_risk=1500.0,
        market_regime=MarketRegime.STRONG_BULLISH,
        reasoning="Day 2 entry",
        trade_context={"agent_id": "technical_analysis", "agent_name": "Technical Analysis Agent"},
    )
    res = orch.execute_validated_proposal(prop_day2, q_day2, day2)
    assert res["approved"] is False


def test_kotak_batch_quote_neosymbol_does_not_trip_circuit_breaker():
    """A single bad neosymbol fault in get_quotes_batch must raise SymbolUnavailable, not trip circuit breaker."""
    provider = KotakNeoMarketDataProvider(consumer_key="dummy-key")
    provider.rest_ready = True
    provider._ensure_rest_client = lambda: True
    provider._resolve_symbol_meta = lambda sym: ({"exchange_segment": "nse_cm", "instrument_token": "99999"}, True)
    provider.client = SimpleNamespace(
        quotes=lambda **kw: {"fault": {"code": "400", "message": "Invalid neosymbol"}}
    )
    for _ in range(5):
        res = provider.get_quotes_batch(["BADSYM"])
        assert res["BADSYM"].status == DataStatus.UNAVAILABLE
    assert provider.is_healthy() is True


def test_bars_are_current_rejects_old_candles_after_hours():
    now_after_hours = datetime(2026, 12, 22, 18, 0, tzinfo=IST)
    old_candles = [{"ts": "2026-10-01T15:15:00+05:30", "open": 100, "high": 101, "low": 99, "close": 100, "volume": 1000}]
    assert MarketDataFailoverManager._bars_are_current(old_candles, "15m", now_after_hours) is False
    recent_candles = [{"ts": "2026-12-22T15:15:00+05:30", "open": 100, "high": 101, "low": 99, "close": 100, "volume": 1000}]
    assert MarketDataFailoverManager._bars_are_current(recent_candles, "15m", now_after_hours) is True


def test_api_health_and_paper_only_enforced():
    client = TestClient(app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["paper_only"] is True
    assert RISK_POLICY.EXECUTION_MODE == "PAPER_ONLY"
