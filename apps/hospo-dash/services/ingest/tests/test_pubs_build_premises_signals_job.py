from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

import pytest

from ingest.pubs.jobs import build_premises_signals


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
    def __init__(
        self,
        *,
        query_rows_by_pattern: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
        insert_errors: Sequence[dict[str, Any]] | None = None,
    ) -> None:
        self.query_calls: list[_QueryCall] = []
        self.insert_calls: list[_InsertCall] = []
        self._query_rows_by_pattern = {
            pattern: list(rows)
            for pattern, rows in (query_rows_by_pattern or {}).items()
        }
        self._insert_errors = list(insert_errors or [])

    def get_table(self, table_ref: str) -> object:
        return {"table_ref": table_ref}

    def query(self, query: str, *, location: str) -> _FakeQueryJob:
        self.query_calls.append(_QueryCall(query=query, location=location))
        for pattern, rows in self._query_rows_by_pattern.items():
            if pattern in query:
                return _FakeQueryJob(rows)
        return _FakeQueryJob()

    def insert_rows_json(
        self,
        table: str,
        json_rows: Sequence[Mapping[str, Any]],
    ) -> Sequence[dict[str, Any]]:
        rows = [dict(row) for row in json_rows]
        self.insert_calls.append(_InsertCall(table=table, rows=rows))
        return self._insert_errors


def test_build_premises_signals_derives_and_marks_primary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ensure_calls: list[tuple[str, str]] = []

    def _fake_ensure_tables(client: object, dataset_id: str, bq_location: str) -> None:
        del client
        ensure_calls.append((dataset_id, bq_location))

    monkeypatch.setattr(build_premises_signals, "ensure_pubs_tables", _fake_ensure_tables)

    client = _FakeBigQueryClient(
        query_rows_by_pattern={
            "FROM `proj.raw.pubs_premises_sources`": [
                {"premises_id": "prem-1", "source_system": "osm", "source_record_id": "node:1"},
                {"premises_id": "prem-1", "source_system": "fhrs", "source_record_id": "100"},
                {"premises_id": "prem-1", "source_system": "licensing", "source_record_id": "LIC-100"},
                {"premises_id": "prem-1", "source_system": "licensing", "source_record_id": "LIC-101"},
                {"premises_id": "prem-2", "source_system": "licensing", "source_record_id": "LIC-200"},
                {"premises_id": "prem-2", "source_system": "licensing", "source_record_id": "LIC-201"},
                {"premises_id": "prem-3", "source_system": "osm", "source_record_id": "way:999"},
            ],
            "FROM `proj.raw.pubs_raw_osm`": [
                {
                    "source_record_id": "node:1",
                    "ingested_at": "2026-02-24T11:00:00Z",
                    "tags": {"amenity": "pub"},
                },
                {
                    "source_record_id": "node:unmapped",
                    "ingested_at": "2026-02-24T11:05:00Z",
                    "tags": {"disused:amenity": "pub"},
                },
            ],
            "FROM `proj.raw.pubs_raw_fhrs`": [
                {
                    "source_record_id": "100",
                    "rating_date": "2026-02-16",
                    "last_updated_date": "2026-02-20",
                    "ingested_at": "2026-02-24T12:00:00Z",
                    "source_payload": {"BusinessName": "The Crown"},
                },
                {
                    "source_record_id": "101",
                    "rating_date": "2026-02-12",
                    "last_updated_date": "2026-02-12",
                    "ingested_at": "2026-02-24T12:00:00Z",
                    "source_payload": {},
                },
            ],
            "FROM `proj.raw.pubs_raw_licences`": [
                {
                    "source_record_id": "LIC-100",
                    "licence_status": "Active",
                    "last_updated": "2026-02-15",
                    "ingested_at": "2026-02-24T09:00:00Z",
                    "raw_row_json": {"licence_ref": "LIC-100"},
                },
                {
                    "source_record_id": "LIC-101",
                    "licence_status": "Revoked",
                    "last_updated": "2026-02-18",
                    "ingested_at": "2026-02-24T09:10:00Z",
                    "raw_row_json": {"licence_ref": "LIC-101"},
                },
                {
                    "source_record_id": "LIC-200",
                    "licence_status": "Active",
                    "last_updated": "2026-02-10",
                    "ingested_at": "2026-02-24T09:20:00Z",
                    "raw_row_json": {"licence_ref": "LIC-200"},
                },
                {
                    "source_record_id": "LIC-201",
                    "licence_status": "Pending",
                    "last_updated": "2026-02-19",
                    "ingested_at": "2026-02-24T09:30:00Z",
                    "raw_row_json": {"licence_ref": "LIC-201"},
                },
            ],
        }
    )

    result = build_premises_signals.build_premises_signals(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        source_run_id="run-123",
        observed_at=datetime(2026, 2, 24, 14, 0, tzinfo=timezone.utc),
    )

    assert ensure_calls == [("proj.raw", "EU")]
    assert result.source_run_id == "run-123"
    assert result.premises_links == 7
    assert result.signal_rows_upserted == 7

    assert len(client.insert_calls) == 1
    insert_call = client.insert_calls[0]
    assert insert_call.table == "proj.raw.pubs_signals_staging_run_123"

    signals_by_key = {
        (row["premises_id"], row["signal_type"], row["source_id"]): row
        for row in insert_call.rows
    }
    assert signals_by_key[("prem-1", "osm_status", "node:1")]["signal_value"] == "open"
    assert signals_by_key[("prem-1", "osm_status", "node:1")]["signal_confidence"] == pytest.approx(
        0.7
    )
    assert signals_by_key[("prem-1", "osm_status", "node:1")]["is_primary"] is True

    assert signals_by_key[("prem-1", "fhrs_last_seen_date", "100")]["signal_value"] == "2026-02-20"
    assert signals_by_key[("prem-1", "fhrs_last_seen_date", "100")]["is_primary"] is True
    assert signals_by_key[("prem-1", "fhrs_rating_date", "100")]["signal_value"] == "2026-02-16"

    assert signals_by_key[("prem-1", "licence_status", "LIC-100")]["signal_value"] == "active"
    assert signals_by_key[("prem-1", "licence_status", "LIC-100")]["is_primary"] is False
    assert signals_by_key[("prem-1", "licence_status", "LIC-101")]["signal_value"] == "closed"
    assert signals_by_key[("prem-1", "licence_status", "LIC-101")]["is_primary"] is True

    assert signals_by_key[("prem-2", "licence_status", "LIC-200")]["is_primary"] is True
    assert signals_by_key[("prem-2", "licence_status", "LIC-201")]["is_primary"] is False

    required_fields = {
        "premises_id",
        "signal_type",
        "signal_value",
        "signal_confidence",
        "source",
        "source_id",
        "observed_at",
        "is_primary",
    }
    assert all(required_fields.issubset(set(row)) for row in insert_call.rows)

    all_queries = "\n\n".join(call.query for call in client.query_calls)
    assert "ALTER TABLE `proj.raw.pubs_signals` ADD COLUMN IF NOT EXISTS is_primary BOOL" in all_queries
    assert "CREATE TABLE `proj.raw.pubs_signals_staging_run_123`" in all_queries
    assert "MERGE `proj.raw.pubs_signals` AS target" in all_queries
    assert "ON target.premises_id = source.premises_id" in all_queries
    assert "AND target.source = source.source" in all_queries
    assert "AND target.source_id = source.source_id" in all_queries
    assert "AND target.signal_type = source.signal_type" in all_queries
    assert "DROP TABLE IF EXISTS `proj.raw.pubs_signals_staging_run_123`" in all_queries
    assert {call.location for call in client.query_calls} == {"EU"}


