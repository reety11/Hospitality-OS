from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import os
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence, cast
from uuid import uuid4

from ingest.bq import read_bq_env
from ingest.pubs.bq_schema import ensure_pubs_tables
from ingest.pubs.companieshouse import get_company_profile, search_companies
from ingest.pubs.normalize import normalize_name, normalize_postcode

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
_ACTIVE_COMPANY_STATUSES: frozenset[str] = frozenset({"active"})

_DEFAULT_MAX_CANDIDATES_PER_PREMISES = 10

_REQUIRED_PREMISES_COLUMNS: tuple[tuple[str, str], ...] = (
    ("premises_id", "STRING"),
    ("postcode", "STRING"),
)
_REQUIRED_PREMISES_SOURCES_COLUMNS: tuple[tuple[str, str], ...] = (
    ("premises_id", "STRING"),
    ("source_system", "STRING"),
    ("source_record_id", "STRING"),
)
_REQUIRED_RAW_LICENSING_COLUMNS: tuple[tuple[str, str], ...] = (
    ("licence_ref", "STRING"),
    ("row_hash", "STRING"),
    ("licence_holder_name", "STRING"),
    ("licence_status", "STRING"),
    ("postcode", "STRING"),
    ("ingested_at", "TIMESTAMP"),
)
_REQUIRED_COMPANY_CANDIDATES_COLUMNS: tuple[tuple[str, str], ...] = (
    ("candidate_id", "STRING"),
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
    ("match_method", "STRING"),
    ("score", "FLOAT64"),
    ("evidence", "JSON"),
    ("created_at", "TIMESTAMP"),
)

_MERGE_COLUMNS: tuple[str, ...] = (
    "candidate_id",
    "premises_id",
    "licence_holder_name",
    "candidate_company_number",
    "candidate_company_name",
    "candidate_company_status",
    "candidate_address_snippet",
    "candidate_score_rule_based",
    "source_run_id",
    "company_name",
    "company_number",
    "match_method",
    "score",
    "evidence",
    "created_at",
)

CompaniesSearchFn = Callable[[str], Mapping[str, Any]]
CompanyProfileFn = Callable[[str], Mapping[str, Any]]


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
class _PremisesCandidateInput:
    premises_id: str
    licence_holder_name: str
    premises_postcode: str | None


@dataclass(frozen=True)
class _ScoreBreakdown:
    score: float
    name_similarity: float
    postcode_match: bool
    company_postcode: str | None


@dataclass(frozen=True)
class FindCompanyCandidatesResult:
    source_run_id: str
    premises_considered: int
    candidate_rows_upserted: int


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


