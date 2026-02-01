from __future__ import annotations

from datetime import datetime, timezone

from hospo_os.org_memory.chunking import OrgMemoryChunkRecord
from hospo_os.org_memory.embeddings import (
    EmbeddingClock,
    EmbeddingResult,
    InMemoryEmbeddingClient,
    InMemoryOrgMemoryEmbeddingRunStore,
    InMemoryOrgMemoryEmbeddingStore,
    InMemoryOrgMemoryEmbeddingUsageStore,
    OrgMemoryEmbeddingJobRunner,
)


class FakeClock(EmbeddingClock):
    def __init__(self, now: datetime) -> None:
        self._now = now
        self._mono = 0.0
        self._perf = 0.0
        self.slept: list[float] = []

    def now(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        return self._mono

    def perf_counter(self) -> float:
        return self._perf

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self._mono += seconds
        self._perf += seconds


def _config(
    *,
    batch_size: int = 2,
    model: str = "text-embedding-004",
    vector_dim: int = 3,
    max_qps: float = 1.0,
    max_embeddings_per_day: int = 100,
    max_docs_per_day: int = 50,
    hard_stop_on_cap: bool = True,
) -> dict[str, object]:
    return {
        "ingestion": {
            "embedding": {
                "provider": "vertex_ai",
                "model": model,
                "batch_size": batch_size,
                "vector_dim": vector_dim,
                "max_qps": max_qps,
            }
        },
        "cost_controls": {
            "embeddings": {
                "max_embeddings_per_day": max_embeddings_per_day,
                "max_docs_per_day": max_docs_per_day,
                "hard_stop_on_cap": hard_stop_on_cap,
            }
        },
    }


def _chunk(chunk_id: str, *, doc_id: str = "doc-1", chunk_index: int = 0) -> OrgMemoryChunkRecord:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    text = f"text-{chunk_id}"
    return OrgMemoryChunkRecord(
        tenant_id="tenant-1",
        chunk_id=chunk_id,
        doc_id=doc_id,
        doc_version=1,
        source_type="document",
        source_id=None,
        site_id=None,
        occurred_at=None,
        chunk_index=chunk_index,
        char_start=0,
        char_end=len(text),
        text_excerpt=text,
        text_hash=f"hash-{chunk_id}",
        language=None,
        tags=None,
        site_scope=None,
        allowed_roles=None,
        created_at=now,
    )


def test_org_memory_embedding_batches_respect_qps_and_log_counts() -> None:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    config = _config(batch_size=2, max_qps=1.0)
    chunks = [_chunk("chunk-1"), _chunk("chunk-2"), _chunk("chunk-3")]
    embedding_store = InMemoryOrgMemoryEmbeddingStore()
    usage_store = InMemoryOrgMemoryEmbeddingUsageStore()
    run_store = InMemoryOrgMemoryEmbeddingRunStore()
    client = InMemoryEmbeddingClient(default_model="text-embedding-004", default_vector_dim=3)
    clock = FakeClock(now)
    runner = OrgMemoryEmbeddingJobRunner(
        embedding_client=client,
        embedding_store=embedding_store,
        usage_store=usage_store,
        run_store=run_store,
        clock=clock,
    )

    result = runner.run(
        chunks=chunks,
        tenant_id="tenant-1",
        site_id=None,
        config=config,
        now=now,
    )

    assert result.total_chunks == 3
    assert result.success_count == 3
    assert result.failure_count == 0
    assert result.batch_count == 2
    assert len(client.requests) == 2
    assert [len(request) for request in client.requests] == [2, 1]
    assert len(clock.slept) == 1
    assert clock.slept[0] >= 1.0

    records = embedding_store.list_all()
    assert len(records) == 3
    assert all(record.status == "ready" for record in records)
    assert all(record.embedding_model == "text-embedding-004" for record in records)
    assert all(record.vector_dim == 3 for record in records)

    runs = run_store.list_all()
    assert len(runs) == 1
    run_log = runs[0]
    assert run_log.total_chunks == 3
    assert run_log.success_count == 3
    assert run_log.failure_count == 0
    assert run_log.batch_count == 2
    assert run_log.latency_ms >= 0
    assert run_log.failure_messages == ()


def test_org_memory_embedding_runner_hard_stop_on_caps() -> None:
    now = datetime(2026, 1, 2, tzinfo=timezone.utc)
    config = _config(batch_size=2, max_embeddings_per_day=2, hard_stop_on_cap=True)
    chunks = [
        _chunk("chunk-1"),
        _chunk("chunk-2"),
        _chunk("chunk-3"),
        _chunk("chunk-4"),
    ]
    embedding_store = InMemoryOrgMemoryEmbeddingStore()
    usage_store = InMemoryOrgMemoryEmbeddingUsageStore()
    run_store = InMemoryOrgMemoryEmbeddingRunStore()
    client = InMemoryEmbeddingClient(default_model="text-embedding-004", default_vector_dim=3)
    runner = OrgMemoryEmbeddingJobRunner(
        embedding_client=client,
        embedding_store=embedding_store,
        usage_store=usage_store,
        run_store=run_store,
    )

    result = runner.run(
        chunks=chunks,
        tenant_id="tenant-1",
        site_id=None,
        config=config,
        now=now,
    )

    assert result.success_count == 2
    assert result.skipped_count == 2
    assert result.cap_stop_reason == "embeddings_per_day_cap"
    assert result.hard_stop_engaged is True

    records = embedding_store.list_all()
    assert {record.chunk_id for record in records} == {"chunk-1", "chunk-2"}

    usage = usage_store.get("tenant-1", now.date(), None)
    assert usage is not None
    assert usage.embeddings_count == 2
    assert usage.errors_count == 0
    assert usage.cap_stop_reason == "embeddings_per_day_cap"
    assert usage.hard_stop_engaged is True

    run_log = run_store.list_all()[0]
    assert run_log.cap_stop_reason == "embeddings_per_day_cap"
    assert run_log.hard_stop_engaged is True


def test_org_memory_embedding_runner_records_validation_failures() -> None:
    now = datetime(2026, 1, 3, tzinfo=timezone.utc)
    config = _config(model="expected-model", vector_dim=3, batch_size=2)
    chunks = [_chunk("chunk-1"), _chunk("chunk-2")]
    response = EmbeddingResult(
        vectors=[[0.0, 1.0, 2.0], [0.0, 1.0, 2.0]],
        model="unexpected-model",
        vector_dim=3,
    )
    client = InMemoryEmbeddingClient(responses=[response])
    embedding_store = InMemoryOrgMemoryEmbeddingStore()
    usage_store = InMemoryOrgMemoryEmbeddingUsageStore()
    run_store = InMemoryOrgMemoryEmbeddingRunStore()
    runner = OrgMemoryEmbeddingJobRunner(
        embedding_client=client,
        embedding_store=embedding_store,
        usage_store=usage_store,
        run_store=run_store,
    )

    result = runner.run(
        chunks=chunks,
        tenant_id="tenant-1",
        site_id=None,
        config=config,
        now=now,
    )

    assert result.success_count == 0
    assert result.failure_count == 2

    records = embedding_store.list_all()
    assert len(records) == 2
    assert all(record.status == "failed" for record in records)
    assert all(
        record.error_message == "Embedding model mismatch: expected expected-model"
        for record in records
    )

    run_log = run_store.list_all()[0]
    assert run_log.failure_messages == ("Embedding model mismatch: expected expected-model",)

    usage = usage_store.get("tenant-1", now.date(), None)
    assert usage is not None
    assert usage.embeddings_count == 2
    assert usage.errors_count == 2


def test_org_memory_embedding_runner_handles_vector_count_mismatch() -> None:
    now = datetime(2026, 1, 4, tzinfo=timezone.utc)
    config = _config(batch_size=3, vector_dim=3)
    chunks = [_chunk("chunk-1"), _chunk("chunk-2"), _chunk("chunk-3")]
    response = EmbeddingResult(
        vectors=[[0.0, 1.0, 2.0]],
        model="text-embedding-004",
        vector_dim=3,
    )
    client = InMemoryEmbeddingClient(responses=[response])
    embedding_store = InMemoryOrgMemoryEmbeddingStore()
    usage_store = InMemoryOrgMemoryEmbeddingUsageStore()
    run_store = InMemoryOrgMemoryEmbeddingRunStore()
    runner = OrgMemoryEmbeddingJobRunner(
        embedding_client=client,
        embedding_store=embedding_store,
        usage_store=usage_store,
        run_store=run_store,
    )

    result = runner.run(
        chunks=chunks,
        tenant_id="tenant-1",
        site_id=None,
        config=config,
        now=now,
    )

    assert result.success_count == 0
    assert result.failure_count == 3

    records = embedding_store.list_all()
    assert len(records) == 3
    assert all(record.status == "failed" for record in records)
    assert all(
        record.error_message == "Embedding response vector count mismatch" for record in records
    )

    run_log = run_store.list_all()[0]
    assert run_log.failure_messages == ("Embedding response vector count mismatch",)
