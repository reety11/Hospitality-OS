from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from hospo_os.action_hub.messaging_bindings import InMemoryChatBindingStore
from hospo_os.action_hub.source_messages import InMemorySourceMessageStore
from hospo_os.action_hub.task_drafts import InMemoryTaskDraftStore, TaskDraft
from hospo_os.action_hub.task_extraction import TaskDraftService, TaskExtractionSettings
from hospo_os.action_hub.tasks import InMemoryTaskMetaStore, InMemoryTaskStore
from hospo_os.action_hub.telegram_confirmation import DraftEditSessionStore
from hospo_os.action_hub.telegram_inbound import TelegramWebhookHandler, TelegramWebhookSettings
from hospo_os.agent_runs import InMemoryAgentRunStore
from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.idempotency.store import IdempotencyStore
from hospo_os.llm.gemini import InMemoryLlmClient, LlmResponse, LlmUsage
from hospo_os.storage.gcs import InMemoryGcsClient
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
        token="invite-token",
        tenant_id=tenant_id,
        roles=roles,
        site_ids=site_ids,
        created_by="system",
    )
    identity.claim_invite("invite-token", telegram_user_id, hospo_user_id)


def _telegram_update(
    update_id: int,
    message_id: int,
    *,
    text: str,
    chat_id: int,
    chat_type: str,
    from_id: int,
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


def _policy_provider(_tenant_id: str, _site_id: str | None) -> dict:
    return {
        "capture": {
            "telegram": {
                "enabled": True,
                "mode": "tag_and_command",
                "bot_username": "hospo_bot",
                "group_ack": {"enabled": True, "template": "ack"},
                "dm_confirmation": {
                    "required": True,
                    "draft_expiry_days": 7,
                    "max_open_drafts_per_user": 10,
                },
            }
        }
    }


def _build_handler() -> (
    tuple[
        TelegramWebhookHandler,
        InMemoryTaskDraftStore,
        InMemoryTaskStore,
        InMemoryTaskMetaStore,
        InMemoryTelegramClient,
    ]
):
    gcs = InMemoryGcsClient()
    idempotency = IdempotencyStore()
    source_messages = InMemorySourceMessageStore()
    identity = IdentityStore()
    bindings = InMemoryChatBindingStore()
    audit_log = InMemoryAuditLogStore()
    agent_runs = InMemoryAgentRunStore()
    draft_store = InMemoryTaskDraftStore()
    task_store = InMemoryTaskStore()
    task_meta_store = InMemoryTaskMetaStore()
    telegram_client = InMemoryTelegramClient()
    edit_sessions = DraftEditSessionStore()

    payload = {
        "title": "Fix freezer",
        "summary": "Freezer is not cooling.",
        "suggested_severity": "P1",
        "confidence": 0.82,
        "questions_for_operator": [],
    }
    response = LlmResponse(
        output_text=json.dumps(payload),
        model="gemini-test",
        usage=LlmUsage(prompt_tokens=12, completion_tokens=20, total_tokens=32),
    )
    llm_client = InMemoryLlmClient([response])
    draft_settings = TaskExtractionSettings(
        enabled=True,
        max_output_tokens=200,
        require_human_confirmation=True,
        max_json_repair_attempts=1,
        draft_expiry_days=7,
    )
    draft_service = TaskDraftService(
        llm_client=llm_client,
        draft_store=draft_store,
        agent_runs=agent_runs,
        audit_log=audit_log,
        settings=draft_settings,
    )

    settings = TelegramWebhookSettings(secret_token="secret", raw_bucket="raw-bucket")
    handler = TelegramWebhookHandler(
        settings=settings,
        gcs=gcs,
        idempotency=idempotency,
        source_messages=source_messages,
        identity_store=identity,
        chat_bindings=bindings,
        audit_log=audit_log,
        draft_service=draft_service,
        draft_store=draft_store,
        task_store=task_store,
        task_meta_store=task_meta_store,
        telegram_client=telegram_client,
        edit_sessions=edit_sessions,
        policy_provider=_policy_provider,
    )
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-42",
        roles=("gm",),
        site_ids=("site-1",),
    )
    bindings.bind(
        tenant_id="tenant-1",
        provider="telegram",
        chat_id="-100",
        site_id="site-1",
        chat_purpose="ops",
        created_by="hospo-1",
    )
    return handler, draft_store, task_store, task_meta_store, telegram_client


