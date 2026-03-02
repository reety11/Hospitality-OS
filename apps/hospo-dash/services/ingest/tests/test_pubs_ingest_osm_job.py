from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

import pytest

from ingest.pubs.jobs import ingest_osm_pubs
from ingest.pubs.osm_overpass import OsmPubRecord


class _FakeQueryJob:
    def result(self) -> None:
        return None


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

    def query(self, query: str, *, location: str) -> _FakeQueryJob:
        self.query_calls.append(_QueryCall(query=query, location=location))
        return _FakeQueryJob()

    def get_table(self, table_ref: str) -> object:
        return {"table_ref": table_ref}

    def insert_rows_json(
        self,
        table: str,
        json_rows: Sequence[Mapping[str, Any]],
    ) -> Sequence[dict[str, Any]]:
        rows = [dict(row) for row in json_rows]
        self.insert_calls.append(_InsertCall(table=table, rows=rows))
        return self._insert_errors


def _sample_records() -> list[OsmPubRecord]:
    return [
        {
            "osm_type": "node",
            "osm_id": 1001,
            "name": "The North Star",
            "lat": 51.5001,
            "lon": -0.1001,
            "address": {"addr:street": "Bishopsgate"},
            "tags": {"amenity": "pub", "name": "The North Star"},
        },
        {
            "osm_type": "way",
            "osm_id": 2002,
            "name": None,
            "lat": 51.5102,
            "lon": -0.1202,
            "address": {},
            "tags": {"disused:amenity": "pub"},
        },
    ]


def test_ingest_osm_pubs_stages_and_merges_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    ensure_calls: list[tuple[str, str]] = []

    def _fake_ensure_tables(client: object, dataset_id: str, bq_location: str) -> None:
        del client
        ensure_calls.append((dataset_id, bq_location))

    monkeypatch.setattr(ingest_osm_pubs, "ensure_pubs_tables", _fake_ensure_tables)

    client = _FakeBigQueryClient()
    records = _sample_records()
    ingested_at = datetime(2026, 2, 24, 12, 0, tzinfo=timezone.utc)

    result = ingest_osm_pubs.ingest_osm_pubs(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        fetcher=lambda: records,
        source_run_id="run-123",
        ingested_at=ingested_at,
        source_url="https://overpass-api.de/api/interpreter",
    )

    assert ensure_calls == [("proj.raw", "EU")]
    assert result.source_run_id == "run-123"
    assert result.fetched_records == 2
    assert result.upserted_records == 2

    assert len(client.insert_calls) == 2
    raw_insert_call, signals_insert_call = client.insert_calls
    assert raw_insert_call.table == "proj.raw.pubs_raw_osm_staging_run_123"
    assert len(raw_insert_call.rows) == 2
    assert raw_insert_call.rows[0]["source_run_id"] == "run-123"
    assert raw_insert_call.rows[0]["source_record_id"] == "node:1001"
    assert raw_insert_call.rows[0]["ingested_at"] == "2026-02-24T12:00:00Z"
    assert raw_insert_call.rows[0]["source_payload"]["osm_id"] == 1001
    assert raw_insert_call.rows[1]["source_record_id"] == "way:2002"

    assert signals_insert_call.table == "proj.raw.pubs_signals_staging_run_123"
    assert len(signals_insert_call.rows) == 2
    assert signals_insert_call.rows[0]["signal_type"] == "osm_status"
    assert signals_insert_call.rows[0]["signal_value"] == "open"
    assert signals_insert_call.rows[0]["signal_confidence"] == pytest.approx(0.7)
    assert signals_insert_call.rows[0]["source"] == "osm"
    assert signals_insert_call.rows[0]["source_id"] == "node:1001"
    assert signals_insert_call.rows[0]["premises_id"] == "node:1001"
    assert signals_insert_call.rows[1]["signal_value"] == "disused"
    assert signals_insert_call.rows[1]["signal_confidence"] == pytest.approx(0.95)

    all_queries = "\n\n".join(call.query for call in client.query_calls)
    assert "CREATE TABLE `proj.raw.pubs_raw_osm_staging_run_123`" in all_queries
    assert "MERGE `proj.raw.pubs_raw_osm` AS target" in all_queries
    assert "ON target.osm_type = source.osm_type AND target.osm_id = source.osm_id" in all_queries
    assert "CREATE TABLE `proj.raw.pubs_signals_staging_run_123`" in all_queries
    assert "MERGE `proj.raw.pubs_signals` AS target" in all_queries
    assert "ON target.source = source.source" in all_queries
    assert "DROP TABLE IF EXISTS `proj.raw.pubs_raw_osm_staging_run_123`" in all_queries
    assert "DROP TABLE IF EXISTS `proj.raw.pubs_signals_staging_run_123`" in all_queries
    assert {call.location for call in client.query_calls} == {"EU"}


def test_ingest_osm_pubs_returns_zero_when_fetcher_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ingest_osm_pubs, "ensure_pubs_tables", lambda *_args, **_kwargs: None)

    client = _FakeBigQueryClient()

    result = ingest_osm_pubs.ingest_osm_pubs(
        client=client,
        dataset_id="proj.raw",
        bq_location="europe-west2",
        fetcher=lambda: [],
        source_run_id="run-empty",
    )

    assert result.source_run_id == "run-empty"
    assert result.fetched_records == 0
    assert result.upserted_records == 0
    assert client.insert_calls == []
    assert all("MERGE `proj.raw.pubs_raw_osm`" not in call.query for call in client.query_calls)


def test_ingest_osm_pubs_drops_staging_table_when_insert_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ingest_osm_pubs, "ensure_pubs_tables", lambda *_args, **_kwargs: None)
    client = _FakeBigQueryClient(insert_errors=[{"index": 0, "errors": ["invalid row"]}])

    with pytest.raises(RuntimeError, match="BigQuery staging insert failed"):
        ingest_osm_pubs.ingest_osm_pubs(
            client=client,
            dataset_id="proj.raw",
            bq_location="EU",
            fetcher=lambda: _sample_records()[:1],
            source_run_id="run-error",
        )

    assert any(
        "DROP TABLE IF EXISTS `proj.raw.pubs_raw_osm_staging_run_error`" in call.query
        for call in client.query_calls
    )
