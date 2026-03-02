from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from ingest.pubs.fhrs_signals import derive_fhrs_date_signals

_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "fhrs"


def _fixture_records(name: str) -> list[dict[str, Any]]:
    fixture = (_FIXTURES_DIR / name).read_text(encoding="utf-8")
    payload = json.loads(fixture)
    if not isinstance(payload, list):
        raise AssertionError("expected fixture to contain a list")
    records = [record for record in payload if isinstance(record, dict)]
    return [dict(record) for record in records]


def test_derive_fhrs_date_signals_from_fixture_records() -> None:
    records = _fixture_records("signals_sample.json")
    observed_at = datetime(2026, 2, 24, 11, 30, tzinfo=timezone.utc)

    signals = [derive_fhrs_date_signals(record, observed_at=observed_at) for record in records]

    assert [signal[:2] for signal in signals[0]] == [
        ("fhrs_last_seen_date", "2026-01-20"),
        ("fhrs_rating_date", "2026-01-15"),
    ]
    assert [signal[:2] for signal in signals[1]] == [("fhrs_last_seen_date", "2026-01-21")]
    assert [signal[:2] for signal in signals[2]] == [
        ("fhrs_last_seen_date", "2026-02-24"),
        ("fhrs_rating_date", "2025-12-30"),
    ]

    assert signals[0][0][2] == pytest.approx(0.9)
    assert signals[0][1][2] == pytest.approx(0.85)
    assert signals[1][0][2] == pytest.approx(0.9)
    assert signals[2][0][2] == pytest.approx(0.6)
    assert signals[2][1][2] == pytest.approx(0.85)
