#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TF_DIR="$ROOT_DIR/infra/terraform"

if ! command -v terraform >/dev/null 2>&1; then
  echo "terraform not installed; skipping infra validation."
  exit 0
fi

if [ ! -d "$TF_DIR" ]; then
  echo "terraform directory not found at $TF_DIR"
  exit 1
fi

(
  cd "$TF_DIR"
  terraform fmt -check
  terraform init -backend=false -input=false
  terraform validate
)
