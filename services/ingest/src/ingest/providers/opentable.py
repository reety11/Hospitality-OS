from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Literal

from ingest.connectors.base import BaseConnector, FetchResult, WatermarkState, next_watermark_state


OpenTableStatus = Literal["booked", "cancelled", "seated", "completed"]


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def parse_opentable_reservation(payload: dict[str, Any]) -> dict[str, Any]:
    reservation_id = payload.get("reservation_id")
    booked_at = payload.get("booked_at")
    scheduled_at = payload.get("scheduled_at")
    party_size_raw = payload.get("party_size")
    status = payload.get("status")

    if not isinstance(reservation_id, str) or not reservation_id:
        raise ValueError("reservation payload must include string reservation_id")
    if not isinstance(booked_at, str) or not booked_at:
        raise ValueError("reservation payload must include string booked_at")
    if not isinstance(scheduled_at, str) or not scheduled_at:
        raise ValueError("reservation payload must include string scheduled_at")
    if not isinstance(party_size_raw, int) or party_size_raw <= 0:
        raise ValueError("reservation payload must include positive integer party_size")
    if status not in ("booked", "cancelled", "seated", "completed"):
        raise ValueError("reservation payload status must be booked|cancelled|seated|completed")

    guest = payload.get("guest")
    guest_identifier: dict[str, Any] | None = None
    if guest is not None:
        if not isinstance(guest, dict):
            raise ValueError("guest must be an object when provided")
        raw_external_id = guest.get("external_id")
        raw_email = guest.get("email")
        raw_phone = guest.get("phone")
        raw_name = guest.get("name")

        if raw_external_id is not None and not isinstance(raw_external_id, str):
            raise ValueError("guest.external_id must be a string when provided")
        if raw_email is not None and not isinstance(raw_email, str):
            raise ValueError("guest.email must be a string when provided")
        if raw_phone is not None and not isinstance(raw_phone, str):
            raise ValueError("guest.phone must be a string when provided")
        if raw_name is not None and not isinstance(raw_name, str):
            raise ValueError("guest.name must be a string when provided")

        guest_identifier = {
            "external_id": raw_external_id,
            "email": raw_email,
            "phone": raw_phone,
            "name": raw_name,
        }

    record: dict[str, Any] = {
        "reservation_id": reservation_id,
        "booked_at": _parse_datetime(booked_at).isoformat(),
        "scheduled_at": _parse_datetime(scheduled_at).isoformat(),
        "party_size": party_size_raw,
        "status": status,
    }
    if guest_identifier is not None:
        record["guest"] = guest_identifier
    return record


@dataclass(frozen=True)
class OpenTableFixtureConnector(BaseConnector):
    provider: str = "opentable"
    fixtures_dir: Path = Path(__file__).resolve().parents[3] / "fixtures" / "opentable"

    def fetch_sales(
        self, *, site_id: str, start_date: date, end_date: date, state: WatermarkState | None
    ) -> FetchResult:
        raise NotImplementedError

    def fetch_reservations(
        self, *, site_id: str, start_date: date, end_date: date, state: WatermarkState | None
    ) -> FetchResult:
        records: list[dict[str, Any]] = []
        for fixture_path in sorted(self.fixtures_dir.glob("*.json")):
            payload = json.loads(fixture_path.read_text())
            if not isinstance(payload, dict):
                raise ValueError("opentable fixture must be a JSON object")
            record = parse_opentable_reservation(payload)
            records.append(record)

        return FetchResult(records=records, state=next_watermark_state(start_date=start_date, end_date=end_date))

    def fetch_finance(
        self, *, site_id: str, start_date: date, end_date: date, state: WatermarkState | None
    ) -> FetchResult:
        raise NotImplementedError
