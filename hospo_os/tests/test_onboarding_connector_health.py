from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.action_hub.alerts import InMemoryAlertStore
from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.onboarding.connectors import (
    CONNECTOR_OPENTABLE,
    CONNECTOR_STATUS_HEALTHY,
    CONNECTOR_STATUS_UNHEALTHY,
    ConnectorAuthService,
    ConnectorReadResult,
    ConnectorStatus,
    InMemoryConnectorReadClient,
    InMemoryConnectorStatusStore,
    health_check_query,
    run_daily_connector_health_checks,
)
from hospo_os.storage.secrets import InMemorySecretManager
from hospo_os.telegram.client import InMemoryTelegramClient


def test_connector_auth_stores_secret_and_emits_success() -> None:
    now = datetime(2026, 1, 1, 9, 0, 0, tzinfo=timezone.utc)
    secret_manager = InMemorySecretManager()
    status_store = InMemoryConnectorStatusStore()
    read_client = InMemoryConnectorReadClient(
        outcomes={
            CONNECTOR_OPENTABLE: ConnectorReadResult(ok=True, payload={"ok": True}),
        }
    )
    event_store = InMemoryEventLogStore()
    service = ConnectorAuthService(
        secret_manager=secret_manager,
        status_store=status_store,
        read_client=read_client,
        event_store=event_store,
    )

    status = service.authorize_connector(
        tenant_id="tenant-1",
        connector_name=CONNECTOR_OPENTABLE,
        external_account_id="acct-1",
        credentials={"access_token": "secret-token"},
        now_utc=now,
    )

    assert status.status == CONNECTOR_STATUS_HEALTHY
    assert status.last_success_at == now
    assert status.secret_ref in secret_manager.list_refs()

    stored = status_store.get(
        tenant_id="tenant-1",
        connector_name=CONNECTOR_OPENTABLE,
        external_account_id="acct-1",
    )
    assert stored == status

    events = event_store.list_all()
    assert len(events) == 1
    assert events[0].event_type == "connector.auth.succeeded"
    assert "access_token" not in events[0].payload

    queries = read_client.list_queries()
    assert queries
    connector_name, query, credentials = queries[0]
    assert connector_name == CONNECTOR_OPENTABLE
    assert query == health_check_query(CONNECTOR_OPENTABLE)
    assert credentials["access_token"] == "secret-token"


def test_connector_auth_failure_records_status_and_event() -> None:
    now = datetime(2026, 1, 1, 9, 5, 0, tzinfo=timezone.utc)
    secret_manager = InMemorySecretManager()
    status_store = InMemoryConnectorStatusStore()
    read_client = InMemoryConnectorReadClient(
        outcomes={
            CONNECTOR_OPENTABLE: ConnectorReadResult(
                ok=False, payload=None, failure_reason="invalid_credentials"
            ),
        }
    )
    event_store = InMemoryEventLogStore()
    service = ConnectorAuthService(
        secret_manager=secret_manager,
        status_store=status_store,
        read_client=read_client,
        event_store=event_store,
    )

    status = service.authorize_connector(
        tenant_id="tenant-1",
        connector_name=CONNECTOR_OPENTABLE,
        external_account_id="acct-1",
        credentials={"access_token": "bad-token"},
        now_utc=now,
    )

    assert status.status == CONNECTOR_STATUS_UNHEALTHY
    assert status.failure_reason == "invalid_credentials"
    assert status.last_success_at is None

    events = event_store.list_all()
    assert len(events) == 1
    assert events[0].event_type == "connector.auth.failed"


