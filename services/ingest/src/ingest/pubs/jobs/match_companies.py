from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import os
from typing import Any, Iterable, Mapping, Protocol, Sequence, cast
from uuid import uuid4

from ingest.bq import read_bq_env
from ingest.pubs.bq_schema import ensure_pubs_tables
from ingest.pubs.matching.company_matcher import (
    CompanyCandidate,
    select_best_company_match,
)
from ingest.pubs.matching.llm_matcher import LLMTieBreaker, StubLLMTieBreaker

_DEFAULT_MIN_MATCH_SCORE = 0.7
_DEFAULT_TIE_DELTA = 0.02

_REQUIRED_CANDIDATE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("premises_id", "STRING"),
    ("licence_holder_name", "STRING"),
    ("candidate_company_number", "STRING"),
    ("candidate_company_name", "STRING"),
    ("candidate_company_status", "STRING"),
    ("candidate_address_snippet", "STRING"),
    ("candidate_score_rule_based", "FLOAT64"),
    ("source_run_id", "STRING"),
    ("company_name", "STRING"),
    ("company_number", "STRING"),
    ("score", "FLOAT64"),
    ("created_at", "TIMESTAMP"),
)

_REQUIRED_LINK_COLUMNS: tuple[tuple[str, str], ...] = (
    ("link_id", "STRING"),
    ("premises_id", "STRING"),
    ("company_number", "STRING"),
    ("match_method", "STRING"),
    ("match_score", "FLOAT64"),
    ("match_explanation", "STRING"),
    ("matched_at", "TIMESTAMP"),
    ("source_run_id", "STRING"),
    ("company_id", "STRING"),
    ("relationship_type", "STRING"),
    ("confidence_score", "FLOAT64"),
    ("evidence", "JSON"),
    ("linked_at", "TIMESTAMP"),
    ("created_at", "TIMESTAMP"),
)

