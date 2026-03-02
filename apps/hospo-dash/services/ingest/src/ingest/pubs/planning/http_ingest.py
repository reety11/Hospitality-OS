from __future__ import annotations

import csv
import json
from io import StringIO
from typing import Any, Protocol, cast
from urllib.request import Request, urlopen

from ingest.pubs.planning.source_config import PlanningSourceConfig


class HttpTextTransport(Protocol):
    def __call__(
        self,
        *,
        url: str,
        timeout_s: float,
    ) -> str: ...


def _default_transport(
    *,
    url: str,
    timeout_s: float,
) -> str:
    request = Request(url, method="GET")
    with urlopen(request, timeout=timeout_s) as response:
        payload = cast(bytes, response.read())
        encoding = response.headers.get_content_charset() or "utf-8"
    return payload.decode(encoding, errors="replace")


def parse_csv_text(
    csv_text: str,
    *,
    delimiter: str = ",",
) -> list[dict[str, str]]:
    reader = csv.DictReader(StringIO(csv_text), delimiter=delimiter)
    rows: list[dict[str, str]] = []
    for row in reader:
        normalized_row: dict[str, str] = {}
        for key, value in row.items():
            if key is None:
                continue
            clean_key = key.lstrip("\ufeff").strip()
            clean_value = value.strip() if isinstance(value, str) else ""
            normalized_row[clean_key] = clean_value
        rows.append(normalized_row)
    return rows


def _resolve_records_path(payload: dict[str, Any], records_path: str) -> Any:
    current: Any = payload
    for segment in records_path.split("."):
        if not isinstance(current, dict):
            raise ValueError(f"json.recordsPath '{records_path}' does not resolve to a list")
        if segment not in current:
            raise ValueError(f"json.recordsPath '{records_path}' segment '{segment}' not found")
        current = current[segment]
    return current


def parse_json_text(
    json_text: str,
    *,
    records_path: str | None = None,
) -> list[dict[str, Any]]:
    parsed = json.loads(json_text)

    raw_rows: Any = parsed
    if records_path is not None:
        if not isinstance(parsed, dict):
            raise ValueError("JSON payload must be an object when json.recordsPath is configured")
        raw_rows = _resolve_records_path(parsed, records_path)

    if not isinstance(raw_rows, list):
        raise ValueError("Planning JSON payload must resolve to a list of records")

    rows: list[dict[str, Any]] = []
    for item in raw_rows:
        if isinstance(item, dict):
            rows.append(item)
    return rows


def download_text(
    *,
    source_url: str,
    timeout_s: float = 30.0,
    transport: HttpTextTransport | None = None,
) -> str:
    fetch = transport or _default_transport
    return fetch(url=source_url, timeout_s=timeout_s)


def read_planning_rows_from_source(
    *,
    source: PlanningSourceConfig,
    timeout_s: float = 30.0,
    transport: HttpTextTransport | None = None,
) -> list[dict[str, Any]]:
    payload_text = download_text(
        source_url=source.source_url,
        timeout_s=timeout_s,
        transport=transport,
    )

    if source.file_type == "csv":
        return parse_csv_text(payload_text, delimiter=source.csv.delimiter)
    if source.file_type == "json":
        return parse_json_text(payload_text, records_path=source.json.records_path)

    raise ValueError(f"Unsupported planning source file type: {source.file_type}")
