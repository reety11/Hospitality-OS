from __future__ import annotations

from typing import Literal, Mapping

OsmStatus = Literal["open", "closed", "disused", "unknown"]

_TRUTHY_VALUES = frozenset({"1", "true", "yes"})
_STATUS_CONFIDENCE: dict[OsmStatus, float] = {
    "open": 0.7,
    "closed": 0.95,
    "disused": 0.95,
    "unknown": 0.2,
}


def _normalize_tags(tags: Mapping[str, str]) -> dict[str, str]:
    return {
        key.strip().lower(): value.strip().lower()
        for key, value in tags.items()
        if key.strip()
    }


def derive_osm_status(tags: Mapping[str, str]) -> OsmStatus:
    normalized_tags = _normalize_tags(tags)
    amenity = normalized_tags.get("amenity")

    if (
        normalized_tags.get("disused:amenity") == "pub"
        or (amenity == "pub" and normalized_tags.get("disused") in _TRUTHY_VALUES)
    ):
        return "disused"

    if (
        normalized_tags.get("closed:amenity") == "pub"
        or normalized_tags.get("was:amenity") == "pub"
        or amenity == "dead_pub"
        or (amenity == "pub" and normalized_tags.get("closed") in _TRUTHY_VALUES)
    ):
        return "closed"

    if amenity == "pub":
        return "open"

    return "unknown"


def derive_osm_status_signal(tags: Mapping[str, str]) -> tuple[OsmStatus, float]:
    status = derive_osm_status(tags)
    return status, _STATUS_CONFIDENCE[status]
