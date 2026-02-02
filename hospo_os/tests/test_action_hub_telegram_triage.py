from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.action_hub.candidates import Candidate, InMemoryCandidateStore
from hospo_os.action_hub.messaging_bindings import InMemoryChatBindingStore
from hospo_os.action_hub.source_messages import InMemorySourceMessageStore
from hospo_os.action_hub.tasks import InMemoryTaskMetaStore, InMemoryTaskStore, Task
from hospo_os.action_hub.telegram_inbound import TelegramWebhookHandler, TelegramWebhookSettings
from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.idempotency.store import IdempotencyStore
from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.telegram.client import InMemoryTelegramClient


def _policy_provider(_tenant_id: str, _site_id: str | None) -> dict:
    return {
        "capture": {"telegram": {"triage_list": {"page_size": 2, "max_pages": 5}}},
        "routing": {"triage_owner_role": "GM"},
    }


def _build_handler() -> (
    tuple[
        TelegramWebhookHandler,
        InMemoryCandidateStore,
        InMemoryTaskStore,
        InMemoryTelegramClient,
        IdentityStore,
        InMemoryAuditLogStore,
    ]
):
    gcs = InMemoryGcsClient()
    idempotency = IdempotencyStore()
    store = InMemorySourceMessageStore()
    identity = IdentityStore()
    audit_log = InMemoryAuditLogStore()
    task_store = InMemoryTaskStore()
    task_meta_store = InMemoryTaskMetaStore()
    candidate_store = InMemoryCandidateStore()
    telegram_client = InMemoryTelegramClient()
    bindings = InMemoryChatBindingStore()
    handler = TelegramWebhookHandler(
        settings=TelegramWebhookSettings(secret_token="secret", raw_bucket="raw-bucket"),
        gcs=gcs,
        idempotency=idempotency,
        source_messages=store,
        identity_store=identity,
        chat_bindings=bindings,
        audit_log=audit_log,
        task_store=task_store,
        task_meta_store=task_meta_store,
        candidate_store=candidate_store,
        telegram_client=telegram_client,
        policy_provider=_policy_provider,
    )
    return handler, candidate_store, task_store, telegram_client, identity, audit_log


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


def _telegram_update(
    update_id: int,
    message_id: int,
    *,
    text: str,
    chat_id: int,
    from_id: int,
    chat_type: str = "private",
) -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": message_id,
            "date": 1700000000,
            "chat": {"id": chat_id, "type": chat_type},
            "from": {"id": from_id, "is_bot": False, "first_name": "Alice"},
            "text": text,
        },
    }


def _make_candidate(candidate_id: str, **overrides: str | dict | None) -> Candidate:
    now = datetime.now(timezone.utc)
    payload = overrides.get("candidate_task_json")
    if not isinstance(payload, dict):
        payload = {}
    payload.setdefault("title", overrides.get("title") or "Candidate")
    payload.setdefault("summary", overrides.get("summary") or "")
    payload.setdefault("suggested_severity", overrides.get("severity") or "P2")
    return Candidate(
        tenant_id="tenant-1",
        candidate_id=candidate_id,
        site_id=overrides.get("site_id"),
        created_by_provider="telegram",
        created_by_provider_user_id="42",
        source_type="shift_report",
        source_record_id=f"source-{candidate_id}",
        candidate_task_json=payload,
        status=str(overrides.get("status") or "pending_triage"),
        created_at=now,
        updated_at=now,
        resolved_task_id=None,
        dismissed_reason=None,
        metadata={},
    )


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


def test_triage_command_sends_paginated_list() -> None:
    handler, candidate_store, _task_store, telegram_client, identity, _audit_log = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    candidate_store.create(
        _make_candidate("cand-1", title="Fix freezer", severity="P1", site_id="site-1")
    )
    candidate_store.create(
        _make_candidate("cand-2", title="Clean storage", severity="P2", site_id="site-1")
    )
    candidate_store.create(
        _make_candidate("cand-3", title="Order filters", severity="P3", site_id="site-1")
    )

    update = _telegram_update(500, 1, text="/triage", chat_id=42, from_id=42)
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )

    sent = telegram_client.list_sent()
    assert len(sent) == 1
    message = sent[0]
    assert "Inbox Review (Triage)" in message.text
    assert "Fix freezer" in message.text
    assert "Clean storage" in message.text
    assert "Order filters" in message.text
    assert message.reply_markup is not None
    callback_data = [btn.callback_data for row in message.reply_markup for btn in row]
    assert any(data.startswith("inbox_item:review:triage:") for data in callback_data)


