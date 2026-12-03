#!/bin/bash
# Pinto Estimating - cria um backup completo (projetos, banco de dados e arquivos enviados)
# em um unico arquivo na Mesa (Desktop). Use para guardar ou levar para outro computador.
set -e
cd "$(dirname "$0")/.."
APP="$(pwd)"
for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do [ -x "$b" ] && eval "$($b shellenv)"; done
brew services start postgresql@16 >/dev/null 2>&1 || true
PG="$(brew --prefix postgresql@16)/bin"
for i in $(seq 1 20); do "$PG/pg_isready" -q && break; sleep 1; done
TMP="$(mktemp -d)"
OUT="$HOME/Desktop/pinto-backup-$(date +%Y%m%d-%H%M).tar.gz"
echo "== Copiando o banco de dados =="
PGPASSWORD=estim "$PG/pg_dump" -h localhost -U estim -Fc estimating > "$TMP/estimating.dump"
echo "== Juntando os arquivos (pode demorar se houver plantas grandes) =="
mkdir -p "$APP/var"
tar -czf "$OUT" -C "$TMP" estimating.dump -C "$APP" var
rm -rf "$TMP"
echo ""
echo "BACKUP PRONTO: $OUT"
echo "Leve este arquivo para o outro computador (pendrive, AirDrop ou iCloud Drive)."
