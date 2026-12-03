#!/bin/bash
# Pinto Estimating - abre o app no navegador. Deixe esta janela aberta enquanto usa.
cd "$(dirname "$0")/.."
for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do [ -x "$b" ] && eval "$($b shellenv)"; done
brew services start postgresql@16 >/dev/null 2>&1
PG="$(brew --prefix postgresql@16)/bin"
for i in $(seq 1 20); do "$PG/pg_isready" -q && break; sleep 1; done
cd backend
../.venv/bin/python -m app.worker > /tmp/pinto-worker.log 2>&1 &
WORKER=$!
trap 'kill $WORKER 2>/dev/null; echo "App encerrado."' EXIT
(sleep 3; open "http://localhost:8000") &
echo "App rodando em http://localhost:8000  -  para fechar, feche esta janela (ou aperte Control + C)."
../.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
