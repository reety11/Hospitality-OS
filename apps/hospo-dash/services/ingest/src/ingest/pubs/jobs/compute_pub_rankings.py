from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import os
from typing import Any, Iterable, Mapping, Protocol, Sequence, cast
from uuid import uuid4

from ingest.bq import read_bq_env
from ingest.pubs.bq_schema import ensure_pubs_tables
from ingest.pubs.ranking import PremisesRankingInput, compute_rankings_for_premises

_BOOL_SIGNAL_TYPES: frozenset[str] = frozenset(
    {"company_accounts_overdue", "company_confirmation_overdue", "company_has_charges", "company_sic_pubs"}
)
_RANKING_SIGNAL_TYPES: tuple[str, ...] = (
    "osm_status",
    "licence_status",
    "company_status",
    "company_accounts_overdue",
    "company_confirmation_overdue",
    "company_has_charges",
    "company_sic_pubs",
)

_REQUIRED_RANKING_COLUMNS: tuple[tuple[str, str], ...] = (
    ("ranking_id", "STRING"),
    ("premises_id", "STRING"),
    ("target_type", "STRING"),
    ("score_total", "FLOAT64"),
    ("score_components_json", "JSON"),
    ("reason_summary", "STRING"),
    ("computed_at", "TIMESTAMP"),
    ("source_run_id", "STRING"),
    ("created_at", "TIMESTAMP"),
)

_MERGE_COLUMNS: tuple[str, ...] = (
    "ranking_id",
    "premises_id",
    "target_type",
    "score_total",
    "score_components_json",
    "reason_summary",
    "computed_at",
    "source_run_id",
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
class ComputePubRankingsResult:
    source_run_id: str
    premises_considered: int
    rankings_upserted: int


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


def _string_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (float, int)):
        return float(value)
    try:
        return float(str(value).strip())
    except ValueError:
        return None


