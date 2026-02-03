from __future__ import annotations

from datetime import datetime, timedelta, timezone

from hospo_os.action_hub.candidates import Candidate, InMemoryCandidateStore
from hospo_os.action_hub.messaging_bindings import InMemoryChatBindingStore
from hospo_os.action_hub.source_messages import InMemorySourceMessageStore
from hospo_os.action_hub.task_drafts import InMemoryTaskDraftStore, TaskDraft
from hospo_os.action_hub.tasks import InMemoryTaskMetaStore, InMemoryTaskStore, Task
from hospo_os.action_hub.telegram_inbound import TelegramWebhookHandler, TelegramWebhookSettings
from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.idempotency.store import IdempotencyStore
from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.telegram.client import InMemoryTelegramClient


def _policy_provider(_tenant_id: str, _site_id: str | None) -> dict:
    return {
        "routing": {"triage_owner_role": "GM"},
        "capture": {"telegram": {"inbox_list": {"page_size": 3, "max_pages": 5}}},
    }


def _build_handler() -> (
    tuple[
        TelegramWebhookHandler,
        InMemoryTaskDraftStore,
        InMemoryCandidateStore,
        InMemoryTaskStore,
        InMemoryTelegramClient,
        IdentityStore,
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
    draft_store = InMemoryTaskDraftStore()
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
        draft_store=draft_store,
        telegram_client=telegram_client,
        policy_provider=_policy_provider,
    )
    return handler, draft_store, candidate_store, task_store, telegram_client, identity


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


def _make_draft(draft_id: str, *, actor_id: str, title: str) -> TaskDraft:
    now = datetime.now(timezone.utc)
    return TaskDraft(
        tenant_id="tenant-1",
        draft_id=draft_id,
        site_id="site-1",
        created_by_provider="telegram",
        created_by_provider_user_id=actor_id,
        source_type="telegram_tagged",
        source_record_id=f"msg-{draft_id}",
        draft_task_json={"title": title},
        status="pending_confirm",
        created_at=now,
        expires_at=now + timedelta(hours=6),
    )


def _make_candidate(candidate_id: str, *, title: str, severity: str) -> Candidate:
    now = datetime.now(timezone.utc)
    return Candidate(
        tenant_id="tenant-1",
        candidate_id=candidate_id,
        site_id="site-1",
        created_by_provider="telegram",
        created_by_provider_user_id="42",
        source_type="shift_report",
        source_record_id=f"src-{candidate_id}",
        candidate_task_json={"title": title, "suggested_severity": severity},
        status="pending_triage",
        created_at=now,
        updated_at=now,
        resolved_task_id=None,
        dismissed_reason=None,
        metadata={},
    )


def _make_task(task_id: str, *, title: str, actor_id: str) -> Task:
    now = datetime.now(timezone.utc)
    return Task(
        tenant_id="tenant-1",
        task_id=task_id,
        site_id="site-1",
        title=title,
        summary="",
        severity="P2",
        status="open",
        assigned_role="GM",
        assigned_to_provider_user_id=None,
        created_at=now,
        due_date=None,
        due_time_local=None,
        source_type="telegram_tagged",
        source_record_id=f"msg-{task_id}",
        source_draft_id=None,
        metadata={
            "reassign_requests": [
                {
                    "actor_id": actor_id,
                    "reason": "Overloaded",
                    "suggested_role": "Ops",
                    "created_at": now.isoformat(),
                }
            ]
        },
    )


def test_inbox_command_lists_review_items() -> None:
    handler, draft_store, candidate_store, task_store, telegram_client, identity = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    draft_store.create(_make_draft("draft-1", actor_id="42", title="Fix signage"))
    candidate_store.create(_make_candidate("cand-1", title="Clean fridge", severity="P1"))
    task_store.create(_make_task("task-1", title="Reassign prep", actor_id="user-9"))

    update = _telegram_update(700, 1, text="/inbox", chat_id=42, from_id=42)
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )

    sent = telegram_client.list_sent()
    assert len(sent) == 1
    message = sent[0]
    assert "Inbox Review" in message.text
    assert "Draft • Fix signage" in message.text
    assert "Triage • [P1] Clean fridge" in message.text
    assert "Reassign • Reassign prep" in message.text
    assert message.reply_markup is not None
    tab_labels = [btn.text for btn in message.reply_markup[0]]
    assert "Review ✅" in tab_labels
    assert any(label.startswith("Alerts") for label in tab_labels)


def test_drafts_command_filters_review_items() -> None:
    handler, draft_store, candidate_store, task_store, telegram_client, identity = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    draft_store.create(_make_draft("draft-1", actor_id="42", title="Fix signage"))
    candidate_store.create(_make_candidate("cand-1", title="Clean fridge", severity="P1"))
    task_store.create(_make_task("task-1", title="Reassign prep", actor_id="user-9"))

    update = _telegram_update(710, 1, text="/drafts", chat_id=42, from_id=42)
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )

    sent = telegram_client.list_sent()
    assert len(sent) == 1
    message = sent[0]
    assert "Inbox Review (Drafts)" in message.text
    assert "Draft • Fix signage" in message.text
    assert "Triage •" not in message.text
    assert "Reassign •" not in message.text


def test_drafts_command_hides_expired_drafts() -> None:
    (
        handler,
        draft_store,
        _candidate_store,
        _task_store,
        telegram_client,
        identity,
    ) = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    now = datetime.now(timezone.utc)
    expired = TaskDraft(
        tenant_id="tenant-1",
        draft_id="draft-expired",
        site_id="site-1",
        created_by_provider="telegram",
        created_by_provider_user_id="42",
        source_type="telegram_tagged",
        source_record_id="msg-expired",
        draft_task_json={"title": "Expired draft"},
        status="pending_confirm",
        created_at=now - timedelta(days=1),
        expires_at=now - timedelta(hours=1),
    )
    active = TaskDraft(
        tenant_id="tenant-1",
        draft_id="draft-active",
        site_id="site-1",
        created_by_provider="telegram",
        created_by_provider_user_id="42",
        source_type="telegram_tagged",
        source_record_id="msg-active",
        draft_task_json={"title": "Active draft"},
        status="pending_confirm",
        created_at=now,
        expires_at=now + timedelta(hours=4),
    )
    draft_store.create(expired)
    draft_store.create(active)

    update = _telegram_update(720, 1, text="/drafts", chat_id=42, from_id=42)
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )

    sent = telegram_client.list_sent()
    assert len(sent) == 1
    message = sent[0]
    assert "Inbox Review (Drafts)" in message.text
    assert "Draft • Active draft" in message.text
    assert "Expired draft" not in message.text


def test_triage_command_non_triage_role_shows_empty_review() -> None:
    handler, _draft_store, candidate_store, _task_store, telegram_client, identity = (
        _build_handler()
    )
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("Ops",),
        site_ids=("site-1",),
    )
    candidate_store.create(_make_candidate("cand-1", title="Clean fridge", severity="P1"))

    update = _telegram_update(730, 1, text="/triage", chat_id=42, from_id=42)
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
    assert "No items to review." in message.text
    assert "Triage •" not in message.text
