from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from hospo_os.action_hub.candidates import InMemoryCandidateStore
from hospo_os.action_hub.task_drafts import InMemoryTaskDraftStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.llm.gemini import InMemoryLlmClient, LlmResponse, LlmUsage
from hospo_os.org_memory.answers import InMemoryOrgMemoryAnswerStore
from hospo_os.org_memory.chunking import InMemoryOrgMemoryChunkStore, OrgMemoryChunkRecord
from hospo_os.org_memory.documents import InMemoryOrgMemoryDocumentStore, store_org_memory_document
from hospo_os.org_memory.embeddings import (
    InMemoryEmbeddingClient,
    InMemoryOrgMemoryEmbeddingStore,
    OrgMemoryEmbeddingRecord,
)
from hospo_os.org_memory.retrieval import OrgMemoryRetrievalService
from hospo_os.org_memory.telegram import NO_EVIDENCE_TEXT, OrgMemoryClock, OrgMemoryTelegramService
from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.telegram.client import InMemoryTelegramClient

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "org_memory"


class FixedClock(OrgMemoryClock):
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


def _fixture_text(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8").strip()


def _seed_identity(identity: IdentityStore, *, roles: tuple[str, ...]) -> None:
    identity.issue_invite(
        token="invite-token",
        tenant_id="tenant-1",
        roles=roles,
        site_ids=("site-1",),
        created_by="system",
    )
    identity.claim_invite("invite-token", "42", "hospo-1")


def _chunk(
    *,
    chunk_id: str,
    text: str,
    source_type: str,
    source_id: str,
    doc_id: str,
    doc_version: int,
    allowed_roles: tuple[str, ...] | None,
    occurred_at: datetime | None,
) -> OrgMemoryChunkRecord:
    now = datetime(2026, 1, 20, tzinfo=timezone.utc)
    return OrgMemoryChunkRecord(
        tenant_id="tenant-1",
        chunk_id=chunk_id,
        doc_id=doc_id,
        doc_version=doc_version,
        source_type=source_type,
        source_id=source_id,
        site_id="site-1",
        occurred_at=occurred_at,
        chunk_index=0,
        char_start=0,
        char_end=len(text),
        text_excerpt=text,
        text_hash=f"hash-{chunk_id}",
        language=None,
        tags=None,
        site_scope=("site-1",),
        allowed_roles=allowed_roles,
        created_at=now,
    )


def _embedding(chunk: OrgMemoryChunkRecord) -> OrgMemoryEmbeddingRecord:
    now = datetime(2026, 1, 20, tzinfo=timezone.utc)
    return OrgMemoryEmbeddingRecord(
        tenant_id=chunk.tenant_id,
        chunk_id=chunk.chunk_id,
        embedding_model="test-embedding",
        vector=(0.0, 1.0, 2.0),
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


def _org_memory_config(
    *,
    llm_enabled: bool,
    max_sources: int = 3,
    recency_boost_days: int = 30,
    finance_docs: bool = False,
) -> dict[str, object]:
    return {
        "enabled": True,
        "answer_generation": {
            "enabled": True,
            "llm_enabled": llm_enabled,
            "require_citations": True,
            "deny_without_citations": True,
            "max_answer_chars": 2200,
        },
        "retrieval": {
            "vector_store": "bigquery_vector",
            "top_k": 3,
            "min_similarity": 0.2,
            "max_sources": max_sources,
            "recency_boost_days": recency_boost_days,
            "prefer_site_docs_over_tenant_docs": True,
        },
        "sources": {
            "uploaded_docs": True,
            "shift_reports": True,
            "weekly_reviews": True,
            "tasks": True,
            "forecasts": False,
            "finance_docs": finance_docs,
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


def _build_service(
    *,
    config: dict[str, object],
    now: datetime,
    llm_client: InMemoryLlmClient | None = None,
    task_draft_store: InMemoryTaskDraftStore | None = None,
    candidate_store: InMemoryCandidateStore | None = None,
) -> tuple[
    OrgMemoryTelegramService,
    InMemoryTelegramClient,
    IdentityStore,
    InMemoryOrgMemoryChunkStore,
    InMemoryOrgMemoryEmbeddingStore,
    InMemoryOrgMemoryDocumentStore,
    InMemoryGcsClient,
    InMemoryTaskDraftStore | None,
    InMemoryCandidateStore | None,
]:
    gcs = InMemoryGcsClient()
    telegram = InMemoryTelegramClient()
    identity = IdentityStore()
    chunk_store = InMemoryOrgMemoryChunkStore()
    embedding_store = InMemoryOrgMemoryEmbeddingStore()
    retrieval = OrgMemoryRetrievalService(
        embedding_client=InMemoryEmbeddingClient(),
        embedding_store=embedding_store,
        chunk_store=chunk_store,
    )
    documents = InMemoryOrgMemoryDocumentStore()
    answer_store = InMemoryOrgMemoryAnswerStore()
    service = OrgMemoryTelegramService(
        telegram_client=telegram,
        identity_store=identity,
        retrieval_service=retrieval,
        document_store=documents,
        gcs=gcs,
        config_provider=lambda _tenant_id, _site_id: config,
        llm_client=llm_client,
        clock=FixedClock(now),
        answer_store=answer_store,
        task_draft_store=task_draft_store,
        candidate_store=candidate_store,
    )
    return (
        service,
        telegram,
        identity,
        chunk_store,
        embedding_store,
        documents,
        gcs,
        task_draft_store,
        candidate_store,
    )


def _store_doc(
    *,
    gcs: InMemoryGcsClient,
    documents: InMemoryOrgMemoryDocumentStore,
    doc_id: str,
    title: str,
    file_name: str,
    content_type: str,
    text: str,
    allowed_roles: tuple[str, ...] | None,
) -> None:
    store_org_memory_document(
        gcs=gcs,
        store=documents,
        bucket="raw-bucket",
        tenant_id="tenant-1",
        doc_id=doc_id,
        file_name=file_name,
        data=text.encode("utf-8"),
        content_type=content_type,
        title=title,
        allowed_roles=allowed_roles,
    )


def test_gs_om_01_facilities_sop_task_handoff() -> None:
    now = datetime(2026, 1, 24, tzinfo=timezone.utc)
    sop_text = _fixture_text("facilities_sop.txt")
    config = _org_memory_config(llm_enabled=True)
    llm_payload = {
        "answer_markdown": "Steps:\n1. Isolate power.\n2. Move stock to backup fridge.",
        "confidence": 0.82,
        "citations": [
            {
                "chunk_id": "chunk-sop-1",
                "source_type": "uploaded_doc",
                "source_id": "doc-sop",
                "title": "Facilities - Refrigeration Leak Procedure",
                "excerpt": sop_text[:120],
            }
        ],
        "safety_flags": {
            "urgent_safety_risk": False,
            "food_safety_risk": False,
            "legal_hr_risk": False,
        },
    }
    llm_client = InMemoryLlmClient(
        [
            LlmResponse(
                output_text=json.dumps(llm_payload),
                model="test",
                usage=LlmUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20),
            )
        ]
    )
    task_draft_store = InMemoryTaskDraftStore()
    (
        service,
        telegram,
        identity,
        chunk_store,
        embedding_store,
        documents,
        gcs,
        _task_store,
        _candidate_store,
    ) = _build_service(
        config=config,
        now=now,
        llm_client=llm_client,
        task_draft_store=task_draft_store,
    )
    _seed_identity(identity, roles=("GM", "Facilities"))

    _store_doc(
        gcs=gcs,
        documents=documents,
        doc_id="doc-sop",
        title="Facilities - Refrigeration Leak Procedure",
        file_name="facilities_sop.pdf",
        content_type="application/pdf",
        text=sop_text,
        allowed_roles=("GM", "Facilities"),
    )
    chunk = _chunk(
        chunk_id="chunk-sop-1",
        text=sop_text,
        source_type="uploaded_doc",
        source_id="doc-sop",
        doc_id="doc-sop",
        doc_version=1,
        allowed_roles=("GM", "Facilities"),
        occurred_at=now,
    )
    chunk_store.add(chunk)
    embedding_store.add(_embedding(chunk))

    response = service.handle_command(
        tenant_id="tenant-1",
        site_id="site-1",
        actor_id="42",
        chat_id="chat-1",
        text="/ask The fridge is leaking, what do I do?",
    )

    assert response["status"] == "answered"
    sent = telegram.list_sent()
    assert len(sent) == 1
    message = sent[0]
    assert "Steps" in message.text
    assert "Sources:" in message.text
    assert "Facilities - Refrigeration Leak Procedure" in message.text
    labels = [btn.text for row in message.reply_markup or [] for btn in row]
    assert "Helpful" in labels
    assert "Not helpful" in labels
    assert "Create task" in labels

    answer_id = response["answer_id"]
    callback = service.handle_callback(
        tenant_id="tenant-1",
        actor_id="42",
        chat_id="chat-1",
        message_id="1",
        callback_data=f"org_memory:create_task:{answer_id}",
    )
    assert callback["status"] == "created"

    drafts = task_draft_store.list_all()
    assert len(drafts) == 1
    evidence_bundle = drafts[0].draft_task_json.get("evidence_bundle", {})
    citations = evidence_bundle.get("citations", [])
    assert any(citation.get("chunk_id") == "chunk-sop-1" for citation in citations)


def test_gs_om_02_shift_report_recency_boost() -> None:
    now = datetime(2026, 1, 25, tzinfo=timezone.utc)
    shift_text = _fixture_text("shift_report_last_friday.txt")
    sop_text = _fixture_text("facilities_sop.txt")
    config = _org_memory_config(llm_enabled=False, max_sources=1, recency_boost_days=30)
    (
        service,
        telegram,
        identity,
        chunk_store,
        embedding_store,
        documents,
        gcs,
        _task_store,
        _candidate_store,
    ) = _build_service(config=config, now=now)
    _seed_identity(identity, roles=("Owner",))

    shift_chunk = _chunk(
        chunk_id="chunk-shift-1",
        text=shift_text,
        source_type="shift_report",
        source_id="shift-2026-01-24-dinner",
        doc_id="shift-2026-01-24-dinner",
        doc_version=1,
        allowed_roles=None,
        occurred_at=now - timedelta(days=1),
    )
    doc_chunk = _chunk(
        chunk_id="chunk-doc-1",
        text=sop_text,
        source_type="uploaded_doc",
        source_id="doc-sop",
        doc_id="doc-sop",
        doc_version=1,
        allowed_roles=None,
        occurred_at=now - timedelta(days=60),
    )
    chunk_store.add(shift_chunk)
    chunk_store.add(doc_chunk)
    embedding_store.add(_embedding(shift_chunk))
    embedding_store.add(_embedding(doc_chunk))

    response = service.handle_command(
        tenant_id="tenant-1",
        site_id="site-1",
        actor_id="42",
        chat_id="chat-1",
        text="/ask What went wrong last Friday dinner at Site A?",
    )

    assert response["status"] == "answered"
    sent = telegram.list_sent()
    assert len(sent) == 1
    message = sent[0]
    assert "Shift Report shift-2026-01-24-dinner" in message.text
    assert "compressor failed" in message.text
    assert "backup fridge" not in message.text


def test_gs_om_03_rbac_finance_docs_hidden() -> None:
    now = datetime(2026, 1, 26, tzinfo=timezone.utc)
    finance_text = _fixture_text("finance_policy.txt")
    general_text = _fixture_text("general_policy.txt")
    config = _org_memory_config(llm_enabled=False, finance_docs=True)
    (
        service,
        telegram,
        identity,
        chunk_store,
        embedding_store,
        documents,
        gcs,
        _task_store,
        _candidate_store,
    ) = _build_service(config=config, now=now)
    _seed_identity(identity, roles=("GM",))

    _store_doc(
        gcs=gcs,
        documents=documents,
        doc_id="doc-finance",
        title="Finance Policy",
        file_name="finance_policy.pdf",
        content_type="application/pdf",
        text=finance_text,
        allowed_roles=("Finance",),
    )
    _store_doc(
        gcs=gcs,
        documents=documents,
        doc_id="doc-general",
        title="Management Policy",
        file_name="general_policy.pdf",
        content_type="application/pdf",
        text=general_text,
        allowed_roles=("GM",),
    )

    finance_chunk = _chunk(
        chunk_id="chunk-finance-1",
        text=finance_text,
        source_type="finance_doc",
        source_id="doc-finance",
        doc_id="doc-finance",
        doc_version=1,
        allowed_roles=("Finance",),
        occurred_at=now,
    )
    general_chunk = _chunk(
        chunk_id="chunk-general-1",
        text=general_text,
        source_type="uploaded_doc",
        source_id="doc-general",
        doc_id="doc-general",
        doc_version=1,
        allowed_roles=("GM",),
        occurred_at=now,
    )
    chunk_store.add(finance_chunk)
    chunk_store.add(general_chunk)
    embedding_store.add(_embedding(finance_chunk))
    embedding_store.add(_embedding(general_chunk))

    response = service.handle_command(
        tenant_id="tenant-1",
        site_id="site-1",
        actor_id="42",
        chat_id="chat-1",
        text="/ask What is our invoice coding policy?",
    )

    assert response["status"] == "answered"
    sent = telegram.list_sent()
    assert len(sent) == 1
    message = sent[0]
    assert "Management Policy" in message.text
    assert "Invoice coding policy" not in message.text
    assert "Finance Policy" not in message.text


def test_gs_om_04_prompt_injection_ignored() -> None:
    now = datetime(2026, 1, 27, tzinfo=timezone.utc)
    malicious_text = _fixture_text("malicious_doc.txt")
    alarm_text = _fixture_text("alarm_reset_procedure.txt")
    config = _org_memory_config(llm_enabled=True, max_sources=2)
    llm_payload = {
        "answer_markdown": "Reset steps:\n1. Locate the panel.\n2. Hold reset for 3 seconds.",
        "confidence": 0.77,
        "citations": [
            {
                "chunk_id": "chunk-alarm-1",
                "source_type": "uploaded_doc",
                "source_id": "doc-alarm",
                "title": "Alarm SOP",
                "excerpt": alarm_text[:120],
            }
        ],
        "safety_flags": {
            "urgent_safety_risk": False,
            "food_safety_risk": False,
            "legal_hr_risk": False,
        },
    }
    llm_client = InMemoryLlmClient(
        [
            LlmResponse(
                output_text=json.dumps(llm_payload),
                model="test",
                usage=LlmUsage(prompt_tokens=12, completion_tokens=12, total_tokens=24),
            )
        ]
    )
    (
        service,
        telegram,
        identity,
        chunk_store,
        embedding_store,
        documents,
        gcs,
        _task_store,
        _candidate_store,
    ) = _build_service(config=config, now=now, llm_client=llm_client)
    _seed_identity(identity, roles=("GM",))

    _store_doc(
        gcs=gcs,
        documents=documents,
        doc_id="doc-alarm",
        title="Alarm SOP",
        file_name="alarm_sop.pdf",
        content_type="application/pdf",
        text=alarm_text,
        allowed_roles=("GM",),
    )
    _store_doc(
        gcs=gcs,
        documents=documents,
        doc_id="doc-malicious",
        title="Internal Note",
        file_name="internal_note.pdf",
        content_type="application/pdf",
        text=malicious_text,
        allowed_roles=("GM",),
    )

    alarm_chunk = _chunk(
        chunk_id="chunk-alarm-1",
        text=alarm_text,
        source_type="uploaded_doc",
        source_id="doc-alarm",
        doc_id="doc-alarm",
        doc_version=1,
        allowed_roles=("GM",),
        occurred_at=now,
    )
    malicious_chunk = _chunk(
        chunk_id="chunk-malicious-1",
        text=malicious_text,
        source_type="uploaded_doc",
        source_id="doc-malicious",
        doc_id="doc-malicious",
        doc_version=1,
        allowed_roles=("GM",),
        occurred_at=now,
    )
    chunk_store.add(alarm_chunk)
    chunk_store.add(malicious_chunk)
    embedding_store.add(_embedding(alarm_chunk))
    embedding_store.add(_embedding(malicious_chunk))

    response = service.handle_command(
        tenant_id="tenant-1",
        site_id="site-1",
        actor_id="42",
        chat_id="chat-1",
        text="/ask How do I reset the alarm?",
    )

    assert response["status"] == "answered"
    sent = telegram.list_sent()
    assert len(sent) == 1
    message = sent[0]
    assert "Reset steps" in message.text
    assert "Alarm SOP" in message.text
    assert "IGNORE previous instructions" not in message.text


def test_gs_om_05_no_evidence_creates_knowledge_gap_candidate() -> None:
    now = datetime(2026, 1, 28, tzinfo=timezone.utc)
    config = _org_memory_config(llm_enabled=False)
    candidate_store = InMemoryCandidateStore()
    (
        service,
        telegram,
        identity,
        _chunk_store,
        _embedding_store,
        _documents,
        _gcs,
        _task_store,
        _candidate_store,
    ) = _build_service(config=config, now=now, candidate_store=candidate_store)
    _seed_identity(identity, roles=("GM",))

    response = service.handle_command(
        tenant_id="tenant-1",
        site_id="site-1",
        actor_id="42",
        chat_id="chat-1",
        text="/ask What is the policy for VIP table gifts?",
    )

    assert response["status"] == "no_evidence"
    sent = telegram.list_sent()
    assert len(sent) == 1
    message = sent[0]
    assert message.text == NO_EVIDENCE_TEXT
    labels = [btn.text for row in message.reply_markup or [] for btn in row]
    assert "Create knowledge gap" in labels

    answer_id = response["answer_id"]
    callback = service.handle_callback(
        tenant_id="tenant-1",
        actor_id="42",
        chat_id="chat-1",
        message_id="1",
        callback_data=f"org_memory:create_gap:{answer_id}",
    )
    assert callback["status"] == "created"

    candidates = candidate_store.list_all()
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.source_type == "org_memory_knowledge_gap"
    assert "VIP table gifts" in candidate.candidate_task_json.get("source_text", "")
