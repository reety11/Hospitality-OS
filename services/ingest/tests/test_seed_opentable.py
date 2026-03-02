from __future__ import annotations

import json
from datetime import date

import pytest

from ingest.seed import seed_demo_data


def test_seed_opentable_dry_run_outputs_reservation_rows(capsys: pytest.CaptureFixture[str]) -> None:
    seed_demo_data(
        provider="opentable",
        site_id="site_001",
        start_date=date(2026, 1, 3),
        end_date=date(2026, 1, 3),
        dry_run=True,
    )

    out = capsys.readouterr().out.strip().splitlines()
    assert out

    planned = [json.loads(line) for line in out if line.startswith("{")]
    assert planned

    assert all(entry["table"] == "opentable_reservations" for entry in planned)
    assert all(entry["row"]["provider"] == "opentable" for entry in planned)
    assert all(entry["row"]["site_id"] == "site_001" for entry in planned)
    assert all(entry["row"]["ingestion_date"] == "2026-01-03" for entry in planned)
    assert any(entry["row"]["payload"]["reservation_id"] == "ot_res_0001" for entry in planned)

