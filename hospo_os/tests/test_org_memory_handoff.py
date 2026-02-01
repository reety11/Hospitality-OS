from __future__ import annotations

from datetime import datetime, timedelta, timezone

from hospo_os.action_hub.messaging_bindings import InMemoryChatBindingStore
from hospo_os.action_hub.source_messages import InMemorySourceMessageStore
from hospo_os.action_hub.task_drafts import InMemoryTaskDraftStore
from hospo_os.action_hub.tasks import InMemoryTaskMetaStore, InMemoryTaskStore
from hospo_os.action_hub.telegram_confirmation import DraftEditSessionStore
from hospo_os.action_hub.telegram_inbound import TelegramWebhookHandler, TelegramWebhookSettings
from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.idempotency.store import IdempotencyStore
from hospo_os.org_memory.answers import InMemoryOrgMemoryAnswerStore
from hospo_os.org_memory.chunking import InMemoryOrgMemoryChunkStore, OrgMemoryChunkRecord
from hospo_os.org_memory.documents import InMemoryOrgMemoryDocumentStore
from hospo_os.org_memory.embeddings import (
    EmbeddingResult,
    InMemoryEmbeddingClient,
    InMemoryOrgMemoryEmbeddingStore,
    OrgMemoryEmbeddingRecord,
)
from hospo_os.org_memory.retrieval import OrgMemoryRetrievalService
from hospo_os.org_memory.telegram import OrgMemoryClock, OrgMemoryTelegramService
from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.telegram.client import InMemoryTelegramClient


def _telegram_update(update_id: int, message_id: int, text: str) -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": message_id,
            "date": 1700000000,
            "chat": {"id": 111, "type": "private"},
            "from": {"id": 42, "is_bot": False, "first_name": "Alice"},
            "text": text,
        },
    }


def _callback_update(update_id: int, callback_id: str, data: str, message_id: int) -> dict:
    return {
        "update_id": update_id,
        "callback_query": {
            "id": callback_id,
            "from": {"id": 42, "is_bot": False},
            "message": {"message_id": message_id, "chat": {"id": 111, "type": "private"}},
            "data": data,
        },
    }


def _seed_identity(identity: IdentityStore) -> None:
    identity.issue_invite(
        token="invite-token",
        tenant_id="tenant-1",
        roles=("GM",),
        site_ids=("site-1",),
        created_by="system",
    )
    identity.claim_invite("invite-token", "42", "hospo-1")


def _chunk(chunk_id: str, text: str) -> OrgMemoryChunkRecord:
    now = datetime(2026, 1, 10, tzinfo=timezone.utc)
    return OrgMemoryChunkRecord(
        tenant_id="tenant-1",
        chunk_id=chunk_id,
        doc_id="doc-1",
        doc_version=1,
        source_type="uploaded_doc",
        source_id="doc-1",
        site_id="site-1",
        occurred_at=now,
        chunk_index=0,
        char_start=0,
        char_end=len(text),
        text_excerpt=text,
        text_hash=f"hash-{chunk_id}",
        language=None,
        tags=None,
        site_scope=("site-1",),
        allowed_roles=("GM",),
        created_at=now,
    )


def _embedding(chunk: OrgMemoryChunkRecord) -> OrgMemoryEmbeddingRecord:
    now = datetime(2026, 1, 10, tzinfo=timezone.utc)
    return OrgMemoryEmbeddingRecord(
        tenant_id=chunk.tenant_id,
        chunk_id=chunk.chunk_id,
        embedding_model="test-model",
        vector=(1.0, 0.0, 0.0),
        vector_dim=3,
        doc_id=chunk.doc_id,
        doc_version=chunk.doc_version,
        source_type=chunk.source_type,
        source_id=chunk.source_id,
        site_id=chunk.site_id,
        status="ready",
        error_message=None,
        created_at=now,
    )


