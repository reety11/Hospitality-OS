from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.action_hub.reminders import run_daily_sla_scan, run_weekly_digest
from hospo_os.action_hub.tasks import InMemoryTaskMetaStore, InMemoryTaskStore, Task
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


def _make_task(task_id: str, **overrides: str | None) -> Task:
    now = datetime.now(timezone.utc)
    metadata = overrides.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    return Task(
        tenant_id="tenant-1",
        task_id=task_id,
        site_id=overrides.get("site_id"),
        title=str(overrides.get("title") or "Task"),
        summary=str(overrides.get("summary") or ""),
        severity=str(overrides.get("severity") or "P2"),
        status=str(overrides.get("status") or "open"),
        assigned_role=overrides.get("assigned_role"),
        assigned_to_provider_user_id=overrides.get("assigned_to_provider_user_id"),
        created_at=now,
        due_date=overrides.get("due_date"),
        due_time_local=overrides.get("due_time_local"),
        source_type="telegram_tagged",
        source_record_id="msg-1",
        source_draft_id=None,
        metadata=metadata,
    )


def _policy_provider(_tenant_id: str, _site_id: str | None) -> dict:
    return {
        "acknowledgement": {
            "enabled": True,
            "ack_window_hours": 1,
            "due_soon_window_days": 7,
            "ack_is_implicit_on_any_update": True,
            "send_ack_notifications": False,
        },
        "escalation": {
            "enabled": True,
            "role_escalation_chain": {"GM": ["Owner"]},
            "overdue_grace_hours_by_severity": {"P0": 0, "P1": 1, "P2": 2, "P3": 4},
            "blocked_stale_days": 7,
        },
        "reminders": {
            "weekly_digest": {
                "enabled": True,
                "day_of_week": "mon",
                "time_local": "09:00",
                "max_tasks_in_message": 20,
                "include_due_within_days": 7,
            },
            "due_soon_nudges": {
                "enabled": True,
                "send_when_due_within_hours": 72,
                "min_gap_hours_between_nudges_per_task": 72,
            },
            "candidate_triage": {
                "enabled": True,
                "notify_role": "GM",
                "day_of_week": "mon",
                "time_local": "08:45",
            },
        },
    }


def _effective_config_provider(_tenant_id: str, _site_id: str | None) -> dict:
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
        "service_windows": [{"days": ["mon"], "start": "08:00", "end": "12:00"}],
    }


def test_weekly_digest_bundles_by_role_and_site() -> None:
    task_store = InMemoryTaskStore()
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

    task_store.create(
        _make_task(
            "task-1",
            title="Fix freezer",
            severity="P1",
            assigned_role="GM",
            site_id="site-1",
            due_date="2026-01-28",
            due_time_local="09:00",
        )
    )
    task_store.create(
        _make_task(
            "task-2",
            title="Clean storage",
            severity="P2",
            assigned_role="GM",
            site_id="site-1",
            due_date="2026-01-29",
            due_time_local="09:00",
        )
    )

    now = datetime(2026, 1, 26, 9, 0, tzinfo=timezone.utc)
    deliveries = run_weekly_digest(
        tenant_id="tenant-1",
        task_store=task_store,
        telegram_client=telegram,
        identity_store=identity,
        audit_log=audit_log,
        policy_provider=_policy_provider,
        effective_config_provider=lambda tenant_id, site_id: {
            **_effective_config_provider(tenant_id, site_id),
            "service_windows": [],
        },
        now_utc=now,
    )

    sent = telegram.list_sent()
    assert len(sent) == 1
    assert len(deliveries) == 1
    message = sent[0]
    assert "Weekly digest" in message.text
    assert "Fix freezer" in message.text
    assert "Clean storage" in message.text


def test_service_window_blocks_non_p0_sla_messages() -> None:
    task_store = InMemoryTaskStore()
    meta_store = InMemoryTaskMetaStore()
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

    task_store.create(
        _make_task(
            "task-1",
            title="Restock pantry",
            severity="P1",
            assigned_role="GM",
            site_id="site-1",
            due_date="2026-01-26",
            due_time_local="10:00",
        )
    )

    now = datetime(2026, 1, 26, 9, 0, tzinfo=timezone.utc)
    deliveries = run_daily_sla_scan(
        tenant_id="tenant-1",
        task_store=task_store,
        task_meta_store=meta_store,
        telegram_client=telegram,
        identity_store=identity,
        audit_log=audit_log,
        policy_provider=_policy_provider,
        effective_config_provider=_effective_config_provider,
        now_utc=now,
    )

    assert deliveries == []
    assert telegram.list_sent() == []