def test_triage_accept_creates_task() -> None:
    handler, candidate_store, task_store, _telegram_client, identity, audit_log = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    candidate_store.create(
        _make_candidate("cand-10", title="Fix freezer", severity="P1", site_id="site-1")
    )
    callback_update = {
        "update_id": 510,
        "callback_query": {
            "id": "cb-10",
            "from": {"id": 42, "is_bot": False},
            "message": {"message_id": 1, "chat": {"id": 42, "type": "private"}},
            "data": "triage_accept:cand-10",
        },
    }
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=callback_update,
        secret_token="secret",
    )

    tasks = task_store.list_all()
    assert len(tasks) == 1
    candidate = candidate_store.get("tenant-1", "cand-10")
    assert candidate is not None
    assert candidate.status == "accepted"
    assert candidate.resolved_task_id == tasks[0].task_id
    assert any(entry.action == "triage_accepted" for entry in audit_log.list_all())


def test_triage_merge_appends_evidence() -> None:
    handler, candidate_store, task_store, telegram_client, identity, audit_log = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    candidate_store.create(
        _make_candidate(
            "cand-20",
            title="Review invoice",
            severity="P2",
            site_id="site-1",
            candidate_task_json={
                "title": "Review invoice",
                "summary": "Check invoice #123",
                "suggested_severity": "P2",
                "evidence_links": ["gs://attachments/invoice.pdf"],
            },
        )
    )
    task_store.create(
        _make_task(
            "task-123",
            title="Existing task",
            metadata={"evidence_links": ["gs://existing/link"]},
            site_id="site-1",
        )
    )
    callback_update = {
        "update_id": 520,
        "callback_query": {
            "id": "cb-20",
            "from": {"id": 42, "is_bot": False},
            "message": {"message_id": 1, "chat": {"id": 42, "type": "private"}},
            "data": "triage_merge:cand-20",
        },
    }
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=callback_update,
        secret_token="secret",
    )
    assert any("Reply with the task ID" in msg.text for msg in telegram_client.list_sent())

    merge_message = _telegram_update(
        521,
        2,
        text="task-123",
        chat_id=42,
        from_id=42,
    )
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=merge_message,
        secret_token="secret",
    )
    candidate = candidate_store.get("tenant-1", "cand-20")
    assert candidate is not None
    assert candidate.status == "merged"
    assert candidate.resolved_task_id == "task-123"
    task = task_store.get("tenant-1", "task-123")
    assert task is not None
    assert "gs://attachments/invoice.pdf" in (task.metadata.get("evidence_links") or [])
    assert any(entry.action == "triage_merged" for entry in audit_log.list_all())


def test_triage_dismiss_records_reason() -> None:
    handler, candidate_store, _task_store, _telegram_client, identity, audit_log = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    candidate_store.create(
        _make_candidate("cand-30", title="Follow up", severity="P3", site_id="site-1")
    )
    callback_update = {
        "update_id": 530,
        "callback_query": {
            "id": "cb-30",
            "from": {"id": 42, "is_bot": False},
            "message": {"message_id": 1, "chat": {"id": 42, "type": "private"}},
            "data": "triage_dismiss_reason:cand-30:duplicate",
        },
    }
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=callback_update,
        secret_token="secret",
    )
    candidate = candidate_store.get("tenant-1", "cand-30")
    assert candidate is not None
    assert candidate.status == "dismissed"
    assert candidate.dismissed_reason == "duplicate"
    assert any(entry.action == "triage_dismissed" for entry in audit_log.list_all())
