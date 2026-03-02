from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.action_hub.alerts import (
    ALERT_STATUS_DISMISSED,
    ALERT_STATUS_NEW,
    ALERT_STATUS_READ,
    ALERT_STATUS_SNOOZED,
    Alert,
    InMemoryAlertStore,
)
from hospo_os.action_hub.messaging_bindings import InMemoryChatBindingStore
from hospo_os.action_hub.source_messages import InMemorySourceMessageStore
from hospo_os.action_hub.tasks import InMemoryTaskMetaStore, InMemoryTaskStore
from hospo_os.action_hub.telegram_inbound import TelegramWebhookHandler, TelegramWebhookSettings
from hospo_os.action_hub.telegram_inbox_constants import (
    INBOX_FILTER_ALL,
    INBOX_TAB_ALERTS,
    build_inbox_open_callback,
)
from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.idempotency.store import IdempotencyStore
from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.telegram.client import InMemoryTelegramClient


def _policy_provider(_tenant_id: str, _site_id: str | None) -> dict:
    return {
        "alerts_inbox": {
            "assign_enabled": True,
            "allow_dismiss_by_severity": {
                "info": True,
                "warning": True,
                "urgent": True,
                "safety": False,
            },
        },
        "capture": {"telegram": {"alerts_list": {"page_size": 2, "max_pages": 5}}},
    }


def _build_handler() -> (
    tuple[
        TelegramWebhookHandler,
        InMemoryAlertStore,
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
    alert_store = InMemoryAlertStore()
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
        alert_store=alert_store,
        telegram_client=telegram_client,
        policy_provider=_policy_provider,
    )
    return handler, alert_store, task_store, telegram_client, identity, audit_log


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


def _make_alert(
    alert_id: str,
    *,
    status: str = ALERT_STATUS_NEW,
    assigned_to_user_id: str = "42",
    title: str = "Alert",
) -> Alert:
    now = datetime.now(timezone.utc)
    return Alert(
        tenant_id="tenant-1",
        alert_id=alert_id,
        site_id="site-1",
        alert_type="virtual_controller",
        source_agent="virtual_controller",
        severity="P1",
        title=title,
        preview_lines=("Check variance",),
        data_updated_as_of=now,
        evidence_refs=("gs://evidence/file",),
        status=status,
        assigned_to_user_id=assigned_to_user_id,
        created_at=now,
    )


def _callback_update(
    update_id: int,
    callback_id: str,
    *,
    data: str,
    chat_id: int,
    message_id: str,
    from_id: int,
) -> dict:
    return {
        "update_id": update_id,
        "callback_query": {
            "id": callback_id,
            "from": {"id": from_id, "is_bot": False},
            "message": {"message_id": message_id, "chat": {"id": chat_id, "type": "private"}},
            "data": data,
        },
    }


def test_home_panel_badge_counts_unhandled_alerts() -> None:
    handler, alert_store, _task_store, telegram_client, identity, _audit_log = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    alert_store.create(_make_alert("alert-1", status=ALERT_STATUS_NEW))
    alert_store.create(_make_alert("alert-2", status=ALERT_STATUS_READ))
    alert_store.create(_make_alert("alert-3", status=ALERT_STATUS_SNOOZED))

    update = _telegram_update(600, 1, text="hello", chat_id=42, from_id=42)
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )

    sent = telegram_client.list_sent()
    assert sent
    inbox_button = sent[0].reply_markup[0][1]
    assert "Inbox" in inbox_button.text
    assert "2" in inbox_button.text


