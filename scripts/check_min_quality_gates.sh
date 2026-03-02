#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

"$ROOT_DIR/scripts/check_hospo_os.sh"
"$ROOT_DIR/scripts/check_hospo_dash_ingest.sh"
