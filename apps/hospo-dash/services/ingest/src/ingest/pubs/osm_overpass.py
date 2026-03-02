from __future__ import annotations

import json
import time
from typing import Any, Callable, Literal, Protocol, TypedDict, cast
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

OVERPASS_ENDPOINT = "https://overpass-api.de/api/interpreter"
_RETRYABLE_HTTP_STATUS_CODES = {429, 500, 502, 503, 504}
_ALLOWED_OSM_TYPES = ("node", "way", "relation")


class OverpassRequestError(RuntimeError):
    """Raised when an Overpass request fails or returns invalid JSON."""


class OverpassTransport(Protocol):
    def __call__(self, *, endpoint: str, body: bytes, timeout_s: float) -> str: ...


OsmType = Literal["node", "way", "relation"]


class OsmPubRecord(TypedDict):
    osm_type: OsmType
    osm_id: int
    name: str | None
    lat: float
    lon: float
    address: dict[str, str]
    tags: dict[str, str]


def build_greater_london_pubs_query(*, timeout_s: int = 180) -> str:
    """Build the canonical Overpass query for Greater London pub-like venues."""

    if timeout_s <= 0:
        raise ValueError("timeout_s must be positive")

    return (
        f"[out:json][timeout:{timeout_s}];\n"
        'area["name"="Greater London"]["boundary"="administrative"]["admin_level"="6"]->.searchArea;\n'
        "(\n"
        '  nwr["amenity"="pub"](area.searchArea);\n'
        '  nwr["disused:amenity"="pub"](area.searchArea);\n'
        '  nwr["closed:amenity"="pub"](area.searchArea);\n'
        '  nwr["was:amenity"="pub"](area.searchArea);\n'
        '  nwr["amenity"="dead_pub"](area.searchArea);\n'
        ");\n"
        "out tags center;"
    )


def _default_transport(*, endpoint: str, body: bytes, timeout_s: float) -> str:
    request = Request(
        endpoint,
        data=body,
        method="POST",
        headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
        },
    )
    with urlopen(request, timeout=timeout_s) as response:
        payload = cast(bytes, response.read())
    return payload.decode("utf-8")


def _is_retryable_http_error(exc: HTTPError) -> bool:
    return exc.code in _RETRYABLE_HTTP_STATUS_CODES


def fetch_overpass_json(
    query: str,
    *,
    endpoint: str = OVERPASS_ENDPOINT,
    timeout_s: float = 60.0,
    max_retries: int = 2,
    retry_backoff_s: float = 1.0,
    transport: OverpassTransport | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """POST an Overpass query and return parsed JSON with timeout/retry handling."""

    if not query.strip():
        raise ValueError("query must not be empty")
    if timeout_s <= 0:
        raise ValueError("timeout_s must be positive")
    if max_retries < 0:
        raise ValueError("max_retries must be >= 0")
    if retry_backoff_s < 0:
        raise ValueError("retry_backoff_s must be >= 0")

    payload = urlencode({"data": query}).encode("utf-8")
    transport_fn = transport or _default_transport

    for attempt in range(max_retries + 1):
        try:
            response_text = transport_fn(endpoint=endpoint, body=payload, timeout_s=timeout_s)
            parsed = json.loads(response_text)
            if not isinstance(parsed, dict):
                raise OverpassRequestError("Overpass response is not a JSON object")
            return cast(dict[str, Any], parsed)
        except HTTPError as exc:
            if attempt >= max_retries or not _is_retryable_http_error(exc):
                raise OverpassRequestError("Overpass HTTP request failed") from exc
        except (TimeoutError, URLError) as exc:
            if attempt >= max_retries:
                raise OverpassRequestError("Overpass request failed after retries") from exc
        except json.JSONDecodeError as exc:
            raise OverpassRequestError("Overpass response is not valid JSON") from exc

        sleep_fn(retry_backoff_s * (2**attempt))

    raise OverpassRequestError("Overpass request failed unexpectedly")


def _coerce_float(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _extract_center(element: dict[str, Any]) -> tuple[float, float] | None:
    lat = _coerce_float(element.get("lat"))
    lon = _coerce_float(element.get("lon"))
    if lat is not None and lon is not None:
        return (lat, lon)

    center_raw = element.get("center")
    if not isinstance(center_raw, dict):
        return None

    center_lat = _coerce_float(center_raw.get("lat"))
    center_lon = _coerce_float(center_raw.get("lon"))
    if center_lat is None or center_lon is None:
        return None

    return (center_lat, center_lon)


def _normalize_tags(raw_tags: Any) -> dict[str, str]:
    if not isinstance(raw_tags, dict):
        return {}

    tags: dict[str, str] = {}
    for key, value in raw_tags.items():
        if not isinstance(key, str):
            continue
        if isinstance(value, str):
            tags[key] = value
            continue
        tags[key] = str(value)
    return tags


def parse_overpass_pubs(payload: dict[str, Any]) -> list[OsmPubRecord]:
    """Parse Overpass payload into normalized pub records."""

    elements = payload.get("elements")
    if not isinstance(elements, list):
        raise ValueError("Overpass payload must include a list under 'elements'")

    records: list[OsmPubRecord] = []
    for raw_element in elements:
        if not isinstance(raw_element, dict):
            continue

        osm_type_raw = raw_element.get("type")
        if osm_type_raw not in _ALLOWED_OSM_TYPES:
            continue

        osm_id = raw_element.get("id")
        if not isinstance(osm_id, int):
            continue

        center = _extract_center(raw_element)
        if center is None:
            continue
        lat, lon = center

        tags = _normalize_tags(raw_element.get("tags"))
        address = {key: value for key, value in tags.items() if key.startswith("addr:")}

        records.append(
            {
                "osm_type": cast(OsmType, osm_type_raw),
                "osm_id": osm_id,
                "name": tags.get("name"),
                "lat": lat,
                "lon": lon,
                "address": address,
                "tags": tags,
            },
        )

    return records


def fetch_london_pubs(
    *,
    endpoint: str = OVERPASS_ENDPOINT,
    request_timeout_s: float = 60.0,
    query_timeout_s: int = 180,
    max_retries: int = 2,
    retry_backoff_s: float = 1.0,
    transport: OverpassTransport | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[OsmPubRecord]:
    """Fetch and parse all Greater London pub records from Overpass."""

    query = build_greater_london_pubs_query(timeout_s=query_timeout_s)
    payload = fetch_overpass_json(
        query,
        endpoint=endpoint,
        timeout_s=request_timeout_s,
        max_retries=max_retries,
        retry_backoff_s=retry_backoff_s,
        transport=transport,
        sleep_fn=sleep_fn,
    )
    return parse_overpass_pubs(payload)
