from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

import pytest

from ingest.pubs.jobs import ingest_voa_ratinglist


@dataclass(frozen=True)
class _FakeSchemaField:
    name: str
    field_type: str


@dataclass(frozen=True)
class _FakeLoadJobConfig:
    source_format: str
    schema: list[_FakeSchemaField]
    skip_leading_rows: int
    write_disposition: str
    allow_quoted_newlines: bool
    field_delimiter: str


class _FakeSourceFormat:
    CSV = "CSV"


class _FakeWriteDisposition:
    WRITE_TRUNCATE = "WRITE_TRUNCATE"


class _FakeBigQueryModule:
    SchemaField = _FakeSchemaField
    LoadJobConfig = _FakeLoadJobConfig
    SourceFormat = _FakeSourceFormat
    WriteDisposition = _FakeWriteDisposition


class _FakeLoadJob:
    output_rows: int | None

    def __init__(self, *, output_rows: int) -> None:
        self.output_rows = output_rows
        self.result_called = False

    def result(self) -> None:
        self.result_called = True


class _FakeClient:
    def __init__(self) -> None:
        self.load_calls: list[dict[str, Any]] = []
        self.job = _FakeLoadJob(output_rows=123)

    def get_table(self, table_ref: str) -> object:
        return {"table_ref": table_ref}

    def query(self, query: str, *, location: str) -> _FakeLoadJob:
        del query, location
        return self.job

    def load_table_from_uri(
        self,
        source_uris: str | Sequence[str],
        destination: str,
        *,
        job_config: Any,
        location: str,
    ) -> _FakeLoadJob:
        self.load_calls.append(
            {
                "source_uris": source_uris,
                "destination": destination,
                "job_config": job_config,
                "location": location,
            }
        )
        return self.job


def test_build_load_job_config_has_expected_schema_mapping() -> None:
    job_config = ingest_voa_ratinglist.build_load_job_config(bigquery_module=_FakeBigQueryModule)

    assert [field.name for field in job_config.schema] == [
        "list_year",
        "billing_authority_code",
        "billing_authority_name",
        "assessment_reference",
        "hereditament_address",
        "postcode",
        "primary_description",
        "secondary_description",
        "rateable_value",
        "effective_date",
        "list_alteration_date",
    ]
    assert [field.field_type for field in job_config.schema] == [
        "STRING",
        "STRING",
        "STRING",
        "STRING",
        "STRING",
        "STRING",
        "STRING",
        "STRING",
        "INT64",
        "DATE",
        "DATE",
    ]
    assert job_config.source_format == "CSV"
    assert job_config.skip_leading_rows == 1
    assert job_config.write_disposition == "WRITE_TRUNCATE"


def test_ingest_voa_ratinglist_loads_csv_and_csv_gz_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ensure_calls: list[tuple[str, str]] = []

    def _fake_ensure_tables(client: object, dataset_id: str, bq_location: str) -> None:
        del client
        ensure_calls.append((dataset_id, bq_location))

    monkeypatch.setattr(ingest_voa_ratinglist, "ensure_pubs_tables", _fake_ensure_tables)

    client = _FakeClient()
    result = ingest_voa_ratinglist.ingest_voa_ratinglist(
        client=client,
        dataset_id="proj.raw",
        bq_location="EU",
        voa_gcs_uri="gs://bucket/voa_extracts",
        job_config={"configured": True},
    )

    assert ensure_calls == [("proj.raw", "EU")]
    assert result.source_uris == ("gs://bucket/voa_extracts/*.csv", "gs://bucket/voa_extracts/*.csv.gz")
    assert result.destination_table == "proj.raw.pubs_voa_ratinglist"
    assert result.loaded_rows == 123
    assert client.job.result_called is True
    assert len(client.load_calls) == 1
    assert client.load_calls[0]["location"] == "EU"


def test_run_from_env_requires_voa_gcs_uri() -> None:
    with pytest.raises(SystemExit, match="VOA_GCS_URI env var is required"):
        ingest_voa_ratinglist.run_from_env(
            environ={
                "BQ_PROJECT": "proj",
                "BQ_DATASET": "raw",
                "BQ_LOCATION": "EU",
            }
        )
