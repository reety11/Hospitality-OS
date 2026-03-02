from __future__ import annotations

from datetime import date

from ingest.providers.opentable import OpenTableFixtureConnector


def test_opentable_fixture_parses() -> None:
    connector = OpenTableFixtureConnector()
    result = connector.fetch_reservations(
        site_id="site_1",
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 7),
        state=None,
    )

    assert result.records
    record = result.records[0]
    assert record["reservation_id"]
    assert record["booked_at"].startswith("2026-")
    assert record["scheduled_at"].startswith("2026-")
    assert record["party_size"] == 4
    assert record["status"] == "booked"
    assert record["guest"]["email"] == "guest@example.com"

