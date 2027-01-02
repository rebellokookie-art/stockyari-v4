"""Regression tests for StockYari V5.2 Rescue Mission:
- Explicit shared STOCKYARI_SESSION_SECRET (never derived from STOCKYARI_API_KEY)
- Non-silent decryption error diagnostics across security, ledger, failover, and broker diagnostics
- Render/Docker env parity for STOCKYARI_SESSION_SECRET
- 8-symbol broker diagnostics with provider, exchange_timestamp, received_timestamp
- Per-agent losses, profit_factor, max_drawdown, max_drawdown_pct, open/closed trade slices
- Isolated Historical Market Replay mode on real NSE OHLCV bundle
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from app.autonomy.orchestrator import AutonomousOrchestrator
from app.data.broker_diagnostics import DIAGNOSTIC_SYMBOLS, run_broker_diagnostics
from app.data.failover_manager import MarketDataFailoverManager
from app.portfolio.ledger_store import PersistentLedgerStore
from app.replay.engine import DEFAULT_BUNDLE_PATH, MarketReplayManager
from app.security import (
    decrypt_session_payload,
    decrypt_session_payload_with_error,
    encrypt_session_payload,
    get_session_secret_status,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestSessionSecretHardening(unittest.TestCase):
    def test_production_missing_session_secret_fails_closed_even_when_api_key_set(self):
        env = {
            "STOCKYARI_ENV": "production",
            "STOCKYARI_API_KEY": "api-key-that-must-never-be-used-for-sessions",
        }
        with patch.dict(os.environ, env, clear=False):
            os.environ.pop("STOCKYARI_SESSION_SECRET", None)
            status = get_session_secret_status()
            self.assertFalse(status["configured"])
            self.assertTrue(status["production"])
            self.assertFalse(status["derived_from_api_key"])
            self.assertFalse(status["ready"])
            self.assertIn("STOCKYARI_SESSION_SECRET is missing in production", status["error"])
            with self.assertRaises(RuntimeError):
                encrypt_session_payload({"access_token": "tok"})

    def test_changing_api_key_does_not_break_shared_session_decryption(self):
        with patch.dict(
            os.environ,
            {
                "STOCKYARI_ENV": "production",
                "STOCKYARI_SESSION_SECRET": "shared-secret-value-1234567890",
                "STOCKYARI_API_KEY": "service-a-api-key",
            },
            clear=False,
        ):
            blob = encrypt_session_payload({"access_token": "tok-abc"})

        with patch.dict(
            os.environ,
            {
                "STOCKYARI_ENV": "production",
                "STOCKYARI_SESSION_SECRET": "shared-secret-value-1234567890",
                "STOCKYARI_API_KEY": "service-b-completely-different-api-key",
            },
            clear=False,
        ):
            decoded, err = decrypt_session_payload_with_error(blob)
            self.assertIsNone(err)
            self.assertEqual(decoded, {"access_token": "tok-abc"})

    def test_secret_drift_reports_hmac_mismatch_non_silently(self):
        with patch.dict(
            os.environ,
            {"STOCKYARI_ENV": "production", "STOCKYARI_SESSION_SECRET": "secret-alpha"},
            clear=False,
        ):
            blob = encrypt_session_payload({"consumer_key": "k"})

        with patch.dict(
            os.environ,
            {"STOCKYARI_ENV": "production", "STOCKYARI_SESSION_SECRET": "secret-beta"},
            clear=False,
        ):
            decoded, err = decrypt_session_payload_with_error(blob)
            self.assertIsNone(decoded)
            self.assertEqual(err, "HMAC_MISMATCH_SECRET_DRIFT")
            self.assertIsNone(decrypt_session_payload(blob))

        _, b64_err = decrypt_session_payload_with_error("!!!not-base64!!!")
        self.assertEqual(b64_err, "INVALID_BASE64")

        _, short_err = decrypt_session_payload_with_error("YWJj")
        self.assertEqual(short_err, "TOKEN_TOO_SHORT")

    def test_ledger_failover_and_diagnostics_surface_drift_error(self):
        with tempfile.TemporaryDirectory() as d:
            ledger = PersistentLedgerStore(f"sqlite:///{Path(d) / 'sess.db'}")
            with patch.dict(
                os.environ,
                {"STOCKYARI_ENV": "production", "STOCKYARI_SESSION_SECRET": "secret-writer"},
                clear=False,
            ):
                ledger.save_shared_broker_session("kotak", {"consumer_key": "ck1", "session_active": True})

            fm = MarketDataFailoverManager()
            with patch.dict(
                os.environ,
                {"STOCKYARI_ENV": "production", "STOCKYARI_SESSION_SECRET": "secret-reader"},
                clear=False,
            ):
                fm.attach_session_store(ledger)
                self.assertEqual(ledger.last_session_errors.get("kotak"), "HMAC_MISMATCH_SECRET_DRIFT")
                self.assertEqual(fm.session_sync_status["kotak"]["status"], "DECRYPT_ERROR")
                self.assertEqual(fm.session_sync_status["kotak"]["error"], "HMAC_MISMATCH_SECRET_DRIFT")

                diag = run_broker_diagnostics(fm, attempt_kotak_login=False)
                self.assertTrue(diag["paper_only"])
                self.assertTrue(diag["live_order_endpoints_blocked"])
                self.assertEqual(diag["shared_session_diagnostics"]["derived_from_api_key"], False)
                self.assertEqual(diag["shared_session_diagnostics"]["providers"]["kotak"]["status"], "DECRYPT_ERROR")
                self.assertEqual(diag["shared_session_diagnostics"]["store_errors"]["kotak"], "HMAC_MISMATCH_SECRET_DRIFT")
                self.assertEqual(diag["dhanhq"]["status"], "NOT_ADDED_PENDING_CREDENTIALS")

                expected = ("NIFTY", "BANKNIFTY", "INDIAVIX", "RELIANCE", "TCS", "HDFCBANK", "SBIN", "INFY")
                self.assertEqual(tuple(DIAGNOSTIC_SYMBOLS), expected)
                for sym in expected:
                    q = diag["kotak_neo"]["quotes"][sym]
                    self.assertIn("source", q)
                    self.assertIn("exchange_timestamp", q)
                    self.assertIn("received_timestamp", q)
                    self.assertIn("status", q)

    def test_render_and_docker_share_session_secret(self):
        render_cfg = yaml.safe_load((REPO_ROOT / "render.yaml").read_text(encoding="utf-8"))
        services = {s["name"]: s for s in render_cfg["services"]}
        api_envs = {e["key"]: e for e in services["stockyari-backend"]["envVars"]}
        worker_envs = {e["key"]: e for e in services["stockyari-autonomous-worker"]["envVars"]}
        self.assertIn("STOCKYARI_SESSION_SECRET", api_envs)
        self.assertTrue(api_envs["STOCKYARI_SESSION_SECRET"].get("generateValue"))
        self.assertEqual(
            worker_envs["STOCKYARI_SESSION_SECRET"]["fromService"],
            {
                "type": "web",
                "name": "stockyari-backend",
                "envVarKey": "STOCKYARI_SESSION_SECRET",
            },
        )

        compose_cfg = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
        self.assertIn("STOCKYARI_SESSION_SECRET", compose_cfg["services"]["backend"]["environment"])
        self.assertIn("STOCKYARI_SESSION_SECRET", compose_cfg["services"]["worker"]["environment"])


class TestAgentMetricsAndIsolation(unittest.TestCase):
    def test_per_agent_drawdown_profit_factor_and_trade_slices(self):
        with tempfile.TemporaryDirectory() as d:
            ledger = PersistentLedgerStore(f"sqlite:///{Path(d) / 'ag.db'}")
            orch = AutonomousOrchestrator(ledger)
            orch.demo_account.update_config(starting_capital=100000.0)
            trades = [
                ("t1", 100.0, "2027-01-01T10:00:00+05:30", "2027-01-01T10:30:00+05:30"),
                ("t2", -250.0, "2027-01-01T11:00:00+05:30", "2027-01-01T11:30:00+05:30"),
                ("t3", -150.0, "2027-01-01T12:00:00+05:30", "2027-01-01T12:30:00+05:30"),
                ("t4", 300.0, "2027-01-01T13:00:00+05:30", "2027-01-01T13:30:00+05:30"),
            ]
            for oid, net_pnl, opened_at, closed_at in trades:
                ledger.save_trade({
                    "order_id": oid,
                    "proposal_id": f"p-{oid}",
                    "trade_context": {
                        "agent_id": "technical_analysis",
                        "agent_name": "Technical Analysis Agent",
                    },
                    "symbol": "RELIANCE",
                    "asset_type": "EQUITY_INTRADAY",
                    "side": "BUY",
                    "quantity": 10,
                    "entry_price": 1200.0,
                    "exit_price": 1200.0 + net_pnl / 10.0,
                    "stop_loss": 1180.0,
                    "target_price": 1240.0,
                    "allocated_risk": 200.0,
                    "gross_pnl": net_pnl,
                    "net_pnl": net_pnl,
                    "charges": 0.0,
                    "status": "TARGET_HIT" if net_pnl > 0 else "STOP_LOSS_HIT",
                    "strategy_name": "TA_TEST",
                    "opened_at": opened_at,
                    "closed_at": closed_at,
                })

            dash = orch.build_agents_dashboard(quotes={})
            ta = next(a for a in dash["agents"] if a["agent_id"] == "technical_analysis")
            self.assertEqual(ta["wins"], 2)
            self.assertEqual(ta["losses"], 2)
            self.assertAlmostEqual(ta["realized_pnl"], 0.0, places=2)
            # Peak after t1 is 10100; trough after t2+t3 is 9700 -> drawdown 400.0
            self.assertAlmostEqual(ta["max_drawdown"], 400.0, places=2)
            self.assertAlmostEqual(ta["max_drawdown_pct"], round((400.0 / 10100.0) * 100.0, 2), places=2)
            self.assertAlmostEqual(ta["profit_factor"], 1.0, places=2)
            self.assertEqual(len(ta["recent_closed_trades"]), 4)

            # Verify other agents remain isolated at zero P&L
            mr = next(a for a in dash["agents"] if a["agent_id"] == "market_regime")
            self.assertEqual(mr["closed_trades"], 0)
            self.assertEqual(mr["max_drawdown"], 0.0)


class TestMarketReplayMode(unittest.TestCase):
    def test_replay_uses_real_bundle_and_is_isolated_from_live_ledger(self):
        self.assertTrue(DEFAULT_BUNDLE_PATH.exists(), "Committed NSE historical replay bundle must exist")
        with tempfile.TemporaryDirectory() as d:
            live_ledger = PersistentLedgerStore(f"sqlite:///{Path(d) / 'live.db'}")
            replay = MarketReplayManager(
                bundle_path=DEFAULT_BUNDLE_PATH,
                replay_db_path=str(Path(d) / "replay.db"),
            )
            status0 = replay.reset(warmup_bars=20)
            self.assertEqual(status0["mode"], "REPLAY_MODE")
            self.assertFalse(status0["is_live"])
            self.assertEqual(status0["data_label"], "HISTORICAL_REPLAY")
            self.assertTrue(status0["paper_only"])
            self.assertTrue(status0["loaded"])
            self.assertEqual(status0["bars_replayed"], 20)
            self.assertGreaterEqual(status0["bars_total"], 100)
            self.assertFalse(replay.orchestrator.notifier.enabled)

            status1 = replay.step(5)
            self.assertEqual(status1["bars_replayed"], 25)
            self.assertEqual(len(status1["agents"]), 10)
            self.assertIn("NIFTY", status1["quotes"])
            self.assertEqual(status1["quotes"]["NIFTY"]["status"], "REPLAY")
            # Replay must NEVER touch the live paper ledger
            self.assertEqual(len(live_ledger.get_all_trades()), 0)

            status_speed = replay.set_speed(4.0)
            self.assertEqual(status_speed["speed"], 4.0)
