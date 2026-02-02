from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Mapping, Sequence
from uuid import uuid4

from hospo_os.action_hub.alerts import ALERT_STATUS_NEW, Alert, AlertStore
from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.event_log import EventLogEntry, EventLogStore
from hospo_os.onboarding.state_machine import build_connector_auth_idempotency_key
from hospo_os.storage.secrets import SecretManager, SecretNotFoundError
from hospo_os.telegram.client import TelegramClient

CONNECTOR_OPENTABLE = "opentable"
CONNECTOR_TOAST = "toast"
CONNECTOR_XERO = "xero"
SUPPORTED_CONNECTORS = {
    CONNECTOR_OPENTABLE,
    CONNECTOR_TOAST,
    CONNECTOR_XERO,
}

CONNECTOR_STATUS_HEALTHY = "healthy"
CONNECTOR_STATUS_UNHEALTHY = "unhealthy"


@dataclass(frozen=True)
class ConnectorHealthQuery:
    name: str
    statement: str


HEALTH_CHECK_QUERIES: dict[str, ConnectorHealthQuery] = {
    CONNECTOR_OPENTABLE: ConnectorHealthQuery(
        name="opentable.reservations.sample",
        statement="GET /reservations?limit=1",
    ),
    CONNECTOR_TOAST: ConnectorHealthQuery(
        name="toast.orders.sample",
        statement="GET /orders?limit=1",
    ),
    CONNECTOR_XERO: ConnectorHealthQuery(
        name="xero.organisations.sample",
        statement="GET /organisations",
    ),
}


def health_check_query(connector_name: str) -> ConnectorHealthQuery:
    query = HEALTH_CHECK_QUERIES.get(connector_name)
    if not query:
        raise ValueError(f"Unsupported connector: {connector_name}")
    return query


@dataclass(frozen=True)
class ConnectorReadResult:
    ok: bool
    payload: Mapping[str, Any] | None
    failure_reason: str | None = None


class ConnectorReadClient:
    def run_read_query(
        self,
        *,
        connector_name: str,
        credentials: Mapping[str, Any],
        query: ConnectorHealthQuery,
    ) -> ConnectorReadResult:
        raise NotImplementedError


class InMemoryConnectorReadClient(ConnectorReadClient):
    def __init__(self, outcomes: Mapping[str, ConnectorReadResult] | None = None) -> None:
        self._outcomes = dict(outcomes) if outcomes else {}
        self._queries: list[tuple[str, ConnectorHealthQuery, Mapping[str, Any]]] = []

    def run_read_query(
        self,
        *,
        connector_name: str,
        credentials: Mapping[str, Any],
        query: ConnectorHealthQuery,
    ) -> ConnectorReadResult:
        self._queries.append((connector_name, query, dict(credentials)))
        return self._outcomes.get(
            connector_name, ConnectorReadResult(ok=True, payload={"sample": True})
        )

    def list_queries(self) -> list[tuple[str, ConnectorHealthQuery, Mapping[str, Any]]]:
        return list(self._queries)


@dataclass(frozen=True)
class ConnectorStatus:
    tenant_id: str
    connector_name: str
    external_account_id: str
    status: str
    last_success_at: datetime | None
    last_checked_at: datetime
    failure_reason: str | None
    secret_ref: str
    metadata: Mapping[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "connector_name": self.connector_name,
            "external_account_id": self.external_account_id,
            "status": self.status,
            "last_success_at": self.last_success_at.isoformat() if self.last_success_at else None,
            "last_checked_at": self.last_checked_at.isoformat(),
            "failure_reason": self.failure_reason,
            "secret_ref": self.secret_ref,
            "metadata": self.metadata,
        }


class ConnectorStatusStore:
    def upsert(self, status: ConnectorStatus) -> ConnectorStatus:
        raise NotImplementedError

    def get(
        self, *, tenant_id: str, connector_name: str, external_account_id: str
    ) -> ConnectorStatus | None:
        raise NotImplementedError

    def list_all(self) -> list[ConnectorStatus]:
        raise NotImplementedError

    def list_for_tenant(self, tenant_id: str) -> list[ConnectorStatus]:
        raise NotImplementedError


