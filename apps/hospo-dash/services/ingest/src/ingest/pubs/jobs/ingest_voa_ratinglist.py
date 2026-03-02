from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Any, Mapping, Protocol, Sequence

from ingest.bq import read_bq_env
from ingest.pubs.bq_schema import ensure_pubs_tables

_VOA_SCHEMA_MAPPING: tuple[tuple[str, str], ...] = (
    ("list_year", "STRING"),
    ("billing_authority_code", "STRING"),
    ("billing_authority_name", "STRING"),
    ("assessment_reference", "STRING"),
    ("hereditament_address", "STRING"),
    ("postcode", "STRING"),
    ("primary_description", "STRING"),
    ("secondary_description", "STRING"),
    ("rateable_value", "INT64"),
    ("effective_date", "DATE"),
    ("list_alteration_date", "DATE"),
)


class _QueryJob(Protocol):
    def result(self) -> object: ...


class _LoadJob(Protocol):
    output_rows: int | None

    def result(self) -> object: ...


class BigQueryClient(Protocol):
    def get_table(self, table_ref: str) -> object: ...

    def query(self, query: str, *, location: str) -> _QueryJob: ...

    def load_table_from_uri(
        self,
        source_uris: str | Sequence[str],
        destination: str,
        *,
        job_config: Any,
        location: str,
    ) -> _LoadJob: ...


@dataclass(frozen=True)
class VOARatingListIngestResult:
    source_uris: tuple[str, ...]
    destination_table: str
    loaded_rows: int | None


def voa_schema_mapping() -> tuple[tuple[str, str], ...]:
    return _VOA_SCHEMA_MAPPING


def _build_source_uris(voa_gcs_uri: str) -> tuple[str, ...]:
    trimmed = voa_gcs_uri.strip()
    if not trimmed:
        raise ValueError("VOA_GCS_URI must not be empty")
    if not trimmed.startswith("gs://"):
        raise ValueError("VOA_GCS_URI must start with gs://")

    lowered = trimmed.lower()
    if "*" in trimmed or lowered.endswith(".csv") or lowered.endswith(".csv.gz"):
        return (trimmed,)

    prefix = trimmed.rstrip("/")
    return (f"{prefix}/*.csv", f"{prefix}/*.csv.gz")


def build_load_job_config(*, bigquery_module: Any) -> Any:
    schema = [
        bigquery_module.SchemaField(name=field_name, field_type=field_type)
        for field_name, field_type in _VOA_SCHEMA_MAPPING
    ]
    return bigquery_module.LoadJobConfig(
        source_format=bigquery_module.SourceFormat.CSV,
        schema=schema,
        skip_leading_rows=1,
        write_disposition=bigquery_module.WriteDisposition.WRITE_TRUNCATE,
        allow_quoted_newlines=True,
        field_delimiter=",",
    )


def ingest_voa_ratinglist(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
    voa_gcs_uri: str,
    job_config: Any,
) -> VOARatingListIngestResult:
    ensure_pubs_tables(client, dataset_id=dataset_id, bq_location=bq_location)

    source_uris = _build_source_uris(voa_gcs_uri)
    destination_table = f"{dataset_id}.pubs_voa_ratinglist"
    load_job = client.load_table_from_uri(
        source_uris=source_uris,
        destination=destination_table,
        job_config=job_config,
        location=bq_location,
    )
    load_job.result()

    loaded_rows: int | None = None
    output_rows = getattr(load_job, "output_rows", None)
    if isinstance(output_rows, int) and not isinstance(output_rows, bool):
        loaded_rows = output_rows

    return VOARatingListIngestResult(
        source_uris=source_uris,
        destination_table=destination_table,
        loaded_rows=loaded_rows,
    )


def run_from_env(*, environ: Mapping[str, str] | None = None) -> VOARatingListIngestResult:
    env = os.environ if environ is None else environ
    bq_location = env.get("BQ_LOCATION")
    if not bq_location:
        raise SystemExit("BQ_LOCATION env var is required")

    voa_gcs_uri = env.get("VOA_GCS_URI")
    if not voa_gcs_uri:
        raise SystemExit("VOA_GCS_URI env var is required")

    try:
        bq_env = read_bq_env(environ=dict(env))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    try:
        from google.cloud import bigquery  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise SystemExit(
            "google-cloud-bigquery is required for VOA ingest. "
            "Install it in your environment before running this job."
        ) from exc

    dataset_id = f"{bq_env.project_id}.{bq_env.dataset_id}"
    client: Any = bigquery.Client(project=bq_env.project_id)
    result = ingest_voa_ratinglist(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
        voa_gcs_uri=voa_gcs_uri,
        job_config=build_load_job_config(bigquery_module=bigquery),
    )
    print(
        "voa ratinglist ingest complete",
        f"destination={result.destination_table}",
        f"source_uris={','.join(result.source_uris)}",
        f"loaded_rows={result.loaded_rows if result.loaded_rows is not None else 'unknown'}",
        f"location={bq_location}",
    )
    return result


def main() -> None:
    run_from_env()


if __name__ == "__main__":  # pragma: no cover
    main()