def _timestamp_string(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _normalize_postcode_or_none(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = normalize_postcode(value)
    return normalized if normalized else None


def _tokenize_name(value: str | None) -> frozenset[str]:
    normalized = normalize_name(value)
    if not normalized:
        return frozenset()
    return frozenset(token for token in normalized.split() if token)


def _jaccard_similarity(left: frozenset[str], right: frozenset[str]) -> float:
    if not left or not right:
        return 0.0
    intersection = left & right
    union = left | right
    return len(intersection) / len(union)


def _is_active_company_status(status: str | None) -> bool:
    if status is None:
        return False
    return status.strip().lower() in _ACTIVE_COMPANY_STATUSES


def _score_rule_based(
    *,
    licence_holder_name: str,
    candidate_company_name: str | None,
    premises_postcode: str | None,
    company_postcode: str | None,
    candidate_company_status: str | None,
) -> _ScoreBreakdown:
    name_similarity = _jaccard_similarity(
        _tokenize_name(licence_holder_name),
        _tokenize_name(candidate_company_name),
    )

    normalized_premises_postcode = _normalize_postcode_or_none(premises_postcode)
    normalized_company_postcode = _normalize_postcode_or_none(company_postcode)
    postcode_match = (
        normalized_premises_postcode is not None
        and normalized_company_postcode is not None
        and normalized_premises_postcode == normalized_company_postcode
    )

    score = 0.75 * name_similarity
    if postcode_match:
        score += 0.2
    if _is_active_company_status(candidate_company_status):
        score += 0.05

    clamped = min(1.0, max(0.0, score))
    return _ScoreBreakdown(
        score=round(clamped, 6),
        name_similarity=round(name_similarity, 6),
        postcode_match=postcode_match,
        company_postcode=normalized_company_postcode,
    )


def _safe_mapping(value: Any) -> Mapping[str, Any] | None:
    if isinstance(value, Mapping):
        return cast(Mapping[str, Any], value)
    return None


def _address_snippet_from_profile(profile: Mapping[str, Any]) -> str | None:
    office = _safe_mapping(profile.get("registered_office_address"))
    if office is None:
        return None

    parts: list[str] = []
    for key in (
        "premises",
        "address_line_1",
        "address_line_2",
        "locality",
        "region",
        "postal_code",
    ):
        value = _string_or_none(office.get(key))
        if value is not None:
            parts.append(value)
    if not parts:
        return None
    return ", ".join(parts)


def _extract_search_items(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw_items = payload.get("items")
    if not isinstance(raw_items, Sequence):
        return []

    items: list[Mapping[str, Any]] = []
    for raw_item in raw_items:
        if isinstance(raw_item, Mapping):
            items.append(cast(Mapping[str, Any], raw_item))
    return items


def _dedupe_items_by_company_number(
    items: Sequence[Mapping[str, Any]],
    *,
    max_items: int,
) -> list[Mapping[str, Any]]:
    selected: list[Mapping[str, Any]] = []
    seen_company_numbers: set[str] = set()
    for item in items:
        company_number = _string_or_none(item.get("company_number"))
        if company_number is None or company_number in seen_company_numbers:
            continue
        seen_company_numbers.add(company_number)
        selected.append(item)
        if len(selected) >= max_items:
            break
    return selected


def _load_premises_candidate_inputs(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> list[_PremisesCandidateInput]:
    active_statuses = ", ".join(f"'{status}'" for status in sorted(_LICENSE_OPEN_STATUSES))
    closed_statuses = ", ".join(f"'{status}'" for status in sorted(_LICENSE_CLOSED_STATUSES))
    query = f"""
WITH latest_licensing AS (
  SELECT
    ps.premises_id,
    rl.licence_holder_name,
    rl.postcode AS licence_postcode,
    rl.licence_status,
    rl.ingested_at
  FROM `{dataset_id}.pubs_premises_sources` AS ps
  JOIN `{dataset_id}.pubs_raw_licences` AS rl
    ON ps.source_system = 'licensing'
    AND ps.source_record_id = COALESCE(rl.licence_ref, rl.row_hash)
  WHERE rl.licence_holder_name IS NOT NULL
    AND TRIM(rl.licence_holder_name) != ''
  QUALIFY ROW_NUMBER() OVER (
    PARTITION BY ps.premises_id
    ORDER BY
      CASE
        WHEN LOWER(COALESCE(rl.licence_status, '')) IN ({active_statuses}) THEN 2
        WHEN LOWER(COALESCE(rl.licence_status, '')) IN ({closed_statuses}) THEN 0
        ELSE 1
      END DESC,
      rl.ingested_at DESC
  ) = 1
)
SELECT
  p.premises_id,
  latest_licensing.licence_holder_name,
  COALESCE(
    NULLIF(TRIM(p.postcode), ''),
    NULLIF(TRIM(latest_licensing.licence_postcode), '')
  ) AS premises_postcode
FROM `{dataset_id}.pubs_premises` AS p
JOIN latest_licensing
  ON latest_licensing.premises_id = p.premises_id
WHERE p.premises_id IS NOT NULL
  AND latest_licensing.licence_holder_name IS NOT NULL
  AND TRIM(latest_licensing.licence_holder_name) != ''
""".strip()
    rows = _fetch_query_rows(client, query=query, bq_location=bq_location)

    candidates: list[_PremisesCandidateInput] = []
    for row in rows:
        premises_id = _string_or_none(row.get("premises_id"))
        licence_holder_name = _string_or_none(row.get("licence_holder_name"))
        if premises_id is None or licence_holder_name is None:
            continue
        candidates.append(
            _PremisesCandidateInput(
                premises_id=premises_id,
                licence_holder_name=licence_holder_name,
                premises_postcode=_string_or_none(row.get("premises_postcode")),
            )
        )
    return candidates


def _build_staging_table_ref(dataset_id: str, source_run_id: str) -> str:
    return f"{dataset_id}.pubs_company_candidates_staging_{source_run_id.replace('-', '_')}"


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
  AND target.candidate_company_number = source.candidate_company_number
WHEN MATCHED THEN
  UPDATE SET
      {updates}
WHEN NOT MATCHED THEN
  INSERT ({insert_columns})
  VALUES ({insert_values})
""".strip()
    _run_query(client, query=merge_query, bq_location=bq_location)


def _read_positive_int(
    *,
    raw_value: str | None,
    default: int,
    env_name: str,
) -> int:
    if raw_value is None:
        return default
    try:
        parsed = int(raw_value)
    except ValueError as exc:
        raise ValueError(f"{env_name} must be a positive integer") from exc
    if parsed <= 0:
        raise ValueError(f"{env_name} must be a positive integer")
    return parsed


def find_company_candidates(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
    source_run_id: str | None = None,
    observed_at: datetime | None = None,
    search_companies_fn: CompaniesSearchFn = search_companies,
    get_company_profile_fn: CompanyProfileFn = get_company_profile,
    max_candidates_per_premises: int = _DEFAULT_MAX_CANDIDATES_PER_PREMISES,
) -> FindCompanyCandidatesResult:
    if max_candidates_per_premises <= 0:
        raise ValueError("max_candidates_per_premises must be a positive integer")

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
        table_ref=f"{dataset_id}.pubs_raw_licences",
        columns=_REQUIRED_RAW_LICENSING_COLUMNS,
        bq_location=bq_location,
    )
    _ensure_columns(
        client,
        table_ref=f"{dataset_id}.pubs_company_candidates",
        columns=_REQUIRED_COMPANY_CANDIDATES_COLUMNS,
        bq_location=bq_location,
    )

    resolved_source_run_id = source_run_id or str(uuid4())
    resolved_observed_at = observed_at or datetime.now(timezone.utc)
    created_at_value = _timestamp_string(resolved_observed_at)

    premises_inputs = _load_premises_candidate_inputs(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
    )
    if not premises_inputs:
        return FindCompanyCandidatesResult(
            source_run_id=resolved_source_run_id,
            premises_considered=0,
            candidate_rows_upserted=0,
        )

    profile_cache: dict[str, Mapping[str, Any]] = {}
    staged_rows: list[dict[str, Any]] = []
    for premises_input in premises_inputs:
        search_response = search_companies_fn(premises_input.licence_holder_name)
        search_items = _dedupe_items_by_company_number(
            _extract_search_items(search_response),
            max_items=max_candidates_per_premises,
        )
        for search_item in search_items:
            candidate_company_number = _string_or_none(search_item.get("company_number"))
            if candidate_company_number is None:
                continue

            profile = profile_cache.get(candidate_company_number)
            if profile is None:
                profile_response = get_company_profile_fn(candidate_company_number)
                profile = (
                    cast(Mapping[str, Any], profile_response)
                    if isinstance(profile_response, Mapping)
                    else {}
                )
                profile_cache[candidate_company_number] = profile

            candidate_company_name = _string_or_none(search_item.get("title")) or _string_or_none(
                profile.get("company_name")
            )
            candidate_company_status = _string_or_none(search_item.get("company_status")) or _string_or_none(
                profile.get("company_status")
            )
            registered_office = _safe_mapping(profile.get("registered_office_address"))
            company_postcode = (
                _string_or_none(registered_office.get("postal_code"))
                if registered_office is not None
                else None
            )
            score = _score_rule_based(
                licence_holder_name=premises_input.licence_holder_name,
                candidate_company_name=candidate_company_name,
                premises_postcode=premises_input.premises_postcode,
                company_postcode=company_postcode,
                candidate_company_status=candidate_company_status,
            )

            candidate_address_snippet = _string_or_none(search_item.get("address_snippet"))
            if candidate_address_snippet is None:
                candidate_address_snippet = _address_snippet_from_profile(profile)

            staged_rows.append(
                {
                    "candidate_id": (
                        f"{resolved_source_run_id}:{premises_input.premises_id}:{candidate_company_number}"
                    ),
                    "premises_id": premises_input.premises_id,
                    "licence_holder_name": premises_input.licence_holder_name,
                    "candidate_company_number": candidate_company_number,
                    "candidate_company_name": candidate_company_name,
                    "candidate_company_status": candidate_company_status,
                    "candidate_address_snippet": candidate_address_snippet,
                    "candidate_score_rule_based": score.score,
                    "source_run_id": resolved_source_run_id,
                    "company_name": candidate_company_name,
                    "company_number": candidate_company_number,
                    "match_method": "rule_based",
                    "score": score.score,
                    "evidence": {
                        "name_similarity": score.name_similarity,
                        "postcode_match": score.postcode_match,
                        "premises_postcode": _normalize_postcode_or_none(
                            premises_input.premises_postcode
                        ),
                        "company_postcode": score.company_postcode,
                    },
                    "created_at": created_at_value,
                }
            )

    if not staged_rows:
        return FindCompanyCandidatesResult(
            source_run_id=resolved_source_run_id,
            premises_considered=len(premises_inputs),
            candidate_rows_upserted=0,
        )

    staged_rows.sort(
        key=lambda row: (
            cast(str, row["premises_id"]),
            -cast(float, row["candidate_score_rule_based"]),
            cast(str, row["candidate_company_number"]),
        )
    )

    target_table_ref = f"{dataset_id}.pubs_company_candidates"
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

    return FindCompanyCandidatesResult(
        source_run_id=resolved_source_run_id,
        premises_considered=len(premises_inputs),
        candidate_rows_upserted=len(staged_rows),
    )


def run_from_env(
    *,
    environ: Mapping[str, str] | None = None,
) -> FindCompanyCandidatesResult:
    env = os.environ if environ is None else environ
    bq_location = env.get("BQ_LOCATION")
    if not bq_location:
        raise SystemExit("BQ_LOCATION env var is required")

    max_candidates_per_premises = _read_positive_int(
        raw_value=env.get("CH_CANDIDATES_MAX_PER_PREMISES"),
        default=_DEFAULT_MAX_CANDIDATES_PER_PREMISES,
        env_name="CH_CANDIDATES_MAX_PER_PREMISES",
    )
    bq_env = read_bq_env(environ=dict(env))
    dataset_id = f"{bq_env.project_id}.{bq_env.dataset_id}"

    try:
        from google.cloud import bigquery  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise SystemExit(
            "google-cloud-bigquery is required for company candidate generation. "
            "Install it in your environment before running this job."
        ) from exc

    client: Any = bigquery.Client(project=bq_env.project_id)
    result = find_company_candidates(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
        max_candidates_per_premises=max_candidates_per_premises,
    )
    print(
        "company candidates generation complete",
        f"source_run_id={result.source_run_id}",
        f"premises_considered={result.premises_considered}",
        f"candidate_rows_upserted={result.candidate_rows_upserted}",
        f"dataset={dataset_id}",
        f"location={bq_location}",
    )
    return result


def main() -> None:
    run_from_env()


if __name__ == "__main__":  # pragma: no cover
    main()