class InMemoryConnectorStatusStore(ConnectorStatusStore):
    def __init__(self) -> None:
        self._records: dict[tuple[str, str, str], ConnectorStatus] = {}

    def upsert(self, status: ConnectorStatus) -> ConnectorStatus:
        key = (status.tenant_id, status.connector_name, status.external_account_id)
        existing = self._records.get(key)
        resolved = status
        if existing and status.last_success_at is None:
            resolved = replace(status, last_success_at=existing.last_success_at)
        if existing and status.metadata is None and existing.metadata is not None:
            resolved = replace(resolved, metadata=existing.metadata)
        if existing and status.metadata is not None and existing.metadata is not None:
            merged = {**existing.metadata, **status.metadata}
            resolved = replace(resolved, metadata=merged)
        self._records[key] = resolved
        return resolved

    def get(
        self, *, tenant_id: str, connector_name: str, external_account_id: str
    ) -> ConnectorStatus | None:
        return self._records.get((tenant_id, connector_name, external_account_id))

    def list_all(self) -> list[ConnectorStatus]:
        return list(self._records.values())

    def list_for_tenant(self, tenant_id: str) -> list[ConnectorStatus]:
        return [record for record in self._records.values() if record.tenant_id == tenant_id]


class ConnectorAuthService:
    def __init__(
        self,
        *,
        secret_manager: SecretManager,
        status_store: ConnectorStatusStore,
        read_client: ConnectorReadClient,
        event_store: EventLogStore | None = None,
    ) -> None:
        self._secret_manager = secret_manager
        self._status_store = status_store
        self._read_client = read_client
        self._event_store = event_store

    def authorize_connector(
        self,
        *,
        tenant_id: str,
        connector_name: str,
        external_account_id: str,
        credentials: Mapping[str, Any],
        now_utc: datetime | None = None,
    ) -> ConnectorStatus:
        _validate_connector(connector_name)
        now = now_utc or datetime.now(timezone.utc)
        secret = self._secret_manager.store(
            tenant_id=tenant_id,
            connector_name=connector_name,
            external_account_id=external_account_id,
            payload=credentials,
            created_at=now,
        )
        status = _run_health_check(
            tenant_id=tenant_id,
            connector_name=connector_name,
            external_account_id=external_account_id,
            secret_ref=secret.secret_ref,
            secret_manager=self._secret_manager,
            read_client=self._read_client,
            status_store=self._status_store,
            now=now,
        )
        self._emit_auth_event(status=status, now=now)
        return status

    def _emit_auth_event(self, *, status: ConnectorStatus, now: datetime) -> None:
        if not self._event_store:
            return
        event_type = (
            "connector.auth.succeeded"
            if status.status == CONNECTOR_STATUS_HEALTHY
            else "connector.auth.failed"
        )
        base_key = build_connector_auth_idempotency_key(
            status.tenant_id,
            status.connector_name,
            status.external_account_id,
        )
        idempotency_key = f"{base_key}:WF-ONB-CONNECTOR-AUTH"
        event = EventLogEntry(
            event_id=str(uuid4()),
            event_type=event_type,
            occurred_at=now,
            received_at=now,
            tenant_id=status.tenant_id,
            site_id=None,
            source_system="onboarding",
            source_record_id=status.external_account_id,
            correlation_id=None,
            idempotency_key=idempotency_key,
            payload={
                "connector_name": status.connector_name,
                "external_account_id": status.external_account_id,
                "status": status.status,
                "failure_reason": status.failure_reason,
                "secret_ref": status.secret_ref,
            },
        )
        self._event_store.record(event)


