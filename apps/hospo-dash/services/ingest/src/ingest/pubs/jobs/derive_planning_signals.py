from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
import os
import re
from typing import Any, Iterable, Mapping, Protocol, Sequence, cast
from uuid import uuid4

from ingest.bq import read_bq_env
from ingest.pubs.bq_schema import ensure_pubs_tables
from ingest.pubs.normalize import normalize_address_lines, normalize_postcode, normalize_whitespace

_REQUIRED_SIGNALS_COLUMNS: tuple[tuple[str, str], ...] = (
    ("signal_confidence", "FLOAT64"),
    ("source", "STRING"),
    ("source_id", "STRING"),
    ("is_primary", "BOOL"),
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

_SIGNAL_TYPE_CHANGE_OF_USE = "planning_change_of_use_pub"
_SIGNAL_TYPE_REDEVELOPMENT_RISK = "planning_redevelopment_risk"

_CHANGE_OF_USE_PATTERN = re.compile(
    r"\bchange\s+of\s+use\b.{0,100}\b(public\s+house|pub)\b"
    r"|\b(public\s+house|pub)\b.{0,100}\bchange\s+of\s+use\b"
    r"|\bloss\s+of\s+(a\s+)?(public\s+house|pub)\b",
    flags=re.IGNORECASE,
)

_REDEVELOPMENT_RISK_PATTERN = re.compile(
    r"\b(demolition|redevelop(?:ment|ed|ing)?|replacement)\b.{0,100}\b(public\s+house|pub)\b"
    r"|\b(public\s+house|pub)\b.{0,100}\b(demolition|redevelop(?:ment|ed|ing)?|replacement)\b",
    flags=re.IGNORECASE,
)

_ADDRESS_STOP_WORDS: frozenset[str] = frozenset(
    {
        "AND",
        "AVENUE",
        "BUILDING",
        "FLAT",
        "HOUSE",
        "LANE",
        "LONDON",
        "PUBLIC",
        "PUB",
        "ROAD",
        "STREET",
        "THE",
        "UNIT",
    }
)

_MIN_JOIN_SCORE = 0.48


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
class _PremisesRecord:
    premises_id: str
    address_full: str
    postcode: str


@dataclass(frozen=True)
class _PlanningRecord:
    source_id: str
    source_record_id: str
    application_ref: str | None
    description: str
    address: str
    postcode: str
    status: str | None
    decision: str | None
    application_date: str | None
    ingested_at: datetime | None


@dataclass(frozen=True)
class _KeywordMatch:
    signal_type: str
    explanation: str
    match_snippet: str


@dataclass(frozen=True)
class _PlanningJoin:
    premises_id: str
    score: float
    address_similarity: float
    number_overlap: bool
    signal_confidence: float
    join_quality: str


@dataclass(frozen=True)
class _MatchedPlanningRecord:
    planning_record: _PlanningRecord
    planning_join: _PlanningJoin
    keyword_matches: tuple[_KeywordMatch, ...]


@dataclass(frozen=True)
class DerivePlanningSignalsResult:
    source_run_id: str
    planning_records_considered: int
    planning_records_matched: int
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


def _timestamp_string(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _tokenize_address(value: str | None) -> set[str]:
    normalized_lines = normalize_address_lines((value,))
    if not normalized_lines:
        return set()

    tokens: set[str] = set()
    for line in normalized_lines:
        for token in line.split(" "):
            cleaned = token.strip()
            if not cleaned:
                continue
            if cleaned in _ADDRESS_STOP_WORDS:
                continue
            if len(cleaned) < 2 and not cleaned.isdigit():
                continue
            tokens.add(cleaned)
    return tokens


def _jaccard_similarity(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    union = left | right
    if not union:
        return 0.0
    return len(left & right) / len(union)


def _score_join(planning_address: str, premises_address: str) -> tuple[float, float, bool]:
    planning_tokens = _tokenize_address(planning_address)
    premises_tokens = _tokenize_address(premises_address)

    address_similarity = _jaccard_similarity(planning_tokens, premises_tokens)
    planning_numbers = {token for token in planning_tokens if token.isdigit()}
    premises_numbers = {token for token in premises_tokens if token.isdigit()}
    number_overlap = bool(planning_numbers and premises_numbers and planning_numbers & premises_numbers)

    score = address_similarity
    if number_overlap:
        score = min(1.0, score + 0.1)
    return score, address_similarity, number_overlap


def _confidence_for_score(score: float) -> tuple[float, str]:
    if score >= 0.82:
        return 0.9, "high"
    if score >= 0.66:
        return 0.78, "medium"
    return 0.64, "low"


def _extract_match_snippet(description: str, *, pattern: re.Pattern[str]) -> str | None:
    matched = pattern.search(description)
    if matched is None:
        return None

    left = max(0, matched.start() - 36)
    right = min(len(description), matched.end() + 36)
    snippet = normalize_whitespace(description[left:right])
    if not snippet:
        return None
    if left > 0:
        snippet = f"...{snippet}"
    if right < len(description):
        snippet = f"{snippet}..."
    return snippet


def _match_signal_keywords(description: str) -> tuple[_KeywordMatch, ...]:
    normalized_description = normalize_whitespace(description)
    if not normalized_description:
        return ()

    matches: list[_KeywordMatch] = []
    change_snippet = _extract_match_snippet(
        normalized_description,
        pattern=_CHANGE_OF_USE_PATTERN,
    )
    if change_snippet:
        matches.append(
            _KeywordMatch(
                signal_type=_SIGNAL_TYPE_CHANGE_OF_USE,
                explanation="Planning application mentions change of use from a public house.",
                match_snippet=change_snippet,
            )
        )

    redevelopment_snippet = _extract_match_snippet(
        normalized_description,
        pattern=_REDEVELOPMENT_RISK_PATTERN,
    )
    if redevelopment_snippet:
        matches.append(
            _KeywordMatch(
                signal_type=_SIGNAL_TYPE_REDEVELOPMENT_RISK,
                explanation="Planning application mentions demolition or redevelopment risk for a pub.",
                match_snippet=redevelopment_snippet,
            )
        )

    return tuple(matches)


def _load_premises_by_postcode(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> dict[str, list[_PremisesRecord]]:
    query = f"""
SELECT
  premises_id,
  address_full,
  postcode
FROM `{dataset_id}.pubs_premises`
WHERE premises_id IS NOT NULL
  AND postcode IS NOT NULL
""".strip()
    rows = _fetch_query_rows(client, query=query, bq_location=bq_location)

    indexed: dict[str, list[_PremisesRecord]] = defaultdict(list)
    for row in rows:
        premises_id = _string_or_none(row.get("premises_id"))
        normalized_postcode = normalize_postcode(_string_or_none(row.get("postcode")))
        if premises_id is None or not normalized_postcode:
            continue
        indexed[normalized_postcode].append(
            _PremisesRecord(
                premises_id=premises_id,
                address_full=_string_or_none(row.get("address_full")) or "",
                postcode=normalized_postcode,
            )
        )

    for postcode_rows in indexed.values():
        postcode_rows.sort(key=lambda row: row.premises_id)
    return indexed


def _load_latest_planning_rows(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> list[_PlanningRecord]:
    query = f"""
SELECT
  source_id,
  source_record_id,
  application_ref,
  application_description,
  application_address,
  postcode,
  application_status,
  application_decision,
  application_date,
  ingested_at
FROM `{dataset_id}.pubs_raw_planning`
WHERE source_id IS NOT NULL
  AND source_record_id IS NOT NULL
  AND application_description IS NOT NULL
  AND application_address IS NOT NULL
  AND postcode IS NOT NULL
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY source_id, source_record_id
  ORDER BY ingested_at DESC
) = 1
""".strip()
    rows = _fetch_query_rows(client, query=query, bq_location=bq_location)

    records: list[_PlanningRecord] = []
    for row in rows:
        source_id = _string_or_none(row.get("source_id"))
        source_record_id = _string_or_none(row.get("source_record_id"))
        description = _string_or_none(row.get("application_description"))
        address = _string_or_none(row.get("application_address"))
        normalized_postcode = normalize_postcode(_string_or_none(row.get("postcode")))
        if source_id is None or source_record_id is None:
            continue
        if description is None or address is None or not normalized_postcode:
            continue
        records.append(
            _PlanningRecord(
                source_id=source_id,
                source_record_id=source_record_id,
                application_ref=_string_or_none(row.get("application_ref")),
                description=description,
                address=address,
                postcode=normalized_postcode,
                status=_string_or_none(row.get("application_status")),
                decision=_string_or_none(row.get("application_decision")),
                application_date=_string_or_none(row.get("application_date")),
                ingested_at=_parse_datetime(row.get("ingested_at")),
            )
        )

    records.sort(key=lambda row: (row.source_id, row.source_record_id))
    return records


def _best_join_for_planning(
    planning_row: _PlanningRecord,
    *,
    premises_by_postcode: Mapping[str, Sequence[_PremisesRecord]],
) -> _PlanningJoin | None:
    premises_candidates = premises_by_postcode.get(planning_row.postcode, ())
    if not premises_candidates:
        return None

    best_join: _PlanningJoin | None = None
    for premises in premises_candidates:
        score, address_similarity, number_overlap = _score_join(
            planning_row.address,
            premises.address_full,
        )
        if score < _MIN_JOIN_SCORE:
            continue
        if address_similarity < 0.36 and not number_overlap:
            continue

        signal_confidence, join_quality = _confidence_for_score(score)
        candidate = _PlanningJoin(
            premises_id=premises.premises_id,
            score=score,
            address_similarity=address_similarity,
            number_overlap=number_overlap,
            signal_confidence=signal_confidence,
            join_quality=join_quality,
        )
        if best_join is None:
            best_join = candidate
            continue

        candidate_key = (
            candidate.score,
            candidate.address_similarity,
            candidate.number_overlap,
            candidate.premises_id,
        )
        best_key = (
            best_join.score,
            best_join.address_similarity,
            best_join.number_overlap,
            best_join.premises_id,
        )
        if candidate_key > best_key:
            best_join = candidate

    return best_join


def _build_signal_rows(
    matched_planning_rows: Sequence[_MatchedPlanningRecord],
    *,
    source_run_id: str,
    created_at: datetime,
) -> list[dict[str, Any]]:
    created_at_value = _timestamp_string(created_at)
    rows: list[dict[str, Any]] = []
    for matched in matched_planning_rows:
        planning_row = matched.planning_record
        planning_join = matched.planning_join

        observed_at = (
            _parse_datetime(planning_row.application_date)
            or planning_row.ingested_at
            or created_at
        )
        observed_at_value = _timestamp_string(observed_at)
        planning_source_id = f"{planning_row.source_id}:{planning_row.source_record_id}"

        for keyword_match in matched.keyword_matches:
            signal_payload: dict[str, Any] = {
                "source": "planning",
                "source_id": planning_source_id,
                "source_run_id": source_run_id,
                "application_ref": planning_row.application_ref,
                "application_status": planning_row.status,
                "application_decision": planning_row.decision,
                "application_date": planning_row.application_date,
                "match_snippet": keyword_match.match_snippet,
                "join": {
                    "quality": planning_join.join_quality,
                    "score": round(planning_join.score, 4),
                    "address_similarity": round(planning_join.address_similarity, 4),
                    "number_overlap": planning_join.number_overlap,
                    "postcode": planning_row.postcode,
                },
            }

            rows.append(
                {
                    "signal_id": (
                        f"{keyword_match.signal_type}:{planning_join.premises_id}:"
                        f"planning:{planning_source_id}"
                    ),
                    "premises_id": planning_join.premises_id,
                    "signal_type": keyword_match.signal_type,
                    "signal_value": keyword_match.explanation,
                    "signal_confidence": planning_join.signal_confidence,
                    "is_primary": True,
                    "numeric_value": None,
                    "signal_payload": signal_payload,
                    "source": "planning",
                    "source_id": planning_source_id,
                    "observed_at": observed_at_value,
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


def _build_staging_table_ref(dataset_id: str, source_run_id: str) -> str:
    return f"{dataset_id}.pubs_signals_planning_staging_{source_run_id.replace('-', '_')}"


def derive_planning_signals(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
    source_run_id: str | None = None,
    observed_at: datetime | None = None,
) -> DerivePlanningSignalsResult:
    ensure_pubs_tables(client, dataset_id=dataset_id, bq_location=bq_location)

    target_table_ref = f"{dataset_id}.pubs_signals"
    _ensure_columns(
        client,
        table_ref=target_table_ref,
        columns=_REQUIRED_SIGNALS_COLUMNS,
        bq_location=bq_location,
    )

    premises_by_postcode = _load_premises_by_postcode(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
    )
    planning_rows = _load_latest_planning_rows(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
    )
    resolved_source_run_id = source_run_id or str(uuid4())

    if not planning_rows or not premises_by_postcode:
        return DerivePlanningSignalsResult(
            source_run_id=resolved_source_run_id,
            planning_records_considered=len(planning_rows),
            planning_records_matched=0,
            signal_rows_upserted=0,
        )

    matched_planning_rows: list[_MatchedPlanningRecord] = []
    for planning_row in planning_rows:
        keyword_matches = _match_signal_keywords(planning_row.description)
        if not keyword_matches:
            continue

        planning_join = _best_join_for_planning(
            planning_row,
            premises_by_postcode=premises_by_postcode,
        )
        if planning_join is None:
            continue

        matched_planning_rows.append(
            _MatchedPlanningRecord(
                planning_record=planning_row,
                planning_join=planning_join,
                keyword_matches=keyword_matches,
            )
        )

    resolved_observed_at = observed_at or datetime.now(timezone.utc)
    signal_rows = _build_signal_rows(
        matched_planning_rows,
        source_run_id=resolved_source_run_id,
        created_at=resolved_observed_at,
    )
    if not signal_rows:
        return DerivePlanningSignalsResult(
            source_run_id=resolved_source_run_id,
            planning_records_considered=len(planning_rows),
            planning_records_matched=0,
            signal_rows_upserted=0,
        )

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

    return DerivePlanningSignalsResult(
        source_run_id=resolved_source_run_id,
        planning_records_considered=len(planning_rows),
        planning_records_matched=len(matched_planning_rows),
        signal_rows_upserted=len(signal_rows),
    )


def run_from_env(*, environ: Mapping[str, str] | None = None) -> DerivePlanningSignalsResult:
    env = os.environ if environ is None else environ
    bq_location = env.get("BQ_LOCATION")
    if not bq_location:
        raise SystemExit("BQ_LOCATION env var is required")

    try:
        bq_env = read_bq_env(environ=dict(env))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    try:
        from google.cloud import bigquery  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise SystemExit(
            "google-cloud-bigquery is required for planning signal derivation. "
            "Install it in your environment before running this job."
        ) from exc

    dataset_id = f"{bq_env.project_id}.{bq_env.dataset_id}"
    client: Any = bigquery.Client(project=bq_env.project_id)
    result = derive_planning_signals(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
    )
    print(
        "planning signal derivation complete",
        f"source_run_id={result.source_run_id}",
        f"planning_records_considered={result.planning_records_considered}",
        f"planning_records_matched={result.planning_records_matched}",
        f"signal_rows_upserted={result.signal_rows_upserted}",
        f"dataset={dataset_id}",
        f"location={bq_location}",
    )
    return result


def main() -> None:
    run_from_env()


if __name__ == "__main__":  # pragma: no cover
    main()
