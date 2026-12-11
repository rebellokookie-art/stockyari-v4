#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

echo "[StockYari V4] Installing Python dependencies..."
pip install -q -r backend/requirements.txt

echo "[StockYari V4] Building React + Vite PWA..."
if [ ! -d "frontend/dist" ]; then
  (cd frontend && npm install --no-audit --no-fund && npm run build)
fi

echo "[StockYari V4] Running Alembic migrations..."
(cd backend && python3 -m alembic upgrade head)

echo "[StockYari V4] Starting APScheduler background worker..."
(cd backend && python3 -m app.worker) &

echo "[StockYari V4] Starting FastAPI server on port ${PORT:-8000}..."
cd backend
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
