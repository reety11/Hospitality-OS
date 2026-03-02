from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import os
from typing import Any, Iterable, Mapping, Protocol, Sequence, cast
from uuid import uuid4

from ingest.bq import read_bq_env
from ingest.pubs.bq_schema import ensure_pubs_tables
from ingest.pubs.matching.premises_matcher import (
    CanonicalPremisesRecord,
    PremisesSourceLink,
    SourcePremisesRecord,
    build_canonical_premises,
)

_REQUIRED_PREMISES_COLUMNS: tuple[tuple[str, str], ...] = (
    ("name", "STRING"),
    ("address_full", "STRING"),
    ("postcode", "STRING"),
    ("lat", "FLOAT64"),
    ("lon", "FLOAT64"),
    ("borough", "STRING"),
    ("status", "STRING"),
    ("last_seen_at", "TIMESTAMP"),
    ("created_at", "TIMESTAMP"),
    ("updated_at", "TIMESTAMP"),
)

_REQUIRED_PREMISES_SOURCES_COLUMNS: tuple[tuple[str, str], ...] = (
    ("source_name", "STRING"),
    ("source_payload", "JSON"),
    ("match_confidence", "FLOAT64"),
    ("match_method", "STRING"),
    ("observed_at", "TIMESTAMP"),
    ("created_at", "TIMESTAMP"),
)

_REQUIRED_RAW_OSM_COLUMNS: tuple[tuple[str, str], ...] = (
    ("ingested_at", "TIMESTAMP"),
    ("source_record_id", "STRING"),
    ("osm_type", "STRING"),
    ("osm_id", "INT64"),
    ("name", "STRING"),
    ("lat", "FLOAT64"),
    ("lon", "FLOAT64"),
    ("address", "JSON"),
    ("tags", "JSON"),
    ("source_payload", "JSON"),
)

_REQUIRED_RAW_FHRS_COLUMNS: tuple[tuple[str, str], ...] = (
    ("ingested_at", "TIMESTAMP"),
    ("source_record_id", "STRING"),
    ("fhrs_id", "INT64"),
    ("name", "STRING"),
    ("address_line_1", "STRING"),
    ("address_line_2", "STRING"),
    ("address_line_3", "STRING"),
    ("address_line_4", "STRING"),
    ("postcode", "STRING"),
    ("lat", "FLOAT64"),
    ("lon", "FLOAT64"),
    ("local_authority_name", "STRING"),
    ("last_updated_date", "STRING"),
    ("source_payload", "JSON"),
)

_REQUIRED_RAW_LICENSING_COLUMNS: tuple[tuple[str, str], ...] = (
    ("ingested_at", "TIMESTAMP"),
    ("licensing_authority", "STRING"),
    ("premises_name", "STRING"),
    ("address_full", "STRING"),
    ("postcode", "STRING"),
    ("licence_status", "STRING"),
    ("licence_ref", "STRING"),
    ("last_updated", "STRING"),
    ("row_hash", "STRING"),
    ("raw_row_json", "JSON"),
)

_PREMISES_UPDATE_COLUMNS: tuple[str, ...] = (
    "name",
    "address_full",
    "postcode",
    "lat",
    "lon",
    "borough",
    "status",
    "last_seen_at",
    "updated_at",
)

_PREMISES_INSERT_COLUMNS: tuple[str, ...] = (
    "premises_id",
    "name",
    "address_full",
    "postcode",
    "lat",
    "lon",
    "borough",
    "status",
    "last_seen_at",
    "created_at",
    "updated_at",
)

_PREMISES_SOURCES_UPDATE_COLUMNS: tuple[str, ...] = (
    "source_name",
    "source_payload",
    "match_confidence",
    "match_method",
    "observed_at",
)

_PREMISES_SOURCES_INSERT_COLUMNS: tuple[str, ...] = (
    "premises_id",
    "source_system",
    "source_record_id",
    "source_name",
    "source_payload",
    "match_confidence",
    "match_method",
    "observed_at",
    "created_at",
)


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


