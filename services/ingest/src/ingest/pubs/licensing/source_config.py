from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_LICENSING_SOURCES_CONFIG_PATH = (
    Path(__file__).resolve().parent.parent / "config" / "licensing_sources.json"
)
_SUPPORTED_FILE_TYPES = {"csv"}


@dataclass(frozen=True)
class CsvSourceOptions:
    delimiter: str = ","


@dataclass(frozen=True)
class LicensingColumnMapping:
    premises_name: str
    postcode: str
    licence_holder_name: str
    licence_status: str
    address_lines: tuple[str, ...] = ()
    address_full: str | None = None
    licence_ref: str | None = None
    last_updated: str | None = None


@dataclass(frozen=True)
class LicensingSourceConfig:
    source_id: str
    licensing_authority: str
    source_url: str
    file_type: str
    column_mapping: LicensingColumnMapping
    csv: CsvSourceOptions
    status_map: dict[str, str]


def _require_non_empty_string(payload: dict[str, Any], key: str) -> str:
    raw_value = payload.get(key)
    if not isinstance(raw_value, str) or not raw_value.strip():
        raise ValueError(f"Licensing source field '{key}' must be a non-empty string")
    return raw_value.strip()


def _parse_address_lines(payload: dict[str, Any]) -> tuple[str, ...]:
    raw_lines = payload.get("address_lines")
    if raw_lines is None:
        return ()
    if not isinstance(raw_lines, list):
        raise ValueError("columnMapping.address_lines must be a list when provided")

    lines: list[str] = []
    for raw_line in raw_lines:
        if not isinstance(raw_line, str) or not raw_line.strip():
            raise ValueError("columnMapping.address_lines entries must be non-empty strings")
        lines.append(raw_line.strip())

    return tuple(lines)


def _parse_column_mapping(payload: Any) -> LicensingColumnMapping:
    if not isinstance(payload, dict):
        raise ValueError("columnMapping must be an object")

    mapping = LicensingColumnMapping(
        premises_name=_require_non_empty_string(payload, "premises_name"),
        postcode=_require_non_empty_string(payload, "postcode"),
        licence_holder_name=_require_non_empty_string(payload, "licence_holder_name"),
        licence_status=_require_non_empty_string(payload, "licence_status"),
        address_lines=_parse_address_lines(payload),
        address_full=payload.get("address_full"),
        licence_ref=payload.get("licence_ref"),
        last_updated=payload.get("last_updated"),
    )

    if mapping.address_full is not None:
        if not isinstance(mapping.address_full, str) or not mapping.address_full.strip():
            raise ValueError("columnMapping.address_full must be a non-empty string")
        mapping = LicensingColumnMapping(
            premises_name=mapping.premises_name,
            postcode=mapping.postcode,
            licence_holder_name=mapping.licence_holder_name,
            licence_status=mapping.licence_status,
            address_lines=mapping.address_lines,
            address_full=mapping.address_full.strip(),
            licence_ref=mapping.licence_ref.strip() if isinstance(mapping.licence_ref, str) else None,
            last_updated=(
                mapping.last_updated.strip() if isinstance(mapping.last_updated, str) else None
            ),
        )
    else:
        if not mapping.address_lines:
            raise ValueError(
                "columnMapping requires address_full or at least one address_lines entry",
            )
        mapping = LicensingColumnMapping(
            premises_name=mapping.premises_name,
            postcode=mapping.postcode,
            licence_holder_name=mapping.licence_holder_name,
            licence_status=mapping.licence_status,
            address_lines=mapping.address_lines,
            licence_ref=mapping.licence_ref.strip() if isinstance(mapping.licence_ref, str) else None,
            last_updated=(
                mapping.last_updated.strip() if isinstance(mapping.last_updated, str) else None
            ),
        )

    return mapping


def _parse_csv_options(payload: Any) -> CsvSourceOptions:
    if payload is None:
        return CsvSourceOptions()
    if not isinstance(payload, dict):
        raise ValueError("csv options must be an object")

    delimiter_raw = payload.get("delimiter", ",")
    if not isinstance(delimiter_raw, str) or len(delimiter_raw) != 1:
        raise ValueError("csv.delimiter must be a single-character string")
    return CsvSourceOptions(delimiter=delimiter_raw)


def _parse_status_map(payload: Any) -> dict[str, str]:
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise ValueError("transforms.status_map must be an object when provided")

    parsed: dict[str, str] = {}
    for key, value in payload.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError("transforms.status_map keys must be non-empty strings")
        if not isinstance(value, str) or not value.strip():
            raise ValueError("transforms.status_map values must be non-empty strings")
        parsed[key.strip().lower()] = value.strip()
    return parsed


def _parse_source(payload: Any) -> LicensingSourceConfig:
    if not isinstance(payload, dict):
        raise ValueError("Each licensing source must be an object")

    file_type = _require_non_empty_string(payload, "fileType").lower()
    if file_type not in _SUPPORTED_FILE_TYPES:
        supported = ", ".join(sorted(_SUPPORTED_FILE_TYPES))
        raise ValueError(
            f"Unsupported licensing source fileType '{file_type}'. Supported: {supported}",
        )

    transforms = payload.get("transforms")
    if transforms is not None and not isinstance(transforms, dict):
        raise ValueError("transforms must be an object when provided")

    return LicensingSourceConfig(
        source_id=_require_non_empty_string(payload, "sourceId"),
        licensing_authority=_require_non_empty_string(payload, "licensingAuthority"),
        source_url=_require_non_empty_string(payload, "sourceUrl"),
        file_type=file_type,
        column_mapping=_parse_column_mapping(payload.get("columnMapping")),
        csv=_parse_csv_options(payload.get("csv")),
        status_map=_parse_status_map(
            transforms.get("status_map") if isinstance(transforms, dict) else None,
        ),
    )


def load_licensing_sources(
    *,
    config_path: Path = DEFAULT_LICENSING_SOURCES_CONFIG_PATH,
) -> list[LicensingSourceConfig]:
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Licensing sources config must be a JSON object")

    sources_payload = payload.get("sources")
    if not isinstance(sources_payload, list) or not sources_payload:
        raise ValueError("Licensing sources config must include a non-empty 'sources' list")

    sources = [_parse_source(raw_source) for raw_source in sources_payload]
    unique_ids = {source.source_id for source in sources}
    if len(unique_ids) != len(sources):
        raise ValueError("Licensing source IDs must be unique")

    return sources
