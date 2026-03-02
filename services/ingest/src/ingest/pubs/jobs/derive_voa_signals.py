from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
import os
from typing import Any, Iterable, Mapping, Protocol, Sequence, cast
from uuid import uuid4

from ingest.bq import read_bq_env
from ingest.pubs.bq_schema import ensure_pubs_tables
from ingest.pubs.normalize import normalize_name, normalize_postcode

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

_SIGNAL_TYPE_RATEABLE_VALUE = "voa_rateable_value"
_SIGNAL_TYPE_DESCRIPTION = "voa_description"
_MIN_MATCH_SCORE = 0.48
_STOP_WORDS: frozenset[str] = frozenset(
    {
        "AND",
        "BAR",
        "HOUSE",
        "INN",
        "LTD",
        "LIMITED",
        "PH",
        "PREMISES",
        "PUB",
        "PUBLIC",
        "THE",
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
class _PremisesRecord:
    premises_id: str
    name: str
    address_full: str
    postcode: str


@dataclass(frozen=True)
class _VOARecord:
    source_id: str
    list_year: str | None
    assessment_reference: str | None
    hered_address: str
    postcode: str
    primary_description: str
    secondary_description: str
    rateable_value: int | None
    observed_at: datetime | None


@dataclass(frozen=True)
class _VOAMatch:
    premises_id: str
    voa_record: _VOARecord
    score: float
    address_score: float
    name_score: float
    has_number_overlap: bool
    signal_confidence: float
    join_quality: str


@dataclass(frozen=True)
class DeriveVOASignalsResult:
    source_run_id: str
    premises_considered: int
    premises_matched: int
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


def _int_or_none(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None

    cleaned = str(value).replace(",", "").strip()
    if not cleaned:
        return None
    try:
        return int(cleaned)
    except ValueError:
        return None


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


def _tokenize(value: str | None) -> set[str]:
    normalized = normalize_name(value)
    if not normalized:
        return set()

    tokens: set[str] = set()
    for token in normalized.split(" "):
        cleaned = token.strip()
        if not cleaned:
            continue
        if cleaned in _STOP_WORDS:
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


def _score_candidate(premises: _PremisesRecord, voa_record: _VOARecord) -> tuple[float, float, float, bool]:
    premises_address_tokens = _tokenize(premises.address_full)
    premises_name_tokens = _tokenize(premises.name)

    voa_address_tokens = _tokenize(voa_record.hered_address)
    voa_description_tokens = _tokenize(
        " ".join(part for part in (voa_record.primary_description, voa_record.secondary_description) if part)
    )

    address_score = _jaccard_similarity(premises_address_tokens, voa_address_tokens)
    name_score = _jaccard_similarity(premises_name_tokens, voa_description_tokens)
    cross_score = _jaccard_similarity(premises_name_tokens, voa_address_tokens)

    premises_numbers = {token for token in premises_address_tokens if token.isdigit()}
    voa_numbers = {token for token in voa_address_tokens if token.isdigit()}
    has_number_overlap = bool(premises_numbers and voa_numbers and premises_numbers & voa_numbers)

    score = (0.75 * address_score) + (0.25 * max(name_score, cross_score))
    if has_number_overlap:
        score = min(1.0, score + 0.1)

    return score, address_score, name_score, has_number_overlap


def _confidence_for_score(score: float) -> tuple[float, str]:
    if score >= 0.78:
        return 0.92, "high"
    if score >= 0.6:
        return 0.76, "medium"
    return 0.62, "low"


def _build_voa_source_id(row: Mapping[str, Any], *, normalized_postcode: str) -> str:
    list_year = _string_or_none(row.get("list_year"))
    assessment_reference = _string_or_none(row.get("assessment_reference"))
    if list_year and assessment_reference:
        return f"{list_year}:{assessment_reference}"
    if assessment_reference:
        return assessment_reference

    hered_address = normalize_name(_string_or_none(row.get("hereditament_address")))
    description = normalize_name(_string_or_none(row.get("primary_description")))
    fallback_parts = [part for part in (list_year, normalized_postcode, hered_address, description) if part]
    if fallback_parts:
        return "|".join(fallback_parts)
    return f"voa|{normalized_postcode}"


def _load_premises_rows(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> list[_PremisesRecord]:
    query = f"""
SELECT
  premises_id,
  name,
  address_full,
  postcode
FROM `{dataset_id}.pubs_premises`
WHERE premises_id IS NOT NULL
  AND postcode IS NOT NULL
""".strip()
    rows = _fetch_query_rows(client, query=query, bq_location=bq_location)

    records: list[_PremisesRecord] = []
    for row in rows:
        premises_id = _string_or_none(row.get("premises_id"))
        normalized_postcode = normalize_postcode(_string_or_none(row.get("postcode")))
        if premises_id is None or not normalized_postcode:
            continue

        records.append(
            _PremisesRecord(
                premises_id=premises_id,
                name=_string_or_none(row.get("name")) or "",
                address_full=_string_or_none(row.get("address_full")) or "",
                postcode=normalized_postcode,
            )
        )

    records.sort(key=lambda record: record.premises_id)
    return records


def _load_voa_rows(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> dict[str, list[_VOARecord]]:
    query = f"""
SELECT
  list_year,
  assessment_reference,
  hereditament_address,
  postcode,
  primary_description,
  secondary_description,
  rateable_value,
  effective_date,
  list_alteration_date
FROM `{dataset_id}.pubs_voa_ratinglist`
WHERE postcode IS NOT NULL
""".strip()
    rows = _fetch_query_rows(client, query=query, bq_location=bq_location)

    indexed: dict[str, list[_VOARecord]] = defaultdict(list)
    for row in rows:
        normalized_postcode = normalize_postcode(_string_or_none(row.get("postcode")))
        if not normalized_postcode:
            continue

        source_id = _build_voa_source_id(row, normalized_postcode=normalized_postcode)
        indexed[normalized_postcode].append(
            _VOARecord(
                source_id=source_id,
                list_year=_string_or_none(row.get("list_year")),
                assessment_reference=_string_or_none(row.get("assessment_reference")),
                hered_address=_string_or_none(row.get("hereditament_address")) or "",
                postcode=normalized_postcode,
                primary_description=_string_or_none(row.get("primary_description")) or "",
                secondary_description=_string_or_none(row.get("secondary_description")) or "",
                rateable_value=_int_or_none(row.get("rateable_value")),
                observed_at=_parse_datetime(row.get("list_alteration_date"))
                or _parse_datetime(row.get("effective_date")),
            )
        )

    for voa_rows in indexed.values():
        voa_rows.sort(
            key=lambda row: (
                row.source_id,
                row.rateable_value if row.rateable_value is not None else -1,
            )
        )
    return indexed


def _best_match_for_premises(
    premises: _PremisesRecord,
    *,
    voa_rows: Sequence[_VOARecord],
) -> _VOAMatch | None:
    if not voa_rows:
        return None

    best_match: _VOAMatch | None = None
    for voa_row in voa_rows:
        score, address_score, name_score, has_number_overlap = _score_candidate(premises, voa_row)
        if score < _MIN_MATCH_SCORE:
            continue
        if address_score < 0.34 and not has_number_overlap:
            continue

        signal_confidence, join_quality = _confidence_for_score(score)
        candidate = _VOAMatch(
            premises_id=premises.premises_id,
            voa_record=voa_row,
            score=score,
            address_score=address_score,
            name_score=name_score,
            has_number_overlap=has_number_overlap,
            signal_confidence=signal_confidence,
            join_quality=join_quality,
        )

        if best_match is None:
            best_match = candidate
            continue

        candidate_key = (
            candidate.score,
            candidate.address_score,
            candidate.voa_record.rateable_value if candidate.voa_record.rateable_value is not None else -1,
            candidate.voa_record.source_id,
        )
        best_key = (
            best_match.score,
            best_match.address_score,
            best_match.voa_record.rateable_value if best_match.voa_record.rateable_value is not None else -1,
            best_match.voa_record.source_id,
        )
        if candidate_key > best_key:
            best_match = candidate

    return best_match


def _build_voa_description_value(voa_record: _VOARecord) -> str | None:
    primary = voa_record.primary_description.strip()
    secondary = voa_record.secondary_description.strip()
    if primary and secondary:
        if primary.lower() == secondary.lower():
            return primary
        return f"{primary} | {secondary}"
    if primary:
        return primary
    if secondary:
        return secondary
    return None


def _build_signal_rows(
    matches: Sequence[_VOAMatch],
    *,
    source_run_id: str,
    created_at: datetime,
) -> list[dict[str, Any]]:
    created_at_value = _timestamp_string(created_at)
    rows: list[dict[str, Any]] = []

    for match in matches:
        voa_record = match.voa_record
        observed_at_value = _timestamp_string(voa_record.observed_at or created_at)

        payload: dict[str, Any] = {
            "source": "voa",
            "source_id": voa_record.source_id,
            "source_run_id": source_run_id,
            "join": {
                "quality": match.join_quality,
                "score": round(match.score, 4),
                "address_score": round(match.address_score, 4),
                "name_score": round(match.name_score, 4),
                "postcode": voa_record.postcode,
                "number_overlap": match.has_number_overlap,
            },
            "assessment_reference": voa_record.assessment_reference,
            "list_year": voa_record.list_year,
        }

        if voa_record.rateable_value is not None:
            rows.append(
                {
                    "signal_id": (
                        f"{_SIGNAL_TYPE_RATEABLE_VALUE}:{match.premises_id}:"
                        f"voa:{voa_record.source_id}"
                    ),
                    "premises_id": match.premises_id,
                    "signal_type": _SIGNAL_TYPE_RATEABLE_VALUE,
                    "signal_value": str(voa_record.rateable_value),
                    "signal_confidence": match.signal_confidence,
                    "is_primary": True,
                    "numeric_value": float(voa_record.rateable_value),
                    "signal_payload": payload,
                    "source": "voa",
                    "source_id": voa_record.source_id,
                    "observed_at": observed_at_value,
                    "created_at": created_at_value,
                }
            )

        description_value = _build_voa_description_value(voa_record)
        if description_value:
            rows.append(
                {
                    "signal_id": (
                        f"{_SIGNAL_TYPE_DESCRIPTION}:{match.premises_id}:"
                        f"voa:{voa_record.source_id}"
                    ),
                    "premises_id": match.premises_id,
                    "signal_type": _SIGNAL_TYPE_DESCRIPTION,
                    "signal_value": description_value,
                    "signal_confidence": match.signal_confidence,
                    "is_primary": True,
                    "numeric_value": None,
                    "signal_payload": payload,
                    "source": "voa",
                    "source_id": voa_record.source_id,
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
    return f"{dataset_id}.pubs_signals_voa_staging_{source_run_id.replace('-', '_')}"


def derive_voa_signals(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
    source_run_id: str | None = None,
    observed_at: datetime | None = None,
) -> DeriveVOASignalsResult:
    ensure_pubs_tables(client, dataset_id=dataset_id, bq_location=bq_location)
    target_table_ref = f"{dataset_id}.pubs_signals"
    _ensure_columns(
        client,
        table_ref=target_table_ref,
        columns=_REQUIRED_SIGNALS_COLUMNS,
        bq_location=bq_location,
    )

    premises_rows = _load_premises_rows(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
    )
    if not premises_rows:
        resolved_source_run_id = source_run_id or str(uuid4())
        return DeriveVOASignalsResult(
            source_run_id=resolved_source_run_id,
            premises_considered=0,
            premises_matched=0,
            signal_rows_upserted=0,
        )

    voa_by_postcode = _load_voa_rows(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
    )
    resolved_source_run_id = source_run_id or str(uuid4())
    resolved_observed_at = observed_at or datetime.now(timezone.utc)

    matches: list[_VOAMatch] = []
    for premises in premises_rows:
        match = _best_match_for_premises(premises, voa_rows=voa_by_postcode.get(premises.postcode, []))
        if match is not None:
            matches.append(match)

    if not matches:
        return DeriveVOASignalsResult(
            source_run_id=resolved_source_run_id,
            premises_considered=len(premises_rows),
            premises_matched=0,
            signal_rows_upserted=0,
        )

    signal_rows = _build_signal_rows(
        matches=matches,
        source_run_id=resolved_source_run_id,
        created_at=resolved_observed_at,
    )
    if not signal_rows:
        return DeriveVOASignalsResult(
            source_run_id=resolved_source_run_id,
            premises_considered=len(premises_rows),
            premises_matched=len(matches),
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

    return DeriveVOASignalsResult(
        source_run_id=resolved_source_run_id,
        premises_considered=len(premises_rows),
        premises_matched=len(matches),
        signal_rows_upserted=len(signal_rows),
    )


def run_from_env(*, environ: Mapping[str, str] | None = None) -> DeriveVOASignalsResult:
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
            "google-cloud-bigquery is required for VOA signal derivation. "
            "Install it in your environment before running this job."
        ) from exc

    dataset_id = f"{bq_env.project_id}.{bq_env.dataset_id}"
    client: Any = bigquery.Client(project=bq_env.project_id)
    result = derive_voa_signals(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
    )
    print(
        "voa signal derivation complete",
        f"source_run_id={result.source_run_id}",
        f"premises_considered={result.premises_considered}",
        f"premises_matched={result.premises_matched}",
        f"signal_rows_upserted={result.signal_rows_upserted}",
        f"dataset={dataset_id}",
        f"location={bq_location}",
    )
    return result


def main() -> None:
    run_from_env()


if __name__ == "__main__":  # pragma: no cover
    main()