def test_alerts_list_open_back_marks_read() -> None:
    handler, alert_store, _task_store, telegram_client, identity, _audit_log = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    alert_store.create(_make_alert("alert-10", title="First alert"))
    alert_store.create(_make_alert("alert-20", title="Second alert"))
    alert_store.create(_make_alert("alert-30", title="Third alert"))

    update = _telegram_update(610, 1, text="hello", chat_id=42, from_id=42)
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )
    home_message = telegram_client.list_sent()[0]
    callback = _callback_update(
        611,
        "cb-alerts",
        data=build_inbox_open_callback(INBOX_TAB_ALERTS, INBOX_FILTER_ALL),
        chat_id=42,
        message_id=home_message.message_id,
        from_id=42,
    )
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=callback,
        secret_token="secret",
    )

    sent = telegram_client.list_sent()
    assert len(sent) == 2
    list_message = sent[1]
    assert "Alerts Inbox" in list_message.text
    titles = ["First alert", "Second alert", "Third alert"]
    present = [title for title in titles if title in list_message.text]
    assert len(present) == 3

    open_button = list_message.reply_markup[1][0]
    alert_id = open_button.callback_data.split(":")[3]
    open_callback = _callback_update(
        612,
        "cb-open",
        data=open_button.callback_data,
        chat_id=42,
        message_id=list_message.message_id,
        from_id=42,
    )
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=open_callback,
        secret_token="secret",
    )

    edits = telegram_client.list_edits()
    assert edits
    detail_message = edits[-1]
    assert "Alert Detail" in detail_message.text
    assert "Evidence:" in detail_message.text
    assert any(btn.text == "Create task" for row in detail_message.reply_markup for btn in row)

    back_button = [btn for row in detail_message.reply_markup for btn in row if btn.text == "Back"][
        0
    ]
    back_callback = _callback_update(
        613,
        "cb-back",
        data=back_button.callback_data,
        chat_id=42,
        message_id=list_message.message_id,
        from_id=42,
    )
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=back_callback,
        secret_token="secret",
    )
    alert = alert_store.get("tenant-1", alert_id)
    assert alert is not None
    assert alert.status == ALERT_STATUS_READ


def test_assign_routes_alert_to_another_user() -> None:
    handler, alert_store, _task_store, telegram_client, identity, _audit_log = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="99",
        hospo_user_id="hospo-2",
        roles=("GM",),
        site_ids=("site-1",),
    )
    alert_store.create(_make_alert("alert-99", title="Assign me"))

    update = _telegram_update(620, 1, text="hello", chat_id=42, from_id=42)
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )
    home_message = telegram_client.list_sent()[0]
    callback = _callback_update(
        621,
        "cb-alerts",
        data=build_inbox_open_callback(INBOX_TAB_ALERTS, INBOX_FILTER_ALL),
        chat_id=42,
        message_id=home_message.message_id,
        from_id=42,
    )
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=callback,
        secret_token="secret",
    )
    list_message = telegram_client.list_sent()[1]
    open_button = list_message.reply_markup[1][0]
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=_callback_update(
            622,
            "cb-open",
            data=open_button.callback_data,
            chat_id=42,
            message_id=list_message.message_id,
            from_id=42,
        ),
        secret_token="secret",
    )
    detail_message = telegram_client.list_edits()[-1]
    assign_button = [
        btn for row in detail_message.reply_markup for btn in row if btn.text == "Assign"
    ][0]
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=_callback_update(
            623,
            "cb-assign",
            data=assign_button.callback_data,
            chat_id=42,
            message_id=list_message.message_id,
            from_id=42,
        ),
        secret_token="secret",
    )
    prompt = telegram_client.list_sent()[-1]
    assert "Reply with the Telegram user ID" in prompt.text

    assign_update = _telegram_update(624, 3, text="99", chat_id=42, from_id=42)
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=assign_update,
        secret_token="secret",
    )
    alert = alert_store.get("tenant-1", "alert-99")
    assert alert is not None
    assert alert.assigned_to_user_id == "99"

    target_update = _telegram_update(625, 1, text="hello", chat_id=99, from_id=99)
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=target_update,
        secret_token="secret",
    )
    target_home = telegram_client.list_sent()[-1]
    target_inbox_button = target_home.reply_markup[0][1]
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=_callback_update(
            626,
            "cb-target-alerts",
            data=target_inbox_button.callback_data,
            chat_id=99,
            message_id=target_home.message_id,
            from_id=99,
        ),
        secret_token="secret",
    )
    inbox_message = telegram_client.list_sent()[-1]
    alerts_tab = inbox_message.reply_markup[0][1]
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=_callback_update(
            627,
            "cb-target-alerts-tab",
            data=alerts_tab.callback_data,
            chat_id=99,
            message_id=inbox_message.message_id,
            from_id=99,
        ),
        secret_token="secret",
    )
    target_list = telegram_client.list_edits()[-1]
    assert "Assign me" in target_list.text


