#!/bin/bash
# Runs the web app without Docker on http://localhost:8000. Needs uv and a .env file next to this script.
# Extra options go to uvicorn, for example --host 0.0.0.0, --port 8010 or --reload.
cd "$(dirname "$0")/src" || exit 1
[ -f ../.env ] || { echo "No .env file. Copy .env.example to .env first; see README." >&2; exit 1; }
exec uv run --env-file ../.env uvicorn web.main:app --log-config web/uvicorn_log_config.ini "$@"
