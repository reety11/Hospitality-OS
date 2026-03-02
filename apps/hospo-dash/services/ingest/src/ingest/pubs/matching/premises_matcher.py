from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
import re
from typing import Any, Mapping, Sequence, TypedDict
from uuid import NAMESPACE_URL, uuid5

from ingest.pubs.normalize import (
    haversine_meters,
    normalize_address_lines,
    normalize_name,
    normalize_postcode,
    normalize_whitespace,
)

_HOUSE_NUMBER_RE = re.compile(r"^\d+[A-Z]?$")

_ADDRESS_MATCH_MIN = 0.7
_ADDRESS_NAME_FALLBACK_MIN = 0.55
_NAME_MATCH_MIN = 0.33
_GEO_NEARBY_DISTANCE_M = 35.0
_POSTCODE_GEO_DISTANCE_M = 80.0


class SourcePremisesRecord(TypedDict):
    source_system: str
    source_record_id: str
    name: str | None
    address_full: str | None
    postcode: str | None
    lat: float | None
    lon: float | None
    borough: str | None
    status: str | None
    last_seen_at: str | None
    source_payload: Mapping[str, Any] | None


@dataclass(frozen=True)
class CanonicalPremisesRecord:
    premises_id: str
    name: str | None
    address_full: str | None
    postcode: str | None
    lat: float | None
    lon: float | None
    borough: str | None
    status: str
    last_seen_at: str | None


@dataclass(frozen=True)
class PremisesSourceLink:
    premises_id: str
    source_system: str
    source_record_id: str
    source_name: str | None
    source_payload: Mapping[str, Any] | None
    match_confidence: float
    match_method: str
    observed_at: str | None


@dataclass(frozen=True)
class _NormalizedSourceRecord:
    source_system: str
    source_record_id: str
    name: str | None
    address_full: str | None
    postcode: str | None
    lat: float | None
    lon: float | None
    borough: str | None
    status: str
    last_seen_at: datetime | None
    source_payload: Mapping[str, Any] | None
    normalized_name: str
    normalized_address: str
    normalized_postcode: str
    name_tokens: frozenset[str]
    address_tokens: frozenset[str]
    house_number: str | None


@dataclass(frozen=True)
class _MatchResult:
    matched: bool
    score: float
    method: str
    confidence: float


@dataclass(frozen=True)
class _MatchEvidence:
    method: str
    confidence: float


@dataclass
class _Cluster:
    members: list[_NormalizedSourceRecord]
    evidence: dict[tuple[str, str], _MatchEvidence]


