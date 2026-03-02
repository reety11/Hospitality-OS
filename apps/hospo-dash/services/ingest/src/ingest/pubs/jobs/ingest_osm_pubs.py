from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import os
from typing import Any, Callable, Mapping, Protocol, Sequence
from uuid import uuid4

from ingest.bq import read_bq_env
from ingest.pubs.bq_schema import ensure_pubs_tables
from ingest.pubs.osm_overpass import OVERPASS_ENDPOINT, OsmPubRecord, fetch_london_pubs
from ingest.pubs.osm_signals import derive_osm_status_signal


class _QueryJob(Protocol):
    def result(self) -> object: ...


class BigQueryClient(Protocol):
    def get_table(self, table_ref: str) -> object: ...

    def query(self, query: str, *, location: str) -> _QueryJob: ...

    def insert_rows_json(
        self,
        table: str,
        json_rows: Sequence[Mapping[str, Any]],
    ) -> Sequence[dict[str, Any]]: ...


OsmPubFetcher = Callable[[], list[OsmPubRecord]]

_REQUIRED_RAW_OSM_COLUMNS: tuple[tuple[str, str], ...] = (
    ("source_run_id", "STRING"),
    ("osm_type", "STRING"),
    ("osm_id", "INT64"),
    ("name", "STRING"),
    ("lat", "FLOAT64"),
    ("lon", "FLOAT64"),
    ("address", "JSON"),
    ("tags", "JSON"),
    ("source_record_id", "STRING"),
    ("source_payload", "JSON"),
    ("source_url", "STRING"),
)

_REQUIRED_SIGNALS_COLUMNS: tuple[tuple[str, str], ...] = (
    ("signal_confidence", "FLOAT64"),
    ("source", "STRING"),
    ("source_id", "STRING"),
)

_RAW_MERGE_COLUMNS: tuple[str, ...] = (
    "ingested_at",
    "source_run_id",
    "osm_type",
    "osm_id",
    "name",
    "lat",
    "lon",
    "address",
    "tags",
    "source_record_id",
    "source_payload",
    "source_url",
)

_SIGNALS_MERGE_COLUMNS: tuple[str, ...] = (
    "signal_id",
    "premises_id",
    "signal_type",
    "signal_value",
    "signal_confidence",
    "numeric_value",
    "signal_payload",
    "source",
    "source_id",
    "observed_at",
    "created_at",
)


@dataclass(frozen=True)
class OSMIngestResult:
    source_run_id: str
    fetched_records: int
    upserted_records: int


def _run_query(client: BigQueryClient, *, query: str, bq_location: str) -> None:
    client.query(query, location=bq_location).result()


