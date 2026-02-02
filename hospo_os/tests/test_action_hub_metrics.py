from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from hospo_os.action_hub.candidates import Candidate, InMemoryCandidateStore
from hospo_os.action_hub.messaging_bindings import InMemoryChatBindingStore
from hospo_os.action_hub.source_messages import InMemorySourceMessageStore
from hospo_os.action_hub.task_drafts import InMemoryTaskDraftStore, TaskDraft
from hospo_os.action_hub.tasks import InMemoryTaskMetaStore, InMemoryTaskStore, Task
from hospo_os.action_hub.telegram_confirmation import DraftEditSessionStore
from hospo_os.action_hub.telegram_inbound import TelegramWebhookHandler, TelegramWebhookSettings
from hospo_os.action_hub.telegram_tasks import TaskUpdateSessionStore
from hospo_os.action_hub.telegram_triage import TriageMergeSessionStore
from hospo_os.app import create_app
from hospo_os.audit_log import AuditLogEntry, InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.idempotency.store import IdempotencyStore
from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.telegram.client import InMemoryTelegramClient


def _build_app() -> (
    tuple[
        TestClient,
        InMemoryTaskStore,
        InMemoryCandidateStore,
        InMemoryTaskDraftStore,
        InMemoryAuditLogStore,
    ]
):
    gcs = InMemoryGcsClient()
    idempotency = IdempotencyStore()
    source_messages = InMemorySourceMessageStore()
    identity = IdentityStore()
    bindings = InMemoryChatBindingStore()
    audit_log = InMemoryAuditLogStore()
    task_store = InMemoryTaskStore()
    task_meta_store = InMemoryTaskMetaStore()
    candidate_store = InMemoryCandidateStore()
    draft_store = InMemoryTaskDraftStore()
    handler = TelegramWebhookHandler(
        settings=TelegramWebhookSettings(secret_token="secret", raw_bucket="raw"),
        gcs=gcs,
        idempotency=idempotency,
        source_messages=source_messages,
        identity_store=identity,
        chat_bindings=bindings,
        audit_log=audit_log,
        candidate_store=candidate_store,
        task_store=task_store,
        task_meta_store=task_meta_store,
        draft_store=draft_store,
        telegram_client=InMemoryTelegramClient(),
        edit_sessions=DraftEditSessionStore(),
        task_update_sessions=TaskUpdateSessionStore(),
        triage_merge_sessions=TriageMergeSessionStore(),
    )
    app = create_app(telegram_handler=handler)
    return TestClient(app), task_store, candidate_store, draft_store, audit_log


def _make_task(
    *,
    task_id: str,
    status: str,
    created_at: datetime,
    due_date: str | None,
    due_time_local: str | None,
    metadata: dict | None = None,
) -> Task:
    return Task(
        tenant_id="tenant-1",
        task_id=task_id,
        site_id="site-1",
        title=f"Task {task_id}",
        summary="",
        severity="P1",
        status=status,
        assigned_role="GM",
        assigned_to_provider_user_id=None,
        created_at=created_at,
        due_date=due_date,
        due_time_local=due_time_local,
        source_type="telegram_tagged",
        source_record_id=f"msg-{task_id}",
        source_draft_id=None,
        metadata=metadata or {},
    )