@dataclass(frozen=True)
class BuildPremisesCanonicalResult:
    source_run_id: str
    source_records: int
    premises_upserted: int
    source_links_upserted: int


def _run_query(client: BigQueryClient, *, query: str, bq_location: str) -> object:
    return client.query(query, location=bq_location).result()


def _ensure_columns(
    client: BigQueryClient,
    *,
    table_ref: str,
    columns: Sequence[tuple[str, str]],
    bq_location: str,
) -> None:
    for column_name, column_type in columns:
        _run_query(
            client,
            query=(
                f"ALTER TABLE `{table_ref}` "
                f"ADD COLUMN IF NOT EXISTS {column_name} {column_type}"
            ),
            bq_location=bq_location,
        )


def _build_premises_staging_table_ref(dataset_id: str, source_run_id: str) -> str:
    return f"{dataset_id}.pubs_premises_staging_{source_run_id.replace('-', '_')}"


def _build_premises_sources_staging_table_ref(dataset_id: str, source_run_id: str) -> str:
    return f"{dataset_id}.pubs_premises_sources_staging_{source_run_id.replace('-', '_')}"


def _row_to_dict(row: object) -> dict[str, Any]:
    if isinstance(row, Mapping):
        return {str(key): value for key, value in row.items()}
    items = getattr(row, "items", None)
    if callable(items):
        return {str(key): value for key, value in items()}
    raise TypeError(f"Unsupported query row type: {type(row)!r}")


def _fetch_query_rows(client: BigQueryClient, *, query: str, bq_location: str) -> list[dict[str, Any]]:
    result = _run_query(client, query=query, bq_location=bq_location)
    if result is None:
        return []
    rows: list[dict[str, Any]] = []
    for row in cast(Iterable[object], result):
        rows.append(_row_to_dict(row))
    return rows