def _timestamp_string(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _build_staging_table_ref(dataset_id: str, source_run_id: str) -> str:
    return f"{dataset_id}.pubs_rankings_staging_{source_run_id.replace('-', '_')}"


def _normalize_signal_value(row: Mapping[str, Any]) -> str | None:
    signal_type = _string_or_none(row.get("signal_type"))
    signal_value = _string_or_none(row.get("signal_value"))
    numeric_value = _float_or_none(row.get("numeric_value"))
    if signal_type is None:
        return signal_value

    if signal_type in _BOOL_SIGNAL_TYPES:
        if numeric_value is not None:
            return "true" if numeric_value > 0 else "false"
        if signal_value is None:
            return None
        lowered = signal_value.lower()
        if lowered in {"true", "1", "yes", "y", "on"}:
            return "true"
        if lowered in {"false", "0", "no", "n", "off"}:
            return "false"
    return signal_value


def _load_ranking_inputs(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> list[PremisesRankingInput]:
    premises_query = f"""
SELECT
  premises_id,
  status
FROM `{dataset_id}.pubs_premises`
WHERE premises_id IS NOT NULL
""".strip()
    premises_rows = _fetch_query_rows(client, query=premises_query, bq_location=bq_location)

    signals_filter = ", ".join(f"'{signal_type}'" for signal_type in _RANKING_SIGNAL_TYPES)
    signals_query = f"""
SELECT
  premises_id,
  signal_type,
  signal_value,
  numeric_value
FROM `{dataset_id}.pubs_signals`
WHERE premises_id IS NOT NULL
  AND signal_type IN ({signals_filter})
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY premises_id, signal_type
  ORDER BY is_primary DESC, observed_at DESC, created_at DESC
) = 1
""".strip()
    signal_rows = _fetch_query_rows(client, query=signals_query, bq_location=bq_location)

    links_query = f"""
SELECT
  premises_id
FROM `{dataset_id}.pubs_premises_company_links`
WHERE premises_id IS NOT NULL
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY premises_id
  ORDER BY matched_at DESC, linked_at DESC, created_at DESC
) = 1
""".strip()
    link_rows = _fetch_query_rows(client, query=links_query, bq_location=bq_location)

    signals_by_premises: dict[str, dict[str, str]] = {}
    for row in signal_rows:
        premises_id = _string_or_none(row.get("premises_id"))
        signal_type = _string_or_none(row.get("signal_type"))
        if premises_id is None or signal_type is None:
            continue
        signal_value = _normalize_signal_value(row)
        if signal_value is None:
            continue
        signals_by_premises.setdefault(premises_id, {})[signal_type] = signal_value

    linked_premises_ids: set[str] = set()
    for row in link_rows:
        premises_id = _string_or_none(row.get("premises_id"))
        if premises_id is not None:
            linked_premises_ids.add(premises_id)

    ranking_inputs: list[PremisesRankingInput] = []
    for row in premises_rows:
        premises_id = _string_or_none(row.get("premises_id"))
        if premises_id is None:
            continue
        ranking_inputs.append(
            PremisesRankingInput(
                premises_id=premises_id,
                premises_status=_string_or_none(row.get("status")),
                signals=signals_by_premises.get(premises_id, {}),
                has_company_link=premises_id in linked_premises_ids,
            )
        )
    ranking_inputs.sort(key=lambda row: row.premises_id)
    return ranking_inputs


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
    *,
    client: BigQueryClient,
    target_table_ref: str,
    staging_table_ref: str,
    bq_location: str,
) -> None:
    updates = ",\n      ".join(f"{column_name} = source.{column_name}" for column_name in _MERGE_COLUMNS)
    insert_columns = ", ".join(_MERGE_COLUMNS)
    insert_values = ", ".join(f"source.{column_name}" for column_name in _MERGE_COLUMNS)
    merge_query = f"""
MERGE `{target_table_ref}` AS target
USING `{staging_table_ref}` AS source
ON target.premises_id = source.premises_id
  AND target.target_type = source.target_type
  AND target.computed_at = source.computed_at
WHEN MATCHED THEN
  UPDATE SET
      {updates}
WHEN NOT MATCHED THEN
  INSERT ({insert_columns})
  VALUES ({insert_values})
""".strip()
    _run_query(client, query=merge_query, bq_location=bq_location)


def _refresh_current_view(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> None:
    view_query = f"""
CREATE OR REPLACE VIEW `{dataset_id}.pubs_rankings_current` AS
WITH latest AS (
  SELECT premises_id, MAX(computed_at) AS computed_at
  FROM `{dataset_id}.pubs_rankings`
  GROUP BY premises_id
)
SELECT rankings.*
FROM `{dataset_id}.pubs_rankings` AS rankings
INNER JOIN latest
  ON latest.premises_id = rankings.premises_id
 AND latest.computed_at = rankings.computed_at
""".strip()
    _run_query(client, query=view_query, bq_location=bq_location)


def compute_pub_rankings(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
    source_run_id: str | None = None,
    observed_at: datetime | None = None,
) -> ComputePubRankingsResult:
    ensure_pubs_tables(client, dataset_id=dataset_id, bq_location=bq_location)
    target_table_ref = f"{dataset_id}.pubs_rankings"
    _ensure_columns(
        client,
        table_ref=target_table_ref,
        columns=_REQUIRED_RANKING_COLUMNS,
        bq_location=bq_location,
    )

    ranking_inputs = _load_ranking_inputs(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
    )
    ranking_rows = compute_rankings_for_premises(ranking_inputs)

    resolved_source_run_id = source_run_id or str(uuid4())
    resolved_observed_at = observed_at or datetime.now(timezone.utc)
    computed_at_value = _timestamp_string(resolved_observed_at)

    staged_rows: list[dict[str, Any]] = []
    for ranking_row in ranking_rows:
        staged_rows.append(
            {
                "ranking_id": (
                    f"{resolved_source_run_id}:{ranking_row.premises_id}:{ranking_row.target_type}"
                ),
                "premises_id": ranking_row.premises_id,
                "target_type": ranking_row.target_type,
                "score_total": ranking_row.score_total,
                "score_components_json": ranking_row.score_components_json,
                "reason_summary": ranking_row.reason_summary,
                "computed_at": computed_at_value,
                "source_run_id": resolved_source_run_id,
                "created_at": computed_at_value,
            }
        )

    if staged_rows:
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
            _stage_rows(client, staging_table_ref=staging_table_ref, rows=staged_rows)
            _merge_staging_to_target(
                client=client,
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

    _refresh_current_view(client=client, dataset_id=dataset_id, bq_location=bq_location)
    return ComputePubRankingsResult(
        source_run_id=resolved_source_run_id,
        premises_considered=len(ranking_inputs),
        rankings_upserted=len(staged_rows),
    )


def run_from_env(
    *,
    environ: Mapping[str, str] | None = None,
) -> ComputePubRankingsResult:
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
            "google-cloud-bigquery is required for pub ranking. "
            "Install it in your environment before running this job."
        ) from exc

    client: Any = bigquery.Client(project=bq_env.project_id)
    result = compute_pub_rankings(client=client, dataset_id=dataset_id, bq_location=bq_location)
    print(
        "pub ranking computation complete",
        f"source_run_id={result.source_run_id}",
        f"premises_considered={result.premises_considered}",
        f"rankings_upserted={result.rankings_upserted}",
        f"dataset={dataset_id}",
        f"location={bq_location}",
    )
    return result


def main() -> None:
    run_from_env()


if __name__ == "__main__":  # pragma: no cover
    main()
