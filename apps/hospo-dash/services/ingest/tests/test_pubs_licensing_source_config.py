from __future__ import annotations

import json
from pathlib import Path

import pytest

from ingest.pubs.licensing.source_config import load_licensing_sources


def test_load_licensing_sources_from_repo_config() -> None:
    sources = load_licensing_sources()

    assert len(sources) >= 3
    assert {"camden", "ealing", "southwark"} <= {source.source_id for source in sources}

    camden = next(source for source in sources if source.source_id == "camden")
    assert camden.licensing_authority == "Camden"
    assert camden.file_type == "csv"
    assert camden.csv.delimiter == ","
    assert camden.column_mapping.premises_name == "Premises Name"
    assert camden.column_mapping.address_lines == ("Address Line 1", "Address Line 2", "Town")
    assert camden.status_map["granted"] == "active"

    southwark = next(source for source in sources if source.source_id == "southwark")
    assert southwark.column_mapping.premises_name == "Premises"
    assert southwark.column_mapping.address_lines == ("Address 1", "Address 2", "Locality")
    assert southwark.status_map["in force"] == "active"


def test_load_licensing_sources_requires_address_mapping(tmp_path: Path) -> None:
    config_path = tmp_path / "licensing_sources.json"
    config_path.write_text(
        json.dumps(
            {
                "sources": [
                    {
                        "sourceId": "invalid",
                        "licensingAuthority": "Invalid Borough",
                        "sourceUrl": "https://example.org/invalid.csv",
                        "fileType": "csv",
                        "columnMapping": {
                            "premises_name": "name",
                            "postcode": "postcode",
                            "licence_holder_name": "holder",
                            "licence_status": "status",
                        },
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="address_full or at least one address_lines"):
        load_licensing_sources(config_path=config_path)
