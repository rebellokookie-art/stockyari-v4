"""Comprehensive tests for the 10 Independent AI Trading Agents & Persistent Demo Account."""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.autonomy.independent_agents import AGENT_PROFILES, IndependentAgentManager
from app.autonomy.orchestrator import AutonomousOrchestrator
from app.config import RISK_POLICY
from app.main import app
from app.models.schemas import DataStatus, MarketDataRecord
from app.portfolio.demo_account import TEN_AGENT_IDS
from app.portfolio.ledger_store import PersistentLedgerStore

IST = ZoneInfo("Asia/Kolkata")


def _make_live_candles(base: float = 1000.0, count: int = 30, trend_step: float = 2.5):
    now = datetime(2026, 12, 15, 11, 0, tzinfo=IST)
    candles = []
    px = base
    for i in range(count):
        px = round(px + trend_step, 2)
        candles.append({
            "ts": (now - timedelta(minutes=15 * (count - i))).isoformat(),
            "open": round(px - 1.0, 2),
            "high": round(px + 2.0, 2),
            "low": round(px - 2.0, 2),
            "close": px,
            "volume": 50000 if i < count - 1 else 150000,
        })
    return candles


def _make_mock_failover(ltp: float = 1075.0, stale: bool = False, now_ist: datetime | None = None):
    now = now_ist or datetime.now(IST)
    exch_ts = (now - timedelta(seconds=120)) if stale else now
    status = DataStatus.DELAYED if stale else DataStatus.LIVE

    def _quote(sym: str, allow_demo_preview: bool = False):
        if sym == "INDIAVIX":
            return MarketDataRecord("INDIAVIX", 14.5, "KOTAK_NEO_API", exch_ts, now, status, bid=14.4, ask=14.6, bid_qty=100, ask_qty=100, change_pct=-1.2)
        if sym == "NIFTY":
            return MarketDataRecord("NIFTY", 24600.0, "KOTAK_NEO_API", exch_ts, now, status, bid=24599.0, ask=24601.0, bid_qty=500, ask_qty=500, change_pct=1.15)
        return MarketDataRecord(
            sym,
            ltp,
            "KOTAK_NEO_API",
            exch_ts,
            now,
            status,
            bid=ltp - 0.1,
            ask=ltp + 0.1,
            bid_qty=5000,
            ask_qty=1200,
            volume=200000,
            change_pct=1.6,
        )

    failover = MagicMock()
    failover.instrument_master = None
    failover.get_quote.side_effect = _quote
    failover.get_quotes.side_effect = lambda syms, allow_demo_preview=False: {s: _quote(s) for s in syms}
    failover.get_quotes_batch.side_effect = lambda syms, **kwargs: {s: _quote(s) for s in syms}
    listed = ["RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK", "SBIN"]
    failover.get_active_universe.side_effect = lambda limit=None, offset=0: listed[offset:offset + limit]
    failover.get_option_underlyings.side_effect = lambda limit=None, offset=0: ["NIFTY", "BANKNIFTY"][offset:]
    failover.get_historical_candles.side_effect = lambda sym, interval="15m", days=10: {
        "symbol": sym,
        "interval": interval,
        "data_status": "LIVE" if not stale else "CACHED",
        "candles": _make_live_candles(base=ltp - 75.0, count=30, trend_step=2.5),
    }
    failover.get_option_chain.return_value = None
    return failover


def test_demo_account_default_capital_isolation_and_reset():
    ledger = PersistentLedgerStore(":memory:")
    orch = AutonomousOrchestrator(ledger)
    orch.recover_and_reconcile_on_restart()

    snap = orch.demo_account.reconcile()
    assert snap["paper_only"] is True
    assert snap["starting_capital"] == 100000.0
    assert snap["available_cash"] == 100000.0
    assert len(snap["agent_wallets"]) == 10
    assert snap["agent_wallets"]["technical_analysis"]["allocated_capital"] == 10000.0

    # Strict per-agent isolation: ₹10,000 wallet cannot afford ₹15,000 trade
    ok, avail, reason = orch.demo_account.can_agent_afford("technical_analysis", 15000.0)
    assert ok is False
    assert avail == 10000.0
    assert "isolated" in reason.lower()

    # Reset requires explicit confirmation
    try:
        orch.demo_account.reset_account(confirm=False)
        assert False, "Expected ValueError without confirm=true"
    except ValueError:
        pass

    reset_snap = orch.demo_account.reset_account(confirm=True, starting_capital=150000.0)
    assert reset_snap["starting_capital"] == 150000.0
    assert reset_snap["reset_count"] == 1
    assert reset_snap["agent_wallets"]["technical_analysis"]["allocated_capital"] == 15000.0
    logs = ledger.get_audit_logs(20)
    assert any(l["action"] == "DEMO_ACCOUNT_RESET" for l in logs)