def test_metrics_endpoint_returns_expected_rollup() -> None:
    client, task_store, candidate_store, draft_store, audit_log = _build_app()
    now = datetime.now(timezone.utc)
    due_date = (now - timedelta(days=1)).date().isoformat()

    completed_metadata = {"status_updated_at": (now - timedelta(hours=1)).isoformat()}
    task_store.create(
        _make_task(
            task_id="1",
            status="completed",
            created_at=now - timedelta(hours=5),
            due_date=due_date,
            due_time_local="09:00",
            metadata=completed_metadata,
        )
    )
    task_store.create(
        _make_task(
            task_id="2",
            status="open",
            created_at=now - timedelta(days=1),
            due_date=due_date,
            due_time_local="08:00",
        )
    )

    candidate_store.create(
        Candidate(
            tenant_id="tenant-1",
            candidate_id="cand-1",
            site_id="site-1",
            created_by_provider="cadence",
            created_by_provider_user_id=None,
            source_type="shift_report",
            source_record_id="shift-1",
            candidate_task_json={"suggested_assigned_role": "GM"},
            status="pending_triage",
            created_at=now,
            updated_at=now,
            resolved_task_id=None,
            dismissed_reason=None,
            metadata={},
        )
    )
    candidate_store.create(
        Candidate(
            tenant_id="tenant-1",
            candidate_id="cand-2",
            site_id="site-1",
            created_by_provider="cadence",
            created_by_provider_user_id=None,
            source_type="shift_report",
            source_record_id="shift-1",
            candidate_task_json={"suggested_assigned_role": "GM"},
            status="dismissed",
            created_at=now,
            updated_at=now,
            resolved_task_id=None,
            dismissed_reason="duplicate",
            metadata={"is_overflow": True},
        )
    )

    draft_store.create(
        TaskDraft(
            tenant_id="tenant-1",
            draft_id="draft-1",
            site_id="site-1",
            created_by_provider="telegram",
            created_by_provider_user_id="user-1",
            source_type="telegram_tagged",
            source_record_id="msg-1",
            draft_task_json={"suggested_assigned_role": "GM"},
            status="pending_confirm",
            created_at=now,
            expires_at=now + timedelta(days=1),
        )
    )
    draft_store.create(
        TaskDraft(
            tenant_id="tenant-1",
            draft_id="draft-2",
            site_id="site-1",
            created_by_provider="telegram",
            created_by_provider_user_id="user-2",
            source_type="telegram_tagged",
            source_record_id="msg-2",
            draft_task_json={"suggested_assigned_role": "GM"},
            status="confirmed",
            created_at=now,
            expires_at=now + timedelta(days=1),
        )
    )

    audit_log.log(
        AuditLogEntry(
            tenant_id="tenant-1",
            site_id="site-1",
            actor_id="user-1",
            action="draft_confirmation_sent",
            status="success",
            message=None,
            created_at=now,
            payload={"draft_id": "draft-1", "group_ack_message_id": None},
        )
    )
    audit_log.log(
        AuditLogEntry(
            tenant_id="tenant-1",
            site_id="site-1",
            actor_id="user-2",
            action="draft_confirmation_sent",
            status="success",
            message=None,
            created_at=now,
            payload={"draft_id": "draft-2", "group_ack_message_id": "123"},
        )
    )

    for idx in range(3):
        audit_log.log(
            AuditLogEntry(
                tenant_id="tenant-1",
                site_id="site-1",
                actor_id=None,
                action="webhook_ingest",
                status="failed",
                message="boom",
                created_at=now - timedelta(minutes=idx * 10),
                payload={},
            )
        )
        audit_log.log(
            AuditLogEntry(
                tenant_id="tenant-1",
                site_id="site-1",
                actor_id=None,
                action="sla_scan_run",
                status="failed",
                message="scan failed",
                created_at=now - timedelta(minutes=idx * 10),
                payload={},
            )
        )

    response = client.get("/action_hub/metrics", params={"tenant_id": "tenant-1"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["groups"]
    group = payload["groups"][0]
    assert group["site_id"] == "site-1"
    assert group["role"] == "gm"
    assert group["task_completion_rate"] == 0.5
    assert group["median_time_to_complete_hours"] == 4.0
    assert group["overdue_count"] == 1
    assert group["candidate_backlog"] == 1
    assert group["drafts_created"] == 2
    assert group["drafts_confirmed_rate"] == 0.5
    assert group["candidate_cap_hit_count"] == 1
    assert group["group_ack_enabled_rate"] == 0.5

    alerts = payload["monitoring_alerts"]
    alert_types = {alert["alert_type"] for alert in alerts}
    assert "webhook_ingest_failure" in alert_types
    assert "sla_scan_failure" in alert_types
