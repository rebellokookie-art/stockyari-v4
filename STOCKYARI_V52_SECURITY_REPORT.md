# STOCKYARI V5.2 — SECURITY REPORT

**Branch:** `feat/v5.2-product-and-production-completion`  
**Execution Mode:** `STRICT PAPER_ONLY`

---

## 1. Security Controls Implemented

1. **Permanent `PAPER_ONLY` Execution Boundary:** Enforced in `app.config.RISK_POLICY`, `PaperExecutionGateway.assert_paper_only`, and `DeterministicRiskEngine.validate_proposal`. Live real-money broker order routes do not exist.
2. **Authenticated Settings & API Access:**
   - All mutation endpoints require `X-Stockyari-API-Key` (`verify_api_key`).
   - `POST /api/settings` enforces strict `ALLOWED_SETTINGS_SCHEMA` allowlisting; `GET /api/settings` masks/hides internal `__*` session keys.
   - Added HTTP response security headers middleware (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `X-Execution-Mode: PAPER_ONLY`) in `backend/app/main.py`.
3. **Sensitive Endpoint Rate Limiting:** Added sliding-window per-client/per-route rate limiter (`429 Too Many Requests`, default 60 req/min configurable via `STOCKYARI_RATE_LIMIT_PER_MIN`) covering `/api/broker/kotak/login`, `/api/broker/upstox/token`, `/api/paper/execute`, `/api/paper/square-off`, and `/api/settings` (`backend/app/main.py`). Verified returning `429` in `tests/test_v52_product_and_security.py`.
4. **Encrypted Cross-Process Broker Sessions:** Broker session tokens synchronized between API and Worker via PostgreSQL/SQLite use HMAC-SHA256 authenticated stream encryption (`backend/app/security.py`).
5. **Telegram Secret Masking:** `TelegramNotifier._mask_secret` scrubs `TELEGRAM_BOT_TOKEN` before writing logs or persistent `telegram_delivery_logs`. Verified in `tests/test_v52_product_and_security.py` and `tests/test_v5_ai_review.py`.
6. **Android Signing Separation (`frontend/android/app/build.gradle`):** Retained CI-verified `debug.keystore` only for `debug` APK builds (required by `.github/workflows/ci-and-apk.yml` upgrade compatibility checks), while adding environment-driven `RELEASE_KEYSTORE_PATH` / `RELEASE_KEYSTORE_PASSWORD` / `RELEASE_KEY_ALIAS` / `RELEASE_KEY_PASSWORD` resolution for `release` builds so no production keystore credentials are stored in Git.

---

## 2. Vulnerability & Secret Scanning Findings (Observed)

| Check | Result | Notes |
|---|---|---|
| Tracked File Secret Scan (`git grep`) | **PASS** | `NO_RAW_SECRETS_IN_TRACKED_FILES` (`AKIA`, `ghp_`, PEM private keys, Telegram bot token patterns) |
| Backend Security Regression Suite | **PASS** | `tests/test_v52_product_and_security.py` + `tests/test_v4_1_options_calendar_alerts.py` (15 passed) |
| Ruff Static Analysis (`E,F,B`) | **1683 notices** | Primarily `1633` line-length (`E501`) + `18` unused imports (`F401`); no critical security blocker introduced |
| Mypy Type Check | **84 errors / 45 files** | Pre-existing dynamic dict/`Optional` patterns across broker providers |
| `npm audit` (via `npm ci`) | **7 advisories** | `4 moderate, 1 high, 2 critical` inside upstream Vite/Capacitor transitive tooling; production browser bundle excludes build tooling (`npm run build`), recommend periodic minor/major Vite & Capacitor bumps in follow-up maintenance |
| Python `pip-audit` | **NOT INSTALLED** | `pip-audit` CLI not installed in sandbox virtualenv; flag for CI addition |

---

## 3. Incident & Key Rotation Procedure

1. Activate Emergency Pause via Android Control UI or `POST /api/autonomy/pause`.
2. Rotate `STOCKYARI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `UPSTOX_ACCESS_TOKEN`, and Kotak Neo credentials in Render/environment variables (forces invalidation of shared sessions encrypted with `STOCKYARI_API_KEY` context).
3. Inspect `audit_logs` and `telegram_delivery_logs` for anomalous actions before resuming.