def _org_memory_config() -> dict[str, object]:
    return {
        "enabled": True,
        "answer_generation": {
            "enabled": True,
            "llm_enabled": False,
            "require_citations": True,
            "deny_without_citations": True,
            "max_answer_chars": 2200,
        },
        "retrieval": {
            "vector_store": "bigquery_vector",
            "top_k": 3,
            "min_similarity": 0.2,
            "max_sources": 3,
            "recency_boost_days": 30,
            "prefer_site_docs_over_tenant_docs": True,
        },
        "sources": {
            "uploaded_docs": True,
            "shift_reports": True,
            "weekly_reviews": True,
            "tasks": True,
            "forecasts": False,
            "finance_docs": False,
        },
        "handoffs": {
            "action_hub": {
                "allow_create_task_from_answer": True,
                "require_dm_confirm": True,
                "default_due_date_days": 2,
            },
            "knowledge_gap": {
                "allow_create_candidate": True,
                "default_owner_role": "GM",
                "default_due_date_days": 7,
            },
        },
    }


class FixedClock(OrgMemoryClock):
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


def _build_handler(
    now: datetime | None = None,
) -> tuple[
    TelegramWebhookHandler,
    InMemoryTelegramClient,
    IdentityStore,
    InMemoryOrgMemoryChunkStore,
    InMemoryOrgMemoryEmbeddingStore,
    InMemoryTaskDraftStore,
    InMemoryTaskStore,
]:
    if now is None:
        now = datetime.now(timezone.utc)
    gcs = InMemoryGcsClient()
    telegram = InMemoryTelegramClient()
    identity = IdentityStore()
    chunk_store = InMemoryOrgMemoryChunkStore()
    embedding_store = InMemoryOrgMemoryEmbeddingStore()
    embedding_client = InMemoryEmbeddingClient(
        responses=[
            EmbeddingResult(
                vectors=[[1.0, 0.0, 0.0]],
                model="test-model",
                vector_dim=3,
            )
        ]
    )
    retrieval = OrgMemoryRetrievalService(
        embedding_client=embedding_client,
        embedding_store=embedding_store,
        chunk_store=chunk_store,
    )
    documents = InMemoryOrgMemoryDocumentStore()
    answer_store = InMemoryOrgMemoryAnswerStore()
    draft_store = InMemoryTaskDraftStore()
    task_store = InMemoryTaskStore()
    task_meta_store = InMemoryTaskMetaStore()
    edit_sessions = DraftEditSessionStore()
    org_memory_service = OrgMemoryTelegramService(
        telegram_client=telegram,
        identity_store=identity,
        retrieval_service=retrieval,
        document_store=documents,
        gcs=gcs,
        config_provider=lambda _tenant_id, _site_id: _org_memory_config(),
        llm_client=None,
        answer_store=answer_store,
        task_draft_store=draft_store,
        clock=FixedClock(now),
    )
    handler = TelegramWebhookHandler(
        settings=TelegramWebhookSettings(
            secret_token="secret",
            raw_bucket="raw-bucket",
            attachments_bucket="attachments-bucket",
        ),
        gcs=gcs,
        idempotency=IdempotencyStore(),
        source_messages=InMemorySourceMessageStore(),
        identity_store=identity,
        chat_bindings=InMemoryChatBindingStore(),
        audit_log=InMemoryAuditLogStore(),
        telegram_client=telegram,
        org_memory_service=org_memory_service,
        draft_store=draft_store,
        task_store=task_store,
        task_meta_store=task_meta_store,
        edit_sessions=edit_sessions,
    )
    return (
        handler,
        telegram,
        identity,
        chunk_store,
        embedding_store,
        draft_store,
        task_store,
    )


def test_org_memory_handoff_creates_draft_and_dm_confirm() -> None:
    now = datetime.now(timezone.utc)
    (
        handler,
        telegram,
        identity,
        chunk_store,
        embedding_store,
        draft_store,
        _task_store,
    ) = _build_handler(now=now)
    _seed_identity(identity)

    chunk = _chunk("chunk-1", "Always sanitize prep areas after service.")
    chunk_store.add(chunk)
    embedding_store.add(_embedding(chunk))

    update = _telegram_update(400, 500, "/ask Where is the SOP?")
    handler.handle_update(
        tenant_id="tenant-1",
        site_id="site-1",
        update=update,
        secret_token="secret",
    )

    answer_message = telegram.list_sent()[0]
    create_task_btn = next(
        btn
        for row in (answer_message.reply_markup or [])
        for btn in row
        if btn.text == "Create task"
    )
    callback_update = _callback_update(
        401,
        "cb-1",
        create_task_btn.callback_data,
        message_id=int(answer_message.message_id),
    )
    handler.handle_update(
        tenant_id="tenant-1",
        site_id="site-1",
        update=callback_update,
        secret_token="secret",
    )

    drafts = draft_store.list_all()
    assert len(drafts) == 1
    draft = drafts[0]
    assert draft.source_type == "org_memory_answer"
    assert draft.source_record_id == create_task_btn.callback_data.split(":")[-1]
    expected_due = (now + timedelta(days=2)).date().isoformat()
    assert draft.draft_task_json["suggested_due_date"] == expected_due
    bundle = draft.draft_task_json["evidence_bundle"]
    assert bundle["citations"][0]["chunk_id"] == "chunk-1"

    sent = telegram.list_sent()
    confirm_message = sent[1]
    assert "Task Draft" in confirm_message.text
    assert confirm_message.reply_markup is not None
    labels = [btn.text for row in confirm_message.reply_markup for btn in row]
    assert "Confirm Create" in labels