def test_service_window_allows_p0_sla_messages() -> None:
    task_store = InMemoryTaskStore()
    meta_store = InMemoryTaskMetaStore()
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

    task_store.create(
        _make_task(
            "task-1",
            title="Food safety incident",
            severity="P0",
            assigned_role="GM",
            site_id="site-1",
            due_date="2026-01-26",
            due_time_local="10:00",
        )
    )

    now = datetime(2026, 1, 26, 9, 0, tzinfo=timezone.utc)
    deliveries = run_daily_sla_scan(
        tenant_id="tenant-1",
        task_store=task_store,
        task_meta_store=meta_store,
        telegram_client=telegram,
        identity_store=identity,
        audit_log=audit_log,
        policy_provider=_policy_provider,
        effective_config_provider=_effective_config_provider,
        now_utc=now,
    )

    assert len(deliveries) == 1
    assert len(telegram.list_sent()) == 1


def test_acknowledgement_is_implicit_on_updates() -> None:
    task_store = InMemoryTaskStore()
    meta_store = InMemoryTaskMetaStore()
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

    now = datetime(2026, 1, 26, 9, 0, tzinfo=timezone.utc)
    task_store.create(
        _make_task(
            "task-1",
            title="Prep station check",
            severity="P1",
            assigned_role="GM",
            site_id="site-1",
            due_date="2026-01-27",
            due_time_local="09:00",
            metadata={
                "updates": [
                    {
                        "type": "comment",
                        "text": "On it",
                        "actor_id": "gm-1",
                        "created_at": "2026-01-26T08:00:00+00:00",
                    }
                ]
            },
        )
    )

    run_daily_sla_scan(
        tenant_id="tenant-1",
        task_store=task_store,
        task_meta_store=meta_store,
        telegram_client=telegram,
        identity_store=identity,
        audit_log=audit_log,
        policy_provider=_policy_provider,
        effective_config_provider=_effective_config_provider,
        now_utc=now,
    )

    meta = meta_store.get("tenant-1", "task-1")
    assert meta is not None
    assert meta.ack_status == "acknowledged"
    assert meta.ack_required is True
    assert meta.ack_due_at is None


def test_escalation_uses_role_chain() -> None:
    task_store = InMemoryTaskStore()
    meta_store = InMemoryTaskMetaStore()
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

    task_store.create(
        _make_task(
            "task-1",
            title="Escalate this",
            severity="P1",
            assigned_role="GM",
            site_id="site-1",
            due_date="2026-01-26",
            due_time_local="08:00",
        )
    )

    now = datetime(2026, 1, 26, 12, 0, tzinfo=timezone.utc)
    deliveries = run_daily_sla_scan(
        tenant_id="tenant-1",
        task_store=task_store,
        task_meta_store=meta_store,
        telegram_client=telegram,
        identity_store=identity,
        audit_log=audit_log,
        policy_provider=_policy_provider,
        effective_config_provider=_effective_config_provider,
        now_utc=now,
    )

    assert len(deliveries) == 1
    sent = telegram.list_sent()
    assert len(sent) == 1
    assert "Escalations" in sent[0].text
    assert "Escalate this" in sent[0].text

    meta = meta_store.get("tenant-1", "task-1")
    assert meta is not None
    assert meta.escalation_level == 1


def test_weekly_digest_skips_inactive_assignee() -> None:
    task_store = InMemoryTaskStore()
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
    identity.deactivate_user("tenant-1", "gm-1")

    task_store.create(
        _make_task(
            "task-1",
            title="Fix freezer",
            severity="P1",
            assigned_to_provider_user_id="gm-1",
            site_id="site-1",
            due_date="2026-01-28",
            due_time_local="09:00",
        )
    )

    now = datetime(2026, 1, 26, 9, 0, tzinfo=timezone.utc)
    deliveries = run_weekly_digest(
        tenant_id="tenant-1",
        task_store=task_store,
        telegram_client=telegram,
        identity_store=identity,
        audit_log=audit_log,
        policy_provider=_policy_provider,
        effective_config_provider=lambda tenant_id, site_id: {
            **_effective_config_provider(tenant_id, site_id),
            "service_windows": [],
        },
        now_utc=now,
    )

    assert not deliveries
    assert not telegram.list_sent()
