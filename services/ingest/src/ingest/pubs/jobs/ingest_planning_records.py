from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from typing import Any, Mapping, Protocol, Sequence
from uuid import uuid4

from ingest.bq import read_bq_env
from ingest.pubs.bq_schema import ensure_pubs_tables
from ingest.pubs.planning.http_ingest import HttpTextTransport, read_planning_rows_from_source
from ingest.pubs.planning.source_config import PlanningSourceConfig, load_planning_sources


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


_REQUIRED_RAW_PLANNING_COLUMNS: tuple[tuple[str, str], ...] = (
    ("ingested_at", "TIMESTAMP"),
    ("source_run_id", "STRING"),
    ("source_id", "STRING"),
    ("source_record_id", "STRING"),
    ("source_url", "STRING"),
    ("application_ref", "STRING"),
    ("application_description", "STRING"),
    ("application_address", "STRING"),
    ("postcode", "STRING"),
    ("application_status", "STRING"),
    ("application_decision", "STRING"),
    ("application_date", "STRING"),
    ("source_payload", "JSON"),
)

_RAW_MERGE_COLUMNS: tuple[str, ...] = (
    "ingested_at",
    "source_run_id",
    "source_id",
    "source_record_id",
    "source_url",
    "application_ref",
    "application_description",
    "application_address",
    "postcode",
    "application_status",
    "application_decision",
    "application_date",
    "source_payload",
)


@dataclass(frozen=True)
class PlanningIngestResult:
    source_run_id: str
    fetched_records: int
    upserted_records: int
    processed_source_ids: tuple[str, ...]


def _run_query(client: BigQueryClient, *, query: str, bq_location: str) -> None:
    client.query(query, location=bq_location).result()


