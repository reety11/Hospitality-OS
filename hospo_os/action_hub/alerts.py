from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import uuid4

ALERT_STATUS_NEW = "NEW"
ALERT_STATUS_READ = "READ"
ALERT_STATUS_SNOOZED = "SNOOZED"
ALERT_STATUS_ASSIGNED = "ASSIGNED"
ALERT_STATUS_DISMISSED = "DISMISSED"
ALERT_STATUS_TASK_CREATED = "TASK_CREATED"


@dataclass(frozen=True)
class Alert:
    tenant_id: str
    alert_id: str
    site_id: str | None
    alert_type: str
    source_agent: str | None
    severity: str
    title: str
    preview_lines: tuple[str, ...]
    data_updated_as_of: datetime
    evidence_refs: tuple[str, ...]
    status: str
    assigned_to_user_id: str | None
    created_at: datetime
    last_viewed_at: datetime | None = None
    handled_at: datetime | None = None
    snoozed_until: datetime | None = None
    linked_task_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class AlertStore:
    def create(self, alert: Alert) -> Alert:
        raise NotImplementedError

    def get(self, tenant_id: str, alert_id: str) -> Alert | None:
        raise NotImplementedError

    def update(self, alert: Alert) -> Alert:
        raise NotImplementedError

    def list_all(self) -> list[Alert]:
        raise NotImplementedError


class InMemoryAlertStore(AlertStore):
    def __init__(self) -> None:
        self._alerts: dict[tuple[str, str], Alert] = {}

    def create(self, alert: Alert) -> Alert:
        self._alerts[(alert.tenant_id, alert.alert_id)] = alert
        return alert

    def get(self, tenant_id: str, alert_id: str) -> Alert | None:
        return self._alerts.get((tenant_id, alert_id))

    def update(self, alert: Alert) -> Alert:
        self._alerts[(alert.tenant_id, alert.alert_id)] = alert
        return alert

    def list_all(self) -> list[Alert]:
        return list(self._alerts.values())


def new_alert_id() -> str:
    return str(uuid4())
