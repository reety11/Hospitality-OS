from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping


@dataclass(frozen=True)
class AuditLogEntry:
    tenant_id: str
    site_id: str | None
    actor_id: str | None
    action: str
    status: str
    message: str | None
    created_at: datetime
    payload: Mapping[str, Any]


class AuditLogStore:
    def log(self, entry: AuditLogEntry) -> None:
        raise NotImplementedError

    def list_all(self) -> list[AuditLogEntry]:
        raise NotImplementedError


class InMemoryAuditLogStore(AuditLogStore):
    def __init__(self) -> None:
        self._entries: list[AuditLogEntry] = []

    def log(self, entry: AuditLogEntry) -> None:
        self._entries.append(entry)

    def list_all(self) -> list[AuditLogEntry]:
        return list(self._entries)