def test_org_memory_handoff_is_idempotent() -> None:
    now = datetime.now(timezone.utc)
    (
        handler,
        telegram,
        identity,
        chunk_store,
        embedding_store,
        draft_store,
        _task_store,
    ) = _build_handler(now=now)
    _seed_identity(identity)

    chunk = _chunk("chunk-1", "Always sanitize prep areas after service.")
    chunk_store.add(chunk)
    embedding_store.add(_embedding(chunk))

    update = _telegram_update(500, 600, "/ask Where is the SOP?")
    handler.handle_update(
        tenant_id="tenant-1",
        site_id="site-1",
        update=update,
        secret_token="secret",
    )

    answer_message = telegram.list_sent()[0]
    create_task_btn = next(
        btn
        for row in (answer_message.reply_markup or [])
        for btn in row
        if btn.text == "Create task"
    )
    first_callback = _callback_update(
        501,
        "cb-2",
        create_task_btn.callback_data,
        message_id=int(answer_message.message_id),
    )
    handler.handle_update(
        tenant_id="tenant-1",
        site_id="site-1",
        update=first_callback,
        secret_token="secret",
    )
    second_callback = _callback_update(
        502,
        "cb-3",
        create_task_btn.callback_data,
        message_id=int(answer_message.message_id),
    )
    handler.handle_update(
        tenant_id="tenant-1",
        site_id="site-1",
        update=second_callback,
        secret_token="secret",
    )

    drafts = draft_store.list_all()
    assert len(drafts) == 1


def test_org_memory_handoff_confirm_creates_task() -> None:
    now = datetime.now(timezone.utc)
    (
        handler,
        telegram,
        identity,
        chunk_store,
        embedding_store,
        draft_store,
        task_store,
    ) = _build_handler(now=now)
    _seed_identity(identity)

    chunk = _chunk("chunk-1", "Always sanitize prep areas after service.")
    chunk_store.add(chunk)
    embedding_store.add(_embedding(chunk))

    update = _telegram_update(600, 700, "/ask Where is the SOP?")
    handler.handle_update(
        tenant_id="tenant-1",
        site_id="site-1",
        update=update,
        secret_token="secret",
    )

    answer_message = telegram.list_sent()[0]
    create_task_btn = next(
        btn
        for row in (answer_message.reply_markup or [])
        for btn in row
        if btn.text == "Create task"
    )
    callback_update = _callback_update(
        601,
        "cb-4",
        create_task_btn.callback_data,
        message_id=int(answer_message.message_id),
    )
    handler.handle_update(
        tenant_id="tenant-1",
        site_id="site-1",
        update=callback_update,
        secret_token="secret",
    )

    confirm_message = telegram.list_sent()[1]
    confirm_btn = confirm_message.reply_markup[0][0]
    confirm_update = _callback_update(
        602,
        "cb-5",
        confirm_btn.callback_data,
        message_id=int(confirm_message.message_id),
    )
    handler.handle_update(
        tenant_id="tenant-1",
        site_id="site-1",
        update=confirm_update,
        secret_token="secret",
    )

    tasks = task_store.list_all()
    assert len(tasks) == 1
    task = tasks[0]
    bundle = task.metadata["evidence_bundle"]
    assert bundle["citations"][0]["chunk_id"] == "chunk-1"
    assert task.source_type == "org_memory_answer"
    assert task.source_record_id == draft_store.list_all()[0].source_record_id