def test_ten_agents_run_independently_open_manage_and_close_trades():
    ledger = PersistentLedgerStore(":memory:")
    orch = AutonomousOrchestrator(ledger)
    orch.recover_and_reconcile_on_restart()
    mgr = IndependentAgentManager(orch)

    # Seed FII/DII and News so institutional & news agents also have live inputs
    now = datetime(2026, 12, 15, 11, 15, tzinfo=IST)
    ledger.upsert_fii_dii_history(
        trade_date=now.date().isoformat(),
        fii_cash_net=1800.0,
        dii_cash_net=950.0,
        raw_source="NSE_FII_DII",
        fetched_at=now.isoformat(),
    )
    ledger.upsert_market_news([{
        "announcement_id": "ANN-REL-1",
        "symbol": "RELIANCE",
        "headline": "Reliance wins major expansion approval and profit beat",
        "summary": "Strong order win and upgrade",
        "impact_level": "MEDIUM",
        "published_at": now.isoformat(),
        "fetched_at": now.isoformat(),
    }])

    # 1. Run technical_analysis independently -> opens a simulated trade on its own
    failover = _make_mock_failover(ltp=1075.0, now_ist=now)
    res_ta = mgr.run_agent_cycle("technical_analysis", failover=failover, now_ist=now)
    assert res_ta["status"] == "ONLINE"
    assert res_ta["cycles_run"] == 1
    assert res_ta["opened_trade"] is not None
    opened = res_ta["opened_trade"]
    assert opened["trade_context"]["agent_id"] == "technical_analysis"
    assert opened["quantity"] >= 1

    # Demo account reflects open exposure & reduced available cash for technical_analysis only
    snap_open = orch.demo_account.reconcile()
    ta_wallet = snap_open["agent_wallets"]["technical_analysis"]
    of_wallet = snap_open["agent_wallets"]["order_flow"]
    assert ta_wallet["open_positions"] == 1
    assert ta_wallet["open_exposure"] > 0
    assert ta_wallet["available_capital"] < ta_wallet["allocated_capital"]
    assert of_wallet["available_capital"] == of_wallet["allocated_capital"]  # untouched!

    # 2. Partial exit on the open trade reconciles P&L & remaining quantity
    if opened["quantity"] > 1:
        part = orch.partial_close_trade_by_id(
            opened["order_id"], 1, 1090.0, reason="PARTIAL_EXIT", now_ist=now + timedelta(minutes=5)
        )
        assert part is not None
        assert part["status"] == "OPEN"
        assert part["quantity"] == opened["quantity"] - 1
        assert part["charges"] > 0

    # 3. Price hits target -> technical_analysis independently closes its own position on next cycle
    target_px = float(opened["target_price"]) + 5.0
    failover_tp = _make_mock_failover(ltp=target_px, now_ist=now + timedelta(minutes=15))
    res_ta_2 = mgr.run_agent_cycle(
        "technical_analysis",
        failover=failover_tp,
        now_ist=now + timedelta(minutes=15),
        allow_new_entries=False,
    )
    assert opened["order_id"] in res_ta_2["closed_positions"]
    detail = mgr.get_agent_detail("technical_analysis")
    assert len(detail["open_trades"]) == 0
    assert len(detail["closed_trades"]) == 1
    assert detail["wallet"]["realized_pnl"] != 0.0
    assert detail["wallet"]["win_rate"] == 100.0

    # 4. Run all 10 agents independently and verify dashboard & trade_review attribution
    all_res = mgr.run_all_independent_cycles(failover=failover, now_ist=now + timedelta(minutes=20))
    assert set(all_res["results"].keys()) == set(TEN_AGENT_IDS)
    dash = orch.build_agents_dashboard()
    assert dash["total_agents"] == 10
    assert len(dash["agents"]) == 10
    assert all("allocated_capital" in a and "watchlist" in a for a in dash["agents"])


def test_stale_market_data_and_central_risk_block_agents():
    ledger = PersistentLedgerStore(":memory:")
    orch = AutonomousOrchestrator(ledger)
    orch.recover_and_reconcile_on_restart()
    mgr = IndependentAgentManager(orch)

    # Stale quotes must block all new trades
    now = datetime(2026, 12, 15, 11, 15, tzinfo=IST)
    stale_failover = _make_mock_failover(ltp=1075.0, stale=True, now_ist=now)
    res = mgr.run_agent_cycle("technical_analysis", failover=stale_failover, now_ist=now)
    assert res["opened_trade"] is None
    assert "uncertain" in res["reason"].lower() or "stale" in res["reason"].lower() or "unavailable" in res["reason"].lower()

    # Central daily ₹3,000 loss lock blocks all agents
    orch.risk.daily_loss_locked = True
    fresh_failover = _make_mock_failover(ltp=1075.0, stale=False, now_ist=now)
    res_locked = mgr.run_agent_cycle("order_flow", failover=fresh_failover, now_ist=now)
    assert res_locked["opened_trade"] is None
    assert "loss lock" in res_locked["reason"]


def test_demo_account_and_agent_api_endpoints():
    client = TestClient(app)
    headers = {"X-Stockyari-API-Key": os.getenv("STOCKYARI_API_KEY", "stockyari-v3-dev-key")}

    r_demo = client.get("/api/demo-account", headers=headers)
    assert r_demo.status_code == 200
    body = r_demo.json()
    assert body["paper_only"] is True
    assert body["starting_capital"] >= 1000.0
    assert len(body["agent_wallets"]) == 10

    r_agent = client.get("/api/agents/technical_analysis", headers=headers)
    assert r_agent.status_code == 200
    assert r_agent.json()["agent_id"] == "technical_analysis"

    r_cycle = client.post("/api/agents/technical_analysis/run-cycle?allow_new_entries=false", headers=headers)
    assert r_cycle.status_code == 200
    assert r_cycle.json()["agent_id"] == "technical_analysis"

    r_bad_reset = client.post("/api/demo-account/reset", headers=headers, json={"confirm": False})
    assert r_bad_reset.status_code == 400
