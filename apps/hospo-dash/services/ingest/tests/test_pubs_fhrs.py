from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from ingest.pubs.fhrs import FHRSClient, load_london_local_authority_ids, parse_establishments_page

_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "fhrs"


@dataclass(frozen=True)
class _TransportCall:
    url: str
    headers: dict[str, str]
    params: dict[str, str]
    timeout_s: float


class _FakeTransport:
    def __init__(self, *, responses_by_page: dict[int, str]) -> None:
        self._responses_by_page = responses_by_page
        self.calls: list[_TransportCall] = []

    def __call__(
        self,
        *,
        url: str,
        headers: Mapping[str, str],
        params: Mapping[str, str],
        timeout_s: float,
    ) -> str:
        self.calls.append(
            _TransportCall(
                url=url,
                headers=dict(headers),
                params=dict(params),
                timeout_s=timeout_s,
            )
        )
        page_number = int(params["pageNumber"])
        if page_number not in self._responses_by_page:
            raise AssertionError(f"missing fake response for page {page_number}")
        return self._responses_by_page[page_number]


def _fixture_text(name: str) -> str:
    return (_FIXTURES_DIR / name).read_text(encoding="utf-8")


def test_parse_establishments_page_from_fixture_filters_non_objects() -> None:
    payload = json.loads(_fixture_text("establishments_page_1.json"))

    page = parse_establishments_page(payload)

    assert page["page_number"] == 1
    assert page["total_pages"] == 2
    assert len(page["establishments"]) == 2
    assert page["establishments"][0]["FHRSID"] == 1571131
    assert page["establishments"][1]["BusinessName"] == "The Other Arms"


def test_get_establishments_paginates_and_sets_required_headers() -> None:
    transport = _FakeTransport(
        responses_by_page={
            1: _fixture_text("establishments_page_1.json"),
            2: _fixture_text("establishments_page_2.json"),
        }
    )
    client = FHRSClient(
        base_url="https://example.test/fhrs",
        request_timeout_s=12.5,
        transport=transport,
        retry_backoff_s=0.0,
    )

    records = client.get_establishments(local_authority_id=95, business_type_id=7843, page_size=2)

    assert len(records) == 3
    assert records[0]["FHRSID"] == 1571131
    assert records[2]["FHRSID"] == 1571133
    assert len(transport.calls) == 2
    assert transport.calls[0].url == "https://example.test/fhrs/establishments"
    assert transport.calls[0].headers["x-api-version"] == "2"
    assert transport.calls[0].headers["Accept"] == "application/json"
    assert transport.calls[0].params == {
        "localAuthorityId": "95",
        "businessTypeId": "7843",
        "pageSize": "2",
        "pageNumber": "1",
    }
    assert transport.calls[0].timeout_s == 12.5
    assert transport.calls[1].params["pageNumber"] == "2"


def test_load_london_local_authority_ids_returns_greater_london_ids() -> None:
    ids = load_london_local_authority_ids()

    assert ids[0] == 88
    assert ids[-1] == 120
    assert len(ids) == 33
