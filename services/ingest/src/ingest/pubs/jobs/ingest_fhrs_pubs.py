from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import os
from typing import Any, Callable, Mapping, Protocol, Sequence
from uuid import uuid4

from ingest.bq import read_bq_env
from ingest.pubs.bq_schema import ensure_pubs_tables
from ingest.pubs.fhrs import (
    DEFAULT_PUB_BUSINESS_TYPE_ID,
    FHRS_API_BASE_URL,
    FHRSClient,
    load_london_local_authority_ids,
)
from ingest.pubs.fhrs_signals import derive_fhrs_date_signals

_DEFAULT_PAGE_SIZE = 500
_DEFAULT_SOURCE_URL = f"{FHRS_API_BASE_URL}/establishments"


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


class FHRSEstablishmentsClient(Protocol):
    def get_establishments(
        self,
        local_authority_id: int,
        business_type_id: int = DEFAULT_PUB_BUSINESS_TYPE_ID,
        page_size: int = _DEFAULT_PAGE_SIZE,
    ) -> list[dict[str, Any]]: ...


LocalAuthorityIdsLoader = Callable[[], list[int]]

_REQUIRED_RAW_FHRS_COLUMNS: tuple[tuple[str, str], ...] = (
    ("source_run_id", "STRING"),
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
    ("local_authority_id", "INT64"),
    ("rating_value", "STRING"),
    ("rating_date", "STRING"),
    ("business_type", "STRING"),
    ("last_updated_date", "STRING"),
)

_REQUIRED_SIGNALS_COLUMNS: tuple[tuple[str, str], ...] = (
    ("signal_confidence", "FLOAT64"),
    ("source", "STRING"),
    ("source_id", "STRING"),
)

