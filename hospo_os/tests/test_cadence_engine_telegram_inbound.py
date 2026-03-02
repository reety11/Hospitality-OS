from __future__ import annotations

import json
from datetime import date, datetime, timezone

from fastapi.testclient import TestClient

from hospo_os.action_hub.messaging_bindings import InMemoryChatBindingStore
from hospo_os.action_hub.source_messages import InMemorySourceMessageStore
from hospo_os.app import create_app
from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.cadence_engine.shift_report_flow import (
    InMemoryShiftReportSectionStore,
    InMemoryShiftReportSessionStore,
    InMemoryShiftReportStore,
    ShiftReportFlowService,
    build_shift_report_claim_callback,
)
from hospo_os.cadence_engine.telegram_inbound import (
    CadenceTelegramWebhookHandler,
    CadenceTelegramWebhookSettings,
    build_raw_media_metadata_object_path,
)
from hospo_os.idempotency.store import IdempotencyStore
from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.telegram.client import InMemoryTelegramClient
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


def _telegram_callback_update(
    update_id: int,
    callback_id: str,
    chat_type: str = "group",
    chat_id: int = -100,
    data: str = "claim:shift-1",
) -> dict:
    return {
        "update_id": update_id,
        "callback_query": {
            "id": callback_id,
            "from": {"id": 42, "is_bot": False, "first_name": "Alice"},
            "data": data,
            "message": {
                "message_id": 900,
                "chat": {"id": chat_id, "type": chat_type},
            },
        },
    }


def _build_client(
    *,
    telegram_files: InMemoryTelegramFileClient | None = None,
    shift_report_flow: ShiftReportFlowService | None = None,
) -> tuple[
    TestClient,
    InMemoryGcsClient,
    InMemorySourceMessageStore,
    IdentityStore,
    InMemoryChatBindingStore,
    InMemoryAuditLogStore,
    InMemoryTelegramClient,
]:
    gcs = InMemoryGcsClient()
    idempotency = IdempotencyStore()
    store = InMemorySourceMessageStore()
    identity = IdentityStore()
    bindings = InMemoryChatBindingStore()
    audit_log = InMemoryAuditLogStore()
    telegram = InMemoryTelegramClient()
    shift_report_flow = shift_report_flow or ShiftReportFlowService(
        report_store=InMemoryShiftReportStore(),
        section_store=InMemoryShiftReportSectionStore(),
        session_store=InMemoryShiftReportSessionStore(),
        telegram_client=telegram,
        identity_store=identity,
        audit_log=audit_log,
    )
    handler = CadenceTelegramWebhookHandler(
        settings=CadenceTelegramWebhookSettings(
            secret_token="secret",
            raw_bucket="raw-bucket",
        ),
        gcs=gcs,
        idempotency=idempotency,
        source_messages=store,
        identity_store=identity,
        chat_bindings=bindings,
        audit_log=audit_log,
        telegram_file_client=telegram_files,
        telegram_client=telegram,
        shift_report_flow=shift_report_flow,
    )
    app = create_app(cadence_telegram_handler=handler)
    return TestClient(app), gcs, store, identity, bindings, audit_log, telegram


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


