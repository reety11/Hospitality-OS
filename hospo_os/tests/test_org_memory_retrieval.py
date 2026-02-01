from __future__ import annotations

from datetime import datetime, timedelta, timezone

from hospo_os.auth.rbac import UserContext
from hospo_os.org_memory.chunking import InMemoryOrgMemoryChunkStore, OrgMemoryChunkRecord
from hospo_os.org_memory.embeddings import (
    EmbeddingResult,
    InMemoryEmbeddingClient,
    InMemoryOrgMemoryEmbeddingStore,
    OrgMemoryEmbeddingRecord,
)
from hospo_os.org_memory.retrieval import (
    InMemoryOrgMemoryRetrievalLogStore,
    OrgMemoryRetrievalFilters,
    OrgMemoryRetrievalService,
)


def _chunk(
    chunk_id: str,
    *,
    source_type: str = "uploaded_doc",
    site_scope: tuple[str, ...] | None = None,
    site_id: str | None = None,
    allowed_roles: tuple[str, ...] | None = None,
    occurred_at: datetime | None = None,
) -> OrgMemoryChunkRecord:
    now = datetime(2026, 1, 10, tzinfo=timezone.utc)
    text = f"chunk-{chunk_id}"
    return OrgMemoryChunkRecord(
        tenant_id="tenant-1",
        chunk_id=chunk_id,
        doc_id="doc-1",
        doc_version=1,
        source_type=source_type,
        source_id="source-1",
        site_id=site_id,
        occurred_at=occurred_at,
        chunk_index=0,
        char_start=0,
        char_end=len(text),
        text_excerpt=text,
        text_hash=f"hash-{chunk_id}",
        language=None,
        tags=None,
        site_scope=site_scope,
        allowed_roles=allowed_roles,
        created_at=now,
    )


def _embedding(chunk: OrgMemoryChunkRecord, vector: list[float]) -> OrgMemoryEmbeddingRecord:
    now = datetime(2026, 1, 10, tzinfo=timezone.utc)
    return OrgMemoryEmbeddingRecord(
        tenant_id=chunk.tenant_id,
        chunk_id=chunk.chunk_id,
        embedding_model="test-model",
        vector=tuple(vector),
        vector_dim=len(vector),
        doc_id=chunk.doc_id,
        doc_version=chunk.doc_version,
        source_type=chunk.source_type,
        source_id=chunk.source_id,
        site_id=chunk.site_id,
        status="ready",
        error_message=None,
        created_at=now,
    )


def _config(**overrides: object) -> dict[str, object]:
    base = {
        "retrieval": {
            "vector_store": "bigquery_vector",
            "top_k": 3,
            "min_similarity": 0.5,
            "max_sources": 3,
            "recency_boost_days": 30,
            "prefer_site_docs_over_tenant_docs": True,
        },
        "sources": {
            "uploaded_docs": True,
            "shift_reports": True,
            "weekly_reviews": True,
            "tasks": True,
        },
    }
    base.update(overrides)
    return base


def test_org_memory_retrieval_filters_rbac_and_logs() -> None:
    chunk_store = InMemoryOrgMemoryChunkStore()
    embedding_store = InMemoryOrgMemoryEmbeddingStore()
    log_store = InMemoryOrgMemoryRetrievalLogStore()
    client = InMemoryEmbeddingClient(
        responses=[EmbeddingResult(vectors=[[1.0, 0.0, 0.0]], model="test-model", vector_dim=3)]
    )
    service = OrgMemoryRetrievalService(
        embedding_client=client,
        embedding_store=embedding_store,
        chunk_store=chunk_store,
        retrieval_log_store=log_store,
    )

    allowed = _chunk("allowed", site_scope=("site-1",), allowed_roles=("GM",))
    blocked_role = _chunk("blocked-role", site_scope=("site-1",), allowed_roles=("Owner",))
    blocked_site = _chunk("blocked-site", site_scope=("site-2",), allowed_roles=None)

    for chunk in (allowed, blocked_role, blocked_site):
        chunk_store.add(chunk)
        embedding_store.add(_embedding(chunk, [1.0, 0.0, 0.0]))

    user = UserContext(
        tenant_id="tenant-1",
        user_id="user-1",
        roles=("GM",),
        site_ids=("site-1",),
        active=True,
    )

    result = service.retrieve(
        tenant_id="tenant-1",
        user=user,
        query_text="leak procedure",
        filters=OrgMemoryRetrievalFilters(site_id="site-1"),
        config=_config(),
        now=datetime(2026, 1, 10, tzinfo=timezone.utc),
    )

    assert len(result.results) == 1
    assert result.results[0].chunk.chunk_id == "allowed"

    logs = log_store.list_all()
    assert len(logs) == 1
    assert logs[0].chunk_id == "allowed"
    assert logs[0].score >= logs[0].similarity


