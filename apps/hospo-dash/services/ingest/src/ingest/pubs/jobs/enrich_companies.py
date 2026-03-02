from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
import os
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence, cast
from uuid import uuid4

from ingest.bq import read_bq_env
from ingest.pubs.bq_schema import ensure_pubs_tables
from ingest.pubs.companieshouse import get_company_profile

_COMPANIES_HOUSE_SOURCE = "companies_house"
_PUB_SIC_CODE_PREFIXES: tuple[str, ...] = ("5630",)
_PUB_SIC_CODES: frozenset[str] = frozenset({"56301", "56302"})

_REQUIRED_LINK_COLUMNS: tuple[tuple[str, str], ...] = (
    ("premises_id", "STRING"),
    ("company_number", "STRING"),
    ("matched_at", "TIMESTAMP"),
    ("linked_at", "TIMESTAMP"),
    ("created_at", "TIMESTAMP"),
)

_REQUIRED_COMPANY_COLUMNS: tuple[tuple[str, str], ...] = (
    ("company_id", "STRING"),
    ("company_name", "STRING"),
    ("company_number", "STRING"),
    ("status", "STRING"),
    ("registered_address", "STRING"),
    ("sic_codes", "ARRAY<STRING>"),
    ("company_payload", "JSON"),
    ("created_at", "TIMESTAMP"),
    ("updated_at", "TIMESTAMP"),
)

_REQUIRED_SIGNAL_COLUMNS: tuple[tuple[str, str], ...] = (
    ("signal_id", "STRING"),
    ("premises_id", "STRING"),
    ("signal_type", "STRING"),
    ("signal_value", "STRING"),
    ("signal_confidence", "FLOAT64"),
    ("is_primary", "BOOL"),
    ("numeric_value", "FLOAT64"),
    ("signal_payload", "JSON"),
    ("source", "STRING"),
    ("source_id", "STRING"),
    ("observed_at", "TIMESTAMP"),
    ("created_at", "TIMESTAMP"),
)

