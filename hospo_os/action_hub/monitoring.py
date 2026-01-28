from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

from hospo_os.audit_log import AuditLogEntry, AuditLogStore


@dataclass(frozen=True)
class MonitoringAlertRule:
    alert_type: str
    action: str
    status: str
    threshold: int
    window_minutes: int


@dataclass(frozen=True)
class MonitoringAlert:
    tenant_id: str
    site_id: str | None
    alert_type: str
    status: str
    failure_count: int
    window_minutes: int
    first_seen_at: datetime
    last_seen_at: datetime
    last_error: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "site_id": self.site_id,
            "alert_type": self.alert_type,
            "status": self.status,
            "failure_count": self.failure_count,
            "window_minutes": self.window_minutes,
            "first_seen_at": self.first_seen_at.isoformat(),
            "last_seen_at": self.last_seen_at.isoformat(),
            "last_error": self.last_error,
        }


DEFAULT_ALERT_RULES: tuple[MonitoringAlertRule, ...] = (
    MonitoringAlertRule(
        alert_type="sla_scan_failure",
        action="sla_scan_run",
        status="failed",
        threshold=3,
        window_minutes=60,
    ),
    MonitoringAlertRule(
        alert_type="webhook_ingest_failure",
        action="webhook_ingest",
        status="failed",
        threshold=3,
        window_minutes=60,
    ),
)


def log_webhook_ingest_failure(
    *,
    audit_log: AuditLogStore,
    tenant_id: str,
    site_id: str | None,
    error_type: str,
    message: str,
    payload: Mapping[str, Any] | None = None,
) -> None:
    entry = AuditLogEntry(
        tenant_id=tenant_id,
        site_id=site_id,
        actor_id=None,
        action="webhook_ingest",
        status="failed",
        message=message,
        created_at=datetime.now(timezone.utc),
        payload={
            "error_type": error_type,
            "payload": dict(payload or {}),
        },
    )
    audit_log.log(entry)


def log_sla_scan_run(
    *,
    audit_log: AuditLogStore,
    tenant_id: str,
    site_id: str | None,
    status: str,
    message: str | None,
    payload: Mapping[str, Any] | None = None,
    now: datetime | None = None,
) -> None:
    entry = AuditLogEntry(
        tenant_id=tenant_id,
        site_id=site_id,
        actor_id=None,
        action="sla_scan_run",
        status=status,
        message=message,
        created_at=now or datetime.now(timezone.utc),
        payload=dict(payload or {}),
    )
    audit_log.log(entry)


def scan_monitoring_alerts(
    *,
    audit_log: AuditLogStore | None,
    tenant_id: str,
    site_id: str | None = None,
    now: datetime | None = None,
    rules: Iterable[MonitoringAlertRule] = DEFAULT_ALERT_RULES,
) -> list[MonitoringAlert]:
    if audit_log is None:
        return []

    now_ts = now or datetime.now(timezone.utc)
    entries = [entry for entry in audit_log.list_all() if entry.tenant_id == tenant_id]
    alerts: list[MonitoringAlert] = []

    for rule in rules:
        cutoff = now_ts - timedelta(minutes=rule.window_minutes)
        matching = [
            entry
            for entry in entries
            if entry.action == rule.action
            and entry.status == rule.status
            and entry.created_at >= cutoff
        ]
        grouped: dict[str | None, list[AuditLogEntry]] = {}
        for entry in matching:
            if site_id is not None and entry.site_id != site_id:
                continue
            grouped.setdefault(entry.site_id, []).append(entry)
        for group_site_id, group_entries in grouped.items():
            if len(group_entries) < rule.threshold:
                continue
            ordered = sorted(group_entries, key=lambda item: item.created_at)
            last_error = None
            for entry in reversed(ordered):
                if entry.message:
                    last_error = entry.message
                    break
            alerts.append(
                MonitoringAlert(
                    tenant_id=tenant_id,
                    site_id=group_site_id,
                    alert_type=rule.alert_type,
                    status="active",
                    failure_count=len(group_entries),
                    window_minutes=rule.window_minutes,
                    first_seen_at=ordered[0].created_at,
                    last_seen_at=ordered[-1].created_at,
                    last_error=last_error,
                )
            )
    return alerts
