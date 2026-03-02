from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
import os
from typing import Any, Iterable, Mapping, Protocol, Sequence, cast
from uuid import uuid4

from ingest.bq import read_bq_env
from ingest.pubs.bq_schema import ensure_pubs_tables
from ingest.pubs.fhrs_signals import derive_fhrs_date_signals
from ingest.pubs.osm_signals import derive_osm_status_signal

_REQUIRED_SIGNALS_COLUMNS: tuple[tuple[str, str], ...] = (
    ("signal_confidence", "FLOAT64"),
    ("source", "STRING"),
    ("source_id", "STRING"),
    ("is_primary", "BOOL"),
)

_REQUIRED_PREMISES_SOURCES_COLUMNS: tuple[tuple[str, str], ...] = (
    ("premises_id", "STRING"),
    ("source_system", "STRING"),
    ("source_record_id", "STRING"),
    ("observed_at", "TIMESTAMP"),
    ("created_at", "TIMESTAMP"),
)

_REQUIRED_RAW_OSM_COLUMNS: tuple[tuple[str, str], ...] = (
    ("ingested_at", "TIMESTAMP"),
    ("source_record_id", "STRING"),
    ("osm_type", "STRING"),
    ("osm_id", "INT64"),
    ("tags", "JSON"),
)

_REQUIRED_RAW_FHRS_COLUMNS: tuple[tuple[str, str], ...] = (
    ("ingested_at", "TIMESTAMP"),
    ("source_record_id", "STRING"),
    ("fhrs_id", "INT64"),
    ("rating_date", "STRING"),
    ("last_updated_date", "STRING"),
    ("source_payload", "JSON"),
)

_REQUIRED_RAW_LICENSING_COLUMNS: tuple[tuple[str, str], ...] = (
    ("ingested_at", "TIMESTAMP"),
    ("licence_ref", "STRING"),
    ("row_hash", "STRING"),
    ("licence_status", "STRING"),
    ("last_updated", "STRING"),
    ("raw_row_json", "JSON"),
)

_SIGNAL_MERGE_COLUMNS: tuple[str, ...] = (
    "signal_id",
    "premises_id",
    "signal_type",
    "signal_value",
    "signal_confidence",
    "is_primary",
    "numeric_value",
    "signal_payload",
    "source",
    "source_id",
    "observed_at",
    "created_at",
)