def _utc_timestamp_string(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _ensure_raw_planning_columns(client: BigQueryClient, *, dataset_id: str, bq_location: str) -> None:
    table_ref = f"{dataset_id}.pubs_raw_planning"
    for column_name, column_type in _REQUIRED_RAW_PLANNING_COLUMNS:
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
    return f"{dataset_id}.pubs_raw_planning_staging_{sanitized_run_id}"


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
ON target.source_id = source.source_id
  AND target.source_record_id = source.source_record_id
WHEN MATCHED THEN
  UPDATE SET
      {updates}
WHEN NOT MATCHED THEN
  INSERT ({columns})
  VALUES ({values})
""".strip()
    _run_query(client, query=merge_query, bq_location=bq_location)


def _normalize_source_ids(value: Sequence[str]) -> tuple[str, ...]:
    unique_ids: list[str] = []
    seen: set[str] = set()
    for source_id in value:
        normalized = source_id.strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        unique_ids.append(normalized)
    return tuple(unique_ids)


def _resolve_sources(
    *,
    sources: Sequence[PlanningSourceConfig],
    source_ids: Sequence[str] | None,
) -> list[PlanningSourceConfig]:
    if source_ids is None:
        return list(sources)

    normalized_source_ids = _normalize_source_ids(source_ids)
    if not normalized_source_ids:
        raise ValueError("At least one non-empty planning source ID is required")

    by_id = {source.source_id: source for source in sources}
    unknown_source_ids = [source_id for source_id in normalized_source_ids if source_id not in by_id]
    if unknown_source_ids:
        joined = ", ".join(unknown_source_ids)
        raise ValueError(f"Unknown planning source IDs: {joined}")

    return [by_id[source_id] for source_id in normalized_source_ids]


def _string_or_none(value: Any) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip()
    return normalized or None


def _mapped_string(record: Mapping[str, Any], field_name: str | None) -> str | None:
    if field_name is None:
        return None
    return _string_or_none(record.get(field_name))


def _stable_record_id(*, source_id: str, record: Mapping[str, Any]) -> str:
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), default=str)
    payload = f"{source_id}:{canonical}".encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()
    return f"hash:{digest}"


def _build_staging_rows(
    *,
    source: PlanningSourceConfig,
    rows: Sequence[Mapping[str, Any]],
    source_run_id: str,
    ingested_at: datetime,
) -> list[dict[str, Any]]:
    ingested_at_value = _utc_timestamp_string(ingested_at)
    staged_rows: list[dict[str, Any]] = []
    for record in rows:
        source_record_id = _mapped_string(record, source.column_mapping.record_id)
        if source_record_id is None:
            source_record_id = _stable_record_id(source_id=source.source_id, record=record)

        staged_rows.append(
            {
                "ingested_at": ingested_at_value,
                "source_run_id": source_run_id,
                "source_id": source.source_id,
                "source_record_id": source_record_id,
                "source_url": source.source_url,
                "application_ref": _mapped_string(record, source.column_mapping.application_ref),
                "application_description": _mapped_string(record, source.column_mapping.description),
                "application_address": _mapped_string(record, source.column_mapping.address),
                "postcode": _mapped_string(record, source.column_mapping.postcode),
                "application_status": _mapped_string(record, source.column_mapping.status),
                "application_decision": _mapped_string(record, source.column_mapping.decision),
                "application_date": _mapped_string(record, source.column_mapping.application_date),
                "source_payload": dict(record),
            }
        )

    return staged_rows


def ingest_planning_records(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
    source_ids: Sequence[str] | None = None,
    sources: Sequence[PlanningSourceConfig] | None = None,
    source_run_id: str | None = None,
    ingested_at: datetime | None = None,
    timeout_s: float = 30.0,
    transport: HttpTextTransport | None = None,
) -> PlanningIngestResult:
    if timeout_s <= 0:
        raise ValueError("timeout_s must be positive")

    ensure_pubs_tables(client, dataset_id=dataset_id, bq_location=bq_location)
    _ensure_raw_planning_columns(client, dataset_id=dataset_id, bq_location=bq_location)

    loaded_sources = list(sources) if sources is not None else load_planning_sources()
    selected_sources = _resolve_sources(sources=loaded_sources, source_ids=source_ids)

    resolved_source_run_id = source_run_id or str(uuid4())
    resolved_ingested_at = ingested_at or datetime.now(timezone.utc)

    fetched_records = 0
    deduped_rows: dict[tuple[str, str], dict[str, Any]] = {}
    processed_source_ids: list[str] = []

    for source in selected_sources:
        source_rows = read_planning_rows_from_source(
            source=source,
            timeout_s=timeout_s,
            transport=transport,
        )
        fetched_records += len(source_rows)

        staging_rows = _build_staging_rows(
            source=source,
            rows=source_rows,
            source_run_id=resolved_source_run_id,
            ingested_at=resolved_ingested_at,
        )
        for row in staging_rows:
            deduped_rows[(row["source_id"], row["source_record_id"])] = row
        processed_source_ids.append(source.source_id)

    all_staging_rows = list(deduped_rows.values())
    if not all_staging_rows:
        return PlanningIngestResult(
            source_run_id=resolved_source_run_id,
            fetched_records=fetched_records,
            upserted_records=0,
            processed_source_ids=tuple(processed_source_ids),
        )

    target_table_ref = f"{dataset_id}.pubs_raw_planning"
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
        _stage_rows(client, staging_table_ref=staging_table_ref, rows=all_staging_rows)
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

    return PlanningIngestResult(
        source_run_id=resolved_source_run_id,
        fetched_records=fetched_records,
        upserted_records=len(all_staging_rows),
        processed_source_ids=tuple(processed_source_ids),
    )


def _read_positive_float_env(
    env: Mapping[str, str],
    *,
    variable: str,
    default: float,
) -> float:
    value_text = env.get(variable)
    if value_text is None:
        return default
    try:
        value = float(value_text)
    except ValueError as exc:
        raise SystemExit(f"{variable} must be a positive number") from exc
    if value <= 0:
        raise SystemExit(f"{variable} must be a positive number")
    return value


def _read_source_ids_env(
    env: Mapping[str, str],
    *,
    variable: str,
) -> tuple[str, ...] | None:
    value_text = env.get(variable)
    if value_text is None:
        return None

    source_ids = _normalize_source_ids(value_text.split(","))
    if not source_ids:
        raise SystemExit(f"{variable} must include at least one source id when set")
    return source_ids


def run_from_env(*, environ: Mapping[str, str] | None = None) -> PlanningIngestResult:
    env = os.environ if environ is None else environ
    bq_location = env.get("BQ_LOCATION")
    if not bq_location:
        raise SystemExit("BQ_LOCATION env var is required")

    bq_env = read_bq_env(environ=dict(env))
    source_ids = _read_source_ids_env(env, variable="PLANNING_SOURCES")
    timeout_s = _read_positive_float_env(
        env,
        variable="PLANNING_TIMEOUT_S",
        default=30.0,
    )

    try:
        from google.cloud import bigquery  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise SystemExit(
            "google-cloud-bigquery is required for planning ingest. "
            "Install it in your environment before running this job."
        ) from exc

    dataset_id = f"{bq_env.project_id}.{bq_env.dataset_id}"
    client: Any = bigquery.Client(project=bq_env.project_id)

    try:
        result = ingest_planning_records(
            client=client,
            dataset_id=dataset_id,
            bq_location=bq_location,
            source_ids=source_ids,
            timeout_s=timeout_s,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    print(
        "planning ingest complete",
        f"source_run_id={result.source_run_id}",
        f"fetched_records={result.fetched_records}",
        f"upserted_records={result.upserted_records}",
        f"processed_sources={','.join(result.processed_source_ids)}",
        f"dataset={dataset_id}",
        f"location={bq_location}",
    )
    return result


def main() -> None:
    run_from_env()


if __name__ == "__main__":  # pragma: no cover
    main()