def test_org_memory_retrieval_applies_site_and_recency_boost() -> None:
    now = datetime(2026, 1, 10, tzinfo=timezone.utc)
    chunk_store = InMemoryOrgMemoryChunkStore()
    embedding_store = InMemoryOrgMemoryEmbeddingStore()
    client = InMemoryEmbeddingClient(
        responses=[EmbeddingResult(vectors=[[1.0, 0.0, 0.0]], model="test-model", vector_dim=3)]
    )
    service = OrgMemoryRetrievalService(
        embedding_client=client,
        embedding_store=embedding_store,
        chunk_store=chunk_store,
    )

    recent = _chunk(
        "recent",
        source_type="shift_report",
        site_id="site-1",
        occurred_at=now - timedelta(days=2),
    )
    older = _chunk(
        "older",
        source_type="shift_report",
        site_id="site-1",
        occurred_at=now - timedelta(days=40),
    )
    global_doc = _chunk("global", source_type="uploaded_doc", site_scope=None, site_id=None)

    for chunk in (recent, older, global_doc):
        chunk_store.add(chunk)
        embedding_store.add(_embedding(chunk, [1.0, 0.0, 0.0]))

    user = UserContext(
        tenant_id="tenant-1",
        user_id="user-1",
        roles=("GM",),
        site_ids=("site-1",),
        active=True,
    )

    result = service.retrieve(
        tenant_id="tenant-1",
        user=user,
        query_text="how was service",
        filters=OrgMemoryRetrievalFilters(site_id="site-1"),
        config=_config(),
        now=now,
    )

    chunk_ids = [item.chunk.chunk_id for item in result.results]
    assert chunk_ids[:3] == ["recent", "older", "global"]


def test_org_memory_retrieval_structured_filters() -> None:
    now = datetime(2026, 1, 10, tzinfo=timezone.utc)
    chunk_store = InMemoryOrgMemoryChunkStore()
    embedding_store = InMemoryOrgMemoryEmbeddingStore()
    client = InMemoryEmbeddingClient(
        responses=[EmbeddingResult(vectors=[[0.5, 0.5, 0.0]], model="test-model", vector_dim=3)]
    )
    service = OrgMemoryRetrievalService(
        embedding_client=client,
        embedding_store=embedding_store,
        chunk_store=chunk_store,
    )

    in_range_task = _chunk(
        "task-1",
        source_type="task",
        site_id="site-1",
        occurred_at=now - timedelta(days=3),
    )
    out_of_range = _chunk(
        "task-2",
        source_type="task",
        site_id="site-1",
        occurred_at=now - timedelta(days=40),
    )
    other_source = _chunk(
        "shift-1",
        source_type="shift_report",
        site_id="site-1",
        occurred_at=now - timedelta(days=2),
    )

    for chunk in (in_range_task, out_of_range, other_source):
        chunk_store.add(chunk)
        embedding_store.add(_embedding(chunk, [0.5, 0.5, 0.0]))

    user = UserContext(
        tenant_id="tenant-1",
        user_id="user-1",
        roles=("GM",),
        site_ids=("site-1",),
        active=True,
    )

    result = service.retrieve(
        tenant_id="tenant-1",
        user=user,
        query_text="maintenance",
        filters=OrgMemoryRetrievalFilters(
            site_id="site-1",
            source_types=("TASK",),
            start_at=now - timedelta(days=10),
            end_at=now,
        ),
        config=_config(),
        now=now,
    )

    assert [item.chunk.chunk_id for item in result.results] == ["task-1"]