_MERGE_COLUMNS: tuple[str, ...] = (
    "link_id",
    "premises_id",
    "company_number",
    "match_method",
    "match_score",
    "match_explanation",
    "matched_at",
    "source_run_id",
    "company_id",
    "relationship_type",
    "confidence_score",
    "evidence",
    "linked_at",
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
class MatchCompaniesResult:
    source_run_id: str
    premises_considered: int
    links_upserted: int
    no_match_count: int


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
    return f"{dataset_id}.pubs_premises_company_links_staging_{source_run_id.replace('-', '_')}"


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
ON target.source_run_id = source.source_run_id
  AND target.premises_id = source.premises_id
WHEN MATCHED THEN
  UPDATE SET
      {updates}
WHEN NOT MATCHED THEN
  INSERT ({insert_columns})
  VALUES ({insert_values})
""".strip()
    _run_query(client, query=merge_query, bq_location=bq_location)


def _load_candidates_by_premises(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> dict[str, list[CompanyCandidate]]:
    table_ref = f"{dataset_id}.pubs_company_candidates"
    query = f"""
SELECT
  premises_id,
  licence_holder_name,
  COALESCE(candidate_company_number, company_number) AS company_number,
  COALESCE(candidate_company_name, company_name) AS company_name,
  candidate_company_status AS company_status,
  candidate_address_snippet AS address_snippet,
  COALESCE(candidate_score_rule_based, score) AS score
FROM `{table_ref}`
WHERE premises_id IS NOT NULL
  AND COALESCE(candidate_company_number, company_number) IS NOT NULL
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY premises_id, COALESCE(candidate_company_number, company_number)
  ORDER BY created_at DESC
) = 1
""".strip()
    rows = _fetch_query_rows(client, query=query, bq_location=bq_location)

    candidates_by_premises: dict[str, list[CompanyCandidate]] = {}
    for row in rows:
        premises_id = _string_or_none(row.get("premises_id"))
        company_number = _string_or_none(row.get("company_number"))
        score = _float_or_none(row.get("score"))
        if premises_id is None or company_number is None or score is None:
            continue

        candidate = CompanyCandidate(
            premises_id=premises_id,
            company_number=company_number,
            company_name=_string_or_none(row.get("company_name")),
            company_status=_string_or_none(row.get("company_status")),
            score=score,
            licence_holder_name=_string_or_none(row.get("licence_holder_name")),
            address_snippet=_string_or_none(row.get("address_snippet")),
        )
        candidates_by_premises.setdefault(premises_id, []).append(candidate)

    return candidates_by_premises


def _read_positive_float(
    *,
    raw_value: str | None,
    default: float,
    env_name: str,
) -> float:
    if raw_value is None:
        return default
    try:
        parsed = float(raw_value)
    except ValueError as exc:
        raise ValueError(f"{env_name} must be a positive number") from exc
    if parsed <= 0:
        raise ValueError(f"{env_name} must be a positive number")
    return parsed


def _read_bool(
    *,
    raw_value: str | None,
    default: bool,
) -> bool:
    if raw_value is None:
        return default
    lowered = raw_value.strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    raise ValueError("boolean env vars must be one of: true/false/1/0/yes/no/on/off")


def match_companies(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
    source_run_id: str | None = None,
    observed_at: datetime | None = None,
    min_match_score: float = _DEFAULT_MIN_MATCH_SCORE,
    tie_delta: float = _DEFAULT_TIE_DELTA,
    llm_matching_enabled: bool = False,
    llm_tie_breaker: LLMTieBreaker | None = None,
) -> MatchCompaniesResult:
    ensure_pubs_tables(client, dataset_id=dataset_id, bq_location=bq_location)
    _ensure_columns(
        client,
        table_ref=f"{dataset_id}.pubs_company_candidates",
        columns=_REQUIRED_CANDIDATE_COLUMNS,
        bq_location=bq_location,
    )
    _ensure_columns(
        client,
        table_ref=f"{dataset_id}.pubs_premises_company_links",
        columns=_REQUIRED_LINK_COLUMNS,
        bq_location=bq_location,
    )

    candidates_by_premises = _load_candidates_by_premises(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
    )
    premises_ids = sorted(candidates_by_premises.keys())

    resolved_source_run_id = source_run_id or str(uuid4())
    resolved_observed_at = observed_at or datetime.now(timezone.utc)
    matched_at_value = _timestamp_string(resolved_observed_at)

    if llm_matching_enabled and llm_tie_breaker is None:
        llm_tie_breaker = StubLLMTieBreaker()

    staged_rows: list[dict[str, Any]] = []
    no_match_count = 0
    for premises_id in premises_ids:
        match = select_best_company_match(
            candidates_by_premises[premises_id],
            min_match_score=min_match_score,
            tie_delta=tie_delta,
            llm_matching_enabled=llm_matching_enabled,
            llm_tie_breaker=llm_tie_breaker,
        )
        if match is None:
            no_match_count += 1
            continue

        staged_rows.append(
            {
                "link_id": f"{resolved_source_run_id}:{premises_id}",
                "premises_id": premises_id,
                "company_number": match.company_number,
                "match_method": match.match_method,
                "match_score": match.match_score,
                "match_explanation": match.match_explanation,
                "matched_at": matched_at_value,
                "source_run_id": resolved_source_run_id,
                "company_id": match.company_number,
                "relationship_type": "operator",
                "confidence_score": match.match_score,
                "evidence": {
                    "company_name": match.company_name,
                    "company_status": match.company_status,
                    "match_explanation": match.match_explanation,
                },
                "linked_at": matched_at_value,
                "created_at": matched_at_value,
            }
        )

    if not staged_rows:
        return MatchCompaniesResult(
            source_run_id=resolved_source_run_id,
            premises_considered=len(premises_ids),
            links_upserted=0,
            no_match_count=no_match_count,
        )

    target_table_ref = f"{dataset_id}.pubs_premises_company_links"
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

    return MatchCompaniesResult(
        source_run_id=resolved_source_run_id,
        premises_considered=len(premises_ids),
        links_upserted=len(staged_rows),
        no_match_count=no_match_count,
    )


def run_from_env(
    *,
    environ: Mapping[str, str] | None = None,
) -> MatchCompaniesResult:
    env = os.environ if environ is None else environ
    bq_location = env.get("BQ_LOCATION")
    if not bq_location:
        raise SystemExit("BQ_LOCATION env var is required")

    min_match_score = _read_positive_float(
        raw_value=env.get("COMPANY_MATCH_MIN_SCORE"),
        default=_DEFAULT_MIN_MATCH_SCORE,
        env_name="COMPANY_MATCH_MIN_SCORE",
    )
    tie_delta = _read_positive_float(
        raw_value=env.get("COMPANY_MATCH_TIE_DELTA"),
        default=_DEFAULT_TIE_DELTA,
        env_name="COMPANY_MATCH_TIE_DELTA",
    )
    llm_matching_enabled = _read_bool(
        raw_value=env.get("LLM_MATCHING_ENABLED"),
        default=False,
    )

    bq_env = read_bq_env(environ=dict(env))
    dataset_id = f"{bq_env.project_id}.{bq_env.dataset_id}"

    try:
        from google.cloud import bigquery  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise SystemExit(
            "google-cloud-bigquery is required for company matching. "
            "Install it in your environment before running this job."
        ) from exc

    client: Any = bigquery.Client(project=bq_env.project_id)
    result = match_companies(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
        min_match_score=min_match_score,
        tie_delta=tie_delta,
        llm_matching_enabled=llm_matching_enabled,
    )
    print(
        "company matching complete",
        f"source_run_id={result.source_run_id}",
        f"premises_considered={result.premises_considered}",
        f"links_upserted={result.links_upserted}",
        f"no_match_count={result.no_match_count}",
        f"dataset={dataset_id}",
        f"location={bq_location}",
        f"llm_matching_enabled={llm_matching_enabled}",
    )
    return result


def main() -> None:
    run_from_env()


if __name__ == "__main__":  # pragma: no cover
    main()
