from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import sys
import types
from typing import Any, Mapping, Sequence, cast

import pytest

from ingest.bq import BigQueryEnv
from ingest.pubs.jobs import ingest_planning_records
from ingest.pubs.planning.source_config import (
    CsvSourceOptions,
    JsonSourceOptions,
    PlanningColumnMapping,
    PlanningSourceConfig,
)

_FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "planning"
_CSV_FIXTURE_PATH = _FIXTURE_DIR / "planning_sample.csv"
_JSON_FIXTURE_PATH = _FIXTURE_DIR / "planning_sample.json"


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


class _FakeTransport:
    def __init__(self, responses: Mapping[str, str]) -> None:
        self._responses = dict(responses)

    def __call__(self, *, url: str, timeout_s: float) -> str:
        del timeout_s
        return self._responses[url]


def _build_csv_source(*, source_url: str) -> PlanningSourceConfig:
    return PlanningSourceConfig(
        source_id="london_datahub_csv",
        source_url=source_url,
        file_type="csv",
        column_mapping=PlanningColumnMapping(
            record_id="record_id",
            application_ref="application_ref",
            description="description",
            address="address",
            postcode="postcode",
            status="status",
            decision="decision",
            application_date="application_date",
        ),
        csv=CsvSourceOptions(delimiter=","),
        json=JsonSourceOptions(),
    )


def _build_json_source(*, source_url: str) -> PlanningSourceConfig:
    return PlanningSourceConfig(
        source_id="camden_json",
        source_url=source_url,
        file_type="json",
        column_mapping=PlanningColumnMapping(
            record_id="id",
            application_ref="reference",
            description="description",
            address="address",
            postcode="postcode",
            status="status",
            decision="decision",
            application_date="application_date",
        ),
        csv=CsvSourceOptions(delimiter=","),
        json=JsonSourceOptions(records_path="applications"),
    )


def test_ingest_planning_records_stages_and_merges_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ensure_calls: list[tuple[str, str]] = []

    def _fake_ensure_tables(client: object, dataset_id: str, bq_location: str) -> None:
        del client
        ensure_calls.append((dataset_id, bq_location))

    monkeypatch.setattr(ingest_planning_records, "ensure_pubs_tables", _fake_ensure_tables)

    csv_url = "https://example.org/london/planning.csv"
    json_url = "https://example.org/camden/planning.json"
    sources = [_build_csv_source(source_url=csv_url), _build_json_source(source_url=json_url)]
    transport = _FakeTransport(
        {
            csv_url: _CSV_FIXTURE_PATH.read_text(encoding="utf-8"),
            json_url: _JSON_FIXTURE_PATH.read_text(encoding="utf-8"),
        }
    )
    client = _FakeBigQueryClient()

    result = ingest_planning_records.ingest_planning_records(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        sources=sources,
        transport=transport,
        source_run_id="run-123",
        ingested_at=datetime(2026, 2, 24, 13, 0, tzinfo=timezone.utc),
    )

    assert ensure_calls == [("proj.raw", "EU")]
    assert result.source_run_id == "run-123"
    assert result.fetched_records == 4
    assert result.upserted_records == 4
    assert result.processed_source_ids == ("london_datahub_csv", "camden_json")

    assert len(client.insert_calls) == 1
    insert_call = client.insert_calls[0]
    assert insert_call.table == "proj.raw.pubs_raw_planning_staging_run_123"
    assert len(insert_call.rows) == 4

    rows_by_key = {
        (row["source_id"], row["source_record_id"]): row for row in insert_call.rows
    }
    csv_row = rows_by_key[("london_datahub_csv", "camden-1001")]
    assert csv_row["application_ref"] == "2026/00123/FUL"
    assert csv_row["application_description"] == "Change of use from public house to flats"
    assert csv_row["application_address"] == "10 Example Road"
    assert csv_row["postcode"] == "SW1A 1AA"
    assert csv_row["ingested_at"] == "2026-02-24T13:00:00Z"
    assert csv_row["source_payload"]["record_id"] == "camden-1001"

    json_row = rows_by_key[("camden_json", "json-9001")]
    assert json_row["application_ref"] == "2026/9001/FUL"
    assert json_row["application_status"] == "Validated"
    assert json_row["source_payload"]["id"] == "json-9001"

    all_queries = "\n\n".join(call.query for call in client.query_calls)
    assert (
        "ALTER TABLE `proj.raw.pubs_raw_planning` "
        "ADD COLUMN IF NOT EXISTS source_id STRING"
    ) in all_queries
    assert "CREATE TABLE `proj.raw.pubs_raw_planning_staging_run_123`" in all_queries
    assert "MERGE `proj.raw.pubs_raw_planning` AS target" in all_queries
    assert "ON target.source_id = source.source_id" in all_queries
    assert "target.source_record_id = source.source_record_id" in all_queries
    assert "DROP TABLE IF EXISTS `proj.raw.pubs_raw_planning_staging_run_123`" in all_queries
    assert {call.location for call in client.query_calls} == {"EU"}