def test_daily_health_check_uses_existing_secret() -> None:
    now = datetime(2026, 1, 2, 8, 0, 0, tzinfo=timezone.utc)
    secret_manager = InMemorySecretManager()
    status_store = InMemoryConnectorStatusStore()
    read_client = InMemoryConnectorReadClient(
        outcomes={
            CONNECTOR_OPENTABLE: ConnectorReadResult(ok=True, payload={"ok": True}),
        }
    )

    secret = secret_manager.store(
        tenant_id="tenant-1",
        connector_name=CONNECTOR_OPENTABLE,
        external_account_id="acct-1",
        payload={"access_token": "stored-token"},
        created_at=now,
    )
    status_store.upsert(
        ConnectorStatus(
            tenant_id="tenant-1",
            connector_name=CONNECTOR_OPENTABLE,
            external_account_id="acct-1",
            status=CONNECTOR_STATUS_UNHEALTHY,
            last_success_at=None,
            last_checked_at=now,
            failure_reason="previous_failure",
            secret_ref=secret.secret_ref,
        )
    )
    initial_refs = set(secret_manager.list_refs())

    results = run_daily_connector_health_checks(
        secret_manager=secret_manager,
        status_store=status_store,
        read_client=read_client,
        tenant_ids=["tenant-1"],
        now_utc=now,
    )

    assert set(secret_manager.list_refs()) == initial_refs
    assert results
    assert results[0].secret_ref == secret.secret_ref


def test_connector_health_alert_triggers_after_two_days() -> None:
    secret_manager = InMemorySecretManager()
    status_store = InMemoryConnectorStatusStore()
    read_client = InMemoryConnectorReadClient(
        outcomes={
            CONNECTOR_OPENTABLE: ConnectorReadResult(
                ok=False, payload=None, failure_reason="timeout"
            ),
        }
    )
    audit_log = InMemoryAuditLogStore()
    alert_store = InMemoryAlertStore()
    identity_store = IdentityStore()
    telegram = InMemoryTelegramClient()

    identity_store.issue_invite(
        token="prov-token",
        tenant_id="tenant-1",
        roles=("provider_onboarding_admin",),
        site_ids=("site-1",),
        created_by="system",
    )
    identity_store.claim_invite("prov-token", telegram_user_id="42", hospo_user_id="prov-1")

    day_one = datetime(2026, 1, 10, 9, 0, 0, tzinfo=timezone.utc)
    secret = secret_manager.store(
        tenant_id="tenant-1",
        connector_name=CONNECTOR_OPENTABLE,
        external_account_id="acct-1",
        payload={"access_token": "stored-token"},
        created_at=day_one,
    )
    status_store.upsert(
        ConnectorStatus(
            tenant_id="tenant-1",
            connector_name=CONNECTOR_OPENTABLE,
            external_account_id="acct-1",
            status=CONNECTOR_STATUS_UNHEALTHY,
            last_success_at=None,
            last_checked_at=day_one,
            failure_reason="previous_failure",
            secret_ref=secret.secret_ref,
        )
    )

    run_daily_connector_health_checks(
        secret_manager=secret_manager,
        status_store=status_store,
        read_client=read_client,
        tenant_ids=["tenant-1"],
        audit_log=audit_log,
        alert_store=alert_store,
        identity_store=identity_store,
        required_connectors_by_tenant={"tenant-1": [CONNECTOR_OPENTABLE]},
        telegram_client=telegram,
        now_utc=day_one,
    )

    day_two = datetime(2026, 1, 11, 9, 0, 0, tzinfo=timezone.utc)
    run_daily_connector_health_checks(
        secret_manager=secret_manager,
        status_store=status_store,
        read_client=read_client,
        tenant_ids=["tenant-1"],
        audit_log=audit_log,
        alert_store=alert_store,
        identity_store=identity_store,
        required_connectors_by_tenant={"tenant-1": [CONNECTOR_OPENTABLE]},
        telegram_client=telegram,
        now_utc=day_two,
    )

    alerts = alert_store.list_all()
    assert len(alerts) == 1
    assert alerts[0].severity == "P1"
    assert alerts[0].assigned_to_user_id == "42"
    assert telegram.list_sent()
    assert any("P1 onboarding blocker" in msg.text for msg in telegram.list_sent())
