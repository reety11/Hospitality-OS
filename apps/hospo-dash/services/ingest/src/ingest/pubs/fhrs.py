from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any, Callable, Mapping, Protocol, TypedDict, cast
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

FHRS_API_BASE_URL = "https://api.ratings.food.gov.uk"
FHRS_API_VERSION = "2"
DEFAULT_PUB_BUSINESS_TYPE_ID = 7843
_RETRYABLE_HTTP_STATUS_CODES = {429, 500, 502, 503, 504}
_DEFAULT_LONDON_AUTHORITIES_CONFIG_PATH = (
    Path(__file__).resolve().parent / "config" / "london_local_authorities.json"
)


class FHRSRequestError(RuntimeError):
    """Raised when FHRS API requests fail or return invalid JSON."""


class FHRSTransport(Protocol):
    def __call__(
        self,
        *,
        url: str,
        headers: Mapping[str, str],
        params: Mapping[str, str],
        timeout_s: float,
    ) -> str: ...


class FHRSEstablishmentsPage(TypedDict):
    establishments: list[dict[str, Any]]
    page_number: int
    total_pages: int


def _default_transport(
    *,
    url: str,
    headers: Mapping[str, str],
    params: Mapping[str, str],
    timeout_s: float,
) -> str:
    encoded_params = urlencode(params)
    request = Request(
        f"{url}?{encoded_params}",
        method="GET",
        headers=dict(headers),
    )
    with urlopen(request, timeout=timeout_s) as response:
        payload = cast(bytes, response.read())
    return payload.decode("utf-8")


def _is_retryable_http_error(exc: HTTPError) -> bool:
    return exc.code in _RETRYABLE_HTTP_STATUS_CODES


def parse_establishments_page(payload: dict[str, Any]) -> FHRSEstablishmentsPage:
    """Parse a single FHRS establishments page payload."""

    meta = payload.get("meta")
    if not isinstance(meta, dict):
        raise ValueError("FHRS payload must include object 'meta'")

    page_number_raw = meta.get("pageNumber")
    total_pages_raw = meta.get("totalPages")
    if not isinstance(page_number_raw, int) or page_number_raw < 0:
        raise ValueError("FHRS payload meta.pageNumber must be a non-negative integer")
    if not isinstance(total_pages_raw, int) or total_pages_raw < 0:
        raise ValueError("FHRS payload meta.totalPages must be a non-negative integer")

    establishments_raw = payload.get("establishments")
    if not isinstance(establishments_raw, list):
        raise ValueError("FHRS payload must include list 'establishments'")

    establishments = [item for item in establishments_raw if isinstance(item, dict)]
    return {
        "establishments": establishments,
        "page_number": page_number_raw,
        "total_pages": total_pages_raw,
    }


class FHRSClient:
    def __init__(
        self,
        *,
        base_url: str = FHRS_API_BASE_URL,
        api_version: str = FHRS_API_VERSION,
        request_timeout_s: float = 30.0,
        max_retries: int = 2,
        retry_backoff_s: float = 1.0,
        transport: FHRSTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if not base_url:
            raise ValueError("base_url must not be empty")
        if not api_version:
            raise ValueError("api_version must not be empty")
        if request_timeout_s <= 0:
            raise ValueError("request_timeout_s must be positive")
        if max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        if retry_backoff_s < 0:
            raise ValueError("retry_backoff_s must be >= 0")

        self._base_url = base_url.rstrip("/")
        self._api_version = api_version
        self._request_timeout_s = request_timeout_s
        self._max_retries = max_retries
        self._retry_backoff_s = retry_backoff_s
        self._transport = transport or _default_transport
        self._sleep_fn = sleep_fn

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "x-api-version": self._api_version,
        }

    def _fetch_establishments_page(
        self,
        *,
        local_authority_id: int,
        business_type_id: int,
        page_number: int,
        page_size: int,
    ) -> FHRSEstablishmentsPage:
        params = {
            "localAuthorityId": str(local_authority_id),
            "businessTypeId": str(business_type_id),
            "pageSize": str(page_size),
            "pageNumber": str(page_number),
        }
        url = f"{self._base_url}/establishments"

        for attempt in range(self._max_retries + 1):
            try:
                response_text = self._transport(
                    url=url,
                    headers=self._headers(),
                    params=params,
                    timeout_s=self._request_timeout_s,
                )
                payload = json.loads(response_text)
                if not isinstance(payload, dict):
                    raise FHRSRequestError("FHRS response is not a JSON object")
                return parse_establishments_page(payload)
            except HTTPError as exc:
                if attempt >= self._max_retries or not _is_retryable_http_error(exc):
                    raise FHRSRequestError("FHRS HTTP request failed") from exc
            except (TimeoutError, URLError) as exc:
                if attempt >= self._max_retries:
                    raise FHRSRequestError("FHRS request failed after retries") from exc
            except json.JSONDecodeError as exc:
                raise FHRSRequestError("FHRS response is not valid JSON") from exc

            self._sleep_fn(self._retry_backoff_s * (2**attempt))

        raise FHRSRequestError("FHRS request failed unexpectedly")

    def get_establishments(
        self,
        local_authority_id: int,
        business_type_id: int = DEFAULT_PUB_BUSINESS_TYPE_ID,
        page_size: int = 500,
    ) -> list[dict[str, Any]]:
        if local_authority_id <= 0:
            raise ValueError("local_authority_id must be positive")
        if business_type_id <= 0:
            raise ValueError("business_type_id must be positive")
        if page_size <= 0:
            raise ValueError("page_size must be positive")

        establishments: list[dict[str, Any]] = []
        page_number = 1
        while True:
            page = self._fetch_establishments_page(
                local_authority_id=local_authority_id,
                business_type_id=business_type_id,
                page_number=page_number,
                page_size=page_size,
            )
            establishments.extend(page["establishments"])

            if page["total_pages"] <= 0 or page_number >= page["total_pages"]:
                break
            page_number += 1

        return establishments


def load_london_local_authority_ids(
    *,
    config_path: Path = _DEFAULT_LONDON_AUTHORITIES_CONFIG_PATH,
) -> list[int]:
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("London authorities config must be a JSON object")

    ids_raw = payload.get("localAuthorityIds")
    if not isinstance(ids_raw, list):
        raise ValueError("London authorities config must include list 'localAuthorityIds'")

    ids: list[int] = []
    for raw_id in ids_raw:
        if not isinstance(raw_id, int) or raw_id <= 0:
            raise ValueError("localAuthorityIds must contain positive integers")
        ids.append(raw_id)

    return ids