def test_cadence_telegram_webhook_happy_path_private_chat() -> None:
    client, gcs, store, _identity, _bindings, _audit_log, _telegram = _build_client()
    update = _telegram_update(123, 999, text="Ping", chat_type="private")

    response = client.post(
        "/integrations/telegram/cadence/webhook",
        params={"tenant_id": "tenant-1", "site_id": "site-1"},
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
    assert message.site_id == "site-1"
    assert message.received_at == datetime.fromtimestamp(1700000000, tz=timezone.utc)
    assert message.raw_gcs_uri.startswith("gs://raw-bucket/tenants/tenant-1/")
    assert "123" in message.raw_gcs_uri

    stored = json.loads(gcs.get_bytes(message.raw_gcs_uri).decode("utf-8"))
    assert stored["update_id"] == 123


def test_cadence_telegram_webhook_dedupes_update_id() -> None:
    client, _gcs, store, _identity, _bindings, _audit_log, _telegram = _build_client()
    update = _telegram_update(100, 500, chat_type="private")

    first = client.post(
        "/integrations/telegram/cadence/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )
    second = client.post(
        "/integrations/telegram/cadence/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["deduped"] is True
    assert len(store.list_all()) == 1


def test_cadence_telegram_webhook_dedupes_provider_message_id() -> None:
    client, _gcs, store, _identity, _bindings, _audit_log, _telegram = _build_client()
    update_one = _telegram_update(201, 700, chat_type="private")
    update_two = _telegram_update(202, 700, text="Replay", chat_type="private")

    first = client.post(
        "/integrations/telegram/cadence/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update_one,
    )
    second = client.post(
        "/integrations/telegram/cadence/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update_two,
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(store.list_all()) == 1


def test_cadence_telegram_voice_note_downloads_and_metadata() -> None:
    telegram_files = InMemoryTelegramFileClient({"voice-1": b"voice-bytes"})
    client, gcs, store, _identity, _bindings, _audit_log, _telegram = _build_client(
        telegram_files=telegram_files
    )
    update = {
        "update_id": 555,
        "message": {
            "message_id": 888,
            "date": 1700000000,
            "chat": {"id": 42, "type": "private"},
            "from": {"id": 42, "is_bot": False, "first_name": "Alice"},
            "voice": {
                "file_id": "voice-1",
                "file_size": 12,
                "duration": 2,
                "mime_type": "audio/ogg",
            },
        },
    }

    response = client.post(
        "/integrations/telegram/cadence/webhook",
        params={"tenant_id": "tenant-1", "site_id": "site-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )

    assert response.status_code == 200
    messages = store.list_all()
    assert len(messages) == 1
    message = messages[0]
    assert len(message.attachment_gcs_uris) == 1
    media_uri = message.attachment_gcs_uris[0]
    assert media_uri.startswith(
        "gs://raw-bucket/tenants/tenant-1/raw/telegram/cadence/media/555/voice-1"
    )
    assert gcs.get_bytes(media_uri) == b"voice-bytes"

    metadata_path = build_raw_media_metadata_object_path("tenant-1", "555", "voice-1")
    metadata_uri = f"gs://raw-bucket/{metadata_path}"
    metadata = json.loads(gcs.get_bytes(metadata_uri).decode("utf-8"))
    assert metadata["file_id"] == "voice-1"
    assert metadata["stored_gcs_uri"] == media_uri
    assert metadata["duration_seconds"] == 2


def test_bind_command_creates_chat_binding() -> None:
    client, _gcs, store, identity, bindings, audit_log, _telegram = _build_client()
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
        "/integrations/telegram/cadence/webhook",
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


def test_unbound_group_chat_does_not_set_site_id() -> None:
    client, _gcs, store, _identity, _bindings, _audit_log, _telegram = _build_client()
    update = _telegram_update(403, 903, text="hello")

    response = client.post(
        "/integrations/telegram/cadence/webhook",
        params={"tenant_id": "tenant-1", "site_id": "site-ignored"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )

    assert response.status_code == 200
    messages = store.list_all()
    assert len(messages) == 1
    assert messages[0].site_id is None


def test_callback_query_unbound_group_ignored() -> None:
    client, _gcs, store, _identity, _bindings, audit_log, _telegram = _build_client()
    update = _telegram_callback_update(900, "cb-1")

    response = client.post(
        "/integrations/telegram/cadence/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["callback"]["status"] == "ignored"
    assert payload["callback"]["reason"] == "unbound_chat"
    assert len(store.list_all()) == 0
    assert len(audit_log.list_all()) == 1


def test_callback_query_private_chat_records_message() -> None:
    client, _gcs, store, identity, _bindings, _audit_log, _telegram = _build_client()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-42",
        roles=("gm",),
        site_ids=("site-1",),
    )
    update = _telegram_callback_update(901, "cb-2", chat_type="private", chat_id=42)

    response = client.post(
        "/integrations/telegram/cadence/webhook",
        params={"tenant_id": "tenant-1", "site_id": "site-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["callback"]["status"] == "recorded"

    messages = store.list_all()
    assert len(messages) == 1
    message = messages[0]
    assert message.message_kind == "callback_query"
    assert message.message_text == "claim:shift-1"
    assert message.site_id == "site-1"


def test_shift_report_claim_callback_starts_dm_flow() -> None:
    client, _gcs, _store, identity, bindings, _audit_log, telegram = _build_client()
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
        chat_purpose="site_managers",
        created_by="system",
    )
    claim_data = build_shift_report_claim_callback(
        site_id="site-1",
        service_date=date(2026, 1, 26),
        service_name="dinner",
        section_type="single",
    )
    update = _telegram_callback_update(902, "cb-claim", data=claim_data)

    response = client.post(
        "/integrations/telegram/cadence/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["shift_report"]["status"] == "started"

    dm_messages = [msg for msg in telegram.list_sent() if msg.chat_id == "42"]
    assert len(dm_messages) == 1
    assert "Service overview" in dm_messages[0].text


def test_shiftreport_command_starts_dm_flow() -> None:
    client, _gcs, _store, identity, _bindings, _audit_log, telegram = _build_client()
    _seed_identity(
        identity,
        tenant_id="tenant-1",
        telegram_user_id="42",
        hospo_user_id="hospo-42",
        roles=("gm",),
        site_ids=("site-1",),
    )
    update = _telegram_update(903, 1, text="/shiftreport", chat_type="private")
    update["message"]["chat"]["id"] = 42

    response = client.post(
        "/integrations/telegram/cadence/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["shift_report_command"]["status"] == "started"

    dm_messages = [msg for msg in telegram.list_sent() if msg.chat_id == "42"]
    assert len(dm_messages) == 1
    assert "Service overview" in dm_messages[0].text


def test_shiftreport_command_unbound_prompts_onboarding() -> None:
    client, _gcs, _store, _identity, _bindings, _audit_log, telegram = _build_client()
    update = _telegram_update(904, 1, text="/shiftreport", chat_type="private")
    update["message"]["chat"]["id"] = 42

    response = client.post(
        "/integrations/telegram/cadence/webhook",
        params={"tenant_id": "tenant-1"},
        headers={"x-telegram-bot-api-secret-token": "secret"},
        json=update,
    )

    assert response.status_code == 200

    dm_messages = [msg for msg in telegram.list_sent() if msg.chat_id == "42"]
    assert len(dm_messages) == 1
    assert dm_messages[0].text == "Please complete onboarding before submitting shift reports."
