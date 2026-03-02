from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from ingest.pubs.licensing.csv_ingest import parse_csv_text
from ingest.pubs.licensing.normalize import normalize_licensing_rows
from ingest.pubs.licensing.source_config import load_licensing_sources

_FIXTURE_DIR = (
    Path(__file__).resolve().parent.parent
    / "src"
    / "ingest"
    / "pubs"
    / "licensing"
    / "fixtures"
)

_SEED_EXPECTATIONS = [
    (
        "camden",
        "camden_register_sample.csv",
        {
            "licensing_authority": "Camden",
            "premises_name": "The King's Arms",
            "address_full": "10 HIGH STREET, LONDON",
            "postcode": "NW1 2AB",
            "licence_holder_name": "King's Arms Ltd",
            "licence_status": "active",
            "licence_ref": "LIC-123",
        },
    ),
    (
        "ealing",
        "ealing_register_sample.csv",
        {
            "licensing_authority": "Ealing",
            "premises_name": "The Fox & Hound",
            "address_full": "12 MARKET LANE EALING LONDON",
            "postcode": "W5 2PJ",
            "licence_holder_name": "Fox and Hound Ltd",
            "licence_status": "active",
            "licence_ref": "EAL-456",
        },
    ),
    (
        "southwark",
        "southwark_register_sample.csv",
        {
            "licensing_authority": "Southwark",
            "premises_name": "The Rotherhithe Arms",
            "address_full": "1 DOCK STREET, LONDON",
            "postcode": "SE16 4AD",
            "licence_holder_name": "Rotherhithe Taverns Ltd",
            "licence_status": "active",
            "licence_ref": "SOU-901",
        },
    ),
]

@pytest.mark.parametrize(("source_id", "fixture_name", "expected"), _SEED_EXPECTATIONS)
def test_normalize_licensing_rows_from_fixture(
    source_id: str,
    fixture_name: str,
    expected: dict[str, str],
) -> None:
    source = next(source for source in load_licensing_sources() if source.source_id == source_id)
    rows = parse_csv_text((_FIXTURE_DIR / fixture_name).read_text(encoding="utf-8"))

    normalized = normalize_licensing_rows(
        source=source,
        rows=rows,
        source_run_id="run-001",
        ingested_at=datetime(2026, 2, 24, 12, 30, tzinfo=timezone.utc),
    )

    assert len(normalized) == 2
    assert normalized[0]["licensing_authority"] == expected["licensing_authority"]
    assert normalized[0]["premises_name"] == expected["premises_name"]
    assert normalized[0]["address_full"] == expected["address_full"]
    assert normalized[0]["postcode"] == expected["postcode"]
    assert normalized[0]["licence_holder_name"] == expected["licence_holder_name"]
    assert normalized[0]["licence_status"] == expected["licence_status"]
    assert normalized[0]["licence_ref"] == expected["licence_ref"]
    assert normalized[0]["source_url"] == source.source_url
    assert normalized[0]["ingested_at"] == "2026-02-24T12:30:00Z"
    assert normalized[0]["source_run_id"] == "run-001"

    assert normalized[1]["licence_ref"] is None
    assert normalized[1]["postcode"] != ""
    assert normalized[1]["licence_status"] != ""


def test_normalized_row_hash_is_stable() -> None:
    source = next(source for source in load_licensing_sources() if source.source_id == "camden")
    rows = parse_csv_text((_FIXTURE_DIR / "camden_register_sample.csv").read_text(encoding="utf-8"))

    first = normalize_licensing_rows(
        source=source,
        rows=rows[:1],
        source_run_id="run-a",
        ingested_at=datetime(2026, 2, 24, 12, 30, tzinfo=timezone.utc),
    )[0]
    second = normalize_licensing_rows(
        source=source,
        rows=rows[:1],
        source_run_id="run-b",
        ingested_at=datetime(2026, 2, 24, 13, 30, tzinfo=timezone.utc),
    )[0]

    assert len(first["row_hash"]) == 64
    assert first["row_hash"] == second["row_hash"]
