# Stage 1: Build React + Vite PWA
FROM node:22-slim AS frontend-builder
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Production Python 3.11 runtime (shared by API & Autonomous Worker)
FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/backend

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends libpq5 curl \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt backend/requirements.txt
COPY backend/vendor backend/vendor
RUN pip install --upgrade pip && pip install -r backend/requirements.txt

COPY backend backend
COPY --from=frontend-builder /src/frontend/dist frontend/dist

EXPOSE 8000

CMD ["sh", "-c", "cd /app/backend && PYTHONPATH=. alembic upgrade head && cd /app && uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port ${PORT:-8000}"]
