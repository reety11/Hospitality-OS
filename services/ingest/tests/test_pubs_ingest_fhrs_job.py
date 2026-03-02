from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

import pytest

from ingest.pubs.jobs import ingest_fhrs_pubs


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


@dataclass(frozen=True)
class _FHRSCall:
    local_authority_id: int
    business_type_id: int
    page_size: int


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


class _FakeFHRSClient:
    def __init__(self, responses_by_authority: Mapping[int, list[dict[str, Any]]]) -> None:
        self._responses_by_authority = responses_by_authority
        self.calls: list[_FHRSCall] = []

    def get_establishments(
        self,
        local_authority_id: int,
        business_type_id: int = 7843,
        page_size: int = 500,
    ) -> list[dict[str, Any]]:
        self.calls.append(
            _FHRSCall(
                local_authority_id=local_authority_id,
                business_type_id=business_type_id,
                page_size=page_size,
            )
        )
        return list(self._responses_by_authority.get(local_authority_id, []))


def test_ingest_fhrs_pubs_stages_and_merges_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    ensure_calls: list[tuple[str, str]] = []

    def _fake_ensure_tables(client: object, dataset_id: str, bq_location: str) -> None:
        del client
        ensure_calls.append((dataset_id, bq_location))

    monkeypatch.setattr(ingest_fhrs_pubs, "ensure_pubs_tables", _fake_ensure_tables)

    fhrs_client = _FakeFHRSClient(
        {
            88: [
                {
                    "FHRSID": 1001,
                    "BusinessName": "The First Arms",
                    "AddressLine1": "1 Street",
                    "AddressLine2": "London",
                    "PostCode": "EC1A 1AA",
                    "LocalAuthorityName": "Authority 88",
                    "BusinessType": "Pub/bar/nightclub",
                    "RatingValue": "5",
                    "RatingDate": "2026-01-15",
                    "LastUpdatedDate": "2026-01-20",
                    "geocode": {"latitude": "51.5001", "longitude": "-0.1001"},
                }
            ],
            89: [
                {
                    "FHRSID": "1002",
                    "BusinessName": "The Second Arms",
                    "AddressLine1": "2 Street",
                    "AddressLine2": "London",
                    "AddressLine3": "Marylebone",
                    "AddressLine4": "Westminster",
                    "PostCode": "W1U 1AA",
                    "LocalAuthorityName": "Authority 89",
                    "LocalAuthorityId": "89",
                    "BusinessType": "Pub/bar/nightclub",
                    "RatingValue": 4,
                    "RatingDate": "2026-01-16",
                    "LastUpdated": "2026-01-21T10:00:00",
                    "Latitude": 51.5102,
                    "Longitude": -0.1202,
                },
                {
                    "FHRSID": 1001,
                    "BusinessName": "The First Arms (Updated)",
                    "AddressLine1": "1 Street",
                    "AddressLine2": "London",
                    "PostCode": "EC1A 1AA",
                    "LocalAuthorityName": "Authority 89",
                    "BusinessType": "Pub/bar/nightclub",
                    "RatingValue": "AwaitingInspection",
                    "RatingDate": "2026-01-17",
                    "LastUpdatedDate": "2026-01-22",
                    "geocode": {"latitude": "51.5010", "longitude": "-0.1010"},
                },
            ],
        }
    )
    client = _FakeBigQueryClient()
    ingested_at = datetime(2026, 2, 24, 12, 30, tzinfo=timezone.utc)

    result = ingest_fhrs_pubs.ingest_fhrs_pubs(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        fhrs_client=fhrs_client,
        local_authority_ids=[88, 89],
        business_type_id=7843,
        page_size=250,
        source_run_id="run-123",
        ingested_at=ingested_at,
    )

    assert ensure_calls == [("proj.raw", "EU")]
    assert result.source_run_id == "run-123"
    assert result.fetched_records == 3
    assert result.upserted_records == 2
    assert fhrs_client.calls == [
        _FHRSCall(local_authority_id=88, business_type_id=7843, page_size=250),
        _FHRSCall(local_authority_id=89, business_type_id=7843, page_size=250),
    ]

    assert len(client.insert_calls) == 2
    raw_insert_call, signals_insert_call = client.insert_calls
    assert raw_insert_call.table == "proj.raw.pubs_raw_fhrs_staging_run_123"

    rows_by_id = {row["fhrs_id"]: row for row in raw_insert_call.rows}
    assert set(rows_by_id) == {1001, 1002}
    assert rows_by_id[1001]["name"] == "The First Arms (Updated)"
    assert rows_by_id[1001]["source_record_id"] == "1001"
    assert rows_by_id[1001]["local_authority_id"] == 89
    assert rows_by_id[1001]["lat"] == pytest.approx(51.5010)
    assert rows_by_id[1001]["lon"] == pytest.approx(-0.1010)
    assert rows_by_id[1001]["rating_value"] == "AwaitingInspection"
    assert rows_by_id[1001]["ingested_at"] == "2026-02-24T12:30:00Z"
    assert rows_by_id[1002]["local_authority_id"] == 89
    assert rows_by_id[1002]["lat"] == pytest.approx(51.5102)
    assert rows_by_id[1002]["lon"] == pytest.approx(-0.1202)
    assert rows_by_id[1002]["last_updated_date"] == "2026-01-21T10:00:00"
    assert rows_by_id[1002]["source_url"] == "https://api.ratings.food.gov.uk/establishments"

    assert signals_insert_call.table == "proj.raw.pubs_signals_staging_run_123"
    assert len(signals_insert_call.rows) == 4
    signals_by_key = {
        (row["source_id"], row["signal_type"]): row for row in signals_insert_call.rows
    }
    assert signals_by_key[("1001", "fhrs_last_seen_date")]["signal_value"] == "2026-01-22"
    assert signals_by_key[("1001", "fhrs_last_seen_date")]["signal_confidence"] == pytest.approx(0.9)
    assert signals_by_key[("1001", "fhrs_rating_date")]["signal_value"] == "2026-01-17"
    assert signals_by_key[("1002", "fhrs_last_seen_date")]["signal_value"] == "2026-01-21"
    assert signals_by_key[("1002", "fhrs_rating_date")]["signal_value"] == "2026-01-16"
    assert signals_by_key[("1001", "fhrs_last_seen_date")]["source"] == "fhrs"

    all_queries = "\n\n".join(call.query for call in client.query_calls)
    assert "ALTER TABLE `proj.raw.pubs_raw_fhrs` ADD COLUMN IF NOT EXISTS source_run_id STRING" in all_queries
    assert "ALTER TABLE `proj.raw.pubs_signals` ADD COLUMN IF NOT EXISTS signal_confidence FLOAT64" in all_queries
    assert "CREATE TABLE `proj.raw.pubs_raw_fhrs_staging_run_123`" in all_queries
    assert "MERGE `proj.raw.pubs_raw_fhrs` AS target" in all_queries
    assert "ON target.fhrs_id = source.fhrs_id" in all_queries
    assert "CREATE TABLE `proj.raw.pubs_signals_staging_run_123`" in all_queries
    assert "MERGE `proj.raw.pubs_signals` AS target" in all_queries
    assert "ON target.source = source.source" in all_queries
    assert "DROP TABLE IF EXISTS `proj.raw.pubs_raw_fhrs_staging_run_123`" in all_queries
    assert "DROP TABLE IF EXISTS `proj.raw.pubs_signals_staging_run_123`" in all_queries
    assert {call.location for call in client.query_calls} == {"EU"}


