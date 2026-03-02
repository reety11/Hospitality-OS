from __future__ import annotations

import os
from pathlib import Path

CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
os.environ.setdefault("HOSPO_CONFIG_DIR", str(CONFIG_DIR))