def test_create_task_from_alert() -> None:
    handler, alert_store, task_store, telegram_client, identity, _audit_log = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    alert_store.create(_make_alert("alert-200", title="Create task"))

    update = _telegram_update(630, 1, text="hello", chat_id=42, from_id=42)
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )
    home_message = telegram_client.list_sent()[0]
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=_callback_update(
            631,
            "cb-alerts",
            data=build_inbox_open_callback(INBOX_TAB_ALERTS, INBOX_FILTER_ALL),
            chat_id=42,
            message_id=home_message.message_id,
            from_id=42,
        ),
        secret_token="secret",
    )
    list_message = telegram_client.list_sent()[1]
    open_button = list_message.reply_markup[1][0]
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=_callback_update(
            632,
            "cb-open",
            data=open_button.callback_data,
            chat_id=42,
            message_id=list_message.message_id,
            from_id=42,
        ),
        secret_token="secret",
    )
    detail_message = telegram_client.list_edits()[-1]
    create_button = [
        btn for row in detail_message.reply_markup for btn in row if btn.text == "Create task"
    ][0]
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=_callback_update(
            633,
            "cb-create",
            data=create_button.callback_data,
            chat_id=42,
            message_id=list_message.message_id,
            from_id=42,
        ),
        secret_token="secret",
    )

    tasks = task_store.list_all()
    assert len(tasks) == 1
    assert tasks[0].metadata.get("alert_id") == "alert-200"


def test_alert_dismiss_confirmation_and_undo() -> None:
    handler, alert_store, _task_store, telegram_client, identity, audit_log = _build_handler()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    alert_store.create(_make_alert("alert-dismiss", title="Dismiss me"))

    update = _telegram_update(640, 1, text="hello", chat_id=42, from_id=42)
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=update,
        secret_token="secret",
    )
    home_message = telegram_client.list_sent()[0]
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=_callback_update(
            641,
            "cb-alerts",
            data=build_inbox_open_callback(INBOX_TAB_ALERTS, INBOX_FILTER_ALL),
            chat_id=42,
            message_id=home_message.message_id,
            from_id=42,
        ),
        secret_token="secret",
    )
    list_message = telegram_client.list_sent()[1]
    open_button = list_message.reply_markup[1][0]
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=_callback_update(
            642,
            "cb-open",
            data=open_button.callback_data,
            chat_id=42,
            message_id=list_message.message_id,
            from_id=42,
        ),
        secret_token="secret",
    )
    detail_message = telegram_client.list_edits()[-1]
    dismiss_button = [
        btn for row in detail_message.reply_markup for btn in row if btn.text == "Dismiss"
    ][0]
    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=_callback_update(
            643,
            "cb-dismiss",
            data=dismiss_button.callback_data,
            chat_id=42,
            message_id=list_message.message_id,
            from_id=42,
        ),
        secret_token="secret",
    )
    alert = alert_store.get("tenant-1", "alert-dismiss")
    assert alert is not None
    assert alert.status == ALERT_STATUS_DISMISSED
    confirmation = telegram_client.list_sent()[-1]
    assert "Alert dismissed" in confirmation.text
    assert "/action-hub/history" in confirmation.text
    callback_data = [btn.callback_data for row in (confirmation.reply_markup or []) for btn in row]
    assert "alert_undo:alert-dismiss" in callback_data
    assert "alert_history:alert-dismiss" in callback_data

    handler.handle_update(
        tenant_id="tenant-1",
        site_id=None,
        update=_callback_update(
            644,
            "cb-undo",
            data="alert_undo:alert-dismiss",
            chat_id=42,
            message_id=confirmation.message_id,
            from_id=42,
        ),
        secret_token="secret",
    )
    alert = alert_store.get("tenant-1", "alert-dismiss")
    assert alert is not None
    assert alert.status == ALERT_STATUS_READ
    assert any(
        entry.action == "alert_undo" and entry.status == "success" for entry in audit_log.list_all()
    )