def test_ingest_fhrs_pubs_returns_zero_when_fetcher_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ingest_fhrs_pubs, "ensure_pubs_tables", lambda *_args, **_kwargs: None)
    client = _FakeBigQueryClient()
    fhrs_client = _FakeFHRSClient({88: []})

    result = ingest_fhrs_pubs.ingest_fhrs_pubs(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        fhrs_client=fhrs_client,
        local_authority_ids=[88],
        source_run_id="run-empty",
    )

    assert result.source_run_id == "run-empty"
    assert result.fetched_records == 0
    assert result.upserted_records == 0
    assert client.insert_calls == []
    assert all("MERGE `proj.raw.pubs_raw_fhrs`" not in call.query for call in client.query_calls)


def test_ingest_fhrs_pubs_drops_staging_table_when_insert_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ingest_fhrs_pubs, "ensure_pubs_tables", lambda *_args, **_kwargs: None)
    client = _FakeBigQueryClient(insert_errors=[{"index": 0, "errors": ["invalid row"]}])
    fhrs_client = _FakeFHRSClient(
        {
            88: [
                {
                    "FHRSID": 1001,
                    "BusinessName": "The First Arms",
                    "BusinessType": "Pub/bar/nightclub",
                }
            ]
        }
    )

    with pytest.raises(RuntimeError, match="BigQuery staging insert failed"):
        ingest_fhrs_pubs.ingest_fhrs_pubs(
            client=client,
            dataset_id="proj.raw",
            bq_location="EU",
            fhrs_client=fhrs_client,
            local_authority_ids=[88],
            source_run_id="run-error",
        )

    assert any(
        "DROP TABLE IF EXISTS `proj.raw.pubs_raw_fhrs_staging_run_error`" in call.query
        for call in client.query_calls
    )
