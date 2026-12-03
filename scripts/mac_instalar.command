#!/bin/bash
# Pinto Estimating - instalacao no macOS (rode uma vez).
set -e
cd "$(dirname "$0")/.."
echo "== 1/6 Verificando Homebrew =="
if ! command -v brew >/dev/null 2>&1; then
  for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do [ -x "$b" ] && eval "$($b shellenv)"; done
fi
if ! command -v brew >/dev/null 2>&1; then
  echo "Homebrew nao encontrado. Instale primeiro (veja o passo a passo) e rode este arquivo de novo."
  exit 1
fi
echo "== 2/6 Instalando Python e PostgreSQL (pode demorar alguns minutos) =="
brew install python@3.12 postgresql@16
PG="$(brew --prefix postgresql@16)/bin"
PY="$(brew --prefix python@3.12)/bin/python3.12"
echo "== 3/6 Iniciando o banco de dados =="
brew services start postgresql@16
for i in $(seq 1 20); do "$PG/pg_isready" -q && break; sleep 1; done
echo "== 4/6 Criando o banco =="
"$PG/psql" -d postgres -tc "SELECT 1 FROM pg_roles WHERE rolname='estim'" | grep -q 1 || \
  "$PG/psql" -d postgres -c "CREATE USER estim WITH PASSWORD 'estim' CREATEDB;"
for db in estimating estimating_test; do
  "$PG/psql" -d postgres -tc "SELECT 1 FROM pg_database WHERE datname='$db'" | grep -q 1 || "$PG/createdb" -O estim "$db"
done
echo "== 5/6 Instalando as bibliotecas do app =="
[ -d .venv ] || "$PY" -m venv .venv
.venv/bin/pip install --upgrade pip -q
.venv/bin/pip install -r requirements.txt -q
echo "== 6/6 Preparando tabelas, usuarios de demonstracao e arquivos de exemplo =="
cd backend
../.venv/bin/alembic upgrade head
../.venv/bin/python -m app.seed
cd ..
.venv/bin/python sample/generate_sample.py
echo ""
echo "PRONTO! Agora de dois cliques em scripts/mac_abrir.command para usar o app."