def _utc_timestamp_string(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _ensure_raw_osm_columns(client: BigQueryClient, *, dataset_id: str, bq_location: str) -> None:
    table_ref = f"{dataset_id}.pubs_raw_osm"
    for column_name, column_type in _REQUIRED_RAW_OSM_COLUMNS:
        _run_query(
            client,
            query=(
                f"ALTER TABLE `{table_ref}` "
                f"ADD COLUMN IF NOT EXISTS {column_name} {column_type}"
            ),
            bq_location=bq_location,
        )


def _ensure_signals_columns(client: BigQueryClient, *, dataset_id: str, bq_location: str) -> None:
    table_ref = f"{dataset_id}.pubs_signals"
    for column_name, column_type in _REQUIRED_SIGNALS_COLUMNS:
        _run_query(
            client,
            query=(
                f"ALTER TABLE `{table_ref}` "
                f"ADD COLUMN IF NOT EXISTS {column_name} {column_type}"
            ),
            bq_location=bq_location,
        )


def _build_staging_table_ref(dataset_id: str, source_run_id: str) -> str:
    sanitized_run_id = source_run_id.replace("-", "_")
    return f"{dataset_id}.pubs_raw_osm_staging_{sanitized_run_id}"


def _build_signals_staging_table_ref(dataset_id: str, source_run_id: str) -> str:
    sanitized_run_id = source_run_id.replace("-", "_")
    return f"{dataset_id}.pubs_signals_staging_{sanitized_run_id}"


def _build_staging_rows(
    records: list[OsmPubRecord],
    *,
    source_run_id: str,
    ingested_at: datetime,
    source_url: str,
) -> list[dict[str, Any]]:
    ingested_at_value = _utc_timestamp_string(ingested_at)
    rows: list[dict[str, Any]] = []
    for record in records:
        osm_type = record["osm_type"]
        osm_id = record["osm_id"]
        rows.append(
            {
                "ingested_at": ingested_at_value,
                "source_run_id": source_run_id,
                "osm_type": osm_type,
                "osm_id": osm_id,
                "name": record["name"],
                "lat": record["lat"],
                "lon": record["lon"],
                "address": record["address"],
                "tags": record["tags"],
                "source_record_id": f"{osm_type}:{osm_id}",
                "source_payload": dict(record),
                "source_url": source_url,
            }
        )
    return rows


def _stage_rows(
    client: BigQueryClient,
    *,
    staging_table_ref: str,
    rows: list[dict[str, Any]],
) -> None:
    if not rows:
        return
    insert_errors = client.insert_rows_json(staging_table_ref, rows)
    if insert_errors:
        raise RuntimeError(f"BigQuery staging insert failed: {insert_errors}")


def _merge_staging_to_target(
    client: BigQueryClient,
    *,
    target_table_ref: str,
    staging_table_ref: str,
    bq_location: str,
) -> None:
    updates = ",\n      ".join(
        f"{column_name} = source.{column_name}" for column_name in _RAW_MERGE_COLUMNS
    )
    columns = ", ".join(_RAW_MERGE_COLUMNS)
    values = ", ".join(f"source.{column_name}" for column_name in _RAW_MERGE_COLUMNS)
    merge_query = f"""
MERGE `{target_table_ref}` AS target
USING `{staging_table_ref}` AS source
ON target.osm_type = source.osm_type AND target.osm_id = source.osm_id
WHEN MATCHED THEN
  UPDATE SET
      {updates}
WHEN NOT MATCHED THEN
  INSERT ({columns})
  VALUES ({values})
""".strip()
    _run_query(client, query=merge_query, bq_location=bq_location)


def _build_signal_rows(
    records: list[OsmPubRecord],
    *,
    source_run_id: str,
    observed_at: datetime,
) -> list[dict[str, Any]]:
    observed_at_value = _utc_timestamp_string(observed_at)
    rows: list[dict[str, Any]] = []
    for record in records:
        source_id = f"{record['osm_type']}:{record['osm_id']}"
        status, confidence = derive_osm_status_signal(record["tags"])
        rows.append(
            {
                "signal_id": f"osm_status:{source_id}",
                "premises_id": source_id,
                "signal_type": "osm_status",
                "signal_value": status,
                "signal_confidence": confidence,
                "numeric_value": None,
                "signal_payload": {
                    "source": "osm",
                    "source_id": source_id,
                    "source_run_id": source_run_id,
                    "tags": record["tags"],
                },
                "source": "osm",
                "source_id": source_id,
                "observed_at": observed_at_value,
                "created_at": observed_at_value,
            }
        )
    return rows


def _merge_signal_staging_to_target(
    client: BigQueryClient,
    *,
    target_table_ref: str,
    staging_table_ref: str,
    bq_location: str,
) -> None:
    updates = ",\n      ".join(
        f"{column_name} = source.{column_name}" for column_name in _SIGNALS_MERGE_COLUMNS
    )
    columns = ", ".join(_SIGNALS_MERGE_COLUMNS)
    values = ", ".join(f"source.{column_name}" for column_name in _SIGNALS_MERGE_COLUMNS)
    merge_query = f"""
MERGE `{target_table_ref}` AS target
USING `{staging_table_ref}` AS source
ON target.source = source.source
  AND target.source_id = source.source_id
  AND target.signal_type = source.signal_type
WHEN MATCHED THEN
  UPDATE SET
      {updates}
WHEN NOT MATCHED THEN
  INSERT ({columns})
  VALUES ({values})
""".strip()
    _run_query(client, query=merge_query, bq_location=bq_location)


def ingest_osm_pubs(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
    fetcher: OsmPubFetcher = fetch_london_pubs,
    source_url: str = OVERPASS_ENDPOINT,
    source_run_id: str | None = None,
    ingested_at: datetime | None = None,
) -> OSMIngestResult:
    ensure_pubs_tables(client, dataset_id=dataset_id, bq_location=bq_location)
    _ensure_raw_osm_columns(client, dataset_id=dataset_id, bq_location=bq_location)
    _ensure_signals_columns(client, dataset_id=dataset_id, bq_location=bq_location)

    records = fetcher()
    resolved_source_run_id = source_run_id or str(uuid4())
    resolved_ingested_at = ingested_at or datetime.now(timezone.utc)
    if not records:
        return OSMIngestResult(
            source_run_id=resolved_source_run_id,
            fetched_records=0,
            upserted_records=0,
        )

    target_table_ref = f"{dataset_id}.pubs_raw_osm"
    staging_table_ref = _build_staging_table_ref(dataset_id, resolved_source_run_id)
    _run_query(
        client,
        query=(
            f"CREATE TABLE `{staging_table_ref}` "
            f"AS SELECT * FROM `{target_table_ref}` WHERE FALSE"
        ),
        bq_location=bq_location,
    )

    try:
        staging_rows = _build_staging_rows(
            records,
            source_run_id=resolved_source_run_id,
            ingested_at=resolved_ingested_at,
            source_url=source_url,
        )
        _stage_rows(client, staging_table_ref=staging_table_ref, rows=staging_rows)
        _merge_staging_to_target(
            client,
            target_table_ref=target_table_ref,
            staging_table_ref=staging_table_ref,
            bq_location=bq_location,
        )
    finally:
        _run_query(
            client,
            query=f"DROP TABLE IF EXISTS `{staging_table_ref}`",
            bq_location=bq_location,
        )

    signals_target_table_ref = f"{dataset_id}.pubs_signals"
    signals_staging_table_ref = _build_signals_staging_table_ref(dataset_id, resolved_source_run_id)
    _run_query(
        client,
        query=(
            f"CREATE TABLE `{signals_staging_table_ref}` "
            f"AS SELECT * FROM `{signals_target_table_ref}` WHERE FALSE"
        ),
        bq_location=bq_location,
    )
    try:
        signal_rows = _build_signal_rows(
            records,
            source_run_id=resolved_source_run_id,
            observed_at=resolved_ingested_at,
        )
        _stage_rows(client, staging_table_ref=signals_staging_table_ref, rows=signal_rows)
        _merge_signal_staging_to_target(
            client,
            target_table_ref=signals_target_table_ref,
            staging_table_ref=signals_staging_table_ref,
            bq_location=bq_location,
        )
    finally:
        _run_query(
            client,
            query=f"DROP TABLE IF EXISTS `{signals_staging_table_ref}`",
            bq_location=bq_location,
        )

    return OSMIngestResult(
        source_run_id=resolved_source_run_id,
        fetched_records=len(records),
        upserted_records=len(records),
    )


def run_from_env(
    *,
    environ: Mapping[str, str] | None = None,
    fetcher: OsmPubFetcher = fetch_london_pubs,
    source_url: str = OVERPASS_ENDPOINT,
) -> OSMIngestResult:
    env = os.environ if environ is None else environ
    bq_location = env.get("BQ_LOCATION")
    if not bq_location:
        raise SystemExit("BQ_LOCATION env var is required")

    bq_env = read_bq_env(environ=dict(env))

    try:
        from google.cloud import bigquery  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise SystemExit(
            "google-cloud-bigquery is required for OSM ingest. "
            "Install it in your environment before running this job."
        ) from exc

    client: Any = bigquery.Client(project=bq_env.project_id)
    dataset_id = f"{bq_env.project_id}.{bq_env.dataset_id}"
    result = ingest_osm_pubs(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
        fetcher=fetcher,
        source_url=source_url,
    )
    print(
        "osm ingest complete",
        f"source_run_id={result.source_run_id}",
        f"fetched_records={result.fetched_records}",
        f"upserted_records={result.upserted_records}",
        f"dataset={dataset_id}",
        f"location={bq_location}",
    )
    return result


def main() -> None:
    run_from_env()


if __name__ == "__main__":  # pragma: no cover
    main()
