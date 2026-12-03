#!/usr/bin/env bash
# Start the API (http://localhost:8000) and one background worker.
set -euo pipefail
cd "$(dirname "$0")/../backend"
python -m app.worker &
WORKER=$!
trap 'kill $WORKER 2>/dev/null' EXIT
uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
