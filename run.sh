#!/bin/bash
# Starts the print service. Bound to localhost; change HOST to 0.0.0.0 to reach it from other devices.
cd "$(dirname "$0")"
set -a; [ -f .env ] && . ./.env; set +a
export DYLD_LIBRARY_PATH="/opt/homebrew/lib:${DYLD_LIBRARY_PATH}"
exec .venv/bin/uvicorn main:app --host "${HOST:-127.0.0.1}" --port "${PORT:-8787}"
