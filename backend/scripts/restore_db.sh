#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <backup_file_path>" >&2
  exit 1
fi

BACKUP_FILE="$1"
if [[ ! -f "${BACKUP_FILE}" ]]; then
  echo "Backup file not found: ${BACKUP_FILE}" >&2
  exit 1
fi

if [[ -n "${DATABASE_URL:-}" && "${DATABASE_URL}" == postgresql* ]]; then
  echo "Restoring PostgreSQL database from ${BACKUP_FILE}..."
  pg_restore --clean --if-exists --no-owner --no-acl --dbname="${DATABASE_URL}" "${BACKUP_FILE}"
  echo "PostgreSQL restore complete. Run 'alembic upgrade head' next."
else
  DB_FILE="${SQLITE_PATH:-./backend/stockyari_v4_ledger.db}"
  echo "Restoring SQLite database ${DB_FILE} from ${BACKUP_FILE}..."
  cp -f "${BACKUP_FILE}" "${DB_FILE}"
  echo "SQLite restore complete. Run 'alembic upgrade head' next."
fi
