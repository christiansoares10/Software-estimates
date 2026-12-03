#!/bin/bash
# Pinto Estimating - restaura um backup criado pelo mac_backup.command.
# Uso: bash scripts/mac_restaurar.command ~/Desktop/pinto-backup-AAAAMMDD-HHMM.tar.gz
# ATENCAO: substitui os projetos deste computador pelos do backup.
set -e
cd "$(dirname "$0")/.."
APP="$(pwd)"
FILE="$1"
if [ -z "$FILE" ]; then
  FILE="$(ls -t "$HOME"/Desktop/pinto-backup-*.tar.gz "$HOME"/Downloads/pinto-backup-*.tar.gz 2>/dev/null | head -1)"
fi
[ -f "$FILE" ] || { echo "Nao encontrei o arquivo de backup. Coloque o pinto-backup-....tar.gz na Mesa (Desktop) e rode de novo."; exit 1; }
echo "Backup: $FILE"
read -r -p "Isto vai SUBSTITUIR os projetos deste computador pelos do backup. Digite SIM para continuar: " OK
[ "$OK" = "SIM" ] || { echo "Cancelado."; exit 1; }
for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do [ -x "$b" ] && eval "$($b shellenv)"; done
pkill -f "uvicorn app.main" 2>/dev/null || true
pkill -f "app.worker" 2>/dev/null || true
brew services start postgresql@16 >/dev/null 2>&1 || true
PG="$(brew --prefix postgresql@16)/bin"
for i in $(seq 1 20); do "$PG/pg_isready" -q && break; sleep 1; done
TMP="$(mktemp -d)"
tar -xzf "$FILE" -C "$TMP"
echo "== Restaurando o banco de dados =="
PGPASSWORD=estim "$PG/pg_restore" --clean --if-exists --no-owner -h localhost -U estim -d estimating "$TMP/estimating.dump" || true
echo "== Restaurando os arquivos =="
if [ -d "$TMP/var" ]; then
  [ -d "$APP/var" ] && mv "$APP/var" "$APP/var-antes-restauracao-$(date +%Y%m%d-%H%M)"
  mv "$TMP/var" "$APP/var"
fi
rm -rf "$TMP"
cd backend
../.venv/bin/alembic upgrade head
cd ..
echo ""
echo "RESTAURADO! Abra o app com: bash scripts/mac_abrir.command"
