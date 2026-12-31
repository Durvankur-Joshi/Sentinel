#!/usr/bin/env bash
# Start command for Render (and any platform that sets $PORT).
#
# - Puts the SQLite DB and the three signing keys on the persistent disk
#   (default /var/data) so keys are created once and reused across deploys.
# - `python -m sentinel.keys init` creates missing keys and keeps existing ones.
# - Uvicorn runs as a single process (SQLite + local keys are not shared).
set -euo pipefail

DATA_DIR="${SENTINEL_DATA_DIR:-/var/data}"
export SENTINEL_DB="${SENTINEL_DB:-$DATA_DIR/sentinel.db}"
export SENTINEL_KEYS_DIR="${SENTINEL_KEYS_DIR:-$DATA_DIR/keys}"

mkdir -p "$(dirname "$SENTINEL_DB")" "$SENTINEL_KEYS_DIR"

# First boot creates issuer/signer/holder keys; later boots keep the existing keys.
python -m sentinel.keys init

exec uvicorn sentinel.app:app \
  --host 0.0.0.0 \
  --port "${PORT:-8000}" \
  --proxy-headers \
  --forwarded-allow-ips="*"
