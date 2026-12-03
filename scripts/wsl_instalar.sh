#!/bin/bash
# Pinto Estimating - instalacao no Windows (dentro do Ubuntu/WSL). Rode uma vez.
set -e
cd "$(dirname "$0")/.."
. scripts/wsl_common.sh
echo "== 1/6 Instalando PostgreSQL e Python (vai pedir a senha do Ubuntu) =="
sudo apt-get update -y -qq
sudo apt-get install -y -qq postgresql python3-venv python3-pip >/dev/null
echo "== 2/6 Iniciando o banco de dados =="
start_db
echo "== 3/6 Criando o banco =="
sudo -u postgres psql -tc "SELECT 1 FROM pg_roles WHERE rolname='estim'" | grep -q 1 || \
  sudo -u postgres psql -qc "CREATE USER estim WITH PASSWORD 'estim' CREATEDB;"
for db in estimating estimating_test; do
  sudo -u postgres psql -tc "SELECT 1 FROM pg_database WHERE datname='$db'" | grep -q 1 || sudo -u postgres createdb -O estim "$db"
done
echo "== 4/6 Instalando as bibliotecas do app (alguns minutos) =="
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install --upgrade pip -q
.venv/bin/pip install -r requirements.txt -q
echo "== 5/6 Preparando tabelas e usuarios de demonstracao =="
cd backend
../.venv/bin/alembic upgrade head
../.venv/bin/python -m app.seed
cd ..
echo "== 6/6 Gerando arquivos de exemplo (ficticios) =="
.venv/bin/python sample/generate_sample.py >/dev/null
echo ""
echo "PRONTO! Para abrir o app:  bash ~/pinto-app/scripts/wsl_abrir.sh"
