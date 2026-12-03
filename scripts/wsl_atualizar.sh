#!/bin/bash
# Pinto Estimating - atualiza para a versao mais nova, mantendo projetos e arquivos.
set -e
APP="$HOME/pinto-app"
cd "$APP"
. scripts/wsl_common.sh
pkill -f "uvicorn app.main" 2>/dev/null || true
pkill -f "app.worker" 2>/dev/null || true
TMP="$(mktemp -d)"
echo "== Baixando a versao nova =="
fetch_zip "$TMP/app.zip"
python3 -m zipfile -e "$TMP/app.zip" "$TMP"
BACKUP="$HOME/pinto-app-anterior-$(date +%Y%m%d-%H%M)"
mv "$APP" "$BACKUP"
mv "$TMP/$ZIP_DIR" "$APP"
[ -d "$BACKUP/.venv" ] && mv "$BACKUP/.venv" "$APP/"
[ -d "$BACKUP/var" ] && mv "$BACKUP/var" "$APP/"
rm -rf "$TMP"
cd "$APP"
start_db
echo "== Atualizando bibliotecas e banco de dados =="
.venv/bin/pip install -r requirements.txt -q
cd backend
../.venv/bin/alembic upgrade head
../.venv/bin/python -m app.seed
cd ..
.venv/bin/python sample/generate_sample.py >/dev/null
echo ""
echo "ATUALIZADO! Seus projetos foram mantidos. Abra com: bash ~/pinto-app/scripts/wsl_abrir.sh"
echo "(versao anterior guardada em $BACKUP; pode apagar depois de conferir)"
