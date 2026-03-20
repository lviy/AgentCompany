#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
HOST="${AGENTCOMPANY_HOST:-127.0.0.1}"
PORT="${AGENTCOMPANY_PORT:-8765}"
INTERVAL="${AGENTCOMPANY_ISSUE_INTERVAL_SECONDS:-900}"
PYTHON_BIN="${AGENTCOMPANY_PYTHON_BIN:-python3}"

if [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then
  PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
fi

if [[ -f "$ROOT_DIR/.env" ]]; then
  # shellcheck disable=SC1091
  source "$ROOT_DIR/.env"
fi

cd "$ROOT_DIR"
exec "$PYTHON_BIN" app.py \
  --host "$HOST" \
  --port "$PORT" \
  --enable-issue-bot-scheduler \
  --issue-bot-interval-seconds "$INTERVAL"
