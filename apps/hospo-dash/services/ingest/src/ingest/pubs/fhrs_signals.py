from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Mapping

_LAST_SEEN_DIRECT_CONFIDENCE = 0.9
_LAST_SEEN_FALLBACK_CONFIDENCE = 0.6
_RATING_DATE_CONFIDENCE = 0.85


def _parse_iso_date(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        return None

    cleaned = value.strip()
    if not cleaned:
        return None

    try:
        return date.fromisoformat(cleaned).isoformat()
    except ValueError:
        pass

    normalized = cleaned.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized).date().isoformat()
    except ValueError:
        return None


def _observed_date_string(observed_at: datetime | date) -> str:
    if isinstance(observed_at, datetime):
        return observed_at.astimezone(timezone.utc).date().isoformat()
    return observed_at.isoformat()


def derive_fhrs_date_signals(
    record: Mapping[str, Any],
    *,
    observed_at: datetime | date,
) -> list[tuple[str, str, float]]:
    last_seen_date = _parse_iso_date(record.get("LastUpdatedDate"))
    if last_seen_date is None:
        last_seen_date = _parse_iso_date(record.get("LastUpdated"))

    confidence = _LAST_SEEN_DIRECT_CONFIDENCE
    if last_seen_date is None:
        confidence = _LAST_SEEN_FALLBACK_CONFIDENCE
        last_seen_date = _observed_date_string(observed_at)

    signals: list[tuple[str, str, float]] = [
        ("fhrs_last_seen_date", last_seen_date, confidence),
    ]

    rating_date = _parse_iso_date(record.get("RatingDate"))
    if rating_date is not None:
        signals.append(("fhrs_rating_date", rating_date, _RATING_DATE_CONFIDENCE))

    return signals
