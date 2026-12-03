#!/bin/bash
# Pinto Estimating - restaura um backup feito no Mac (pinto-backup-....tar.gz).
# Coloque o arquivo na pasta Downloads ou na Area de Trabalho do Windows.
# ATENCAO: substitui os projetos deste computador pelos do backup.
set -e
cd "$(dirname "$0")/.."
APP="$(pwd)"
. scripts/wsl_common.sh
FILE="$1"
if [ -z "$FILE" ]; then
  WH="$(win_home)"
  FILE="$(ls -t "$WH"/Downloads/pinto-backup-*.tar.gz "$WH"/Desktop/pinto-backup-*.tar.gz "$WH"/OneDrive/Desktop/pinto-backup-*.tar.gz \
          "$WH"/OneDrive/*/pinto-backup-*.tar.gz 2>/dev/null | head -1)"
fi
[ -f "$FILE" ] || { echo "Nao encontrei o pinto-backup-....tar.gz em Downloads ou na Area de Trabalho do Windows."; exit 1; }
echo "Backup encontrado: $FILE"
read -r -p "Isto vai SUBSTITUIR os projetos deste computador pelos do backup. Digite SIM para continuar: " OK
[ "$OK" = "SIM" ] || { echo "Cancelado."; exit 1; }
pkill -f "uvicorn app.main" 2>/dev/null || true
pkill -f "app.worker" 2>/dev/null || true
start_db
TMP="$(mktemp -d)"
tar -xzf "$FILE" -C "$TMP"
echo "== Restaurando o banco de dados =="
PGPASSWORD=estim pg_restore --clean --if-exists --no-owner -h localhost -U estim -d estimating "$TMP/estimating.dump" || true
echo "== Restaurando os arquivos =="
if [ -d "$TMP/var" ]; then
  [ -d "$APP/var" ] && mv "$APP/var" "$APP/var-antes-restauracao-$(date +%Y%m%d-%H%M)"
  mv "$TMP/var" "$APP/var"
fi
rm -rf "$TMP"
cd backend && ../.venv/bin/alembic upgrade head && cd ..
echo ""
echo "RESTAURADO! Abra o app com: bash ~/pinto-app/scripts/wsl_abrir.sh"
