#!/bin/sh
# KEDERGІSІZ main — run migrations (PostgreSQL) then serve. App also create_all()s as safety net.
set -e
cd /app/backend
echo "== KEDERGІSІZ starting =="
# Migrations for PostgreSQL; SQLite local dev doesn't need it (app create_all).
if [ -n "$DATABASE_URL" ]; then
  case "$DATABASE_URL" in
    sqlite*) : ;;
    *) alembic -c alembic.ini upgrade head || echo "WARN: alembic upgrade failed; app will create_all" ;;
  esac
else
  alembic -c alembic.ini upgrade head || echo "WARN: alembic upgrade failed; app will create_all"
fi
# Behind the platform proxy: take the client IP from X-Forwarded-For (used by rate limits).
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-*}"
