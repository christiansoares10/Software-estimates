#!/bin/bash
# Pinto Estimating - abre o app no navegador do Windows. Deixe esta janela aberta enquanto usa.
cd "$(dirname "$0")/.."
. scripts/wsl_common.sh
start_db
pkill -f "uvicorn app.main" 2>/dev/null; pkill -f "app.worker" 2>/dev/null
cd backend
../.venv/bin/python -m app.worker > /tmp/pinto-worker.log 2>&1 &
WORKER=$!
trap 'kill $WORKER 2>/dev/null; echo "App encerrado."' EXIT
(sleep 3; explorer.exe "http://localhost:8000" >/dev/null 2>&1 || true) &
echo "App rodando em http://localhost:8000  -  para fechar, feche esta janela (ou Ctrl + C)."
# 0.0.0.0 inside WSL is reachable from Windows as localhost; Windows' firewall blocks other machines.
../.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
