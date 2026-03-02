#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

PYTHON_BIN="${PYTHON_BIN:-python3.12}"

VENV_OS="$ROOT_DIR/.venv-hospo-os"
VENV_DASH="$ROOT_DIR/.venv-hospo-dash"

err() {
  echo "ERROR: $*" >&2
}

note() {
  echo "[bootstrap] $*"
}

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  err "Required Python not found: $PYTHON_BIN"
  err "Install Python 3.12 (e.g. 'brew install python@3.12') or set PYTHON_BIN to a compatible interpreter."
  exit 1
fi

note "Using Python: $($PYTHON_BIN --version) ($(command -v "$PYTHON_BIN"))"

create_venv() {
  local venv_dir="$1"

  if [ ! -d "$venv_dir" ]; then
    note "Creating venv: $venv_dir"
    "$PYTHON_BIN" -m venv "$venv_dir"
  else
    note "Venv already exists: $venv_dir"
  fi

  "$venv_dir/bin/python" -m pip install --upgrade pip setuptools wheel >/dev/null
}

bootstrap_hospo_os() {
  note "Bootstrapping Hospo-OS venv"
  create_venv "$VENV_OS"

  note "Installing Hospo-OS dev tools (requirements-dev.txt)"
  "$VENV_OS/bin/python" -m pip install -r "$ROOT_DIR/requirements-dev.txt" >/dev/null

  note "Installing Hospo-OS package (editable)"
  "$VENV_OS/bin/python" -m pip install -e "$ROOT_DIR" >/dev/null

  note "Hospo-OS bootstrap complete"
}

bootstrap_hospo_dash() {
  note "Bootstrapping Hospo-dash venv"
  create_venv "$VENV_DASH"

  note "Installing Hospo-dash Python deps (apps/hospo-dash/requirements-dev.txt)"
  "$VENV_DASH/bin/python" -m pip install -r "$ROOT_DIR/apps/hospo-dash/requirements-dev.txt" >/dev/null

  note "Hospo-dash bootstrap complete (Python)"
  note "Optional: run 'cd apps/hospo-dash/apps/web && npm ci' to install web deps"
}

bootstrap_hospo_os
bootstrap_hospo_dash

note "Done. Next:" 
note "  ./scripts/check_min_quality_gates.sh"
