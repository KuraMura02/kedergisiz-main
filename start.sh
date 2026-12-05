#!/bin/sh
# KEDERGІSІZ main — run migrations, then serve.
set -e
cd "${APP_DIR:-/app/backend}"
echo "== KEDERGІSІZ starting =="
# A failed migration stops here (set -e): the app never serves a database in an unknown state.
alembic -c alembic.ini upgrade head
# Behind the platform proxy: take the client IP from X-Forwarded-For (used by rate limits).
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-*}"
