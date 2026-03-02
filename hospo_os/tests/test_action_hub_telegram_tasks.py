from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.action_hub.messaging_bindings import InMemoryChatBindingStore
from hospo_os.action_hub.source_messages import InMemorySourceMessageStore
from hospo_os.action_hub.tasks import InMemoryTaskStore, Task
from hospo_os.action_hub.telegram_inbound import TelegramWebhookHandler, TelegramWebhookSettings
from hospo_os.action_hub.telegram_tasks import build_task_card
from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.idempotency.store import IdempotencyStore
from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.telegram.client import InMemoryTelegramClient


def _policy_provider(_tenant_id: str, _site_id: str | None) -> dict:
    return {
        "capture": {"telegram": {"task_list": {"page_size": 2, "max_pages": 5}}},
        "routing": {"triage_owner_role": "GM"},
    }


def _build_handler() -> (
    tuple[
        TelegramWebhookHandler,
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
        telegram_client=telegram_client,
        policy_provider=_policy_provider,
    )
    return handler, task_store, telegram_client, identity, audit_log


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


def test_mytasks_command_sends_paginated_list() -> None:
    handler, task_store, telegram_client, identity, _audit_log = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    task_store.create(
        _make_task(
            "task-1",
            title="Fix freezer",
            severity="P1",
            due_date="2026-01-31",
            assigned_to_provider_user_id="42",
            site_id="site-1",
        )
    )
    task_store.create(
        _make_task(
            "task-2",
            title="Clean storage",
            severity="P2",
            due_date="2026-02-01",
            assigned_role="GM",
            site_id="site-1",
        )
    )
    task_store.create(
        _make_task(
            "task-3",
            title="Order filters",
            severity="P3",
            due_date="2026-02-02",
            assigned_role="GM",
            site_id="site-1",
        )
    )

    update = _telegram_update(200, 1, text="/mytasks", chat_id=42, from_id=42)
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )

    sent = telegram_client.list_sent()
    assert len(sent) == 1
    message = sent[0]
    assert "My Tasks" in message.text
    assert "Fix freezer" in message.text
    assert "Clean storage" in message.text
    assert "Order filters" not in message.text
    assert message.reply_markup is not None
    callback_data = [btn.callback_data for row in message.reply_markup for btn in row]
    assert "list_page:mytasks:2" in callback_data


def test_todo_command_sends_paginated_list() -> None:
    handler, task_store, telegram_client, identity, _audit_log = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    task_store.create(
        _make_task(
            "task-1",
            title="Fix freezer",
            severity="P1",
            due_date="2026-01-31",
            assigned_to_provider_user_id="42",
            site_id="site-1",
        )
    )
    task_store.create(
        _make_task(
            "task-2",
            title="Clean storage",
            severity="P2",
            due_date="2026-02-01",
            assigned_role="GM",
            site_id="site-1",
        )
    )
    task_store.create(
        _make_task(
            "task-3",
            title="Order filters",
            severity="P3",
            due_date="2026-02-02",
            assigned_role="GM",
            site_id="site-1",
        )
    )

    update = _telegram_update(205, 1, text="/todo", chat_id=42, from_id=42)
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )

    sent = telegram_client.list_sent()
    assert len(sent) == 1
    message = sent[0]
    assert "My Tasks" in message.text
    assert "Fix freezer" in message.text
    assert "Clean storage" in message.text
    assert message.reply_markup is not None
    callback_data = [btn.callback_data for row in message.reply_markup for btn in row]
    assert "list_page:mytasks:2" in callback_data


def test_todo_command_unbound_prompts_onboarding() -> None:
    handler, _task_store, telegram_client, _identity, _audit_log = _build_handler()

    update = _telegram_update(206, 1, text="/todo", chat_id=42, from_id=42)
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )

    sent = telegram_client.list_sent()
    assert len(sent) == 1
    assert sent[0].text == "Please complete onboarding before using /todo."


def test_mytasks_pagination_callback_updates_message() -> None:
    handler, task_store, telegram_client, identity, _audit_log = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    task_store.create(
        _make_task("task-1", title="Fix freezer", assigned_role="GM", site_id="site-1")
    )
    task_store.create(
        _make_task("task-2", title="Clean storage", assigned_role="GM", site_id="site-1")
    )
    task_store.create(
        _make_task("task-3", title="Order filters", assigned_role="GM", site_id="site-1")
    )

    update = _telegram_update(210, 1, text="/mytasks", chat_id=42, from_id=42)
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )
    message_id = telegram_client.list_sent()[0].message_id
    callback_update = {
        "update_id": 211,
        "callback_query": {
            "id": "cb-1",
            "from": {"id": 42, "is_bot": False},
            "message": {"message_id": int(message_id), "chat": {"id": 42, "type": "private"}},
            "data": "list_page:mytasks:2",
        },
    }
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=callback_update,
        secret_token="secret",
    )
    edits = telegram_client.list_edits()
    assert len(edits) == 1
    assert "Order filters" in edits[0].text


