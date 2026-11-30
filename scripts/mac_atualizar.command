#!/bin/bash
# Pinto Estimating - atualiza para uma versao nova baixada do GitHub,
# mantendo os seus dados (banco de dados, arquivos enviados) e a instalacao.
# Rode a partir da pasta NOVA que voce acabou de descompactar.
set -e
NEW="$(cd "$(dirname "$0")/.." && pwd)"
OLD="$HOME/Downloads/pinto-app"
if [ "$NEW" = "$OLD" ]; then
  echo "Rode este arquivo a partir da pasta NOVA (a que voce acabou de baixar), nao da pinto-app."
  exit 1
fi
[ -d "$OLD" ] || { echo "Nao encontrei $OLD. Use o mac_instalar.command em vez deste."; exit 1; }
for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do [ -x "$b" ] && eval "$($b shellenv)"; done
echo "== Fechando o app se estiver aberto =="
pkill -f "uvicorn app.main" 2>/dev/null || true
pkill -f "app.worker" 2>/dev/null || true
BACKUP="$HOME/Downloads/pinto-app-anterior-$(date +%Y%m%d-%H%M)"
echo "== Guardando a versao anterior em $BACKUP =="
mv "$OLD" "$BACKUP"
mv "$NEW" "$OLD"
[ -d "$BACKUP/.venv" ] && mv "$BACKUP/.venv" "$OLD/"
[ -d "$BACKUP/var" ] && mv "$BACKUP/var" "$OLD/"
cd "$OLD"
echo "== Atualizando bibliotecas e banco de dados =="
brew services start postgresql@16 >/dev/null 2>&1 || true
PG="$(brew --prefix postgresql@16)/bin"
for i in $(seq 1 20); do "$PG/pg_isready" -q && break; sleep 1; done
.venv/bin/pip install -r requirements.txt -q
cd backend
../.venv/bin/alembic upgrade head
../.venv/bin/python -m app.seed
cd ..
.venv/bin/python sample/generate_sample.py >/dev/null
echo ""
echo "ATUALIZADO! Seus projetos foram mantidos. Para abrir: bash scripts/mac_abrir.command"
echo "(A versao anterior ficou guardada em $BACKUP; pode apagar depois que conferir.)"