def run_daily_connector_health_checks(
    *,
    secret_manager: SecretManager,
    status_store: ConnectorStatusStore,
    read_client: ConnectorReadClient,
    tenant_ids: Iterable[str] | None = None,
    audit_log: AuditLogStore | None = None,
    alert_store: AlertStore | None = None,
    identity_store: IdentityStore | None = None,
    required_connectors_by_tenant: Mapping[str, Sequence[str]] | None = None,
    telegram_client: TelegramClient | None = None,
    now_utc: datetime | None = None,
) -> list[ConnectorStatus]:
    now = now_utc or datetime.now(timezone.utc)
    if tenant_ids is None:
        records = status_store.list_all()
    else:
        tenant_set = set(tenant_ids)
        records = [record for record in status_store.list_all() if record.tenant_id in tenant_set]
    updated: list[ConnectorStatus] = []
    touched_tenants: set[str] = set()
    for record in records:
        refreshed = _run_health_check(
            tenant_id=record.tenant_id,
            connector_name=record.connector_name,
            external_account_id=record.external_account_id,
            secret_ref=record.secret_ref,
            secret_manager=secret_manager,
            read_client=read_client,
            status_store=status_store,
            now=now,
        )
        updated.append(refreshed)
        touched_tenants.add(refreshed.tenant_id)
        _log_connector_health_check(audit_log=audit_log, status=refreshed, now=now)
    for tenant_id in touched_tenants:
        _maybe_alert_consecutive_failures(
            audit_log=audit_log,
            alert_store=alert_store,
            identity_store=identity_store,
            telegram_client=telegram_client,
            status_store=status_store,
            tenant_id=tenant_id,
            required_connectors_by_tenant=required_connectors_by_tenant,
            now=now,
        )
    return updated


def _log_connector_health_check(
    *,
    audit_log: AuditLogStore | None,
    status: ConnectorStatus,
    now: datetime,
) -> None:
    if audit_log is None:
        return
    audit_log.log(
        AuditLogEntry(
            tenant_id=status.tenant_id,
            site_id=None,
            actor_id=None,
            action="onboarding_connector_health_check",
            status="success" if status.status == CONNECTOR_STATUS_HEALTHY else "failed",
            message=status.failure_reason,
            created_at=now,
            payload={
                "connector_name": status.connector_name,
                "external_account_id": status.external_account_id,
                "status": status.status,
                "failure_reason": status.failure_reason,
                "last_success_at": status.last_success_at.isoformat()
                if status.last_success_at
                else None,
                "last_checked_at": status.last_checked_at.isoformat(),
            },
        )
    )


def _maybe_alert_consecutive_failures(
    *,
    audit_log: AuditLogStore | None,
    alert_store: AlertStore | None,
    identity_store: IdentityStore | None,
    telegram_client: TelegramClient | None,
    status_store: ConnectorStatusStore,
    tenant_id: str,
    required_connectors_by_tenant: Mapping[str, Sequence[str]] | None,
    now: datetime,
) -> None:
    if audit_log is None or alert_store is None or identity_store is None:
        return
    required = list((required_connectors_by_tenant or {}).get(tenant_id, ()))
    if not required:
        required = sorted(
            {record.connector_name for record in status_store.list_for_tenant(tenant_id)}
        )
    if not required:
        return
    today = now.date()
    yesterday = today - timedelta(days=1)
    entries = [
        entry
        for entry in audit_log.list_all()
        if entry.tenant_id == tenant_id and entry.action == "onboarding_connector_health_check"
    ]
    by_connector: dict[str, list[AuditLogEntry]] = {}
    for entry in entries:
        connector = (
            entry.payload.get("connector_name") if isinstance(entry.payload, Mapping) else None
        )
        if isinstance(connector, str):
            by_connector.setdefault(connector, []).append(entry)

    provider = identity_store.find_first_by_role(
        tenant_id=tenant_id,
        role="provider_onboarding_admin",
    )

    for connector_name in required:
        if _alert_already_sent(entries, connector_name, today):
            continue
        connector_entries = by_connector.get(connector_name, [])
        if not _failed_on_day(connector_entries, yesterday):
            continue
        if not _failed_on_day(connector_entries, today):
            continue
        alert_id = f"onboarding_connector_health:{tenant_id}:{connector_name}:{today.isoformat()}"
        alert = Alert(
            tenant_id=tenant_id,
            alert_id=alert_id,
            site_id=None,
            alert_type="onboarding.connector_health",
            source_agent="onboarding",
            severity="P1",
            title=f"Required connector unhealthy: {connector_name}",
            preview_lines=(
                "Required connector failed health checks two days in a row.",
                f"Connector: {connector_name}",
            ),
            data_updated_as_of=now,
            evidence_refs=(),
            status=ALERT_STATUS_NEW,
            assigned_to_user_id=provider.telegram_user_id if provider else None,
            created_at=now,
            metadata={
                "connector_name": connector_name,
                "required_connectors": required,
                "failure_days": [yesterday.isoformat(), today.isoformat()],
            },
        )
        alert_store.create(alert)
        _log_connector_health_alert(
            audit_log=audit_log,
            tenant_id=tenant_id,
            connector_name=connector_name,
            provider_id=provider.telegram_user_id if provider else None,
            now=now,
        )
        if telegram_client and provider:
            telegram_client.send_message(
                chat_id=provider.telegram_user_id,
                text=(
                    f"🚨 P1 onboarding blocker: {connector_name} failed health checks on "
                    f"{yesterday.isoformat()} and {today.isoformat()}. "
                    "Please re-authenticate or investigate."
                ),
            )


