from __future__ import annotations

from datetime import date
from typing import Any

from ingest.seed import seed_demo_data


def test_seed_demo_data_dry_run_prints_rows(capsys: Any) -> None:
    seed_demo_data(
        provider="toast",
        site_id="demo-site",
        start_date=date.fromisoformat("2026-01-01"),
        end_date=date.fromisoformat("2026-01-01"),
        dry_run=True,
    )

    out = capsys.readouterr().out.strip().splitlines()
    assert out, "expected seed to print planned inserts"
    import json

    payload = json.loads(out[0])
    assert payload["table"] in ("toast_checks", "toast_line_items")
    assert "row" in payload
