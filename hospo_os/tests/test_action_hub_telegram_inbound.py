from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from hospo_os.action_hub.messaging_bindings import InMemoryChatBindingStore
from hospo_os.action_hub.source_messages import InMemorySourceMessageStore
from hospo_os.action_hub.telegram_inbound import TelegramWebhookHandler, TelegramWebhookSettings
from hospo_os.app import create_app
from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.idempotency.store import IdempotencyStore
from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.telegram.files import InMemoryTelegramFileClient


def _telegram_update(
    update_id: int,
    message_id: int,
    text: str = "hello",
    chat_type: str = "group",
) -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": message_id,
            "date": 1700000000,
            "chat": {"id": -100, "type": chat_type},
            "from": {"id": 42, "is_bot": False, "first_name": "Alice"},
            "text": text,
        },
    }


def _build_client(
    *,
    telegram_files: InMemoryTelegramFileClient | None = None,
    attachments_bucket: str | None = None,
) -> tuple[
    TestClient,
    InMemoryGcsClient,
    InMemorySourceMessageStore,
    IdentityStore,
    InMemoryChatBindingStore,
    InMemoryAuditLogStore,
]:
    gcs = InMemoryGcsClient()
    idempotency = IdempotencyStore()
    store = InMemorySourceMessageStore()
    identity = IdentityStore()
    bindings = InMemoryChatBindingStore()
    audit_log = InMemoryAuditLogStore()
    handler = TelegramWebhookHandler(
        settings=TelegramWebhookSettings(
            secret_token="secret",
            raw_bucket="raw-bucket",
            attachments_bucket=attachments_bucket or "attachments-bucket",
        ),
        gcs=gcs,
        idempotency=idempotency,
        source_messages=store,
        identity_store=identity,
        chat_bindings=bindings,
        audit_log=audit_log,
        telegram_file_client=telegram_files,
    )
    app = create_app(telegram_handler=handler)
    return TestClient(app), gcs, store, identity, bindings, audit_log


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


def test_telegram_webhook_happy_path() -> None:
    client, gcs, store, _identity, _bindings, _audit_log = _build_client()
    update = _telegram_update(123, 999, text="Ping")

    response = client.post(
        "/integrations/telegram/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["messages_written"] == 1

    messages = store.list_all()
    assert len(messages) == 1
    message = messages[0]
    assert message.provider == "telegram"
    assert message.provider_message_id == "999"
    assert message.message_kind == "message"
    assert message.chat_id == "-100"
    assert message.from_id == "42"
    assert message.message_text == "Ping"
    assert message.received_at == datetime.fromtimestamp(1700000000, tz=timezone.utc)
    assert message.raw_gcs_uri.startswith("gs://raw-bucket/tenants/tenant-1/")
    assert "123" in message.raw_gcs_uri

    stored = json.loads(gcs.get_bytes(message.raw_gcs_uri).decode("utf-8"))
    assert stored["update_id"] == 123


def test_telegram_webhook_dedupes_update_id() -> None:
    client, _gcs, store, _identity, _bindings, _audit_log = _build_client()
    update = _telegram_update(100, 500)

    first = client.post(
        "/integrations/telegram/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )
    second = client.post(
        "/integrations/telegram/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["deduped"] is True
    assert len(store.list_all()) == 1


def test_telegram_webhook_dedupes_provider_message_id() -> None:
    client, _gcs, store, _identity, _bindings, _audit_log = _build_client()
    update_one = _telegram_update(201, 700)
    update_two = _telegram_update(202, 700, text="Replay")

    first = client.post(
        "/integrations/telegram/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update_one,
    )
    second = client.post(
        "/integrations/telegram/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update_two,
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(store.list_all()) == 1


def test_telegram_webhook_rejects_invalid_secret() -> None:
    client, _gcs, store, _identity, _bindings, _audit_log = _build_client()
    update = _telegram_update(300, 800)

    response = client.post(
        "/integrations/telegram/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "wrong"},
        json=update,
    )

    assert response.status_code == 401
    assert len(store.list_all()) == 0


def test_telegram_webhook_requires_update_id() -> None:
    client, _gcs, store, _identity, _bindings, _audit_log = _build_client()
    update = {"message": {"message_id": 1, "date": 1700000000}}

    response = client.post(
        "/integrations/telegram/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )

    assert response.status_code == 400
    assert len(store.list_all()) == 0


def test_telegram_webhook_stores_attachments() -> None:
    telegram_files = InMemoryTelegramFileClient(
        {
            "photo-large": b"photo-bytes",
            "doc-1": b"doc-bytes",
        }
    )
    client, gcs, store, _identity, _bindings, _audit_log = _build_client(
        telegram_files=telegram_files
    )
    update = {
        "update_id": 555,
        "message": {
            "message_id": 888,
            "date": 1700000000,
            "chat": {"id": -100, "type": "group"},
            "from": {"id": 42, "is_bot": False, "first_name": "Alice"},
            "caption": "Menu",
            "photo": [
                {"file_id": "photo-small", "file_size": 10},
                {"file_id": "photo-large", "file_size": 20},
            ],
            "document": {
                "file_id": "doc-1",
                "file_name": "menu.pdf",
                "mime_type": "application/pdf",
            },
        },
    }

    response = client.post(
        "/integrations/telegram/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )

    assert response.status_code == 200
    messages = store.list_all()
    assert len(messages) == 1
    message = messages[0]
    assert len(message.attachment_gcs_uris) == 2
    for uri in message.attachment_gcs_uris:
        assert uri.startswith("gs://attachments-bucket/")
        assert gcs.get_object(uri).acl == "private"
    assert gcs.get_bytes(message.attachment_gcs_uris[0]) in (b"photo-bytes", b"doc-bytes")


def test_bind_command_creates_chat_binding() -> None:
    client, _gcs, store, identity, bindings, audit_log = _build_client()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("GM",),
        site_ids=("site-1",),
    )
    update = _telegram_update(401, 901, text="/bind site-1 site_managers")

    response = client.post(
        "/integrations/telegram/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["command"]["status"] == "bound"

    binding = bindings.lookup("tenant-1", "telegram", "-100")
    assert binding is not None
    assert binding.site_id == "site-1"
    assert binding.chat_purpose == "site_managers"
    assert binding.created_by == "hospo-1"

    assert len(audit_log.list_all()) == 1
    assert audit_log.list_all()[0].status == "success"

    messages = store.list_all()
    assert len(messages) == 1
    assert messages[0].site_id == "site-1"


def test_bind_command_denied_for_unauthorized_role() -> None:
    client, _gcs, _store, identity, bindings, audit_log = _build_client()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-1",
        roles=("Head Chef",),
        site_ids=("site-1",),
    )
    update = _telegram_update(402, 902, text="/bind site-1 site_managers")

    response = client.post(
        "/integrations/telegram/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["command"]["status"] == "denied"
    assert bindings.lookup("tenant-1", "telegram", "-100") is None
    assert audit_log.list_all()[0].status == "denied"


def test_unbound_group_chat_does_not_set_site_id() -> None:
    client, _gcs, store, _identity, _bindings, _audit_log = _build_client()
    update = _telegram_update(403, 903, text="hello")

    response = client.post(
        "/integrations/telegram/webhook",
        params={"tenant_id": "tenant-1", "site_id": "site-ignored"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )

    assert response.status_code == 200
    messages = store.list_all()
    assert len(messages) == 1
    assert messages[0].site_id is None
