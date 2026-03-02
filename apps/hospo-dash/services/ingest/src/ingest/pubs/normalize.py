from __future__ import annotations

import math
import re
from collections.abc import Iterable

_EARTH_RADIUS_METERS = 6_371_008.8
_WHITESPACE_RE = re.compile(r"\s+")
_UK_POSTCODE_COMPACT_RE = re.compile(
    r"^(GIR0AA|[A-Z]{1,2}[0-9][0-9A-Z]?[0-9][A-Z]{2})$",
)
_NON_ALNUM_RE = re.compile(r"[^0-9A-Z]+")
_APOSTROPHE_RE = re.compile(r"[`'’]")


def normalize_whitespace(value: str | None) -> str:
    """Return ``value`` with leading/trailing whitespace removed and runs collapsed."""

    if value is None:
        return ""
    return _WHITESPACE_RE.sub(" ", value).strip()


def _compact_postcode(value: str) -> str:
    return re.sub(r"[^0-9A-Za-z]+", "", value).upper()


def normalize_postcode(postcode: str | None) -> str:
    """Normalize UK postcodes to uppercase with exactly one inward-code separator.

    Rules:
    - Strip punctuation/spacing to build a compact candidate.
    - If it matches a UK postcode shape, return ``OUTWARD INWARD`` (single space).
    - Otherwise return uppercase text with normalized whitespace.
    """

    normalized = normalize_whitespace(postcode)
    if not normalized:
        return ""

    compact = _compact_postcode(normalized)
    if _UK_POSTCODE_COMPACT_RE.fullmatch(compact):
        return f"{compact[:-3]} {compact[-3:]}"

    return normalized.upper()


def normalize_address_lines(lines: Iterable[str | None]) -> tuple[str, ...]:
    """Normalize address lines for deterministic matching.

    Rules:
    - Drop empty/``None`` lines.
    - Uppercase, remove apostrophes, and collapse non-alphanumeric separators to spaces.
    - If a line is a standalone UK postcode, normalize it with ``normalize_postcode``.
    """

    normalized_lines: list[str] = []

    for line in lines:
        collapsed = normalize_whitespace(line)
        if not collapsed:
            continue

        postcode = normalize_postcode(collapsed)
        if _UK_POSTCODE_COMPACT_RE.fullmatch(postcode.replace(" ", "")):
            normalized_lines.append(postcode)
            continue

        uppercase = collapsed.upper().replace("&", " AND ")
        no_apostrophes = _APOSTROPHE_RE.sub("", uppercase)
        cleaned = _NON_ALNUM_RE.sub(" ", no_apostrophes)
        address_line = normalize_whitespace(cleaned)
        if address_line:
            normalized_lines.append(address_line)

    return tuple(normalized_lines)


def normalize_name(name: str | None) -> str:
    """Normalize business names for deterministic text matching.

    Rules:
    - Uppercase text and collapse whitespace.
    - Expand ``&`` to ``AND``.
    - Remove apostrophes and collapse remaining punctuation to spaces.
    """

    collapsed = normalize_whitespace(name)
    if not collapsed:
        return ""

    uppercase = collapsed.upper().replace("&", " AND ")
    no_apostrophes = _APOSTROPHE_RE.sub("", uppercase)
    cleaned = _NON_ALNUM_RE.sub(" ", no_apostrophes)
    return normalize_whitespace(cleaned)


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance (meters) between two WGS84 lat/lon points."""

    lat1_rad = math.radians(lat1)
    lon1_rad = math.radians(lon1)
    lat2_rad = math.radians(lat2)
    lon2_rad = math.radians(lon2)

    delta_lat = lat2_rad - lat1_rad
    delta_lon = lon2_rad - lon1_rad

    sin_lat = math.sin(delta_lat / 2.0)
    sin_lon = math.sin(delta_lon / 2.0)

    a = sin_lat * sin_lat + math.cos(lat1_rad) * math.cos(lat2_rad) * sin_lon * sin_lon
    a = min(1.0, max(0.0, a))
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return _EARTH_RADIUS_METERS * c