def test_tagged_message_sends_dm_and_group_ack() -> None:
    handler, draft_store, _task_store, _meta_store, telegram_client = _build_handler()
    update = _telegram_update(
        100,
        200,
        text="@hospo_bot please fix freezer",
        chat_id=-100,
        chat_type="group",
        from_id=42,
    )

    response = handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )

    assert response["ok"] is True
    drafts = draft_store.list_all()
    assert len(drafts) == 1
    draft = drafts[0]
    assert draft.status == "pending_confirm"

    sent = telegram_client.list_sent()
    assert len(sent) == 2
    dm_message = next(msg for msg in sent if msg.chat_id == "42")
    ack_message = next(msg for msg in sent if msg.chat_id == "-100")
    assert "Task Draft" in dm_message.text
    assert draft.draft_id in dm_message.text
    assert ack_message.text == "ack"
    assert dm_message.reply_markup is not None
    callback_data = [btn.callback_data for row in dm_message.reply_markup for btn in row]
    assert f"draft_confirm:{draft.draft_id}" in callback_data
    assert f"draft_edit:{draft.draft_id}" in callback_data
    assert f"draft_cancel:{draft.draft_id}" in callback_data


def test_confirm_callback_creates_task_and_meta() -> None:
    handler, draft_store, task_store, meta_store, telegram_client = _build_handler()
    update = _telegram_update(
        101,
        201,
        text="@hospo_bot please fix freezer",
        chat_id=-100,
        chat_type="group",
        from_id=42,
    )

    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )
    draft = draft_store.list_all()[0]
    dm_message = next(msg for msg in telegram_client.list_sent() if msg.chat_id == "42")
    dm_message_id = dm_message.message_id

    callback_update = {
        "update_id": 102,
        "callback_query": {
            "id": "cb-1",
            "from": {"id": 42, "is_bot": False},
            "message": {"message_id": int(dm_message_id), "chat": {"id": 42, "type": "private"}},
            "data": f"draft_confirm:{draft.draft_id}",
        },
    }

    response = handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=callback_update,
        secret_token="secret",
    )

    assert response["callback"]["status"] == "confirmed"
    assert draft_store.get("tenant-1", draft.draft_id).status == "confirmed"

    tasks = task_store.list_all()
    assert len(tasks) == 1
    task = tasks[0]
    assert task.source_draft_id == draft.draft_id

    meta = meta_store.get("tenant-1", task.task_id)
    assert meta is not None
    assert meta.source_type == draft.source_type

    edits = telegram_client.list_edits()
    assert len(edits) == 1
    assert edits[0].text == "Task created."


def test_edit_flow_updates_draft() -> None:
    handler, draft_store, _task_store, _meta_store, telegram_client = _build_handler()
    update = _telegram_update(
        103,
        203,
        text="@hospo_bot please fix freezer",
        chat_id=-100,
        chat_type="group",
        from_id=42,
    )

    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )
    draft = draft_store.list_all()[0]

    callback_update = {
        "update_id": 104,
        "callback_query": {
            "id": "cb-2",
            "from": {"id": 42, "is_bot": False},
            "message": {"message_id": 1, "chat": {"id": 42, "type": "private"}},
            "data": f"draft_edit:{draft.draft_id}",
        },
    }

    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=callback_update,
        secret_token="secret",
    )

    edit_response_update = _telegram_update(
        105,
        204,
        text="New title\nNew summary",
        chat_id=42,
        chat_type="private",
        from_id=42,
    )

    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=edit_response_update,
        secret_token="secret",
    )

    updated = draft_store.get("tenant-1", draft.draft_id)
    assert updated.draft_task_json["title"] == "New title"
    assert updated.draft_task_json["summary"] == "New summary"
    assert any("New title" in msg.text for msg in telegram_client.list_sent())


def test_confirm_callback_rejects_expired_draft() -> None:
    handler, draft_store, task_store, _meta_store, telegram_client = _build_handler()
    update = _telegram_update(
        110,
        210,
        text="@hospo_bot please fix freezer",
        chat_id=-100,
        chat_type="group",
        from_id=42,
    )

    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )
    draft = draft_store.list_all()[0]
    expired = TaskDraft(
        tenant_id=draft.tenant_id,
        draft_id=draft.draft_id,
        site_id=draft.site_id,
        created_by_provider=draft.created_by_provider,
        created_by_provider_user_id=draft.created_by_provider_user_id,
        source_type=draft.source_type,
        source_record_id=draft.source_record_id,
        draft_task_json=draft.draft_task_json,
        status="pending_confirm",
        created_at=draft.created_at,
        expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    draft_store.update(expired)

    dm_message = next(msg for msg in telegram_client.list_sent() if msg.chat_id == "42")
    dm_message_id = dm_message.message_id
    callback_update = {
        "update_id": 111,
        "callback_query": {
            "id": "cb-expired",
            "from": {"id": 42},
            "data": f"draft_confirm:{draft.draft_id}",
            "message": {"message_id": dm_message_id, "chat": {"id": 42}},
        },
    }

    response = handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=callback_update,
        secret_token="secret",
    )

    assert response["ok"] is True
    updated = draft_store.get("tenant-1", draft.draft_id)
    assert updated is not None
    assert updated.status == "expired"
    assert task_store.list_all() == []
    audit_log = getattr(handler, "_audit_log")
    assert any(entry.action == "draft_expired" for entry in audit_log.list_all())