def _coerce_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def _string_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _timestamp_string(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _normalize_last_seen(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _timestamp_string(value)
    text = str(value).strip()
    return text or None


def _mapping_or_none(value: Any) -> Mapping[str, Any] | None:
    if isinstance(value, Mapping):
        return cast(Mapping[str, Any], value)
    return None


def _load_osm_source_records(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> list[SourcePremisesRecord]:
    table_ref = f"{dataset_id}.pubs_raw_osm"
    query = f"""
SELECT
  'osm' AS source_system,
  COALESCE(source_record_id, CONCAT(CAST(osm_type AS STRING), ':', CAST(osm_id AS STRING)))
    AS source_record_id,
  name,
  NULLIF(
    TRIM(
      CONCAT(
        COALESCE(JSON_VALUE(address, '$."addr:housenumber"'), ''),
        ' ',
        COALESCE(JSON_VALUE(address, '$."addr:street"'), ''),
        ' ',
        COALESCE(JSON_VALUE(address, '$."addr:suburb"'), ''),
        ' ',
        COALESCE(JSON_VALUE(address, '$."addr:city"'), ''),
        ' ',
        COALESCE(JSON_VALUE(address, '$."addr:postcode"'), '')
      )
    ),
    ''
  ) AS address_full,
  NULLIF(JSON_VALUE(address, '$."addr:postcode"'), '') AS postcode,
  lat,
  lon,
  NULL AS borough,
  CASE
    WHEN LOWER(COALESCE(JSON_VALUE(tags, '$."disused:amenity"'), '')) = 'pub'
      OR LOWER(COALESCE(JSON_VALUE(tags, '$.disused'), '')) IN ('yes', 'true')
      OR LOWER(COALESCE(JSON_VALUE(tags, '$.abandoned'), '')) IN ('yes', 'true')
      THEN 'closed'
    WHEN LOWER(COALESCE(JSON_VALUE(tags, '$.amenity'), '')) = 'pub'
      THEN 'open'
    ELSE 'unknown'
  END AS status,
  ingested_at AS last_seen_at,
  source_payload
FROM `{table_ref}`
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY COALESCE(source_record_id, CONCAT(CAST(osm_type AS STRING), ':', CAST(osm_id AS STRING)))
  ORDER BY ingested_at DESC
) = 1
""".strip()
    rows = _fetch_query_rows(client, query=query, bq_location=bq_location)

    records: list[SourcePremisesRecord] = []
    for row in rows:
        source_record_id = _string_or_none(row.get("source_record_id"))
        if source_record_id is None:
            continue
        records.append(
            SourcePremisesRecord(
                source_system="osm",
                source_record_id=source_record_id,
                name=_string_or_none(row.get("name")),
                address_full=_string_or_none(row.get("address_full")),
                postcode=_string_or_none(row.get("postcode")),
                lat=_coerce_float(row.get("lat")),
                lon=_coerce_float(row.get("lon")),
                borough=None,
                status=_string_or_none(row.get("status")),
                last_seen_at=_normalize_last_seen(row.get("last_seen_at")),
                source_payload=_mapping_or_none(row.get("source_payload")),
            )
        )
    return records


def _load_fhrs_source_records(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> list[SourcePremisesRecord]:
    table_ref = f"{dataset_id}.pubs_raw_fhrs"
    query = f"""
SELECT
  'fhrs' AS source_system,
  COALESCE(CAST(fhrs_id AS STRING), source_record_id) AS source_record_id,
  name,
  NULLIF(
    TRIM(
      CONCAT(
        COALESCE(address_line_1, ''),
        ' ',
        COALESCE(address_line_2, ''),
        ' ',
        COALESCE(address_line_3, ''),
        ' ',
        COALESCE(address_line_4, ''),
        ' ',
        COALESCE(postcode, '')
      )
    ),
    ''
  ) AS address_full,
  postcode,
  lat,
  lon,
  local_authority_name AS borough,
  'unknown' AS status,
  COALESCE(
    SAFE.PARSE_TIMESTAMP('%Y-%m-%dT%H:%M:%E*S%Ez', last_updated_date),
    SAFE.PARSE_TIMESTAMP('%Y-%m-%dT%H:%M:%E*S', last_updated_date),
    TIMESTAMP(SAFE.PARSE_DATE('%Y-%m-%d', last_updated_date)),
    ingested_at
  ) AS last_seen_at,
  source_payload
FROM `{table_ref}`
WHERE COALESCE(CAST(fhrs_id AS STRING), source_record_id) IS NOT NULL
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY COALESCE(CAST(fhrs_id AS STRING), source_record_id)
  ORDER BY ingested_at DESC
) = 1
""".strip()
    rows = _fetch_query_rows(client, query=query, bq_location=bq_location)

    records: list[SourcePremisesRecord] = []
    for row in rows:
        source_record_id = _string_or_none(row.get("source_record_id"))
        if source_record_id is None:
            continue
        records.append(
            SourcePremisesRecord(
                source_system="fhrs",
                source_record_id=source_record_id,
                name=_string_or_none(row.get("name")),
                address_full=_string_or_none(row.get("address_full")),
                postcode=_string_or_none(row.get("postcode")),
                lat=_coerce_float(row.get("lat")),
                lon=_coerce_float(row.get("lon")),
                borough=_string_or_none(row.get("borough")),
                status=_string_or_none(row.get("status")),
                last_seen_at=_normalize_last_seen(row.get("last_seen_at")),
                source_payload=_mapping_or_none(row.get("source_payload")),
            )
        )
    return records


def _load_licensing_source_records(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> list[SourcePremisesRecord]:
    table_ref = f"{dataset_id}.pubs_raw_licences"
    query = f"""
SELECT
  'licensing' AS source_system,
  COALESCE(licence_ref, row_hash) AS source_record_id,
  premises_name AS name,
  address_full,
  postcode,
  NULL AS lat,
  NULL AS lon,
  licensing_authority AS borough,
  CASE
    WHEN LOWER(COALESCE(licence_status, '')) IN ('active', 'granted', 'approved', 'in force')
      THEN 'open'
    WHEN LOWER(COALESCE(licence_status, '')) IN ('revoked', 'surrendered', 'expired', 'suspended', 'closed')
      THEN 'closed'
    ELSE 'unknown'
  END AS status,
  COALESCE(
    SAFE.PARSE_TIMESTAMP('%Y-%m-%dT%H:%M:%E*S%Ez', last_updated),
    SAFE.PARSE_TIMESTAMP('%Y-%m-%dT%H:%M:%E*S', last_updated),
    TIMESTAMP(SAFE.PARSE_DATE('%Y-%m-%d', last_updated)),
    ingested_at
  ) AS last_seen_at,
  raw_row_json AS source_payload
FROM `{table_ref}`
WHERE COALESCE(licence_ref, row_hash) IS NOT NULL
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY COALESCE(licence_ref, row_hash)
  ORDER BY ingested_at DESC
) = 1
""".strip()
    rows = _fetch_query_rows(client, query=query, bq_location=bq_location)

    records: list[SourcePremisesRecord] = []
    for row in rows:
        source_record_id = _string_or_none(row.get("source_record_id"))
        if source_record_id is None:
            continue
        records.append(
            SourcePremisesRecord(
                source_system="licensing",
                source_record_id=source_record_id,
                name=_string_or_none(row.get("name")),
                address_full=_string_or_none(row.get("address_full")),
                postcode=_string_or_none(row.get("postcode")),
                lat=_coerce_float(row.get("lat")),
                lon=_coerce_float(row.get("lon")),
                borough=_string_or_none(row.get("borough")),
                status=_string_or_none(row.get("status")),
                last_seen_at=_normalize_last_seen(row.get("last_seen_at")),
                source_payload=_mapping_or_none(row.get("source_payload")),
            )
        )
    return records


def _load_source_records(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> list[SourcePremisesRecord]:
    records: list[SourcePremisesRecord] = []
    records.extend(_load_osm_source_records(client=client, dataset_id=dataset_id, bq_location=bq_location))
    records.extend(_load_fhrs_source_records(client=client, dataset_id=dataset_id, bq_location=bq_location))
    records.extend(
        _load_licensing_source_records(client=client, dataset_id=dataset_id, bq_location=bq_location)
    )
    return records


def _build_premises_rows(
    rows: Sequence[CanonicalPremisesRecord],
    *,
    processed_at: datetime,
) -> list[dict[str, Any]]:
    processed_at_value = _timestamp_string(processed_at)
    return [
        {
            "premises_id": row.premises_id,
            "name": row.name,
            "address_full": row.address_full,
            "postcode": row.postcode,
            "lat": row.lat,
            "lon": row.lon,
            "borough": row.borough,
            "status": row.status,
            "last_seen_at": row.last_seen_at,
            "created_at": processed_at_value,
            "updated_at": processed_at_value,
        }
        for row in rows
    ]


def _build_premises_source_rows(
    rows: Sequence[PremisesSourceLink],
    *,
    processed_at: datetime,
) -> list[dict[str, Any]]:
    processed_at_value = _timestamp_string(processed_at)
    return [
        {
            "premises_id": row.premises_id,
            "source_system": row.source_system,
            "source_record_id": row.source_record_id,
            "source_name": row.source_name,
            "source_payload": row.source_payload,
            "match_confidence": row.match_confidence,
            "match_method": row.match_method,
            "observed_at": row.observed_at,
            "created_at": processed_at_value,
        }
        for row in rows
    ]


def _stage_rows(
    client: BigQueryClient,
    *,
    staging_table_ref: str,
    rows: Sequence[Mapping[str, Any]],
) -> None:
    if not rows:
        return
    insert_errors = client.insert_rows_json(staging_table_ref, rows)
    if insert_errors:
        raise RuntimeError(f"BigQuery staging insert failed: {insert_errors}")


def _merge_premises_staging(
    *,
    client: BigQueryClient,
    target_table_ref: str,
    staging_table_ref: str,
    bq_location: str,
) -> None:
    updates = ",\n      ".join(
        f"{column_name} = source.{column_name}" for column_name in _PREMISES_UPDATE_COLUMNS
    )
    insert_columns = ", ".join(_PREMISES_INSERT_COLUMNS)
    insert_values = ", ".join(f"source.{column_name}" for column_name in _PREMISES_INSERT_COLUMNS)
    merge_query = f"""
MERGE `{target_table_ref}` AS target
USING `{staging_table_ref}` AS source
ON target.premises_id = source.premises_id
WHEN MATCHED THEN
  UPDATE SET
      {updates}
WHEN NOT MATCHED THEN
  INSERT ({insert_columns})
  VALUES ({insert_values})
""".strip()
    _run_query(client, query=merge_query, bq_location=bq_location)


def _merge_premises_sources_staging(
    *,
    client: BigQueryClient,
    target_table_ref: str,
    staging_table_ref: str,
    bq_location: str,
) -> None:
    updates = ",\n      ".join(
        f"{column_name} = source.{column_name}" for column_name in _PREMISES_SOURCES_UPDATE_COLUMNS
    )
    insert_columns = ", ".join(_PREMISES_SOURCES_INSERT_COLUMNS)
    insert_values = ", ".join(
        f"source.{column_name}" for column_name in _PREMISES_SOURCES_INSERT_COLUMNS
    )
    merge_query = f"""
MERGE `{target_table_ref}` AS target
USING `{staging_table_ref}` AS source
ON target.premises_id = source.premises_id
  AND target.source_system = source.source_system
  AND target.source_record_id = source.source_record_id
WHEN MATCHED THEN
  UPDATE SET
      {updates}
WHEN NOT MATCHED THEN
  INSERT ({insert_columns})
  VALUES ({insert_values})
""".strip()
    _run_query(client, query=merge_query, bq_location=bq_location)


def build_premises_canonical(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
    source_records: Sequence[SourcePremisesRecord] | None = None,
    source_run_id: str | None = None,
    processed_at: datetime | None = None,
) -> BuildPremisesCanonicalResult:
    ensure_pubs_tables(client, dataset_id=dataset_id, bq_location=bq_location)
    _ensure_columns(
        client,
        table_ref=f"{dataset_id}.pubs_premises",
        columns=_REQUIRED_PREMISES_COLUMNS,
        bq_location=bq_location,
    )
    _ensure_columns(
        client,
        table_ref=f"{dataset_id}.pubs_premises_sources",
        columns=_REQUIRED_PREMISES_SOURCES_COLUMNS,
        bq_location=bq_location,
    )
    _ensure_columns(
        client,
        table_ref=f"{dataset_id}.pubs_raw_osm",
        columns=_REQUIRED_RAW_OSM_COLUMNS,
        bq_location=bq_location,
    )
    _ensure_columns(
        client,
        table_ref=f"{dataset_id}.pubs_raw_fhrs",
        columns=_REQUIRED_RAW_FHRS_COLUMNS,
        bq_location=bq_location,
    )
    _ensure_columns(
        client,
        table_ref=f"{dataset_id}.pubs_raw_licences",
        columns=_REQUIRED_RAW_LICENSING_COLUMNS,
        bq_location=bq_location,
    )

    resolved_source_run_id = source_run_id or str(uuid4())
    resolved_processed_at = processed_at or datetime.now(timezone.utc)

    resolved_source_records = (
        list(source_records)
        if source_records is not None
        else _load_source_records(client=client, dataset_id=dataset_id, bq_location=bq_location)
    )
    if not resolved_source_records:
        return BuildPremisesCanonicalResult(
            source_run_id=resolved_source_run_id,
            source_records=0,
            premises_upserted=0,
            source_links_upserted=0,
        )

    canonical_rows, source_links = build_canonical_premises(resolved_source_records)
    if not canonical_rows:
        return BuildPremisesCanonicalResult(
            source_run_id=resolved_source_run_id,
            source_records=len(resolved_source_records),
            premises_upserted=0,
            source_links_upserted=0,
        )

    premises_target_table_ref = f"{dataset_id}.pubs_premises"
    premises_staging_table_ref = _build_premises_staging_table_ref(dataset_id, resolved_source_run_id)
    _run_query(
        client,
        query=(
            f"CREATE TABLE `{premises_staging_table_ref}` "
            f"AS SELECT * FROM `{premises_target_table_ref}` WHERE FALSE"
        ),
        bq_location=bq_location,
    )
    try:
        _stage_rows(
            client,
            staging_table_ref=premises_staging_table_ref,
            rows=_build_premises_rows(canonical_rows, processed_at=resolved_processed_at),
        )
        _merge_premises_staging(
            client=client,
            target_table_ref=premises_target_table_ref,
            staging_table_ref=premises_staging_table_ref,
            bq_location=bq_location,
        )
    finally:
        _run_query(
            client,
            query=f"DROP TABLE IF EXISTS `{premises_staging_table_ref}`",
            bq_location=bq_location,
        )

    premises_sources_target_table_ref = f"{dataset_id}.pubs_premises_sources"
    premises_sources_staging_table_ref = _build_premises_sources_staging_table_ref(
        dataset_id, resolved_source_run_id
    )
    _run_query(
        client,
        query=(
            f"CREATE TABLE `{premises_sources_staging_table_ref}` "
            f"AS SELECT * FROM `{premises_sources_target_table_ref}` WHERE FALSE"
        ),
        bq_location=bq_location,
    )
    try:
        _stage_rows(
            client,
            staging_table_ref=premises_sources_staging_table_ref,
            rows=_build_premises_source_rows(source_links, processed_at=resolved_processed_at),
        )
        _merge_premises_sources_staging(
            client=client,
            target_table_ref=premises_sources_target_table_ref,
            staging_table_ref=premises_sources_staging_table_ref,
            bq_location=bq_location,
        )
    finally:
        _run_query(
            client,
            query=f"DROP TABLE IF EXISTS `{premises_sources_staging_table_ref}`",
            bq_location=bq_location,
        )

    return BuildPremisesCanonicalResult(
        source_run_id=resolved_source_run_id,
        source_records=len(resolved_source_records),
        premises_upserted=len(canonical_rows),
        source_links_upserted=len(source_links),
    )


def run_from_env(
    *,
    environ: Mapping[str, str] | None = None,
) -> BuildPremisesCanonicalResult:
    env = os.environ if environ is None else environ
    bq_location = env.get("BQ_LOCATION")
    if not bq_location:
        raise SystemExit("BQ_LOCATION env var is required")

    bq_env = read_bq_env(environ=dict(env))
    dataset_id = f"{bq_env.project_id}.{bq_env.dataset_id}"

    try:
        from google.cloud import bigquery  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise SystemExit(
            "google-cloud-bigquery is required for canonical premises build. "
            "Install it in your environment before running this job."
        ) from exc

    client: Any = bigquery.Client(project=bq_env.project_id)
    result = build_premises_canonical(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
    )
    print(
        "premises canonical build complete",
        f"source_run_id={result.source_run_id}",
        f"source_records={result.source_records}",
        f"premises_upserted={result.premises_upserted}",
        f"source_links_upserted={result.source_links_upserted}",
        f"dataset={dataset_id}",
        f"location={bq_location}",
    )
    return result


def main() -> None:
    run_from_env()


if __name__ == "__main__":  # pragma: no cover
    main()
