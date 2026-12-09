#!/usr/bin/env bash
# Installs DocClass: creates .venv, installs dependencies, creates .env.
set -euo pipefail
cd "$(dirname "$0")/.."

command -v python3 >/dev/null || { echo "Python 3.10+ is required."; exit 1; }
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || { echo "Python 3.10+ is required."; exit 1; }

[ -d .venv ] || python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip --quiet
.venv/bin/python -m pip install -r requirements.txt --quiet
.venv/bin/python -m pip install -e . --no-deps --quiet

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env - edit it to choose your model (see DEPLOY.md, step 3)."
fi
echo "DocClass is installed. Start it with: ./scripts/start.sh"