_RAW_MERGE_COLUMNS: tuple[str, ...] = (
    "ingested_at",
    "source_run_id",
    "fhrs_id",
    "name",
    "address_line_1",
    "address_line_2",
    "address_line_3",
    "address_line_4",
    "postcode",
    "lat",
    "lon",
    "local_authority_name",
    "local_authority_id",
    "rating_value",
    "rating_date",
    "business_type",
    "last_updated_date",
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
class FHRSIngestResult:
    source_run_id: str
    fetched_records: int
    upserted_records: int


def _run_query(client: BigQueryClient, *, query: str, bq_location: str) -> None:
    client.query(query, location=bq_location).result()


def _utc_timestamp_string(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _coerce_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        try:
            return int(cleaned)
        except ValueError:
            return None
    return None


def _coerce_float(value: Any) -> float | None:
    if isinstance(value, bool):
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
    return str(value)


def _extract_coordinates(record: Mapping[str, Any]) -> tuple[float | None, float | None]:
    geocode = record.get("geocode")
    latitude: float | None = None
    longitude: float | None = None

    if isinstance(geocode, Mapping):
        latitude = _coerce_float(geocode.get("latitude"))
        longitude = _coerce_float(geocode.get("longitude"))

    if latitude is None:
        latitude = _coerce_float(record.get("Latitude"))
    if longitude is None:
        longitude = _coerce_float(record.get("Longitude"))

    return latitude, longitude


def _ensure_raw_fhrs_columns(client: BigQueryClient, *, dataset_id: str, bq_location: str) -> None:
    table_ref = f"{dataset_id}.pubs_raw_fhrs"
    for column_name, column_type in _REQUIRED_RAW_FHRS_COLUMNS:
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
    return f"{dataset_id}.pubs_raw_fhrs_staging_{sanitized_run_id}"


def _build_signals_staging_table_ref(dataset_id: str, source_run_id: str) -> str:
    sanitized_run_id = source_run_id.replace("-", "_")
    return f"{dataset_id}.pubs_signals_staging_{sanitized_run_id}"


def _fetch_establishments_by_authority(
    *,
    fhrs_client: FHRSEstablishmentsClient,
    local_authority_ids: Sequence[int],
    business_type_id: int,
    page_size: int,
) -> list[tuple[int, dict[str, Any]]]:
    fetched: list[tuple[int, dict[str, Any]]] = []
    for local_authority_id in local_authority_ids:
        records = fhrs_client.get_establishments(
            local_authority_id=local_authority_id,
            business_type_id=business_type_id,
            page_size=page_size,
        )
        fetched.extend((local_authority_id, record) for record in records)
    return fetched


def _build_staging_rows(
    fetched_records: Sequence[tuple[int, dict[str, Any]]],
    *,
    source_run_id: str,
    ingested_at: datetime,
    source_url: str,
) -> list[dict[str, Any]]:
    ingested_at_value = _utc_timestamp_string(ingested_at)
    deduped_rows: dict[int, dict[str, Any]] = {}

    for authority_id, record in fetched_records:
        fhrs_id = _coerce_int(record.get("FHRSID"))
        if fhrs_id is None or fhrs_id <= 0:
            continue

        local_authority_id = _coerce_int(record.get("LocalAuthorityId"))
        if local_authority_id is None:
            local_authority_id = authority_id

        latitude, longitude = _extract_coordinates(record)
        deduped_rows[fhrs_id] = {
            "ingested_at": ingested_at_value,
            "source_run_id": source_run_id,
            "fhrs_id": fhrs_id,
            "name": _string_or_none(record.get("BusinessName")),
            "address_line_1": _string_or_none(record.get("AddressLine1")),
            "address_line_2": _string_or_none(record.get("AddressLine2")),
            "address_line_3": _string_or_none(record.get("AddressLine3")),
            "address_line_4": _string_or_none(record.get("AddressLine4")),
            "postcode": _string_or_none(record.get("PostCode")),
            "lat": latitude,
            "lon": longitude,
            "local_authority_name": _string_or_none(record.get("LocalAuthorityName")),
            "local_authority_id": local_authority_id,
            "rating_value": _string_or_none(record.get("RatingValue")),
            "rating_date": _string_or_none(record.get("RatingDate")),
            "business_type": _string_or_none(record.get("BusinessType")),
            "last_updated_date": _string_or_none(
                record.get("LastUpdatedDate", record.get("LastUpdated"))
            ),
            "source_record_id": str(fhrs_id),
            "source_payload": dict(record),
            "source_url": source_url,
        }

    return list(deduped_rows.values())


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
ON target.fhrs_id = source.fhrs_id
WHEN MATCHED THEN
  UPDATE SET
      {updates}
WHEN NOT MATCHED THEN
  INSERT ({columns})
  VALUES ({values})
""".strip()
    _run_query(client, query=merge_query, bq_location=bq_location)


def _build_signal_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    source_run_id: str,
    observed_at: datetime,
) -> list[dict[str, Any]]:
    observed_at_value = _utc_timestamp_string(observed_at)
    signal_rows: list[dict[str, Any]] = []
    for row in rows:
        fhrs_id = _coerce_int(row.get("fhrs_id"))
        if fhrs_id is None or fhrs_id <= 0:
            continue

        source_id = str(fhrs_id)
        payload: Mapping[str, Any] = {}
        source_payload = row.get("source_payload")
        if isinstance(source_payload, Mapping):
            payload = source_payload

        signals = derive_fhrs_date_signals(payload, observed_at=observed_at)
        for signal_type, signal_value, confidence in signals:
            signal_rows.append(
                {
                    "signal_id": f"{signal_type}:{source_id}",
                    "premises_id": source_id,
                    "signal_type": signal_type,
                    "signal_value": signal_value,
                    "signal_confidence": confidence,
                    "numeric_value": None,
                    "signal_payload": {
                        "source": "fhrs",
                        "source_id": source_id,
                        "source_run_id": source_run_id,
                        "fhrs_id": fhrs_id,
                    },
                    "source": "fhrs",
                    "source_id": source_id,
                    "observed_at": observed_at_value,
                    "created_at": observed_at_value,
                }
            )
    return signal_rows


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


def ingest_fhrs_pubs(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
    fhrs_client: FHRSEstablishmentsClient,
    local_authority_ids: Sequence[int] | None = None,
    authority_ids_loader: LocalAuthorityIdsLoader = load_london_local_authority_ids,
    business_type_id: int = DEFAULT_PUB_BUSINESS_TYPE_ID,
    page_size: int = _DEFAULT_PAGE_SIZE,
    source_url: str = _DEFAULT_SOURCE_URL,
    source_run_id: str | None = None,
    ingested_at: datetime | None = None,
) -> FHRSIngestResult:
    if business_type_id <= 0:
        raise ValueError("business_type_id must be positive")
    if page_size <= 0:
        raise ValueError("page_size must be positive")

    ensure_pubs_tables(client, dataset_id=dataset_id, bq_location=bq_location)
    _ensure_raw_fhrs_columns(client, dataset_id=dataset_id, bq_location=bq_location)
    _ensure_signals_columns(client, dataset_id=dataset_id, bq_location=bq_location)

    resolved_source_run_id = source_run_id or str(uuid4())
    resolved_ingested_at = ingested_at or datetime.now(timezone.utc)
    resolved_authority_ids = (
        list(local_authority_ids) if local_authority_ids is not None else authority_ids_loader()
    )

    fetched_records = _fetch_establishments_by_authority(
        fhrs_client=fhrs_client,
        local_authority_ids=resolved_authority_ids,
        business_type_id=business_type_id,
        page_size=page_size,
    )
    if not fetched_records:
        return FHRSIngestResult(
            source_run_id=resolved_source_run_id,
            fetched_records=0,
            upserted_records=0,
        )

    staging_rows = _build_staging_rows(
        fetched_records,
        source_run_id=resolved_source_run_id,
        ingested_at=resolved_ingested_at,
        source_url=source_url,
    )
    if not staging_rows:
        return FHRSIngestResult(
            source_run_id=resolved_source_run_id,
            fetched_records=len(fetched_records),
            upserted_records=0,
        )

    target_table_ref = f"{dataset_id}.pubs_raw_fhrs"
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
            staging_rows,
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

    return FHRSIngestResult(
        source_run_id=resolved_source_run_id,
        fetched_records=len(fetched_records),
        upserted_records=len(staging_rows),
    )


def _read_positive_int_env(
    env: Mapping[str, str],
    *,
    variable: str,
    default: int,
) -> int:
    value_text = env.get(variable)
    if value_text is None:
        return default
    try:
        value = int(value_text)
    except ValueError as exc:
        raise SystemExit(f"{variable} must be a positive integer") from exc
    if value <= 0:
        raise SystemExit(f"{variable} must be a positive integer")
    return value


def run_from_env(*, environ: Mapping[str, str] | None = None) -> FHRSIngestResult:
    env = os.environ if environ is None else environ
    bq_location = env.get("BQ_LOCATION")
    if not bq_location:
        raise SystemExit("BQ_LOCATION env var is required")

    bq_env = read_bq_env(environ=dict(env))
    business_type_id = _read_positive_int_env(
        env,
        variable="FHRS_BUSINESS_TYPE_ID",
        default=DEFAULT_PUB_BUSINESS_TYPE_ID,
    )
    page_size = _read_positive_int_env(env, variable="FHRS_PAGE_SIZE", default=_DEFAULT_PAGE_SIZE)
    base_url = env.get("FHRS_API_BASE_URL", FHRS_API_BASE_URL)

    try:
        from google.cloud import bigquery  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise SystemExit(
            "google-cloud-bigquery is required for FHRS ingest. "
            "Install it in your environment before running this job."
        ) from exc

    dataset_id = f"{bq_env.project_id}.{bq_env.dataset_id}"
    client: Any = bigquery.Client(project=bq_env.project_id)
    result = ingest_fhrs_pubs(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
        fhrs_client=FHRSClient(base_url=base_url),
        business_type_id=business_type_id,
        page_size=page_size,
    )
    print(
        "fhrs ingest complete",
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
