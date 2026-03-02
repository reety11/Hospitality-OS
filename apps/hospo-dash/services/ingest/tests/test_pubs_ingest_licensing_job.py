from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import sys
import types
from typing import Any, Mapping, Sequence, cast

import pytest

from ingest.bq import BigQueryEnv
from ingest.pubs.jobs import ingest_licensing_registers
from ingest.pubs.licensing.source_config import (
    CsvSourceOptions,
    LicensingColumnMapping,
    LicensingSourceConfig,
)

_FIXTURE_PATH = (
    Path(__file__).resolve().parent.parent
    / "src"
    / "ingest"
    / "pubs"
    / "licensing"
    / "fixtures"
    / "camden_register_sample.csv"
)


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
    def __init__(self, responses: Mapping[str, str], failures: Mapping[str, Exception] | None = None):
        self._responses = dict(responses)
        self._failures = dict(failures or {})

    def __call__(self, *, url: str, timeout_s: float) -> str:
        del timeout_s
        if url in self._failures:
            raise self._failures[url]
        return self._responses[url]


def _build_camden_source(*, source_url: str) -> LicensingSourceConfig:
    return LicensingSourceConfig(
        source_id="camden",
        licensing_authority="Camden",
        source_url=source_url,
        file_type="csv",
        column_mapping=LicensingColumnMapping(
            premises_name="Premises Name",
            address_lines=("Address Line 1", "Address Line 2", "Town"),
            postcode="Postcode",
            licence_holder_name="Licence Holder",
            licence_status="Licence Status",
            licence_ref="Licence Reference",
            last_updated="Last Updated",
        ),
        csv=CsvSourceOptions(delimiter=","),
        status_map={
            "granted": "active",
            "suspended": "suspended",
            "revoked": "revoked",
        },
    )


def _build_ealing_source(*, source_url: str) -> LicensingSourceConfig:
    return LicensingSourceConfig(
        source_id="ealing",
        licensing_authority="Ealing",
        source_url=source_url,
        file_type="csv",
        column_mapping=LicensingColumnMapping(
            premises_name="premises",
            address_full="address",
            postcode="postcode",
            licence_holder_name="holder_name",
            licence_status="status",
            licence_ref="licence_no",
            last_updated="updated_at",
        ),
        csv=CsvSourceOptions(delimiter=","),
        status_map={},
    )


def test_ingest_licensing_registers_stages_and_merges_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ensure_calls: list[tuple[str, str]] = []

    def _fake_ensure_tables(client: object, dataset_id: str, bq_location: str) -> None:
        del client
        ensure_calls.append((dataset_id, bq_location))

    monkeypatch.setattr(ingest_licensing_registers, "ensure_pubs_tables", _fake_ensure_tables)

    source_url = "https://example.org/camden/licensing.csv"
    sources = [_build_camden_source(source_url=source_url)]
    transport = _FakeTransport({source_url: _FIXTURE_PATH.read_text(encoding="utf-8")})
    client = _FakeBigQueryClient()

    result = ingest_licensing_registers.ingest_licensing_registers(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        sources=sources,
        transport=transport,
        source_run_id="run-123",
        ingested_at=datetime(2026, 2, 24, 12, 45, tzinfo=timezone.utc),
    )

    assert ensure_calls == [("proj.raw", "EU")]
    assert result.source_run_id == "run-123"
    assert result.fetched_records == 2
    assert result.upserted_records == 2
    assert result.processed_source_ids == ("camden",)
    assert result.failed_source_ids == ()

    assert len(client.insert_calls) == 1
    insert_call = client.insert_calls[0]
    assert insert_call.table == "proj.raw.pubs_raw_licences_staging_run_123"
    assert len(insert_call.rows) == 2
    assert insert_call.rows[0]["source_run_id"] == "run-123"
    assert insert_call.rows[0]["ingested_at"] == "2026-02-24T12:45:00Z"
    assert insert_call.rows[0]["licensing_authority"] == "Camden"
    assert insert_call.rows[0]["licence_status"] == "active"
    assert insert_call.rows[1]["licence_ref"] is None

    all_queries = "\n\n".join(call.query for call in client.query_calls)
    assert (
        "ALTER TABLE `proj.raw.pubs_raw_licences` "
        "ADD COLUMN IF NOT EXISTS licensing_authority STRING"
    ) in all_queries
    assert "CREATE TABLE `proj.raw.pubs_raw_licences_staging_run_123`" in all_queries
    assert "MERGE `proj.raw.pubs_raw_licences` AS target" in all_queries
    assert "ON target.licensing_authority = source.licensing_authority" in all_queries
    assert "source.licence_ref IS NOT NULL" in all_queries
    assert "target.row_hash = source.row_hash" in all_queries
    assert "DROP TABLE IF EXISTS `proj.raw.pubs_raw_licences_staging_run_123`" in all_queries
    assert {call.location for call in client.query_calls} == {"EU"}


