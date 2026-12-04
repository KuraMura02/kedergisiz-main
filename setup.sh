#!/bin/sh
# First run after cloning (Linux/macOS)
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/python -m pip install -q -r backend/requirements.txt
cd backend
[ -f data/osm/kyzylorda.json.gz ] || ../.venv/bin/python -m app.routing.import_osm
../.venv/bin/python -m alembic upgrade head
echo "Ready. Start: .venv/bin/python -m uvicorn app.main:app --app-dir backend --port 8080"