def test_build_premises_signals_returns_zero_when_no_links(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(build_premises_signals, "ensure_pubs_tables", lambda *_args, **_kwargs: None)
    client = _FakeBigQueryClient(
        query_rows_by_pattern={
            "FROM `proj.raw.pubs_premises_sources`": [],
        }
    )

    result = build_premises_signals.build_premises_signals(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        source_run_id="run-empty",
    )

    assert result.source_run_id == "run-empty"
    assert result.premises_links == 0
    assert result.signal_rows_upserted == 0
    assert client.insert_calls == []
    assert all("MERGE `proj.raw.pubs_signals`" not in call.query for call in client.query_calls)


def test_build_premises_signals_drops_staging_table_when_insert_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(build_premises_signals, "ensure_pubs_tables", lambda *_args, **_kwargs: None)
    client = _FakeBigQueryClient(
        query_rows_by_pattern={
            "FROM `proj.raw.pubs_premises_sources`": [
                {
                    "premises_id": "prem-1",
                    "source_system": "osm",
                    "source_record_id": "node:1",
                }
            ],
            "FROM `proj.raw.pubs_raw_osm`": [
                {
                    "source_record_id": "node:1",
                    "ingested_at": "2026-02-24T11:00:00Z",
                    "tags": {"amenity": "pub"},
                }
            ],
            "FROM `proj.raw.pubs_raw_fhrs`": [],
            "FROM `proj.raw.pubs_raw_licences`": [],
        },
        insert_errors=[{"index": 0, "errors": ["invalid row"]}],
    )

    with pytest.raises(RuntimeError, match="BigQuery staging insert failed"):
        build_premises_signals.build_premises_signals(
            client=client,
            dataset_id="proj.raw",
            bq_location="EU",
            source_run_id="run-error",
        )

    assert any(
        "DROP TABLE IF EXISTS `proj.raw.pubs_signals_staging_run_error`" in call.query
        for call in client.query_calls
    )