def _parse_iso_timestamp(value: str | None) -> datetime | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    candidate = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _timestamp_string(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _address_from_text(value: str | None) -> str:
    normalized_lines = normalize_address_lines((value,))
    if not normalized_lines:
        return ""
    return normalized_lines[0]


def _address_tokens(
    normalized_address: str,
    normalized_postcode: str,
    house_number: str | None,
) -> frozenset[str]:
    postcode_tokens = set(normalized_postcode.split())
    tokens: set[str] = set()
    for token in normalized_address.split():
        if token in postcode_tokens:
            continue
        if house_number is not None and token == house_number:
            continue
        tokens.add(token)
    return frozenset(tokens)


def _extract_house_number(normalized_address: str) -> str | None:
    if not normalized_address:
        return None
    first_token = normalized_address.split()[0]
    if _HOUSE_NUMBER_RE.fullmatch(first_token):
        return first_token
    return None


def _tokenize(value: str) -> frozenset[str]:
    if not value:
        return frozenset()
    return frozenset(token for token in value.split() if token)


def _jaccard_similarity(left: frozenset[str], right: frozenset[str]) -> float:
    if not left and not right:
        return 1.0
    if not left or not right:
        return 0.0
    intersection = len(left & right)
    union = len(left | right)
    if union == 0:
        return 0.0
    return intersection / union


def _normalize_status(value: str | None) -> str:
    text = normalize_whitespace(value).lower()
    if text in {"open", "active", "granted", "valid", "in force"}:
        return "open"
    if text in {"closed", "disused", "inactive", "revoked", "expired", "suspended"}:
        return "closed"
    return "unknown"


def _normalize_source_record(record: SourcePremisesRecord) -> _NormalizedSourceRecord:
    raw_name = normalize_whitespace(record.get("name"))
    raw_address = normalize_whitespace(record.get("address_full"))
    raw_postcode = normalize_whitespace(record.get("postcode"))

    normalized_name = normalize_name(raw_name)
    normalized_address = _address_from_text(raw_address)
    normalized_postcode = normalize_postcode(raw_postcode)
    house_number = _extract_house_number(normalized_address)

    return _NormalizedSourceRecord(
        source_system=record["source_system"],
        source_record_id=record["source_record_id"],
        name=raw_name or None,
        address_full=raw_address or None,
        postcode=normalized_postcode or None,
        lat=record.get("lat"),
        lon=record.get("lon"),
        borough=normalize_whitespace(record.get("borough")) or None,
        status=_normalize_status(record.get("status")),
        last_seen_at=_parse_iso_timestamp(record.get("last_seen_at")),
        source_payload=record.get("source_payload"),
        normalized_name=normalized_name,
        normalized_address=normalized_address,
        normalized_postcode=normalized_postcode,
        name_tokens=_tokenize(normalized_name),
        address_tokens=_address_tokens(normalized_address, normalized_postcode, house_number),
        house_number=house_number,
    )


def _pairwise_match(left: _NormalizedSourceRecord, right: _NormalizedSourceRecord) -> _MatchResult:
    same_postcode = (
        bool(left.normalized_postcode)
        and bool(right.normalized_postcode)
        and left.normalized_postcode == right.normalized_postcode
    )

    if (
        same_postcode
        and left.house_number is not None
        and right.house_number is not None
        and left.house_number != right.house_number
    ):
        return _MatchResult(False, 0.0, "", 0.0)

    address_similarity = _jaccard_similarity(left.address_tokens, right.address_tokens)
    name_similarity = _jaccard_similarity(left.name_tokens, right.name_tokens)

    if same_postcode and address_similarity >= _ADDRESS_MATCH_MIN:
        if (
            left.lat is not None
            and left.lon is not None
            and right.lat is not None
            and right.lon is not None
            and haversine_meters(left.lat, left.lon, right.lat, right.lon) <= _POSTCODE_GEO_DISTANCE_M
        ):
            return _MatchResult(True, 0.97, "postcode_address_geo", 0.97)
        return _MatchResult(True, 0.92, "postcode_address", 0.92)

    if same_postcode and address_similarity >= _ADDRESS_NAME_FALLBACK_MIN and name_similarity >= 0.6:
        return _MatchResult(True, 0.84, "postcode_address_name", 0.84)

    if (
        left.lat is not None
        and left.lon is not None
        and right.lat is not None
        and right.lon is not None
    ):
        distance_meters = haversine_meters(left.lat, left.lon, right.lat, right.lon)
        if distance_meters <= _GEO_NEARBY_DISTANCE_M and name_similarity >= _NAME_MATCH_MIN:
            return _MatchResult(True, 0.76, "geo_only", 0.76)

    return _MatchResult(False, 0.0, "", 0.0)


def _cluster_match(
    record: _NormalizedSourceRecord,
    cluster: _Cluster,
) -> _MatchResult:
    best_match = _MatchResult(False, 0.0, "", 0.0)
    for member in cluster.members:
        candidate = _pairwise_match(record, member)
        if candidate.matched and candidate.score > best_match.score:
            best_match = candidate
    return best_match


def _pick_mode(values: Sequence[str]) -> str | None:
    filtered = [value for value in values if value]
    if not filtered:
        return None
    counts = Counter(filtered)
    winner, _count = min(
        counts.items(),
        key=lambda item: (
            -item[1],
            -len(item[0]),
            item[0],
        ),
    )
    return winner


def _pick_latest(values: Sequence[datetime | None]) -> datetime | None:
    filtered = [value for value in values if value is not None]
    if not filtered:
        return None
    return max(filtered)


def _derive_cluster_status(records: Sequence[_NormalizedSourceRecord]) -> str:
    statuses = {record.status for record in records}
    if "open" in statuses and "closed" in statuses:
        return "unknown"
    if "open" in statuses:
        return "open"
    if "closed" in statuses:
        return "closed"
    return "unknown"


def _derive_cluster_coordinates(records: Sequence[_NormalizedSourceRecord]) -> tuple[float | None, float | None]:
    points = [
        (record.lat, record.lon)
        for record in records
        if record.lat is not None and record.lon is not None
    ]
    if not points:
        return None, None
    lat = sum(point[0] for point in points) / len(points)
    lon = sum(point[1] for point in points) / len(points)
    return round(lat, 7), round(lon, 7)


def _stable_premises_id(
    *,
    name: str | None,
    address_full: str | None,
    postcode: str | None,
    lat: float | None,
    lon: float | None,
    source_keys: Sequence[str],
) -> str:
    normalized_name = normalize_name(name)
    normalized_address = _address_from_text(address_full)
    normalized_postcode = normalize_postcode(postcode)

    if normalized_postcode and normalized_address:
        stable_key = f"{normalized_postcode}|{normalized_address}"
    elif normalized_address and normalized_name:
        stable_key = f"{normalized_address}|{normalized_name}"
    elif normalized_postcode and normalized_name:
        stable_key = f"{normalized_postcode}|{normalized_name}"
    elif lat is not None and lon is not None:
        stable_key = f"{lat:.4f}|{lon:.4f}|{normalized_name}"
    else:
        stable_key = "|".join(sorted(source_keys))

    return str(uuid5(NAMESPACE_URL, f"hospodash:pubs_premises:{stable_key}"))


def build_canonical_premises(
    source_records: Sequence[SourcePremisesRecord],
) -> tuple[list[CanonicalPremisesRecord], list[PremisesSourceLink]]:
    normalized_records = [
        _normalize_source_record(record)
        for record in source_records
        if record.get("source_system") and record.get("source_record_id")
    ]
    normalized_records.sort(key=lambda row: (row.source_system, row.source_record_id))

    clusters: list[_Cluster] = []
    for record in normalized_records:
        best_cluster: _Cluster | None = None
        best_match: _MatchResult | None = None

        for cluster in clusters:
            candidate = _cluster_match(record, cluster)
            if not candidate.matched:
                continue
            if best_match is None or candidate.score > best_match.score:
                best_match = candidate
                best_cluster = cluster

        if best_cluster is None or best_match is None:
            clusters.append(
                _Cluster(
                    members=[record],
                    evidence={
                        (record.source_system, record.source_record_id): _MatchEvidence(
                            method="seed",
                            confidence=1.0,
                        )
                    },
                )
            )
            continue

        best_cluster.members.append(record)
        best_cluster.evidence[(record.source_system, record.source_record_id)] = _MatchEvidence(
            method=best_match.method,
            confidence=best_match.confidence,
        )

    canonical_rows: list[CanonicalPremisesRecord] = []
    source_links: list[PremisesSourceLink] = []

    for cluster in clusters:
        name = _pick_mode(
            [normalize_whitespace(record.name) for record in cluster.members if record.name]
        )
        address_full = _pick_mode(
            [normalize_whitespace(record.address_full) for record in cluster.members if record.address_full]
        )
        postcode = _pick_mode(
            [record.normalized_postcode for record in cluster.members if record.normalized_postcode]
        )
        borough = _pick_mode(
            [normalize_whitespace(record.borough) for record in cluster.members if record.borough]
        )
        status = _derive_cluster_status(cluster.members)
        lat, lon = _derive_cluster_coordinates(cluster.members)
        last_seen_at = _pick_latest([record.last_seen_at for record in cluster.members])

        source_keys = [
            f"{record.source_system}:{record.source_record_id}" for record in cluster.members
        ]
        premises_id = _stable_premises_id(
            name=name,
            address_full=address_full,
            postcode=postcode,
            lat=lat,
            lon=lon,
            source_keys=source_keys,
        )

        canonical_rows.append(
            CanonicalPremisesRecord(
                premises_id=premises_id,
                name=name,
                address_full=address_full,
                postcode=postcode,
                lat=lat,
                lon=lon,
                borough=borough,
                status=status,
                last_seen_at=_timestamp_string(last_seen_at),
            )
        )

        for member in sorted(cluster.members, key=lambda row: (row.source_system, row.source_record_id)):
            evidence = cluster.evidence[(member.source_system, member.source_record_id)]
            source_links.append(
                PremisesSourceLink(
                    premises_id=premises_id,
                    source_system=member.source_system,
                    source_record_id=member.source_record_id,
                    source_name=member.name,
                    source_payload=member.source_payload,
                    match_confidence=evidence.confidence,
                    match_method=evidence.method,
                    observed_at=_timestamp_string(member.last_seen_at) or _timestamp_string(last_seen_at),
                )
            )

    canonical_rows.sort(key=lambda row: row.premises_id)
    source_links.sort(
        key=lambda row: (
            row.premises_id,
            row.source_system,
            row.source_record_id,
        )
    )
    return canonical_rows, source_links
