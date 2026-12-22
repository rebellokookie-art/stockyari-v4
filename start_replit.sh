#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

echo "[StockYari V5] Installing Python dependencies..."
pip install -q -r backend/requirements.txt

echo "[StockYari V5] Building React + Vite PWA from current source..."
# Always rebuild: a pre-existing tracked dist/ directory may be stale after a
# source update and would otherwise ship an outdated frontend on Replit.
(cd frontend && npm ci --no-audit --no-fund && npm run build)

echo "[StockYari V5] Running Alembic migrations..."
(cd backend && python3 -m alembic upgrade head)

echo "[StockYari V5] Starting APScheduler background worker..."
# Restart the worker if it ever exits; nothing else on this host would.
(cd backend && while true; do python3 -m app.worker || true; echo "[StockYari V5] Worker exited; restarting in 10 s"; sleep 10; done) &

echo "[StockYari V5] Starting FastAPI server on port ${PORT:-8000}..."
cd backend
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
