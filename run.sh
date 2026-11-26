#!/usr/bin/env bash
# Start the studio natively (macOS / Linux). First run creates a virtual environment.
set -e
cd "$(dirname "$0")"
PY=${PYTHON:-python3}
[ -d .venv ] || "$PY" -m venv .venv
. .venv/bin/activate
pip install -q -r requirements.txt
exec python launch.py --server.port "${PORT:-8501}"
