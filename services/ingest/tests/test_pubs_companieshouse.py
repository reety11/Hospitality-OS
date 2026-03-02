from __future__ import annotations

import base64
import json
from pathlib import Path
import tempfile
from typing import Callable, Mapping

import pytest

from ingest.pubs.companieshouse import CompaniesHouseClient


class _FakeTransport:
    def __init__(self, *, responses_by_url: Mapping[str, str]) -> None:
        self._responses_by_url = dict(responses_by_url)
        self.calls: list[_TransportCall] = []

    def __call__(self, *, url: str, headers: Mapping[str, str], timeout_s: float) -> str:
        self.calls.append(_TransportCall(url=url, headers=dict(headers), timeout_s=timeout_s))
        if url not in self._responses_by_url:
            raise AssertionError(f"no fake response for {url}")
        return self._responses_by_url[url]


class _FakeClock:
    def __init__(self) -> None:
        self.now_s = 0.0
        self.sleep_calls: list[float] = []

    def now(self) -> float:
        return self.now_s

    def sleep(self, duration_s: float) -> None:
        self.sleep_calls.append(duration_s)
        self.now_s += duration_s


class _TransportCall:
    def __init__(self, *, url: str, headers: dict[str, str], timeout_s: float) -> None:
        self.url = url
        self.headers = headers
        self.timeout_s = timeout_s


def _build_client(
    *,
    cache_dir: Path,
    transport: _FakeTransport,
    max_rps: float = 10.0,
    sleep_fn: Callable[[float], None] | None = None,
    time_fn: Callable[[], float] | None = None,
) -> CompaniesHouseClient:
    return CompaniesHouseClient(
        api_key="api-key-123",
        base_url="https://example.test/ch",
        cache_dir=cache_dir,
        max_rps=max_rps,
        request_timeout_s=8.0,
        transport=transport,
        sleep_fn=(sleep_fn if sleep_fn is not None else lambda _duration_s: None),
        time_fn=(time_fn if time_fn is not None else lambda: 0.0),
    )


def test_search_companies_uses_expected_url_and_cache(tmp_path: Path) -> None:
    search_url = "https://example.test/ch/search/companies?q=King%27s+Arms"
    transport = _FakeTransport(
        responses_by_url={
            search_url: json.dumps(
                {
                    "items": [
                        {
                            "company_number": "12345678",
                            "title": "KING'S ARMS PUB LTD",
                        }
                    ]
                }
            )
        }
    )
    client = _build_client(cache_dir=tmp_path / "ch-cache", transport=transport)

    first = client.search_companies("King's Arms")
    second = client.search_companies("King's Arms")

    assert first == second
    assert first["items"][0]["company_number"] == "12345678"
    assert len(transport.calls) == 1
    assert transport.calls[0].url == search_url
    assert transport.calls[0].timeout_s == 8.0
    auth_header = transport.calls[0].headers["Authorization"]
    assert auth_header.startswith("Basic ")
    encoded_token = auth_header.removeprefix("Basic ")
    assert base64.b64decode(encoded_token).decode("utf-8") == "api-key-123:"
    assert list((tmp_path / "ch-cache").iterdir())


def test_get_company_profile_uses_expected_endpoint(tmp_path: Path) -> None:
    profile_url = "https://example.test/ch/company/01234567"
    transport = _FakeTransport(
        responses_by_url={
            profile_url: json.dumps(
                {
                    "company_number": "01234567",
                    "company_name": "THE STAG FREEHOUSE LTD",
                    "company_status": "active",
                }
            )
        }
    )
    client = _build_client(cache_dir=tmp_path / "cache", transport=transport)

    profile = client.get_company_profile("01234567")

    assert profile["company_number"] == "01234567"
    assert profile["company_status"] == "active"
    assert len(transport.calls) == 1
    assert transport.calls[0].url == profile_url


def test_client_respects_max_rps_when_multiple_requests(tmp_path: Path) -> None:
    search_url = "https://example.test/ch/search/companies?q=Red+Lion"
    profile_url = "https://example.test/ch/company/99887766"
    transport = _FakeTransport(
        responses_by_url={
            search_url: '{"items":[]}',
            profile_url: '{"company_number":"99887766"}',
        }
    )
    clock = _FakeClock()
    client = _build_client(
        cache_dir=tmp_path / "cache",
        transport=transport,
        max_rps=2.0,
        sleep_fn=clock.sleep,
        time_fn=clock.now,
    )

    client.search_companies("Red Lion")
    client.get_company_profile("99887766")

    assert len(transport.calls) == 2
    assert clock.sleep_calls == [pytest.approx(0.5)]


def test_from_env_uses_temp_dir_on_cloud_run() -> None:
    client = CompaniesHouseClient.from_env(
        environ={
            "COMPANIES_HOUSE_API_KEY": "from-env-key",
            "K_SERVICE": "ingest-service",
        },
    )

    expected = Path(tempfile.gettempdir()) / "hospo-dash" / "companieshouse"
    assert client.cache_dir == expected
