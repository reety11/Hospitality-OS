from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from hospo_os.action_hub.source_messages import InMemorySourceMessageStore
from hospo_os.action_hub.telegram_inbound import TelegramWebhookHandler, TelegramWebhookSettings
from hospo_os.app import create_app
from hospo_os.idempotency.store import IdempotencyStore
from hospo_os.storage.gcs import InMemoryGcsClient


def _telegram_update(update_id: int, message_id: int, text: str = "hello") -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": message_id,
            "date": 1700000000,
            "chat": {"id": -100, "type": "group"},
            "from": {"id": 42, "is_bot": False, "first_name": "Alice"},
            "text": text,
        },
    }


def _build_client() -> tuple[TestClient, InMemoryGcsClient, InMemorySourceMessageStore]:
    gcs = InMemoryGcsClient()
    idempotency = IdempotencyStore()
    store = InMemorySourceMessageStore()
    handler = TelegramWebhookHandler(
        settings=TelegramWebhookSettings(secret_token="secret", raw_bucket="raw-bucket"),
        gcs=gcs,
        idempotency=idempotency,
        source_messages=store,
    )
    app = create_app(telegram_handler=handler)
    return TestClient(app), gcs, store


def test_telegram_webhook_happy_path() -> None:
    client, gcs, store = _build_client()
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
    client, _gcs, store = _build_client()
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
    client, _gcs, store = _build_client()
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
    client, _gcs, store = _build_client()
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
    client, _gcs, store = _build_client()
    update = {"message": {"message_id": 1, "date": 1700000000}}

    response = client.post(
        "/integrations/telegram/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )

    assert response.status_code == 400
    assert len(store.list_all()) == 0
