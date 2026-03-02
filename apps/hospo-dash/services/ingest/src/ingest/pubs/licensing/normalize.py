from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from typing import Mapping, Sequence, TypedDict

from ingest.pubs.licensing.source_config import LicensingSourceConfig
from ingest.pubs.normalize import (
    normalize_address_lines,
    normalize_name,
    normalize_postcode,
    normalize_whitespace,
)


class NormalizedLicenceRecord(TypedDict):
    licensing_authority: str
    premises_name: str
    address_full: str
    postcode: str
    licence_holder_name: str
    licence_status: str
    licence_ref: str | None
    last_updated: str | None
    source_url: str
    row_hash: str
    raw_row_json: dict[str, str]
    ingested_at: str
    source_run_id: str


def _utc_timestamp_string(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _column_value(row: Mapping[str, str], column_name: str | None) -> str:
    if column_name is None:
        return ""
    raw_value = row.get(column_name, "")
    return normalize_whitespace(raw_value)


def _normalize_status(
    *,
    source: LicensingSourceConfig,
    raw_status: str,
) -> str:
    normalized_status = normalize_whitespace(raw_status)
    if not normalized_status:
        return ""
    mapped_status = source.status_map.get(normalized_status.lower())
    if mapped_status is not None:
        return normalize_whitespace(mapped_status)
    return normalized_status


def _normalize_address(
    *,
    source: LicensingSourceConfig,
    row: Mapping[str, str],
) -> str:
    mapping = source.column_mapping
    if mapping.address_full is not None:
        address_lines = normalize_address_lines([_column_value(row, mapping.address_full)])
    else:
        address_lines = normalize_address_lines(
            [_column_value(row, column_name) for column_name in mapping.address_lines]
        )
    return ", ".join(address_lines)


def _build_row_hash(
    *,
    licensing_authority: str,
    premises_name: str,
    address_full: str,
    postcode: str,
    licence_holder_name: str,
    licence_status: str,
    licence_ref: str | None,
) -> str:
    normalized_parts = (
        normalize_name(licensing_authority),
        normalize_name(premises_name),
        "|".join(normalize_address_lines([address_full])),
        normalize_postcode(postcode),
        normalize_name(licence_holder_name),
        normalize_whitespace(licence_status).upper(),
        normalize_whitespace(licence_ref).upper() if licence_ref else "",
    )
    input_value = "\x1f".join(normalized_parts).encode("utf-8")
    return hashlib.sha256(input_value).hexdigest()


def normalize_licensing_row(
    *,
    source: LicensingSourceConfig,
    row: Mapping[str, str],
    source_run_id: str,
    ingested_at: datetime,
) -> NormalizedLicenceRecord:
    address_full = _normalize_address(source=source, row=row)
    premises_name = _column_value(row, source.column_mapping.premises_name)
    postcode = normalize_postcode(_column_value(row, source.column_mapping.postcode))
    licence_holder_name = _column_value(row, source.column_mapping.licence_holder_name)
    licence_status = _normalize_status(
        source=source,
        raw_status=_column_value(row, source.column_mapping.licence_status),
    )
    licence_ref_raw = _column_value(row, source.column_mapping.licence_ref)
    licence_ref = licence_ref_raw if licence_ref_raw else None
    last_updated_raw = _column_value(row, source.column_mapping.last_updated)
    last_updated = last_updated_raw if last_updated_raw else None

    return {
        "licensing_authority": source.licensing_authority,
        "premises_name": premises_name,
        "address_full": address_full,
        "postcode": postcode,
        "licence_holder_name": licence_holder_name,
        "licence_status": licence_status,
        "licence_ref": licence_ref,
        "last_updated": last_updated,
        "source_url": source.source_url,
        "row_hash": _build_row_hash(
            licensing_authority=source.licensing_authority,
            premises_name=premises_name,
            address_full=address_full,
            postcode=postcode,
            licence_holder_name=licence_holder_name,
            licence_status=licence_status,
            licence_ref=licence_ref,
        ),
        "raw_row_json": dict(row),
        "ingested_at": _utc_timestamp_string(ingested_at),
        "source_run_id": source_run_id,
    }


def normalize_licensing_rows(
    *,
    source: LicensingSourceConfig,
    rows: Sequence[Mapping[str, str]],
    source_run_id: str,
    ingested_at: datetime | None = None,
) -> list[NormalizedLicenceRecord]:
    timestamp = ingested_at or datetime.now(timezone.utc)
    return [
        normalize_licensing_row(
            source=source,
            row=row,
            source_run_id=source_run_id,
            ingested_at=timestamp,
        )
        for row in rows
    ]
