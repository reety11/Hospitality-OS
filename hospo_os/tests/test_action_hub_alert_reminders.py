from __future__ import annotations

from datetime import datetime, timedelta, timezone

from hospo_os.action_hub.alerts import (
    ALERT_STATUS_ASSIGNED,
    ALERT_STATUS_NEW,
    Alert,
    InMemoryAlertStore,
)
from hospo_os.action_hub.reminders import run_alert_unread_scan
from hospo_os.action_hub.telegram_inbox_constants import (
    INBOX_FILTER_ALL,
    INBOX_TAB_ALERTS,
    build_inbox_open_callback,
)
from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.telegram.client import InMemoryTelegramClient


def _seed_identity(
    identity: IdentityStore,
    *,
    tenant_id: str,
    telegram_user_id: str,
    hospo_user_id: str,
    roles: tuple[str, ...],
    site_ids: tuple[str, ...],
) -> None:
    identity.issue_invite(
        token=f"invite-{telegram_user_id}",
        tenant_id=tenant_id,
        roles=roles,
        site_ids=site_ids,
        created_by="system",
    )
    identity.claim_invite(f"invite-{telegram_user_id}", telegram_user_id, hospo_user_id)


def _make_alert(
    alert_id: str,
    *,
    created_at: datetime,
    assigned_to_user_id: str | None = "gm-1",
    severity: str = "P1",
    status: str = ALERT_STATUS_NEW,
) -> Alert:
    return Alert(
        tenant_id="tenant-1",
        alert_id=alert_id,
        site_id="site-1",
        alert_type="virtual_controller",
        source_agent="virtual_controller",
        severity=severity,
        title="Unread alert",
        preview_lines=("Check variance",),
        data_updated_as_of=created_at,
        evidence_refs=("gs://evidence/file",),
        status=status,
        assigned_to_user_id=assigned_to_user_id,
        created_at=created_at,
    )


def _policy_provider(
    _tenant_id: str,
    _site_id: str | None,
    *,
    reminder_after_hours: int = 2,
    reminder_repeat_max: int = 1,
    escalate_after_hours: int = 0,
    escalate_to_role: str = "Owner",
) -> dict:
    return {
        "alerts_inbox": {
            "p1_unread_reminder_after_hours": reminder_after_hours,
            "p1_unread_reminder_repeat_max": reminder_repeat_max,
            "p1_unread_escalate_after_hours": escalate_after_hours,
            "p1_unread_escalate_to_role": escalate_to_role,
        }
    }


def _effective_config_provider(
    _tenant_id: str,
    _site_id: str | None,
) -> dict:
    return {
        "timezone": "Europe/London",
        "notification_policy": {
            "default_channel": "telegram_dm",
            "quiet_hours": {
                "enabled": True,
                "start_local": "23:00",
                "end_local": "07:00",
                "bypass_severities": ["P0"],
            },
            "queue_outside_quiet_hours": {
                "enabled": True,
                "strategy": "send_at_digest_time",
                "digest_time_local": "07:15",
            },
        },
        "service_windows": [],
    }


def test_p1_unread_alert_sends_reminder() -> None:
    alert_store = InMemoryAlertStore()
    telegram = InMemoryTelegramClient()
    identity = IdentityStore()
    audit_log = InMemoryAuditLogStore()

    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="gm-1",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )

    now = datetime(2026, 1, 26, 12, 0, tzinfo=timezone.utc)
    alert_store.create(_make_alert("alert-1", created_at=now - timedelta(hours=3)))

    deliveries = run_alert_unread_scan(
        tenant_id="tenant-1",
        alert_store=alert_store,
        telegram_client=telegram,
        identity_store=identity,
        audit_log=audit_log,
        policy_provider=lambda tenant_id, site_id: _policy_provider(tenant_id, site_id),
        effective_config_provider=_effective_config_provider,
        now_utc=now,
    )

    sent = telegram.list_sent()
    assert len(sent) == 1
    assert len(deliveries) == 1
    message = sent[0]
    assert "Unread alert reminder" in message.text
    assert message.reply_markup is not None
    assert message.reply_markup[0][0].callback_data == build_inbox_open_callback(
        INBOX_TAB_ALERTS, INBOX_FILTER_ALL
    )

    updated = alert_store.get("tenant-1", "alert-1")
    assert updated is not None
    assert updated.metadata.get("p1_unread_reminder_count") == 1
    assert updated.metadata.get("p1_unread_reminder_last_at")


def test_p1_unread_alert_respects_quiet_hours() -> None:
    alert_store = InMemoryAlertStore()
    telegram = InMemoryTelegramClient()
    identity = IdentityStore()
    audit_log = InMemoryAuditLogStore()

    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="gm-1",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )

    now = datetime(2026, 1, 26, 2, 0, tzinfo=timezone.utc)
    alert_store.create(_make_alert("alert-2", created_at=now - timedelta(hours=3)))

    deliveries = run_alert_unread_scan(
        tenant_id="tenant-1",
        alert_store=alert_store,
        telegram_client=telegram,
        identity_store=identity,
        audit_log=audit_log,
        policy_provider=lambda tenant_id, site_id: _policy_provider(tenant_id, site_id),
        effective_config_provider=_effective_config_provider,
        now_utc=now,
    )

    assert deliveries == []
    assert telegram.list_sent() == []
    updated = alert_store.get("tenant-1", "alert-2")
    assert updated is not None
    assert "p1_unread_reminder_count" not in updated.metadata


def test_p1_unread_alert_escalates_to_role() -> None:
    alert_store = InMemoryAlertStore()
    telegram = InMemoryTelegramClient()
    identity = IdentityStore()
    audit_log = InMemoryAuditLogStore()

    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="gm-1",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="owner-1",
        hospo_user_id="hospo-2",
        roles=("Owner",),
        site_ids=("site-1",),
    )

    now = datetime(2026, 1, 26, 12, 0, tzinfo=timezone.utc)
    alert_store.create(_make_alert("alert-3", created_at=now - timedelta(hours=4)))

    deliveries = run_alert_unread_scan(
        tenant_id="tenant-1",
        alert_store=alert_store,
        telegram_client=telegram,
        identity_store=identity,
        audit_log=audit_log,
        policy_provider=lambda tenant_id, site_id: _policy_provider(
            tenant_id,
            site_id,
            reminder_after_hours=6,
            escalate_after_hours=2,
            escalate_to_role="Owner",
        ),
        effective_config_provider=_effective_config_provider,
        now_utc=now,
    )

    sent = telegram.list_sent()
    assert len(sent) == 1
    assert len(deliveries) == 1
    message = sent[0]
    assert "Unread alert escalated" in message.text
    assert message.reply_markup is not None
    assert message.reply_markup[0][0].callback_data == build_inbox_open_callback(
        INBOX_TAB_ALERTS, INBOX_FILTER_ALL
    )

    updated = alert_store.get("tenant-1", "alert-3")
    assert updated is not None
    assert updated.status == ALERT_STATUS_ASSIGNED
    assert updated.assigned_to_user_id == "owner-1"
    assert updated.metadata.get("p1_unread_escalated_at")
    assert updated.metadata.get("p1_unread_escalated_to_role") == "Owner"
