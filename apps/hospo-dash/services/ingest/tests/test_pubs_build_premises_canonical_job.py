from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

import pytest

from ingest.pubs.jobs import build_premises_canonical
from ingest.pubs.matching.premises_matcher import SourcePremisesRecord


class _FakeQueryJob:
    def __init__(self, rows: Sequence[Mapping[str, Any]] | None = None) -> None:
        self._rows = list(rows or [])

    def result(self) -> list[Mapping[str, Any]]:
        return list(self._rows)


@dataclass(frozen=True)
class _QueryCall:
    query: str
    location: str


@dataclass(frozen=True)
class _InsertCall:
    table: str
    rows: list[dict[str, Any]]


class _FakeBigQueryClient:
    def __init__(self, *, insert_errors: Sequence[dict[str, Any]] | None = None) -> None:
        self.query_calls: list[_QueryCall] = []
        self.insert_calls: list[_InsertCall] = []
        self._insert_errors = list(insert_errors or [])

    def get_table(self, table_ref: str) -> object:
        return {"table_ref": table_ref}

    def query(self, query: str, *, location: str) -> _FakeQueryJob:
        self.query_calls.append(_QueryCall(query=query, location=location))
        return _FakeQueryJob()

    def insert_rows_json(
        self,
        table: str,
        json_rows: Sequence[Mapping[str, Any]],
    ) -> Sequence[dict[str, Any]]:
        rows = [dict(row) for row in json_rows]
        self.insert_calls.append(_InsertCall(table=table, rows=rows))
        return self._insert_errors


def test_build_premises_canonical_stages_and_merges_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    ensure_calls: list[tuple[str, str]] = []

    def _fake_ensure_tables(client: object, dataset_id: str, bq_location: str) -> None:
        del client
        ensure_calls.append((dataset_id, bq_location))

    monkeypatch.setattr(build_premises_canonical, "ensure_pubs_tables", _fake_ensure_tables)

    source_records: list[SourcePremisesRecord] = [
        {
            "source_system": "osm",
            "source_record_id": "node:101",
            "name": "The Crown",
            "address_full": "1 Crown Lane",
            "postcode": "SW1A 1AA",
            "lat": 51.5001,
            "lon": -0.1001,
            "borough": "Westminster",
            "status": "open",
            "last_seen_at": "2026-02-24T12:00:00Z",
            "source_payload": {"osm_id": 101},
        },
        {
            "source_system": "fhrs",
            "source_record_id": "9001",
            "name": "Crown Pub",
            "address_full": "1 Crown Lane",
            "postcode": "SW1A1AA",
            "lat": 51.5001,
            "lon": -0.1001,
            "borough": "Westminster",
            "status": "unknown",
            "last_seen_at": "2026-02-23T10:00:00Z",
            "source_payload": {"fhrs_id": 9001},
        },
        {
            "source_system": "licensing",
            "source_record_id": "LIC-1",
            "name": "The Crown Public House",
            "address_full": "1 Crown Lane",
            "postcode": "SW1A 1AA",
            "lat": None,
            "lon": None,
            "borough": "Westminster",
            "status": "active",
            "last_seen_at": "2026-02-22T09:00:00Z",
            "source_payload": {"licence_ref": "LIC-1"},
        },
    ]
    client = _FakeBigQueryClient()

    result = build_premises_canonical.build_premises_canonical(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        source_records=source_records,
        source_run_id="run-123",
        processed_at=datetime(2026, 2, 24, 13, 15, tzinfo=timezone.utc),
    )

    assert ensure_calls == [("proj.raw", "EU")]
    assert result.source_run_id == "run-123"
    assert result.source_records == 3
    assert result.premises_upserted == 1
    assert result.source_links_upserted == 3

    assert len(client.insert_calls) == 2
    premises_insert, source_links_insert = client.insert_calls
    assert premises_insert.table == "proj.raw.pubs_premises_staging_run_123"
    assert source_links_insert.table == "proj.raw.pubs_premises_sources_staging_run_123"
    assert len(premises_insert.rows) == 1
    assert len(source_links_insert.rows) == 3

    all_queries = "\n\n".join(call.query for call in client.query_calls)
    assert "CREATE TABLE `proj.raw.pubs_premises_staging_run_123`" in all_queries
    assert "MERGE `proj.raw.pubs_premises` AS target" in all_queries
    assert "ON target.premises_id = source.premises_id" in all_queries
    assert "CREATE TABLE `proj.raw.pubs_premises_sources_staging_run_123`" in all_queries
    assert "MERGE `proj.raw.pubs_premises_sources` AS target" in all_queries
    assert "AND target.source_system = source.source_system" in all_queries
    assert "AND target.source_record_id = source.source_record_id" in all_queries
    assert "DROP TABLE IF EXISTS `proj.raw.pubs_premises_staging_run_123`" in all_queries
    assert "DROP TABLE IF EXISTS `proj.raw.pubs_premises_sources_staging_run_123`" in all_queries
    assert {call.location for call in client.query_calls} == {"EU"}
