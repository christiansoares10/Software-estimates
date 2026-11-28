#!/usr/bin/env bash
# One-time local setup: Python deps, PostgreSQL databases, migrations, seed data, fictional sample files.
set -euo pipefail
cd "$(dirname "$0")/.."
pip install -r requirements.txt
DB_USER=${DB_USER:-estim}; DB_PASS=${DB_PASS:-estim}
if command -v psql >/dev/null; then
  (service postgresql start 2>/dev/null || pg_ctlcluster 16 main start 2>/dev/null || true)
  sudo_pg() { if [ "$(id -u)" = 0 ]; then su postgres -c "$1"; else sudo -u postgres bash -c "$1"; fi; }
  sudo_pg "psql -tc \"SELECT 1 FROM pg_roles WHERE rolname='$DB_USER'\" | grep -q 1 || psql -c \"CREATE USER $DB_USER WITH PASSWORD '$DB_PASS' CREATEDB;\""
  for db in estimating estimating_test; do
    sudo_pg "psql -tc \"SELECT 1 FROM pg_database WHERE datname='$db'\" | grep -q 1 || createdb -O $DB_USER $db"
  done
fi
cd backend
alembic upgrade head
python -m app.seed
cd ..
python sample/generate_sample.py
echo "Setup complete. Start with: scripts/dev.sh"