def test_ingest_planning_records_returns_zero_when_sources_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ingest_planning_records, "ensure_pubs_tables", lambda *_args, **_kwargs: None)

    csv_url = "https://example.org/london/planning-empty.csv"
    source = _build_csv_source(source_url=csv_url)
    transport = _FakeTransport({csv_url: "record_id,description,address,postcode\n"})
    client = _FakeBigQueryClient()

    result = ingest_planning_records.ingest_planning_records(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        sources=[source],
        transport=transport,
        source_run_id="run-empty",
    )

    assert result.source_run_id == "run-empty"
    assert result.fetched_records == 0
    assert result.upserted_records == 0
    assert result.processed_source_ids == ("london_datahub_csv",)
    assert client.insert_calls == []
    assert all(
        "MERGE `proj.raw.pubs_raw_planning`" not in call.query
        for call in client.query_calls
    )


def test_ingest_planning_records_drops_staging_table_when_insert_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ingest_planning_records, "ensure_pubs_tables", lambda *_args, **_kwargs: None)

    csv_url = "https://example.org/london/planning.csv"
    source = _build_csv_source(source_url=csv_url)
    transport = _FakeTransport({csv_url: _CSV_FIXTURE_PATH.read_text(encoding="utf-8")})
    client = _FakeBigQueryClient(insert_errors=[{"index": 0, "errors": ["invalid row"]}])

    with pytest.raises(RuntimeError, match="BigQuery staging insert failed"):
        ingest_planning_records.ingest_planning_records(
            client=client,
            dataset_id="proj.raw",
            bq_location="EU",
            sources=[source],
            transport=transport,
            source_run_id="run-error",
        )

    assert any(
        "DROP TABLE IF EXISTS `proj.raw.pubs_raw_planning_staging_run_error`" in call.query
        for call in client.query_calls
    )


def test_run_from_env_supports_planning_sources_subset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _FakeBigQueryClient()

    class _FakeBigQueryModule:
        @staticmethod
        def Client(*, project: str) -> _FakeBigQueryClient:
            assert project == "proj"
            return client

    fake_cloud_module = types.ModuleType("google.cloud")
    cast(Any, fake_cloud_module).bigquery = _FakeBigQueryModule()
    fake_google_module = types.ModuleType("google")
    cast(Any, fake_google_module).cloud = fake_cloud_module

    monkeypatch.setitem(sys.modules, "google", fake_google_module)
    monkeypatch.setitem(sys.modules, "google.cloud", fake_cloud_module)

    captured: dict[str, Any] = {}

    def _fake_ingest(
        *,
        client: object,
        dataset_id: str,
        bq_location: str,
        source_ids: Sequence[str] | None,
        timeout_s: float,
    ) -> ingest_planning_records.PlanningIngestResult:
        captured["client"] = client
        captured["dataset_id"] = dataset_id
        captured["bq_location"] = bq_location
        captured["source_ids"] = tuple(source_ids or [])
        captured["timeout_s"] = timeout_s
        return ingest_planning_records.PlanningIngestResult(
            source_run_id="run-123",
            fetched_records=5,
            upserted_records=4,
            processed_source_ids=("london_datahub_csv",),
        )

    monkeypatch.setattr(ingest_planning_records, "ingest_planning_records", _fake_ingest)

    def _fake_read_bq_env(*, environ: dict[str, str] | None = None) -> BigQueryEnv:
        assert environ is not None
        return BigQueryEnv(project_id=environ["BQ_PROJECT"], dataset_id=environ["BQ_DATASET"])

    monkeypatch.setattr(ingest_planning_records, "read_bq_env", _fake_read_bq_env)

    result = ingest_planning_records.run_from_env(
        environ={
            "BQ_PROJECT": "proj",
            "BQ_DATASET": "raw",
            "BQ_LOCATION": "EU",
            "PLANNING_SOURCES": " london_datahub_csv,camden_json,london_datahub_csv ",
            "PLANNING_TIMEOUT_S": "15.5",
        }
    )

    assert result.source_run_id == "run-123"
    assert captured == {
        "client": client,
        "dataset_id": "proj.raw",
        "bq_location": "EU",
        "source_ids": ("london_datahub_csv", "camden_json"),
        "timeout_s": 15.5,
    }
