from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from urllib.error import URLError

import pytest

from ingest.pubs import osm_overpass

_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "osm" / "overpass_pubs_sample.json"


@dataclass(frozen=True)
class _TransportCall:
    endpoint: str
    body: bytes
    timeout_s: float


class _FakeTransport:
    def __init__(self, responses: list[str | Exception]) -> None:
        self._responses = responses
        self.calls: list[_TransportCall] = []

    def __call__(self, *, endpoint: str, body: bytes, timeout_s: float) -> str:
        self.calls.append(_TransportCall(endpoint=endpoint, body=body, timeout_s=timeout_s))
        if not self._responses:
            raise AssertionError("No queued fake response")

        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def test_build_greater_london_pubs_query_includes_required_filters() -> None:
    query = osm_overpass.build_greater_london_pubs_query(timeout_s=240)

    assert "[timeout:240]" in query
    assert 'area["name"="Greater London"]' in query
    assert 'nwr["amenity"="pub"](area.searchArea);' in query
    assert 'nwr["disused:amenity"="pub"](area.searchArea);' in query
    assert 'nwr["closed:amenity"="pub"](area.searchArea);' in query
    assert 'nwr["was:amenity"="pub"](area.searchArea);' in query
    assert 'nwr["amenity"="dead_pub"](area.searchArea);' in query
    assert "out tags center;" in query


def test_fetch_overpass_json_retries_timeout_then_returns_payload() -> None:
    transport = _FakeTransport(
        responses=[
            TimeoutError("slow"),
            '{"elements": [{"type": "node", "id": 1, "lat": 1.0, "lon": 2.0, "tags": {"amenity": "pub"}}]}',
        ],
    )
    sleep_calls: list[float] = []

    payload = osm_overpass.fetch_overpass_json(
        "node(1);out;",
        endpoint="https://example.test/overpass",
        timeout_s=12.5,
        max_retries=2,
        retry_backoff_s=0.25,
        transport=transport,
        sleep_fn=sleep_calls.append,
    )

    assert len(transport.calls) == 2
    assert transport.calls[0].endpoint == "https://example.test/overpass"
    assert transport.calls[0].timeout_s == 12.5
    assert transport.calls[0].body == b"data=node%281%29%3Bout%3B"
    assert sleep_calls == [0.25]
    assert payload["elements"][0]["id"] == 1


def test_fetch_overpass_json_raises_after_max_retries() -> None:
    transport = _FakeTransport(responses=[URLError("down"), URLError("down"), URLError("down")])

    with pytest.raises(osm_overpass.OverpassRequestError):
        osm_overpass.fetch_overpass_json(
            "node(2);out;",
            max_retries=2,
            retry_backoff_s=0.0,
            transport=transport,
            sleep_fn=lambda _: None,
        )

    assert len(transport.calls) == 3


def test_parse_overpass_pubs_from_fixture() -> None:
    payload = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))

    records = osm_overpass.parse_overpass_pubs(payload)

    assert len(records) == 3

    node = records[0]
    assert node["osm_type"] == "node"
    assert node["osm_id"] == 101
    assert node["name"] == "The Alpha Arms"
    assert node["lat"] == pytest.approx(51.5081)
    assert node["lon"] == pytest.approx(-0.1281)
    assert node["address"] == {
        "addr:housenumber": "10",
        "addr:street": "Downing Street",
        "addr:postcode": "SW1A 1AA",
    }
    assert node["tags"]["amenity"] == "pub"

    way = records[1]
    assert way["osm_type"] == "way"
    assert way["osm_id"] == 202
    assert way["lat"] == pytest.approx(51.5018)
    assert way["lon"] == pytest.approx(-0.1411)
    assert way["address"]["addr:city"] == "London"
    assert way["tags"]["disused:amenity"] == "pub"

    relation = records[2]
    assert relation["osm_type"] == "relation"
    assert relation["osm_id"] == 303
    assert relation["name"] is None
    assert relation["tags"]["amenity"] == "dead_pub"
    assert relation["address"] == {}
