from __future__ import annotations

import csv
from io import StringIO
from typing import Mapping, Protocol, cast
from urllib.request import Request, urlopen


class CsvTransport(Protocol):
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


def download_csv_rows(
    *,
    source_url: str,
    delimiter: str = ",",
    timeout_s: float = 30.0,
    transport: CsvTransport | None = None,
) -> list[dict[str, str]]:
    fetch = transport or _default_transport
    csv_text = fetch(url=source_url, timeout_s=timeout_s)
    return parse_csv_text(csv_text, delimiter=delimiter)


def read_csv_rows_from_source(
    *,
    source_url: str,
    csv_options: Mapping[str, str] | None = None,
    timeout_s: float = 30.0,
    transport: CsvTransport | None = None,
) -> list[dict[str, str]]:
    delimiter = ","
    if csv_options is not None:
        delimiter = csv_options.get("delimiter", delimiter)
    return download_csv_rows(
        source_url=source_url,
        delimiter=delimiter,
        timeout_s=timeout_s,
        transport=transport,
    )
