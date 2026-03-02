from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import os
from typing import Any, Mapping, Protocol, Sequence
from uuid import uuid4

from ingest.bq import read_bq_env
from ingest.pubs.bq_schema import ensure_pubs_tables
from ingest.pubs.licensing.csv_ingest import CsvTransport, read_csv_rows_from_source
from ingest.pubs.licensing.normalize import (
    NormalizedLicenceRecord,
    normalize_licensing_rows,
)
from ingest.pubs.licensing.source_config import LicensingSourceConfig, load_licensing_sources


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


_REQUIRED_RAW_LICENCES_COLUMNS: tuple[tuple[str, str], ...] = (
    ("licensing_authority", "STRING"),
    ("premises_name", "STRING"),
    ("address_full", "STRING"),
    ("postcode", "STRING"),
    ("licence_holder_name", "STRING"),
    ("licence_status", "STRING"),
    ("licence_ref", "STRING"),
    ("last_updated", "STRING"),
    ("source_url", "STRING"),
    ("row_hash", "STRING"),
    ("raw_row_json", "JSON"),
    ("ingested_at", "TIMESTAMP"),
    ("source_run_id", "STRING"),
)

_RAW_MERGE_COLUMNS: tuple[str, ...] = (
    "licensing_authority",
    "premises_name",
    "address_full",
    "postcode",
    "licence_holder_name",
    "licence_status",
    "licence_ref",
    "last_updated",
    "source_url",
    "row_hash",
    "raw_row_json",
    "ingested_at",
    "source_run_id",
)


@dataclass(frozen=True)
class LicensingIngestResult:
    source_run_id: str
    fetched_records: int
    upserted_records: int
    processed_source_ids: tuple[str, ...]
    failed_source_ids: tuple[str, ...]


def _run_query(client: BigQueryClient, *, query: str, bq_location: str) -> None:
    client.query(query, location=bq_location).result()


def _ensure_raw_licences_columns(client: BigQueryClient, *, dataset_id: str, bq_location: str) -> None:
    table_ref = f"{dataset_id}.pubs_raw_licences"
    for column_name, column_type in _REQUIRED_RAW_LICENCES_COLUMNS:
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
    return f"{dataset_id}.pubs_raw_licences_staging_{sanitized_run_id}"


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
ON target.licensing_authority = source.licensing_authority
  AND (
    (
      source.licence_ref IS NOT NULL
      AND source.licence_ref != ''
      AND target.licence_ref = source.licence_ref
    )
    OR
    (
      (source.licence_ref IS NULL OR source.licence_ref = '')
      AND target.row_hash = source.row_hash
    )
  )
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
    sources: Sequence[LicensingSourceConfig],
    source_ids: Sequence[str] | None,
) -> list[LicensingSourceConfig]:
    if source_ids is None:
        return list(sources)

    normalized_source_ids = _normalize_source_ids(source_ids)
    if not normalized_source_ids:
        raise ValueError("At least one non-empty licensing source ID is required")

    by_id = {source.source_id: source for source in sources}
    unknown_source_ids = [source_id for source_id in normalized_source_ids if source_id not in by_id]
    if unknown_source_ids:
        joined = ", ".join(unknown_source_ids)
        raise ValueError(f"Unknown licensing source IDs: {joined}")

    return [by_id[source_id] for source_id in normalized_source_ids]


def _row_identity(row: NormalizedLicenceRecord) -> tuple[str, str]:
    authority = row["licensing_authority"].strip().upper()
    licence_ref = row["licence_ref"]
    if licence_ref is not None and licence_ref.strip():
        return authority, f"ref:{licence_ref.strip().upper()}"
    return authority, f"hash:{row['row_hash']}"


