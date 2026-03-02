#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_OS="$ROOT_DIR/.venv-hospo-os"

if [ ! -x "$VENV_OS/bin/python" ]; then
  echo "ERROR: Hospo-OS venv not found at $VENV_OS" >&2
  echo "Run: ./scripts/bootstrap_combined.sh" >&2
  exit 1
fi

PY="$VENV_OS/bin/python"

cd "$ROOT_DIR"

echo "[hospo_os] pytest (targeted minimum gates)"
$PY -m pytest \
  hospo_os/tests/test_action_hub_telegram_inbound.py \
  hospo_os/tests/test_cadence_engine_shift_report_flow.py \
  hospo_os/tests/test_xero_backfill.py \
  hospo_os/tests/test_xero_incremental.py \
  hospo_os/tests/test_connectors_bq_contracts.py \
  -q
