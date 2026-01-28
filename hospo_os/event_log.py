from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping


@dataclass(frozen=True)
class EventLogEntry:
    event_id: str
    event_type: str
    occurred_at: datetime
    received_at: datetime
    tenant_id: str
    site_id: str | None
    source_system: str
    source_record_id: str | None
    correlation_id: str | None
    idempotency_key: str
    payload: Mapping[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "name": self.event_type,
            "occurred_at": self.occurred_at.isoformat(),
            "received_at": self.received_at.isoformat(),
            "tenant_id": self.tenant_id,
            "site_id": self.site_id,
            "source_system": self.source_system,
            "source_record_id": self.source_record_id,
            "correlation_id": self.correlation_id,
            "idempotency_key": self.idempotency_key,
            "from_agent": self.source_system,
            "to_agent": self.payload.get("to_agent"),
            "type": "event",
            "payload": dict(self.payload),
        }


class EventLogStore:
    def record(self, entry: EventLogEntry) -> bool:
        raise NotImplementedError

    def list_all(self) -> list[EventLogEntry]:
        raise NotImplementedError


class InMemoryEventLogStore(EventLogStore):
    def __init__(self) -> None:
        self._entries: dict[tuple[str, str, str], EventLogEntry] = {}

    def record(self, entry: EventLogEntry) -> bool:
        key = (entry.tenant_id, entry.event_type, entry.idempotency_key)
        if key in self._entries:
            return False
        self._entries[key] = entry
        return True

    def list_all(self) -> list[EventLogEntry]:
        return list(self._entries.values())
