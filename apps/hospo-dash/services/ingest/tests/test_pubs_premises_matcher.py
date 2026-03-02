from __future__ import annotations

from typing import cast

from ingest.pubs.matching.premises_matcher import SourcePremisesRecord, build_canonical_premises


def _source_record(
    *,
    source_system: str,
    source_record_id: str,
    name: str | None,
    address_full: str | None,
    postcode: str | None,
    lat: float | None,
    lon: float | None,
) -> SourcePremisesRecord:
    return cast(
        SourcePremisesRecord,
        {
            "source_system": source_system,
            "source_record_id": source_record_id,
            "name": name,
            "address_full": address_full,
            "postcode": postcode,
            "lat": lat,
            "lon": lon,
            "borough": None,
            "status": "open",
            "last_seen_at": "2026-02-24T12:00:00Z",
            "source_payload": {"source_record_id": source_record_id},
        },
    )


def test_matcher_keeps_same_postcode_different_streets_separate() -> None:
    records: list[SourcePremisesRecord] = [
        _source_record(
            source_system="osm",
            source_record_id="node:1",
            name="The North Star",
            address_full="1 High Street London",
            postcode="SW1A1AA",
            lat=51.5001,
            lon=-0.1001,
        ),
        _source_record(
            source_system="fhrs",
            source_record_id="1001",
            name="North Star",
            address_full="99 King Street London",
            postcode="SW1A 1AA",
            lat=51.5002,
            lon=-0.1002,
        ),
    ]

    canonical_rows, source_links = build_canonical_premises(records)

    assert len(canonical_rows) == 2
    assert len(source_links) == 2


def test_matcher_keeps_same_street_different_numbers_separate() -> None:
    records: list[SourcePremisesRecord] = [
        _source_record(
            source_system="osm",
            source_record_id="node:2",
            name="The Fleet Arms",
            address_full="10 Fleet Street",
            postcode="EC4Y 1AA",
            lat=51.5130,
            lon=-0.1040,
        ),
        _source_record(
            source_system="licensing",
            source_record_id="LIC-10",
            name="Fleet Arms",
            address_full="12 Fleet Street",
            postcode="EC4Y1AA",
            lat=51.5131,
            lon=-0.1041,
        ),
    ]

    canonical_rows, source_links = build_canonical_premises(records)

    assert len(canonical_rows) == 2
    assert len(source_links) == 2


def test_matcher_merges_minor_name_variations_when_address_matches() -> None:
    records: list[SourcePremisesRecord] = [
        _source_record(
            source_system="osm",
            source_record_id="node:3",
            name="The Red Lion",
            address_full="20 Holloway Road London",
            postcode="N7 8AB",
            lat=51.5500,
            lon=-0.1120,
        ),
        _source_record(
            source_system="fhrs",
            source_record_id="2002",
            name="Red Lion Pub",
            address_full="20 Holloway Road London",
            postcode="N78AB",
            lat=51.5500,
            lon=-0.1120,
        ),
    ]

    canonical_rows, source_links = build_canonical_premises(records)

    assert len(canonical_rows) == 1
    assert len(source_links) == 2
    assert {link.match_method for link in source_links} >= {"seed", "postcode_address_geo"}


def test_matcher_merges_geo_only_candidates() -> None:
    records: list[SourcePremisesRecord] = [
        _source_record(
            source_system="osm",
            source_record_id="node:4",
            name="The Anchor",
            address_full=None,
            postcode=None,
            lat=51.50100,
            lon=-0.10000,
        ),
        _source_record(
            source_system="fhrs",
            source_record_id="3003",
            name="Anchor Pub",
            address_full=None,
            postcode=None,
            lat=51.50108,
            lon=-0.10005,
        ),
    ]

    canonical_rows, source_links = build_canonical_premises(records)

    assert len(canonical_rows) == 1
    assert len(source_links) == 2
    assert any(link.match_method == "geo_only" for link in source_links)
