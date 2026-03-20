#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
HOST="${AGENTCOMPANY_HOST:-${CODINGCOMPANY_HOST:-127.0.0.1}}"
PORT="${AGENTCOMPANY_PORT:-${CODINGCOMPANY_PORT:-8765}}"
PYTHON_BIN="${AGENTCOMPANY_PYTHON_BIN:-python3}"

if [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then
  PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
fi

cd "$ROOT_DIR"
exec "$PYTHON_BIN" app.py --host "$HOST" --port "$PORT"