def test_task_update_complete_changes_status_and_audit() -> None:
    handler, task_store, telegram_client, identity, audit_log = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    task = _make_task(
        "task-1",
        title="Fix freezer",
        assigned_to_provider_user_id="42",
        site_id="site-1",
    )
    task_store.create(task)
    callback_update = {
        "update_id": 300,
        "callback_query": {
            "id": "cb-2",
            "from": {"id": 42, "is_bot": False},
            "message": {"message_id": 1, "chat": {"id": 42, "type": "private"}},
            "data": "task_update:task-1:complete",
        },
    }
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=callback_update,
        secret_token="secret",
    )
    updated = task_store.get("tenant-1", "task-1")
    assert updated is not None
    assert updated.status == "completed"
    assert any(entry.action == "task_completed" for entry in audit_log.list_all())
    confirmation = next(msg for msg in telegram_client.list_sent() if "Marked complete" in msg.text)
    assert "/action-hub/history" in confirmation.text
    callback_data = [btn.callback_data for row in (confirmation.reply_markup or []) for btn in row]
    assert "task_undo:task-1" in callback_data
    assert "task_history:task-1" in callback_data


def test_task_undo_reopens_task() -> None:
    handler, task_store, telegram_client, identity, audit_log = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    task = _make_task(
        "task-undo",
        title="Reset fryer",
        assigned_to_provider_user_id="42",
        site_id="site-1",
    )
    task_store.create(task)
    complete_callback = {
        "update_id": 320,
        "callback_query": {
            "id": "cb-complete",
            "from": {"id": 42, "is_bot": False},
            "message": {"message_id": 1, "chat": {"id": 42, "type": "private"}},
            "data": "task_update:task-undo:complete",
        },
    }
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=complete_callback,
        secret_token="secret",
    )
    undo_callback = {
        "update_id": 321,
        "callback_query": {
            "id": "cb-undo",
            "from": {"id": 42, "is_bot": False},
            "message": {"message_id": 2, "chat": {"id": 42, "type": "private"}},
            "data": "task_undo:task-undo",
        },
    }
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=undo_callback,
        secret_token="secret",
    )
    updated = task_store.get("tenant-1", "task-undo")
    assert updated is not None
    assert updated.status == "open"
    assert any(
        entry.action == "task_undo" and entry.status == "success" for entry in audit_log.list_all()
    )
    assert any("Undo applied" in msg.text for msg in telegram_client.list_sent())


def test_task_add_update_flow_appends_comment() -> None:
    handler, task_store, _telegram_client, identity, _audit_log = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    task = _make_task(
        "task-2",
        title="Clean storage",
        assigned_to_provider_user_id="42",
        site_id="site-1",
    )
    task_store.create(task)
    callback_update = {
        "update_id": 310,
        "callback_query": {
            "id": "cb-3",
            "from": {"id": 42, "is_bot": False},
            "message": {"message_id": 1, "chat": {"id": 42, "type": "private"}},
            "data": "task_update:task-2:add_update",
        },
    }
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=callback_update,
        secret_token="secret",
    )
    update_message = _telegram_update(
        311,
        2,
        text="Working on it",
        chat_id=42,
        from_id=42,
    )
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update_message,
        secret_token="secret",
    )
    updated = task_store.get("tenant-1", "task-2")
    assert updated is not None
    updates = updated.metadata.get("updates") or []
    assert any(update.get("text") == "Working on it" for update in updates)


def test_task_reassign_request_notifies_triage_owner() -> None:
    handler, task_store, telegram_client, identity, audit_log = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("Chef",),
        site_ids=("site-1",),
    )
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="99",
        hospo_user_id="hospo-99",
        roles=("GM",),
        site_ids=("site-1",),
    )
    task = _make_task(
        "task-3",
        title="Order filters",
        assigned_to_provider_user_id="42",
        site_id="site-1",
    )
    task_store.create(task)
    callback_update = {
        "update_id": 400,
        "callback_query": {
            "id": "cb-4",
            "from": {"id": 42, "is_bot": False},
            "message": {"message_id": 1, "chat": {"id": 42, "type": "private"}},
            "data": "task_reassign_request:task-3",
        },
    }
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=callback_update,
        secret_token="secret",
    )
    update_message = _telegram_update(
        401,
        2,
        text="Need another person\nRole: Sous Chef",
        chat_id=42,
        from_id=42,
    )
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update_message,
        secret_token="secret",
    )
    assert any(
        msg.chat_id == "99" and "Reassign request" in msg.text
        for msg in telegram_client.list_sent()
    )
    assert any(entry.action == "task_reassign_requested" for entry in audit_log.list_all())


def test_task_card_shows_attachment_count() -> None:
    task = _make_task(
        "task-attachments",
        metadata={
            "attachment_gcs_uris": [
                "gs://attachments/file-1",
                "gs://attachments/file-2",
            ]
        },
    )

    card = build_task_card(task)

    assert "📎 2 attachments" in card
