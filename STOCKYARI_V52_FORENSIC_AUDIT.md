# StockYari V5.2 Forensic Audit — Baseline Snapshot

**Status:** PRELIMINARY STATIC AUDIT — NOT A COMPLETION CERTIFICATE  
**Audit target:** `main` at `510c7989c33c8b3b1ebeb06a9738a57f76200080`  
**Audit branch:** `audit/stockyari-v5.2-forensic-hardening`  
**Date:** 2027-01-01  
**Execution mode:** PAPER_ONLY

## Scope and evidence

The GitHub repository tree was enumerated recursively (209 tracked files; tree not truncated). Read-only source inspection covered README, worker, independent agents, orchestrator, deterministic risk engine, scanner, broker providers, failover manager, options engine, backtest engine, holiday calendar, Android manifest/build, requirements, Render manifest and CI workflow. Existing V5 forensic report and targeted tests were reviewed to avoid repeating already completed work.

This session has GitHub repository read/write access but no repository checkout, shell, Python runtime, Android SDK/emulator, broker credentials, Telegram credentials or Render account connection. Therefore this is a static source audit plus review of recorded CI evidence. No code execution, authenticated broker request, deployment probe, APK build or historical-data backtest was performed in this audit session.

## Verified baseline facts

- `main` resolves to the exact commit stated above.
- The latest recorded push CI run for this SHA is run #95, `51417550818`, completed 2026-12-23 with success. Four jobs succeeded: backend tests, frontend/Android unit tests and debug APK, Android 14 emulator E2E, and release publication. This proves that CI passed at that commit on that date; it does not prove live broker or Render operation.
- README identifies the system as FastAPI + independent worker + React/Vite PWA packaged with Capacitor Android.
- Android Gradle uses namespace/application ID `com.stockyari.v4`, versionCode 3, versionName 5.0.0. MainActivity is Java and the app wraps the web frontend through Capacitor; it is not a native Kotlin/Jetpack Compose app.
- Immutable policy in `backend/app/config.py` sets `EXECUTION_MODE = PAPER_ONLY`, combined intraday/options risk ₹3,000, warning ₹2,400, swing risk ₹3,000, swing minimum R:R 2.0 and quote staleness 15 seconds.
- `AutonomousOrchestrator._execute_entry` explicitly refuses options entries until leg-level mark-to-market and safe exit valuation are implemented. Options analysis/candidate generation must not be confused with executable paper lifecycle support.
- `IndependentAgentManager` defines ten specialist agents and rotates six symbols per agent page. README states the central scan window is 60 symbols and candles are fetched for up to 25 prioritized movers. It estimates a roughly one-hour central pass and about 1.5 days for one agent to cover 5,000 instruments.
- The institutional agent is the only independent agent explicitly assigned swing asset type in the current profile wiring. README separately states central-cycle swing entries are not supported.
- NSE calendar source includes 2027 dates and marks 2025–2027 as verified. The listed 2027 dates correspond to NSE circular NSE/CMTR/78111 dated 22-Dec-2026 (official PDF: https://nsearchives.nseindia.in/content/circulars/CMTR78111.pdf). Muhurat session timing remains to be configured when officially notified.
- Render manifest defines one web service and one worker service with PostgreSQL. A manifest is not proof of deployed/healthy services.

## Findings by severity

### Critical / release-blocking

1. **Authenticated broker operation NOT VERIFIED.** Source code exists for Kotak Neo and Upstox, but no credentials or authenticated read-only calls were exercised. Keep live broker status as NOT VERIFIED.
2. **Options paper lifecycle intentionally disabled.** The orchestrator rejects every OPTIONS proposal before execution. Do not mark options trading complete until per-leg fill valuation, mark-to-market, exits, expiry handling, charges and restart reconciliation are implemented and tested.
3. **Live deployment NOT VERIFIED.** Render configuration exists; no Render service status, logs, database connectivity, worker heartbeat or deployment URL was checked.
4. **No genuine historical backtest result produced in this audit.** The backtest engine exists, but no verified historical dataset was supplied/executed and no result metrics were independently reproduced.

### High

5. **Universe coverage is slow by design.** Six symbols per agent page and 60 central symbols per cycle do not provide fast full-universe coverage. Existing README's own 5,000-symbol estimate is roughly 1.5 days per agent. Measure and improve only within provider rate limits.
6. **Agent test depth is below requested acceptance.** Existing tests exercise broad agent behavior and selected failure paths, but the inspected test files do not demonstrate 20 scenario cases per agent (200 total). Per-agent isolation, attribution, timeout and restart tests remain incomplete/unverified.
7. **Android architecture does not match a native Kotlin/Compose requirement.** Current artifact is Capacitor/React with Java host activity. Preserve the current app unless a deliberate migration is separately approved; do not describe it as native Compose.
8. **Security scanning is not comprehensive in CI.** The workflow compiles and runs tests but does not visibly run a dependency CVE scanner, dedicated secret scanner or Git-history secret scan. These checks remain NOT VERIFIED.
9. **Full scan observability is not demonstrated.** README and inspected scanner code establish rotating pages and prioritized candle retrieval, but a durable per-cycle audit record with all requested metrics (symbols skipped, freshness, each agent outcome, duration, retries) has not been proven end-to-end.

### Medium

10. **Backtest provenance must be explicit.** The engine's result model defaults to `SYNTHETIC_TEST_ONLY`; a result is not evidence of real historical performance unless source, date range and validation mode are independently verified.
11. **Worker singleton behavior across multiple deployed instances NOT VERIFIED.** APScheduler `max_instances=1` limits overlap inside a scheduler process; it does not by itself prove cross-process singleton scheduling. PostgreSQL trade locks and worker lease semantics require targeted multi-process testing.
12. **Existing open PR #7 is stale and unrelated to V5.2.** Do not close or merge it as part of this audit without separately reviewing its ownership and branch state.

## Prior audit carry-forward

The existing V5 forensic report documents prior tests and known issues, including a previously noted unenforced `SWING_MAX_RR` upper bound and partial-close concurrency concerns. Those are carry-forward verification targets, not claimed as newly reproduced defects here. Recheck current main source and regression tests before fixing.

## Immediate remediation order

1. Obtain a real checkout/runtime and run the current full CI suite; capture test counts and logs.
2. Add per-agent 20-scenario matrix tests, agent-level isolation/timeout/attribution checks and deterministic data fixtures.
3. Improve scan scheduling/coverage with bounded concurrency, shared broker pacing, queue fairness and persisted cycle metrics.
4. Keep options entries blocked until full lifecycle valuation and exit controls are complete.
5. Verify Kotak and Upstox authenticated read-only flows, timestamps, failover and recovery.
6. Run secret/history and dependency vulnerability scans; review tracked debug signing material.
7. Probe Render API/worker/PostgreSQL deployment and worker singleton behavior.
8. Build and emulator-test a fresh APK; label it Capacitor-based unless architecture is deliberately migrated.

## Acceptance status

No claim of V5.2 completion is made. Runtime tests, broker auth, live deployment, historical backtest, security scans and APK generation remain outstanding in this session.
