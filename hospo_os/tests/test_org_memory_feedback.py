from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.action_hub.candidates import InMemoryCandidateStore
from hospo_os.action_hub.messaging_bindings import InMemoryChatBindingStore
from hospo_os.action_hub.source_messages import InMemorySourceMessageStore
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
from hospo_os.org_memory.feedback import InMemoryOrgMemoryFeedbackStore
from hospo_os.org_memory.retrieval import OrgMemoryRetrievalService
from hospo_os.org_memory.telegram import OrgMemoryTelegramService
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


def _build_handler() -> (
    tuple[
        TelegramWebhookHandler,
        InMemoryTelegramClient,
        IdentityStore,
        InMemoryOrgMemoryChunkStore,
        InMemoryOrgMemoryEmbeddingStore,
        InMemoryOrgMemoryFeedbackStore,
        InMemoryOrgMemoryAnswerStore,
        InMemoryCandidateStore,
    ]
):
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
    feedback_store = InMemoryOrgMemoryFeedbackStore()
    answer_store = InMemoryOrgMemoryAnswerStore()
    candidate_store = InMemoryCandidateStore()
    org_memory_service = OrgMemoryTelegramService(
        telegram_client=telegram,
        identity_store=identity,
        retrieval_service=retrieval,
        document_store=documents,
        gcs=gcs,
        config_provider=lambda _tenant_id, _site_id: _org_memory_config(),
        llm_client=None,
        answer_store=answer_store,
        feedback_store=feedback_store,
        candidate_store=candidate_store,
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
    )
    return (
        handler,
        telegram,
        identity,
        chunk_store,
        embedding_store,
        feedback_store,
        answer_store,
        candidate_store,
    )


def test_org_memory_feedback_buttons_and_storage() -> None:
    (
        handler,
        telegram,
        identity,
        chunk_store,
        embedding_store,
        feedback_store,
        _answer_store,
        _candidate_store,
    ) = _build_handler()
    _seed_identity(identity)

    chunk = _chunk("chunk-1", "Always sanitize prep areas after service.")
    chunk_store.add(chunk)
    embedding_store.add(_embedding(chunk))

    update = _telegram_update(100, 200, "/ask Where is the SOP?")
    handler.handle_update(
        tenant_id="tenant-1",
        site_id="site-1",
        update=update,
        secret_token="secret",
    )

    sent = telegram.list_sent()
    assert len(sent) == 1
    message = sent[0]
    assert message.reply_markup is not None
    labels = [btn.text for row in message.reply_markup for btn in row]
    assert labels == ["Helpful", "Not helpful", "Create knowledge gap", "Create task"]

    helpful_btn = message.reply_markup[0][0]
    callback_update = _callback_update(
        101,
        "cb-1",
        helpful_btn.callback_data,
        message_id=int(message.message_id),
    )
    handler.handle_update(
        tenant_id="tenant-1",
        site_id="site-1",
        update=callback_update,
        secret_token="secret",
    )

    feedback = feedback_store.list_all()
    assert len(feedback) == 1
    record = feedback[0]
    assert record.answer_id == helpful_btn.callback_data.split(":")[-1]
    assert record.is_helpful is True


def test_org_memory_knowledge_gap_candidate_created() -> None:
    (
        handler,
        telegram,
        identity,
        chunk_store,
        embedding_store,
        _feedback_store,
        _answer_store,
        candidate_store,
    ) = _build_handler()
    _seed_identity(identity)

    chunk = _chunk("chunk-1", "Always sanitize prep areas after service.")
    chunk_store.add(chunk)
    embedding_store.add(_embedding(chunk))

    update = _telegram_update(200, 300, "/ask Where is the SOP?")
    handler.handle_update(
        tenant_id="tenant-1",
        site_id="site-1",
        update=update,
        secret_token="secret",
    )

    message = telegram.list_sent()[0]
    create_gap_btn = next(
        btn
        for row in (message.reply_markup or [])
        for btn in row
        if btn.text == "Create knowledge gap"
    )
    callback_update = _callback_update(
        201,
        "cb-2",
        create_gap_btn.callback_data,
        message_id=int(message.message_id),
    )
    handler.handle_update(
        tenant_id="tenant-1",
        site_id="site-1",
        update=callback_update,
        secret_token="secret",
    )

    candidates = candidate_store.list_all()
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.source_type == "org_memory_knowledge_gap"
    assert candidate.source_record_id == create_gap_btn.callback_data.split(":")[-1]
    summary = candidate.candidate_task_json["summary"]
    assert "Question:" in summary
    assert "Where is the SOP?" in summary
    assert "Evidence:" in summary
    assert "Always sanitize" in summary