def _alert_already_sent(entries: Sequence[AuditLogEntry], connector_name: str, day: date) -> bool:
    for entry in entries:
        if entry.action != "onboarding_connector_health_alert":
            continue
        if entry.created_at.date() != day:
            continue
        payload = entry.payload if isinstance(entry.payload, Mapping) else {}
        if payload.get("connector_name") == connector_name:
            return True
    return False


def _failed_on_day(entries: Sequence[AuditLogEntry], day: date) -> bool:
    day_entries = [entry for entry in entries if entry.created_at.date() == day]
    if not day_entries:
        return False
    if any(entry.status == "success" for entry in day_entries):
        return False
    return any(entry.status == "failed" for entry in day_entries)


def _log_connector_health_alert(
    *,
    audit_log: AuditLogStore,
    tenant_id: str,
    connector_name: str,
    provider_id: str | None,
    now: datetime,
) -> None:
    audit_log.log(
        AuditLogEntry(
            tenant_id=tenant_id,
            site_id=None,
            actor_id=provider_id,
            action="onboarding_connector_health_alert",
            status="success",
            message="Required connector unhealthy two consecutive days",
            created_at=now,
            payload={"connector_name": connector_name},
        )
    )


def _run_health_check(
    *,
    tenant_id: str,
    connector_name: str,
    external_account_id: str,
    secret_ref: str,
    secret_manager: SecretManager,
    read_client: ConnectorReadClient,
    status_store: ConnectorStatusStore,
    now: datetime,
) -> ConnectorStatus:
    failure_reason = None
    last_success_at: datetime | None = None
    status_value = CONNECTOR_STATUS_UNHEALTHY
    try:
        secret = secret_manager.fetch(secret_ref)
        query = health_check_query(connector_name)
        result = read_client.run_read_query(
            connector_name=connector_name,
            credentials=secret.payload,
            query=query,
        )
        if result.ok:
            status_value = CONNECTOR_STATUS_HEALTHY
            last_success_at = now
        else:
            failure_reason = result.failure_reason or "health_check_failed"
    except SecretNotFoundError:
        failure_reason = "secret_missing"
    except Exception as exc:  # noqa: BLE001 - surface connector failures
        failure_reason = type(exc).__name__
    status = ConnectorStatus(
        tenant_id=tenant_id,
        connector_name=connector_name,
        external_account_id=external_account_id,
        status=status_value,
        last_success_at=last_success_at,
        last_checked_at=now,
        failure_reason=failure_reason,
        secret_ref=secret_ref,
    )
    return status_store.upsert(status)


def _validate_connector(connector_name: str) -> None:
    if connector_name not in SUPPORTED_CONNECTORS:
        raise ValueError(f"Unsupported connector: {connector_name}")