def ingest_licensing_registers(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
    source_ids: Sequence[str] | None = None,
    sources: Sequence[LicensingSourceConfig] | None = None,
    source_run_id: str | None = None,
    ingested_at: datetime | None = None,
    timeout_s: float = 30.0,
    transport: CsvTransport | None = None,
    strict: bool = False,
) -> LicensingIngestResult:
    if timeout_s <= 0:
        raise ValueError("timeout_s must be positive")

    ensure_pubs_tables(client, dataset_id=dataset_id, bq_location=bq_location)
    _ensure_raw_licences_columns(client, dataset_id=dataset_id, bq_location=bq_location)

    loaded_sources = list(sources) if sources is not None else load_licensing_sources()
    selected_sources = _resolve_sources(sources=loaded_sources, source_ids=source_ids)

    resolved_source_run_id = source_run_id or str(uuid4())
    resolved_ingested_at = ingested_at or datetime.now(timezone.utc)

    fetched_records = 0
    deduped_rows: dict[tuple[str, str], NormalizedLicenceRecord] = {}
    processed_source_ids: list[str] = []
    failed_source_ids: list[str] = []

    for source in selected_sources:
        try:
            raw_rows = read_csv_rows_from_source(
                source_url=source.source_url,
                csv_options={"delimiter": source.csv.delimiter},
                timeout_s=timeout_s,
                transport=transport,
            )
            fetched_records += len(raw_rows)
            normalized_rows = normalize_licensing_rows(
                source=source,
                rows=raw_rows,
                source_run_id=resolved_source_run_id,
                ingested_at=resolved_ingested_at,
            )
            for row in normalized_rows:
                deduped_rows[_row_identity(row)] = row
            processed_source_ids.append(source.source_id)
        except Exception as exc:  # noqa: BLE001
            failed_source_ids.append(source.source_id)
            print(
                "licensing source failed",
                f"source_id={source.source_id}",
                f"error={exc}",
            )
            if strict:
                raise

    staging_rows = list(deduped_rows.values())
    if not staging_rows:
        return LicensingIngestResult(
            source_run_id=resolved_source_run_id,
            fetched_records=fetched_records,
            upserted_records=0,
            processed_source_ids=tuple(processed_source_ids),
            failed_source_ids=tuple(failed_source_ids),
        )

    target_table_ref = f"{dataset_id}.pubs_raw_licences"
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

    return LicensingIngestResult(
        source_run_id=resolved_source_run_id,
        fetched_records=fetched_records,
        upserted_records=len(staging_rows),
        processed_source_ids=tuple(processed_source_ids),
        failed_source_ids=tuple(failed_source_ids),
    )


def _read_bool_env(
    env: Mapping[str, str],
    *,
    variable: str,
    default: bool,
) -> bool:
    value_text = env.get(variable)
    if value_text is None:
        return default

    normalized = value_text.strip().lower()
    if normalized in {"1", "true", "yes", "y", "on"}:
        return True
    if normalized in {"0", "false", "no", "n", "off"}:
        return False
    raise SystemExit(f"{variable} must be a boolean (true/false)")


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


def run_from_env(*, environ: Mapping[str, str] | None = None) -> LicensingIngestResult:
    env = os.environ if environ is None else environ
    bq_location = env.get("BQ_LOCATION")
    if not bq_location:
        raise SystemExit("BQ_LOCATION env var is required")

    bq_env = read_bq_env(environ=dict(env))
    source_ids = _read_source_ids_env(env, variable="LICENSING_SOURCES")
    strict = _read_bool_env(env, variable="LICENSING_STRICT", default=False)
    timeout_s = _read_positive_float_env(
        env,
        variable="LICENSING_TIMEOUT_S",
        default=30.0,
    )

    try:
        from google.cloud import bigquery  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise SystemExit(
            "google-cloud-bigquery is required for licensing ingest. "
            "Install it in your environment before running this job."
        ) from exc

    dataset_id = f"{bq_env.project_id}.{bq_env.dataset_id}"
    client: Any = bigquery.Client(project=bq_env.project_id)

    try:
        result = ingest_licensing_registers(
            client=client,
            dataset_id=dataset_id,
            bq_location=bq_location,
            source_ids=source_ids,
            timeout_s=timeout_s,
            strict=strict,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    print(
        "licensing ingest complete",
        f"source_run_id={result.source_run_id}",
        f"fetched_records={result.fetched_records}",
        f"upserted_records={result.upserted_records}",
        f"processed_sources={','.join(result.processed_source_ids)}",
        f"failed_sources={','.join(result.failed_source_ids)}",
        f"dataset={dataset_id}",
        f"location={bq_location}",
    )
    return result


def main() -> None:
    run_from_env()


if __name__ == "__main__":  # pragma: no cover
    main()
