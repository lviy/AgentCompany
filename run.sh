#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
HOST="${CODINGCOMPANY_HOST:-127.0.0.1}"
PORT="${CODINGCOMPANY_PORT:-8765}"
cd "$ROOT_DIR"
exec python3 app.py --host "$HOST" --port "$PORT"
