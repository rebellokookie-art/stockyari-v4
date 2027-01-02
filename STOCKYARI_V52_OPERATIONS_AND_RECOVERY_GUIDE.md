# STOCKYARI V5.2 — OPERATIONS & RECOVERY GUIDE

**Scope:** Autonomous Worker Operations, Restart Recovery, Broker Failover & Alert Response

---

## 1. Operational Health & Diagnostics Endpoints

- `GET /api/health` — Overall API, DB connectivity (`db_healthy`), active provider (`data_provider`), data mode (`data_mode`), `worker_heartbeat` (with `scan_metrics`), and `agent_health` summary.
- `GET /api/health/brokers` & `GET /api/broker/status` — Kotak Neo (primary) & Upstox (fallback) configuration and error visibility.
- `GET /api/health/system` — Database backend verification, `paper_only=true`, timezone (`Asia/Kolkata`), and active `risk_limits`.
- `GET /api/agents/dashboard` — Live status (`RUNNING` / `IDLE` / `BLOCKED` / `ERROR` / `DISCONNECTED`), open exposure, win rate, and error logs across all 10 specialist agents.

---

## 2. Singleton Worker Lock & Restart Recovery

- **Single Worker Guarantee:** `run_worker_forever` acquires and renews a database lease (`stockyari-worker`, 120s TTL) via `PersistentLedgerStore.try_acquire_worker_lease`. Duplicate worker processes exit cleanly instead of double-scanning or overwriting trades.
- **Optimistic Locking & Atomic Partial Exits:** Concurrent updates from the Worker Position Monitor and API `/api/paper/partial-close` or `/close` increment row `version`; conflicting writes raise `TradeConflict` and preserve realized P&L + remaining quantity safely.
- **Session Recovery Across Restarts:** Broker tokens encrypted with HMAC-SHA256 are persisted in DB (`shared_sessions`) so both API and Worker stay synchronized across restarts, while open positions and consecutive-loss streaks reload via `recover_and_reconcile_on_restart()` + `refresh_risk()`.

---

## 3. Common Incident Runbooks

| Symptom | Diagnosis | Recovery Action |
|---|---|---|
| Worker `BLOCKED` (`Instrument master invalid`) | Daily 08:45 IST scrip master sync failed or pending | Run `POST /api/instruments/sync` or inspect network/Kotak session logs; worker retries automatically every 5 minutes |
| Market data shows `CACHED` or `UNAVAILABLE` during market hours | Kotak session expired or rate-limited; check `/api/broker/status` | Re-authenticate Kotak TOTP in Control tab (`POST /api/broker/kotak/login`) or refresh `UPSTOX_ACCESS_TOKEN` backup; new paper entries stay safely blocked until fresh quotes resume |
| `DAILY_LOSS_LOCK_3000` or `3 consecutive losses` triggered | Session risk limit reached | Do not override; new intraday/options entries stay locked until next IST trading session |
| Worker crash / stale heartbeat (`> 300s`) | Process exited or host restarted | Inspect worker logs; lease expires after 120s allowing clean replacement start; verify `worker_heartbeats` resumes and run `backup_db.sh` before manual DB maintenance |
