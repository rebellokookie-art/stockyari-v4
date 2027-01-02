#!/usr/bin/env bash
set -euo pipefail

BACKUP_DIR="${1:-./backups}"
STAMP="$(date -u +%Y%m%d_%H%M%SZ)"
mkdir -p "$BACKUP_DIR"

if [[ -n "${DATABASE_URL:-}" && "${DATABASE_URL}" == postgresql* ]]; then
  OUT_FILE="${BACKUP_DIR}/stockyari_pg_${STAMP}.dump"
  echo "Backing up PostgreSQL database to ${OUT_FILE}..."
  pg_dump --format=custom --no-owner --no-acl "${DATABASE_URL}" -f "${OUT_FILE}"
  echo "PostgreSQL backup complete: ${OUT_FILE}"
else
  DB_FILE="${SQLITE_PATH:-./backend/stockyari_v4_ledger.db}"
  OUT_FILE="${BACKUP_DIR}/stockyari_sqlite_${STAMP}.db"
  echo "Backing up SQLite database ${DB_FILE} to ${OUT_FILE}..."
  python3 -c "import sqlite3; src=sqlite3.connect('${DB_FILE}'); dst=sqlite3.connect('${OUT_FILE}'); src.backup(dst); dst.close(); src.close()"
  echo "SQLite backup complete: ${OUT_FILE}"
fi
