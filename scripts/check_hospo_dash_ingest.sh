#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DASH="$ROOT_DIR/.venv-hospo-dash"

if [ ! -x "$VENV_DASH/bin/python" ]; then
  echo "ERROR: Hospo-dash venv not found at $VENV_DASH" >&2
  echo "Run: ./scripts/bootstrap_combined.sh" >&2
  exit 1
fi

PY="$VENV_DASH/bin/python"

cd "$ROOT_DIR/apps/hospo-dash/services/ingest"

echo "[hospo_dash/ingest] pytest"
$PY -m pytest tests -q
