from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_PLANNING_SOURCES_CONFIG_PATH = (
    Path(__file__).resolve().parent.parent / "config" / "planning_sources.json"
)
_SUPPORTED_FILE_TYPES = {"csv", "json"}


@dataclass(frozen=True)
class CsvSourceOptions:
    delimiter: str = ","


@dataclass(frozen=True)
class JsonSourceOptions:
    records_path: str | None = None


@dataclass(frozen=True)
class PlanningColumnMapping:
    description: str
    address: str
    postcode: str
    record_id: str | None = None
    application_ref: str | None = None
    status: str | None = None
    decision: str | None = None
    application_date: str | None = None


@dataclass(frozen=True)
class PlanningSourceConfig:
    source_id: str
    source_url: str
    file_type: str
    column_mapping: PlanningColumnMapping
    csv: CsvSourceOptions
    json: JsonSourceOptions


def _require_non_empty_string(payload: dict[str, Any], key: str) -> str:
    raw_value = payload.get(key)
    if not isinstance(raw_value, str) or not raw_value.strip():
        raise ValueError(f"Planning source field '{key}' must be a non-empty string")
    return raw_value.strip()


def _parse_optional_string(payload: dict[str, Any], key: str) -> str | None:
    raw_value = payload.get(key)
    if raw_value is None:
        return None
    if not isinstance(raw_value, str) or not raw_value.strip():
        raise ValueError(f"columnMapping.{key} must be a non-empty string when provided")
    return raw_value.strip()


def _parse_column_mapping(payload: Any) -> PlanningColumnMapping:
    if not isinstance(payload, dict):
        raise ValueError("columnMapping must be an object")

    return PlanningColumnMapping(
        description=_require_non_empty_string(payload, "description"),
        address=_require_non_empty_string(payload, "address"),
        postcode=_require_non_empty_string(payload, "postcode"),
        record_id=_parse_optional_string(payload, "record_id"),
        application_ref=_parse_optional_string(payload, "application_ref"),
        status=_parse_optional_string(payload, "status"),
        decision=_parse_optional_string(payload, "decision"),
        application_date=_parse_optional_string(payload, "application_date"),
    )


def _parse_csv_options(payload: Any) -> CsvSourceOptions:
    if payload is None:
        return CsvSourceOptions()
    if not isinstance(payload, dict):
        raise ValueError("csv options must be an object")

    delimiter_raw = payload.get("delimiter", ",")
    if not isinstance(delimiter_raw, str) or len(delimiter_raw) != 1:
        raise ValueError("csv.delimiter must be a single-character string")
    return CsvSourceOptions(delimiter=delimiter_raw)


def _parse_json_options(payload: Any) -> JsonSourceOptions:
    if payload is None:
        return JsonSourceOptions()
    if not isinstance(payload, dict):
        raise ValueError("json options must be an object")

    records_path_raw = payload.get("recordsPath")
    if records_path_raw is None:
        return JsonSourceOptions()
    if not isinstance(records_path_raw, str) or not records_path_raw.strip():
        raise ValueError("json.recordsPath must be a non-empty string when provided")
    return JsonSourceOptions(records_path=records_path_raw.strip())


def _parse_source(payload: Any) -> PlanningSourceConfig:
    if not isinstance(payload, dict):
        raise ValueError("Each planning source must be an object")

    file_type = _require_non_empty_string(payload, "fileType").lower()
    if file_type not in _SUPPORTED_FILE_TYPES:
        supported = ", ".join(sorted(_SUPPORTED_FILE_TYPES))
        raise ValueError(
            f"Unsupported planning source fileType '{file_type}'. Supported: {supported}",
        )

    return PlanningSourceConfig(
        source_id=_require_non_empty_string(payload, "sourceId"),
        source_url=_require_non_empty_string(payload, "sourceUrl"),
        file_type=file_type,
        column_mapping=_parse_column_mapping(payload.get("columnMapping")),
        csv=_parse_csv_options(payload.get("csv")),
        json=_parse_json_options(payload.get("json")),
    )


def load_planning_sources(
    *,
    config_path: Path = DEFAULT_PLANNING_SOURCES_CONFIG_PATH,
) -> list[PlanningSourceConfig]:
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Planning sources config must be a JSON object")

    sources_payload = payload.get("sources")
    if not isinstance(sources_payload, list) or not sources_payload:
        raise ValueError("Planning sources config must include a non-empty 'sources' list")

    sources = [_parse_source(raw_source) for raw_source in sources_payload]
    unique_ids = {source.source_id for source in sources}
    if len(unique_ids) != len(sources):
        raise ValueError("Planning source IDs must be unique")

    return sources
