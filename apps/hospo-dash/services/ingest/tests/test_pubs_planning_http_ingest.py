from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ingest.pubs.planning.http_ingest import parse_csv_text, parse_json_text, read_planning_rows_from_source
from ingest.pubs.planning.source_config import (
    CsvSourceOptions,
    JsonSourceOptions,
    PlanningColumnMapping,
    PlanningSourceConfig,
)

_FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "planning"
_CSV_FIXTURE_PATH = _FIXTURE_DIR / "planning_sample.csv"
_JSON_FIXTURE_PATH = _FIXTURE_DIR / "planning_sample.json"


@dataclass(frozen=True)
class _TransportCall:
    url: str
    timeout_s: float


class _FakeTransport:
    def __init__(self, responses: dict[str, str]) -> None:
        self._responses = responses
        self.calls: list[_TransportCall] = []

    def __call__(self, *, url: str, timeout_s: float) -> str:
        self.calls.append(_TransportCall(url=url, timeout_s=timeout_s))
        return self._responses[url]


def _column_mapping() -> PlanningColumnMapping:
    return PlanningColumnMapping(
        record_id="record_id",
        application_ref="application_ref",
        description="description",
        address="address",
        postcode="postcode",
        status="status",
        decision="decision",
        application_date="application_date",
    )


def test_parse_csv_text_returns_dict_rows() -> None:
    rows = parse_csv_text(_CSV_FIXTURE_PATH.read_text(encoding="utf-8"))

    assert len(rows) == 2
    assert rows[0]["record_id"] == "camden-1001"
    assert rows[1]["description"] == "Demolition and redevelopment of existing pub"


def test_parse_json_text_supports_records_path() -> None:
    rows = parse_json_text(
        _JSON_FIXTURE_PATH.read_text(encoding="utf-8"),
        records_path="applications",
    )

    assert len(rows) == 2
    assert rows[0]["id"] == "json-9001"
    assert rows[1]["postcode"] == "E2 2AA"


def test_read_planning_rows_from_source_uses_transport_for_csv_and_json() -> None:
    csv_url = "https://example.org/london/planning.csv"
    json_url = "https://example.org/camden/planning.json"
    transport = _FakeTransport(
        {
            csv_url: _CSV_FIXTURE_PATH.read_text(encoding="utf-8"),
            json_url: _JSON_FIXTURE_PATH.read_text(encoding="utf-8"),
        }
    )

    csv_source = PlanningSourceConfig(
        source_id="csv-source",
        source_url=csv_url,
        file_type="csv",
        column_mapping=_column_mapping(),
        csv=CsvSourceOptions(delimiter=","),
        json=JsonSourceOptions(),
    )
    json_source = PlanningSourceConfig(
        source_id="json-source",
        source_url=json_url,
        file_type="json",
        column_mapping=PlanningColumnMapping(
            record_id="id",
            application_ref="reference",
            description="description",
            address="address",
            postcode="postcode",
            status="status",
            decision="decision",
            application_date="application_date",
        ),
        csv=CsvSourceOptions(delimiter=","),
        json=JsonSourceOptions(records_path="applications"),
    )

    csv_rows = read_planning_rows_from_source(source=csv_source, timeout_s=8.0, transport=transport)
    json_rows = read_planning_rows_from_source(source=json_source, timeout_s=8.0, transport=transport)

    assert len(csv_rows) == 2
    assert len(json_rows) == 2
    assert csv_rows[0]["application_ref"] == "2026/00123/FUL"
    assert json_rows[1]["reference"] == "2026/9002/FUL"
    assert transport.calls == [
        _TransportCall(url=csv_url, timeout_s=8.0),
        _TransportCall(url=json_url, timeout_s=8.0),
    ]