_COMPANY_MERGE_COLUMNS: tuple[str, ...] = (
    "company_id",
    "company_name",
    "company_number",
    "status",
    "registered_address",
    "sic_codes",
    "company_payload",
    "created_at",
    "updated_at",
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
class _PremisesCompanyLink:
    premises_id: str
    company_number: str


@dataclass(frozen=True)
class _DerivedSignal:
    signal_type: str
    signal_value: str
    signal_confidence: float
    numeric_value: float | None
    signal_payload: Mapping[str, Any]


@dataclass(frozen=True)
class EnrichCompaniesResult:
    source_run_id: str
    premises_links: int
    company_rows_upserted: int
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


def _bool_or_none(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value in {0, 1}:
            return bool(value)
        return None
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "y"}:
            return True
        if lowered in {"false", "0", "no", "n"}:
            return False
    return None


def _parse_iso_date(value: Any) -> date | None:
    text = _string_or_none(value)
    if text is None:
        return None
    normalized = text.replace("Z", "+00:00")
    try:
        parsed_datetime = datetime.fromisoformat(normalized)
        return parsed_datetime.date()
    except ValueError:
        pass
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _safe_mapping(value: Any) -> Mapping[str, Any] | None:
    if isinstance(value, Mapping):
        return cast(Mapping[str, Any], value)
    return None


def _mapping_get_path(mapping: Mapping[str, Any] | None, path: Sequence[str]) -> Any:
    current: Any = mapping
    for segment in path:
        if not isinstance(current, Mapping):
            return None
        current = current.get(segment)
    return current


def _timestamp_string(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _to_json_compatible(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _to_json_compatible(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_to_json_compatible(item) for item in value]
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc).isoformat()
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _extract_sic_codes(profile: Mapping[str, Any]) -> list[str]:
    raw_codes = profile.get("sic_codes")
    if not isinstance(raw_codes, Sequence) or isinstance(raw_codes, (str, bytes, bytearray)):
        return []

    parsed: list[str] = []
    seen: set[str] = set()
    for raw_code in raw_codes:
        text = _string_or_none(raw_code)
        if text is None:
            continue
        digits = "".join(char for char in text if char.isdigit())
        if len(digits) >= 5:
            normalized = digits[:5]
        elif digits:
            normalized = digits
        else:
            normalized = text
        if normalized in seen:
            continue
        seen.add(normalized)
        parsed.append(normalized)
    return parsed


def _is_pub_sic_code(sic_code: str) -> bool:
    if sic_code in _PUB_SIC_CODES:
        return True
    return any(sic_code.startswith(prefix) for prefix in _PUB_SIC_CODE_PREFIXES)


def _derive_overdue_flag(
    *,
    section: Mapping[str, Any] | None,
    explicit_overdue_paths: Sequence[Sequence[str]],
    due_date_paths: Sequence[Sequence[str]],
    as_of_date: date,
) -> tuple[bool, float, dict[str, Any]]:
    for path in explicit_overdue_paths:
        explicit = _bool_or_none(_mapping_get_path(section, path))
        if explicit is not None:
            return explicit, 0.95, {"method": "explicit", "path": ".".join(path)}

    for path in due_date_paths:
        due_date = _parse_iso_date(_mapping_get_path(section, path))
        if due_date is not None:
            is_overdue = due_date < as_of_date
            return (
                is_overdue,
                0.75,
                {
                    "method": "due_date",
                    "path": ".".join(path),
                    "as_of_date": as_of_date.isoformat(),
                    "due_date": due_date.isoformat(),
                },
            )

    return False, 0.4, {"method": "default_false"}


def _derive_company_signals(
    *,
    company_number: str,
    profile: Mapping[str, Any],
    as_of_date: date,
) -> list[_DerivedSignal]:
    company_status = _string_or_none(profile.get("company_status")) or "unknown"
    status_confidence = 0.95 if company_status != "unknown" else 0.4

    accounts = _safe_mapping(profile.get("accounts"))
    accounts_overdue, accounts_confidence, accounts_meta = _derive_overdue_flag(
        section=accounts,
        explicit_overdue_paths=(("overdue",), ("next_accounts", "overdue")),
        due_date_paths=(("next_accounts", "due_on"),),
        as_of_date=as_of_date,
    )

    confirmation = _safe_mapping(profile.get("confirmation_statement"))
    confirmation_overdue, confirmation_confidence, confirmation_meta = _derive_overdue_flag(
        section=confirmation,
        explicit_overdue_paths=(("overdue",),),
        due_date_paths=(("next_due",),),
        as_of_date=as_of_date,
    )

    has_charges_bool = _bool_or_none(profile.get("has_charges"))
    charges_confidence = 0.95 if has_charges_bool is not None else 0.4
    if has_charges_bool is None:
        charges = _safe_mapping(profile.get("charges"))
        charges_count = _mapping_get_path(charges, ("count",))
        if isinstance(charges_count, int) and charges_count > 0:
            has_charges_bool = True
            charges_confidence = 0.75
        else:
            has_charges_bool = False

    sic_codes = _extract_sic_codes(profile)
    matched_sic_codes = [code for code in sic_codes if _is_pub_sic_code(code)]
    sic_pubs = bool(matched_sic_codes)
    sic_confidence = 0.9 if sic_codes else 0.4

    return [
        _DerivedSignal(
            signal_type="company_status",
            signal_value=company_status.lower(),
            signal_confidence=status_confidence,
            numeric_value=None,
            signal_payload={"company_number": company_number},
        ),
        _DerivedSignal(
            signal_type="company_accounts_overdue",
            signal_value=str(accounts_overdue).lower(),
            signal_confidence=accounts_confidence,
            numeric_value=1.0 if accounts_overdue else 0.0,
            signal_payload={"company_number": company_number, "derivation": accounts_meta},
        ),
        _DerivedSignal(
            signal_type="company_confirmation_overdue",
            signal_value=str(confirmation_overdue).lower(),
            signal_confidence=confirmation_confidence,
            numeric_value=1.0 if confirmation_overdue else 0.0,
            signal_payload={"company_number": company_number, "derivation": confirmation_meta},
        ),
        _DerivedSignal(
            signal_type="company_has_charges",
            signal_value=str(has_charges_bool).lower(),
            signal_confidence=charges_confidence,
            numeric_value=1.0 if has_charges_bool else 0.0,
            signal_payload={"company_number": company_number},
        ),
        _DerivedSignal(
            signal_type="company_sic_pubs",
            signal_value=str(sic_pubs).lower(),
            signal_confidence=sic_confidence,
            numeric_value=1.0 if sic_pubs else 0.0,
            signal_payload={
                "company_number": company_number,
                "sic_codes": sic_codes,
                "matched_pub_sic_codes": matched_sic_codes,
            },
        ),
    ]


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


def _build_company_row(
    *,
    company_number: str,
    profile: Mapping[str, Any],
    observed_at: datetime,
) -> dict[str, Any]:
    observed_at_value = _timestamp_string(observed_at)
    return {
        "company_id": company_number,
        "company_name": _string_or_none(profile.get("company_name")),
        "company_number": company_number,
        "status": _string_or_none(profile.get("company_status")),
        "registered_address": _address_snippet_from_profile(profile),
        "sic_codes": _extract_sic_codes(profile),
        "company_payload": _to_json_compatible(profile),
        "created_at": observed_at_value,
        "updated_at": observed_at_value,
    }


def _build_signal_rows(
    *,
    link: _PremisesCompanyLink,
    profile: Mapping[str, Any],
    source_run_id: str,
    observed_at: datetime,
) -> list[dict[str, Any]]:
    observed_at_value = _timestamp_string(observed_at)
    rows: list[dict[str, Any]] = []
    for signal in _derive_company_signals(
        company_number=link.company_number,
        profile=profile,
        as_of_date=observed_at.date(),
    ):
        payload = {
            "source_run_id": source_run_id,
            "source": _COMPANIES_HOUSE_SOURCE,
            "source_id": link.company_number,
            "evidence": _to_json_compatible(signal.signal_payload),
        }
        rows.append(
            {
                "signal_id": (
                    f"{signal.signal_type}:{link.premises_id}:"
                    f"{_COMPANIES_HOUSE_SOURCE}:{link.company_number}"
                ),
                "premises_id": link.premises_id,
                "signal_type": signal.signal_type,
                "signal_value": signal.signal_value,
                "signal_confidence": signal.signal_confidence,
                "is_primary": True,
                "numeric_value": signal.numeric_value,
                "signal_payload": payload,
                "source": _COMPANIES_HOUSE_SOURCE,
                "source_id": link.company_number,
                "observed_at": observed_at_value,
                "created_at": observed_at_value,
            }
        )
    return rows


def _load_latest_premises_company_links(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
) -> list[_PremisesCompanyLink]:
    table_ref = f"{dataset_id}.pubs_premises_company_links"
    query = f"""
SELECT
  premises_id,
  company_number
FROM `{table_ref}`
WHERE premises_id IS NOT NULL
  AND company_number IS NOT NULL
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY premises_id
  ORDER BY COALESCE(matched_at, linked_at, created_at) DESC, created_at DESC
) = 1
""".strip()
    rows = _fetch_query_rows(client, query=query, bq_location=bq_location)

    links: list[_PremisesCompanyLink] = []
    for row in rows:
        premises_id = _string_or_none(row.get("premises_id"))
        company_number = _string_or_none(row.get("company_number"))
        if premises_id is None or company_number is None:
            continue
        links.append(_PremisesCompanyLink(premises_id=premises_id, company_number=company_number))
    links.sort(key=lambda link: (link.premises_id, link.company_number))
    return links


def _build_companies_staging_table_ref(dataset_id: str, source_run_id: str) -> str:
    return f"{dataset_id}.pubs_companies_staging_{source_run_id.replace('-', '_')}"


def _build_signals_staging_table_ref(dataset_id: str, source_run_id: str) -> str:
    return f"{dataset_id}.pubs_signals_company_staging_{source_run_id.replace('-', '_')}"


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


def _merge_companies_staging_to_target(
    *,
    client: BigQueryClient,
    target_table_ref: str,
    staging_table_ref: str,
    bq_location: str,
) -> None:
    updates = ",\n      ".join(
        f"{column_name} = source.{column_name}" for column_name in _COMPANY_MERGE_COLUMNS
    )
    columns = ", ".join(_COMPANY_MERGE_COLUMNS)
    values = ", ".join(f"source.{column_name}" for column_name in _COMPANY_MERGE_COLUMNS)
    merge_query = f"""
MERGE `{target_table_ref}` AS target
USING `{staging_table_ref}` AS source
ON target.company_number = source.company_number
WHEN MATCHED THEN
  UPDATE SET
      {updates}
WHEN NOT MATCHED THEN
  INSERT ({columns})
  VALUES ({values})
""".strip()
    _run_query(client, query=merge_query, bq_location=bq_location)


def _merge_signals_staging_to_target(
    *,
    client: BigQueryClient,
    target_table_ref: str,
    staging_table_ref: str,
    bq_location: str,
) -> None:
    updates = ",\n      ".join(f"{column_name} = source.{column_name}" for column_name in _SIGNAL_MERGE_COLUMNS)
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


def enrich_companies(
    *,
    client: BigQueryClient,
    dataset_id: str,
    bq_location: str,
    source_run_id: str | None = None,
    observed_at: datetime | None = None,
    get_company_profile_fn: CompanyProfileFn = get_company_profile,
) -> EnrichCompaniesResult:
    ensure_pubs_tables(client, dataset_id=dataset_id, bq_location=bq_location)
    _ensure_columns(
        client,
        table_ref=f"{dataset_id}.pubs_premises_company_links",
        columns=_REQUIRED_LINK_COLUMNS,
        bq_location=bq_location,
    )
    _ensure_columns(
        client,
        table_ref=f"{dataset_id}.pubs_companies",
        columns=_REQUIRED_COMPANY_COLUMNS,
        bq_location=bq_location,
    )
    _ensure_columns(
        client,
        table_ref=f"{dataset_id}.pubs_signals",
        columns=_REQUIRED_SIGNAL_COLUMNS,
        bq_location=bq_location,
    )

    resolved_source_run_id = source_run_id or str(uuid4())
    resolved_observed_at = observed_at or datetime.now(timezone.utc)

    links = _load_latest_premises_company_links(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
    )
    if not links:
        return EnrichCompaniesResult(
            source_run_id=resolved_source_run_id,
            premises_links=0,
            company_rows_upserted=0,
            signal_rows_upserted=0,
        )

    company_rows: list[dict[str, Any]] = []
    signal_rows: list[dict[str, Any]] = []
    profile_cache: dict[str, Mapping[str, Any]] = {}
    seen_company_numbers: set[str] = set()

    for link in links:
        profile = profile_cache.get(link.company_number)
        if profile is None:
            fetched_profile = get_company_profile_fn(link.company_number)
            profile = fetched_profile if isinstance(fetched_profile, Mapping) else {}
            profile_cache[link.company_number] = profile

        if link.company_number not in seen_company_numbers:
            company_rows.append(
                _build_company_row(
                    company_number=link.company_number,
                    profile=profile,
                    observed_at=resolved_observed_at,
                )
            )
            seen_company_numbers.add(link.company_number)

        signal_rows.extend(
            _build_signal_rows(
                link=link,
                profile=profile,
                source_run_id=resolved_source_run_id,
                observed_at=resolved_observed_at,
            )
        )

    if not company_rows and not signal_rows:
        return EnrichCompaniesResult(
            source_run_id=resolved_source_run_id,
            premises_links=len(links),
            company_rows_upserted=0,
            signal_rows_upserted=0,
        )

    company_rows.sort(key=lambda row: cast(str, row["company_number"]))
    signal_rows.sort(
        key=lambda row: (
            cast(str, row["premises_id"]),
            cast(str, row["signal_type"]),
            cast(str, row["source_id"]),
        )
    )

    companies_table_ref = f"{dataset_id}.pubs_companies"
    companies_staging_table_ref = _build_companies_staging_table_ref(dataset_id, resolved_source_run_id)
    _run_query(
        client,
        query=(
            f"CREATE TABLE `{companies_staging_table_ref}` "
            f"AS SELECT * FROM `{companies_table_ref}` WHERE FALSE"
        ),
        bq_location=bq_location,
    )
    try:
        _stage_rows(client, staging_table_ref=companies_staging_table_ref, rows=company_rows)
        _merge_companies_staging_to_target(
            client=client,
            target_table_ref=companies_table_ref,
            staging_table_ref=companies_staging_table_ref,
            bq_location=bq_location,
        )
    finally:
        _run_query(
            client,
            query=f"DROP TABLE IF EXISTS `{companies_staging_table_ref}`",
            bq_location=bq_location,
        )

    signals_table_ref = f"{dataset_id}.pubs_signals"
    signals_staging_table_ref = _build_signals_staging_table_ref(dataset_id, resolved_source_run_id)
    _run_query(
        client,
        query=(
            f"CREATE TABLE `{signals_staging_table_ref}` "
            f"AS SELECT * FROM `{signals_table_ref}` WHERE FALSE"
        ),
        bq_location=bq_location,
    )
    try:
        _stage_rows(client, staging_table_ref=signals_staging_table_ref, rows=signal_rows)
        _merge_signals_staging_to_target(
            client=client,
            target_table_ref=signals_table_ref,
            staging_table_ref=signals_staging_table_ref,
            bq_location=bq_location,
        )
    finally:
        _run_query(
            client,
            query=f"DROP TABLE IF EXISTS `{signals_staging_table_ref}`",
            bq_location=bq_location,
        )

    return EnrichCompaniesResult(
        source_run_id=resolved_source_run_id,
        premises_links=len(links),
        company_rows_upserted=len(company_rows),
        signal_rows_upserted=len(signal_rows),
    )


def run_from_env(
    *,
    environ: Mapping[str, str] | None = None,
) -> EnrichCompaniesResult:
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
            "google-cloud-bigquery is required for company enrichment. "
            "Install it in your environment before running this job."
        ) from exc

    client: Any = bigquery.Client(project=bq_env.project_id)
    result = enrich_companies(
        client=client,
        dataset_id=dataset_id,
        bq_location=bq_location,
    )
    print(
        "company enrichment complete",
        f"source_run_id={result.source_run_id}",
        f"premises_links={result.premises_links}",
        f"company_rows_upserted={result.company_rows_upserted}",
        f"signal_rows_upserted={result.signal_rows_upserted}",
        f"dataset={dataset_id}",
        f"location={bq_location}",
    )
    return result


def main() -> None:
    run_from_env()


if __name__ == "__main__":  # pragma: no cover
    main()