_LICENSE_OPEN_STATUSES: frozenset[str] = frozenset(
    {"active", "approved", "current", "granted", "in force", "open", "valid"}
)
_LICENSE_CLOSED_STATUSES: frozenset[str] = frozenset(
    {
        "cancelled",
        "ceased",
        "closed",
        "expired",
        "inactive",
        "refused",
        "revoked",
        "surrendered",
        "suspended",
        "terminated",
    }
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
class _SignalCandidate:
    premises_id: str
    signal_type: str
    signal_value: str
    signal_confidence: float
    source: str
    source_id: str
    observed_at: datetime
    signal_payload: Mapping[str, Any] | None


@dataclass(frozen=True)
class BuildPremisesSignalsResult:
    source_run_id: str
    premises_links: int
    signal_rows_upserted: int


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


def _timestamp_string(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _string_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime.combine(value, datetime.min.time(), tzinfo=timezone.utc)
    elif isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        normalized = cleaned.replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(normalized)
        except ValueError:
            try:
                parsed_date = date.fromisoformat(cleaned)
            except ValueError:
                return None
            parsed = datetime.combine(parsed_date, datetime.min.time(), tzinfo=timezone.utc)
    else:
        return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _derive_licence_status_signal(status: Any) -> tuple[str, float]:
    normalized = _string_or_none(status)
    if normalized is None:
        return "unknown", 0.35

    lowered = normalized.lower()
    if lowered in _LICENSE_OPEN_STATUSES:
        return "active", 0.9
    if lowered in _LICENSE_CLOSED_STATUSES:
        return "closed", 0.9
    return lowered, 0.55


def _build_signals_staging_table_ref(dataset_id: str, source_run_id: str) -> str:
    return f"{dataset_id}.pubs_signals_staging_{source_run_id.replace('-', '_')}"


def _load_premises_source_links(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> dict[tuple[str, str], str]:
    table_ref = f"{dataset_id}.pubs_premises_sources"
    query = f"""
SELECT
  premises_id,
  source_system,
  source_record_id
FROM `{table_ref}`
WHERE premises_id IS NOT NULL
  AND source_system IS NOT NULL
  AND source_record_id IS NOT NULL
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY source_system, source_record_id
  ORDER BY observed_at DESC, created_at DESC
) = 1
""".strip()
    rows = _fetch_query_rows(client, query=query, bq_location=bq_location)

    source_to_premises: dict[tuple[str, str], str] = {}
    for row in rows:
        premises_id = _string_or_none(row.get("premises_id"))
        source_system = _string_or_none(row.get("source_system"))
        source_record_id = _string_or_none(row.get("source_record_id"))
        if premises_id is None or source_system is None or source_record_id is None:
            continue
        source_to_premises[(source_system, source_record_id)] = premises_id
    return source_to_premises


def _load_latest_osm_rows(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> list[dict[str, Any]]:
    table_ref = f"{dataset_id}.pubs_raw_osm"
    query = f"""
SELECT
  COALESCE(source_record_id, CONCAT(CAST(osm_type AS STRING), ':', CAST(osm_id AS STRING)))
    AS source_record_id,
  ingested_at,
  tags
FROM `{table_ref}`
WHERE COALESCE(source_record_id, CONCAT(CAST(osm_type AS STRING), ':', CAST(osm_id AS STRING)))
  IS NOT NULL
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY COALESCE(source_record_id, CONCAT(CAST(osm_type AS STRING), ':', CAST(osm_id AS STRING)))
  ORDER BY ingested_at DESC
) = 1
""".strip()
    return _fetch_query_rows(client, query=query, bq_location=bq_location)


def _load_latest_fhrs_rows(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> list[dict[str, Any]]:
    table_ref = f"{dataset_id}.pubs_raw_fhrs"
    query = f"""
SELECT
  COALESCE(CAST(fhrs_id AS STRING), source_record_id) AS source_record_id,
  rating_date,
  last_updated_date,
  ingested_at,
  source_payload
FROM `{table_ref}`
WHERE COALESCE(CAST(fhrs_id AS STRING), source_record_id) IS NOT NULL
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY COALESCE(CAST(fhrs_id AS STRING), source_record_id)
  ORDER BY ingested_at DESC
) = 1
""".strip()
    return _fetch_query_rows(client, query=query, bq_location=bq_location)


def _load_latest_licensing_rows(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> list[dict[str, Any]]:
    table_ref = f"{dataset_id}.pubs_raw_licences"
    query = f"""
SELECT
  COALESCE(licence_ref, row_hash) AS source_record_id,
  licence_status,
  last_updated,
  ingested_at,
  raw_row_json
FROM `{table_ref}`
WHERE COALESCE(licence_ref, row_hash) IS NOT NULL
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY COALESCE(licence_ref, row_hash)
  ORDER BY ingested_at DESC
) = 1
""".strip()
    return _fetch_query_rows(client, query=query, bq_location=bq_location)


def _build_osm_signal_candidates(
    *,
    rows: Sequence[Mapping[str, Any]],
    source_to_premises: Mapping[tuple[str, str], str],
    fallback_observed_at: datetime,
) -> list[_SignalCandidate]:
    candidates: list[_SignalCandidate] = []
    for row in rows:
        source_id = _string_or_none(row.get("source_record_id"))
        if source_id is None:
            continue

        premises_id = source_to_premises.get(("osm", source_id))
        if premises_id is None:
            continue

        tags = row.get("tags")
        tags_mapping: Mapping[str, Any] = {}
        if isinstance(tags, Mapping):
            tags_mapping = cast(Mapping[str, Any], tags)

        signal_value, signal_confidence = derive_osm_status_signal(tags_mapping)
        observed_at = _parse_datetime(row.get("ingested_at")) or fallback_observed_at

        candidates.append(
            _SignalCandidate(
                premises_id=premises_id,
                signal_type="osm_status",
                signal_value=signal_value,
                signal_confidence=signal_confidence,
                source="osm",
                source_id=source_id,
                observed_at=observed_at,
                signal_payload={"tags": dict(tags_mapping)} if tags_mapping else None,
            )
        )
    return candidates


def _build_fhrs_signal_candidates(
    *,
    rows: Sequence[Mapping[str, Any]],
    source_to_premises: Mapping[tuple[str, str], str],
    fallback_observed_at: datetime,
) -> list[_SignalCandidate]:
    candidates: list[_SignalCandidate] = []
    for row in rows:
        source_id = _string_or_none(row.get("source_record_id"))
        if source_id is None:
            continue

        premises_id = source_to_premises.get(("fhrs", source_id))
        if premises_id is None:
            continue

        observed_at = _parse_datetime(row.get("last_updated_date"))
        if observed_at is None:
            observed_at = _parse_datetime(row.get("ingested_at")) or fallback_observed_at

        signal_record: dict[str, Any] = {}
        source_payload = row.get("source_payload")
        if isinstance(source_payload, Mapping):
            signal_record.update(source_payload)

        rating_date = _string_or_none(row.get("rating_date"))
        if rating_date is not None:
            signal_record["RatingDate"] = rating_date

        last_updated_date = _string_or_none(row.get("last_updated_date"))
        if last_updated_date is not None:
            signal_record["LastUpdatedDate"] = last_updated_date

        for signal_type, signal_value, signal_confidence in derive_fhrs_date_signals(
            signal_record,
            observed_at=observed_at,
        ):
            candidates.append(
                _SignalCandidate(
                    premises_id=premises_id,
                    signal_type=signal_type,
                    signal_value=signal_value,
                    signal_confidence=signal_confidence,
                    source="fhrs",
                    source_id=source_id,
                    observed_at=observed_at,
                    signal_payload={"fhrs_id": source_id},
                )
            )
    return candidates


def _build_licensing_signal_candidates(
    *,
    rows: Sequence[Mapping[str, Any]],
    source_to_premises: Mapping[tuple[str, str], str],
    fallback_observed_at: datetime,
) -> list[_SignalCandidate]:
    candidates: list[_SignalCandidate] = []
    for row in rows:
        source_id = _string_or_none(row.get("source_record_id"))
        if source_id is None:
            continue

        premises_id = source_to_premises.get(("licensing", source_id))
        if premises_id is None:
            continue

        signal_value, signal_confidence = _derive_licence_status_signal(row.get("licence_status"))
        observed_at = _parse_datetime(row.get("last_updated"))
        if observed_at is None:
            observed_at = _parse_datetime(row.get("ingested_at")) or fallback_observed_at

        signal_payload = row.get("raw_row_json")
        payload_mapping: Mapping[str, Any] | None = None
        if isinstance(signal_payload, Mapping):
            payload_mapping = cast(Mapping[str, Any], signal_payload)

        candidates.append(
            _SignalCandidate(
                premises_id=premises_id,
                signal_type="licence_status",
                signal_value=signal_value,
                signal_confidence=signal_confidence,
                source="licensing",
                source_id=source_id,
                observed_at=observed_at,
                signal_payload=payload_mapping,
            )
        )
    return candidates


def _select_primary_candidate_indexes(candidates: Sequence[_SignalCandidate]) -> set[int]:
    grouped_indexes: dict[tuple[str, str], list[int]] = defaultdict(list)
    for index, candidate in enumerate(candidates):
        grouped_indexes[(candidate.premises_id, candidate.signal_type)].append(index)

    primary_indexes: set[int] = set()
    for indexes in grouped_indexes.values():
        primary_index = max(
            indexes,
            key=lambda index: (
                candidates[index].signal_confidence,
                candidates[index].observed_at.timestamp(),
                candidates[index].source,
                candidates[index].source_id,
            ),
        )
        primary_indexes.add(primary_index)
    return primary_indexes


def _build_signal_rows(
    *,
    candidates: Sequence[_SignalCandidate],
    source_run_id: str,
    created_at: datetime,
) -> list[dict[str, Any]]:
    primary_indexes = _select_primary_candidate_indexes(candidates)
    created_at_value = _timestamp_string(created_at)

    rows: list[dict[str, Any]] = []
    for index, candidate in enumerate(candidates):
        payload: dict[str, Any] = {
            "source_run_id": source_run_id,
            "source": candidate.source,
            "source_id": candidate.source_id,
        }
        if candidate.signal_payload is not None:
            payload["evidence"] = dict(candidate.signal_payload)

        rows.append(
            {
                "signal_id": (
                    f"{candidate.signal_type}:{candidate.premises_id}:"
                    f"{candidate.source}:{candidate.source_id}"
                ),
                "premises_id": candidate.premises_id,
                "signal_type": candidate.signal_type,
                "signal_value": candidate.signal_value,
                "signal_confidence": candidate.signal_confidence,
                "is_primary": index in primary_indexes,
                "numeric_value": None,
                "signal_payload": payload,
                "source": candidate.source,
                "source_id": candidate.source_id,
                "observed_at": _timestamp_string(candidate.observed_at),
                "created_at": created_at_value,
            }
        )

    return rows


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


def _merge_signal_staging_to_target(
    client: BigQueryClient,
    *,
    target_table_ref: str,
    staging_table_ref: str,
    bq_location: str,
) -> None:
    updates = ",\n      ".join(
        f"{column_name} = source.{column_name}" for column_name in _SIGNAL_MERGE_COLUMNS
    )
    columns = ", ".join(_SIGNAL_MERGE_COLUMNS)
    values = ", ".join(f"source.{column_name}" for column_name in _SIGNAL_MERGE_COLUMNS)
    merge_query = f"""
MERGE `{target_table_ref}` AS target
USING `{staging_table_ref}` AS source
ON target.premises_id = source.premises_id
  AND target.source = source.source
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


def build_premises_signals(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
    source_run_id: str | None = None,
    observed_at: datetime | None = None,
) -> BuildPremisesSignalsResult:
    ensure_pubs_tables(client, dataset_id=dataset_id, bq_location=bq_location)
    _ensure_columns(
        client,
        table_ref=f"{dataset_id}.pubs_signals",
        columns=_REQUIRED_SIGNALS_COLUMNS,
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
    resolved_observed_at = observed_at or datetime.now(timezone.utc)

    source_to_premises = _load_premises_source_links(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
    )
    if not source_to_premises:
        return BuildPremisesSignalsResult(
            source_run_id=resolved_source_run_id,
            premises_links=0,
            signal_rows_upserted=0,
        )

    candidates: list[_SignalCandidate] = []
    candidates.extend(
        _build_osm_signal_candidates(
            rows=_load_latest_osm_rows(client=client, dataset_id=dataset_id, bq_location=bq_location),
            source_to_premises=source_to_premises,
            fallback_observed_at=resolved_observed_at,
        )
    )
    candidates.extend(
        _build_fhrs_signal_candidates(
            rows=_load_latest_fhrs_rows(client=client, dataset_id=dataset_id, bq_location=bq_location),
            source_to_premises=source_to_premises,
            fallback_observed_at=resolved_observed_at,
        )
    )
    candidates.extend(
        _build_licensing_signal_candidates(
            rows=_load_latest_licensing_rows(
                client=client,
                dataset_id=dataset_id,
                bq_location=bq_location,
            ),
            source_to_premises=source_to_premises,
            fallback_observed_at=resolved_observed_at,
        )
    )

    if not candidates:
        return BuildPremisesSignalsResult(
            source_run_id=resolved_source_run_id,
            premises_links=len(source_to_premises),
            signal_rows_upserted=0,
        )

    candidates.sort(
        key=lambda row: (
            row.premises_id,
            row.signal_type,
            row.source,
            row.source_id,
        )
    )

    signal_rows = _build_signal_rows(
        candidates=candidates,
        source_run_id=resolved_source_run_id,
        created_at=resolved_observed_at,
    )

    target_table_ref = f"{dataset_id}.pubs_signals"
    staging_table_ref = _build_signals_staging_table_ref(dataset_id, resolved_source_run_id)
    _run_query(
        client,
        query=(
            f"CREATE TABLE `{staging_table_ref}` "
            f"AS SELECT * FROM `{target_table_ref}` WHERE FALSE"
        ),
        bq_location=bq_location,
    )
    try:
        _stage_rows(client, staging_table_ref=staging_table_ref, rows=signal_rows)
        _merge_signal_staging_to_target(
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

    return BuildPremisesSignalsResult(
        source_run_id=resolved_source_run_id,
        premises_links=len(source_to_premises),
        signal_rows_upserted=len(signal_rows),
    )


def run_from_env(*, environ: Mapping[str, str] | None = None) -> BuildPremisesSignalsResult:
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
            "google-cloud-bigquery is required for premises signals build. "
            "Install it in your environment before running this job."
        ) from exc

    client: Any = bigquery.Client(project=bq_env.project_id)
    result = build_premises_signals(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
    )
    print(
        "premises signals build complete",
        f"source_run_id={result.source_run_id}",
        f"premises_links={result.premises_links}",
        f"signal_rows_upserted={result.signal_rows_upserted}",
        f"dataset={dataset_id}",
        f"location={bq_location}",
    )
    return result


def main() -> None:
    run_from_env()


if __name__ == "__main__":  # pragma: no cover
    main()
