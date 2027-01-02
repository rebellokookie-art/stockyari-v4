# STOCKYARI V5.2 — DEPLOYMENT GUIDE

**Target Platform:** FastAPI Web + Always-On Background Worker + PostgreSQL (`render.yaml`, `Dockerfile`, `docker-compose.yml`)  
**Execution Mode:** `STRICT PAPER_ONLY`

---

## 1. Architecture Topology

StockYari V5.2 separates web/API serving from background scanning & risk monitoring:
1. **`stockyari-backend` (Web Service):** FastAPI (`uvicorn app.main:app`), serves REST endpoints + WebSocket quotes + built React/Vite SPA (`frontend/dist`), runs Alembic migrations (`alembic upgrade head`) on startup.
2. **`stockyari-autonomous-worker` (Background Worker):** Independent APScheduler loop (`python -m app.worker`), acquires a persistent PostgreSQL/SQLite singleton lease (`stockyari-worker`), scans NSE/BSE instruments, runs the 10-agent coordinator, monitors open paper positions/trailing SLs/EOD squareoff independently of the Android app, and updates `worker_heartbeats`.
3. **`stockyari-db` (PostgreSQL 16):** Shared source of truth across API and Worker for trades (with optimistic version locking), risk states, encrypted broker session tokens, Telegram delivery dedup logs, and instrument master tables.

---

## 2. Critical Render Hosting Guidance (Always-On Requirement)

- **Never run the Web API on a sleeping free plan in live market sessions or the Worker without an always-on plan.** Render's free web tier spins down after 15 minutes of inactivity, and Render background workers require a paid always-on instance (`plan: starter` or higher configured in `render.yaml`).
- Set `PYTHONUNBUFFERED=1` and `EXECUTION_MODE=PAPER_ONLY` on both `web` and `worker` services.

---

## 3. Docker Compose Production / Staging Deployment

```bash
# 1. Export required secrets in your environment or untracked .env
export STOCKYARI_API_KEY="$(openssl rand -hex 24)"
export POSTGRES_PASSWORD="<strong-password>"
export STOCKYARI_CORS_ORIGINS="https://your-domain.example,https://localhost,capacitor://localhost"

# 2. Launch PostgreSQL, FastAPI API (runs Alembic migrations automatically), and Worker (with DB healthcheck)
docker compose up -d --build
```

Verified locally:
- `docker-compose.yml` configures `postgres` (with `pg_isready` healthcheck), `backend` (`/api/health` check), and `worker` (`PersistentLedgerStore().check_health()` check).
- `alembic upgrade head` verified cleanly from `0001_initial_schema` through `0006_v52_optimistic_locking`.

---

## 4. Database Backup & Restore (`backend/scripts/`)

- **Backup:** `./backend/scripts/backup_db.sh ./backups` (auto-detects `DATABASE_URL` PostgreSQL `pg_dump` or `SQLITE_PATH` online SQLite backup).
- **Restore:** `./backend/scripts/restore_db.sh ./backups/<file>` followed by `cd backend && PYTHONPATH=. alembic upgrade head`.
- Locally verified round-trip SQLite backup/restore (`BACKUP_RESTORE_OK`). Live Render cloud deployment was **not executed** from this environment (no Render API credentials configured).