def test_ingest_licensing_registers_continues_when_source_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        ingest_licensing_registers,
        "ensure_pubs_tables",
        lambda *_args, **_kwargs: None,
    )

    camden_url = "https://example.org/camden/licensing.csv"
    ealing_url = "https://example.org/ealing/licensing.csv"
    sources = [
        _build_camden_source(source_url=camden_url),
        _build_ealing_source(source_url=ealing_url),
    ]
    transport = _FakeTransport(
        {camden_url: _FIXTURE_PATH.read_text(encoding="utf-8")},
        failures={ealing_url: RuntimeError("network timeout")},
    )
    client = _FakeBigQueryClient()

    result = ingest_licensing_registers.ingest_licensing_registers(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        sources=sources,
        source_ids=["camden", "ealing"],
        transport=transport,
        source_run_id="run-resilient",
        strict=False,
    )

    assert result.fetched_records == 2
    assert result.upserted_records == 2
    assert result.processed_source_ids == ("camden",)
    assert result.failed_source_ids == ("ealing",)
    assert len(client.insert_calls) == 1
    assert client.insert_calls[0].table == "proj.raw.pubs_raw_licences_staging_run_resilient"


def test_ingest_licensing_registers_raises_when_strict_source_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        ingest_licensing_registers,
        "ensure_pubs_tables",
        lambda *_args, **_kwargs: None,
    )

    ealing_url = "https://example.org/ealing/licensing.csv"
    sources = [_build_ealing_source(source_url=ealing_url)]
    transport = _FakeTransport({}, failures={ealing_url: RuntimeError("boom")})
    client = _FakeBigQueryClient()

    with pytest.raises(RuntimeError, match="boom"):
        ingest_licensing_registers.ingest_licensing_registers(
            client=client,
            dataset_id="proj.raw",
            bq_location="EU",
            sources=sources,
            source_ids=["ealing"],
            transport=transport,
            strict=True,
        )

    assert client.insert_calls == []
    assert all("MERGE `proj.raw.pubs_raw_licences`" not in call.query for call in client.query_calls)


def test_run_from_env_supports_licensing_sources_subset(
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
        strict: bool,
    ) -> ingest_licensing_registers.LicensingIngestResult:
        captured["client"] = client
        captured["dataset_id"] = dataset_id
        captured["bq_location"] = bq_location
        captured["source_ids"] = tuple(source_ids or [])
        captured["timeout_s"] = timeout_s
        captured["strict"] = strict
        return ingest_licensing_registers.LicensingIngestResult(
            source_run_id="run-123",
            fetched_records=5,
            upserted_records=4,
            processed_source_ids=("camden", "ealing"),
            failed_source_ids=(),
        )

    monkeypatch.setattr(ingest_licensing_registers, "ingest_licensing_registers", _fake_ingest)

    def _fake_read_bq_env(*, environ: dict[str, str] | None = None) -> BigQueryEnv:
        assert environ is not None
        return BigQueryEnv(project_id=environ["BQ_PROJECT"], dataset_id=environ["BQ_DATASET"])

    monkeypatch.setattr(ingest_licensing_registers, "read_bq_env", _fake_read_bq_env)

    result = ingest_licensing_registers.run_from_env(
        environ={
            "BQ_PROJECT": "proj",
            "BQ_DATASET": "raw",
            "BQ_LOCATION": "EU",
            "LICENSING_SOURCES": " camden,ealing,camden ",
            "LICENSING_STRICT": "true",
            "LICENSING_TIMEOUT_S": "12.5",
        }
    )

    assert result.source_run_id == "run-123"
    assert captured == {
        "client": client,
        "dataset_id": "proj.raw",
        "bq_location": "EU",
        "source_ids": ("camden", "ealing"),
        "timeout_s": 12.5,
        "strict": True,
    }
