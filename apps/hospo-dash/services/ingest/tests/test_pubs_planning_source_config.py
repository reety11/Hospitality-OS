from __future__ import annotations

import json
from pathlib import Path

import pytest

from ingest.pubs.planning.source_config import load_planning_sources


def test_load_planning_sources_from_repo_config() -> None:
    sources = load_planning_sources()

    assert len(sources) >= 2
    assert {"london_datahub_csv", "camden_json"} <= {source.source_id for source in sources}

    csv_source = next(source for source in sources if source.source_id == "london_datahub_csv")
    assert csv_source.file_type == "csv"
    assert csv_source.csv.delimiter == ","
    assert csv_source.column_mapping.record_id == "record_id"
    assert csv_source.column_mapping.description == "description"
    assert csv_source.column_mapping.address == "address"
    assert csv_source.column_mapping.postcode == "postcode"

    json_source = next(source for source in sources if source.source_id == "camden_json")
    assert json_source.file_type == "json"
    assert json_source.json.records_path == "applications"
    assert json_source.column_mapping.record_id == "id"


def test_load_planning_sources_requires_description_mapping(tmp_path: Path) -> None:
    config_path = tmp_path / "planning_sources.json"
    config_path.write_text(
        json.dumps(
            {
                "sources": [
                    {
                        "sourceId": "invalid",
                        "sourceUrl": "https://example.org/invalid.csv",
                        "fileType": "csv",
                        "columnMapping": {
                            "address": "address",
                            "postcode": "postcode",
                        },
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="description"):
        load_planning_sources(config_path=config_path)
