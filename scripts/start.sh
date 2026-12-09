#!/usr/bin/env bash
# Starts the DocClass dashboard on http://127.0.0.1:8765 (Ctrl+C to stop).
set -euo pipefail
cd "$(dirname "$0")/.."
[ -x .venv/bin/python ] || { echo "Run ./scripts/install.sh first."; exit 1; }
exec .venv/bin/python -m docclass ui "$@"
