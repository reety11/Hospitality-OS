from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Mapping, Sequence
from uuid import uuid4

from hospo_os.org_memory.chunking import OrgMemoryChunkRecord


class EmbeddingClientError(RuntimeError):
    pass


@dataclass(frozen=True)
class EmbeddingResult:
    vectors: list[list[float]]
    model: str
    vector_dim: int


class EmbeddingClient:
    def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        raise NotImplementedError


class InMemoryEmbeddingClient(EmbeddingClient):
    def __init__(
        self,
        responses: list[EmbeddingResult] | None = None,
        *,
        default_model: str = "test-embedding",
        default_vector_dim: int = 3,
    ) -> None:
        self._responses = list(responses) if responses else []
        self._default_model = default_model
        self._default_vector_dim = default_vector_dim
        self.requests: list[list[str]] = []

    def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        self.requests.append(list(texts))
        if self._responses:
            return self._responses.pop(0)
        vectors = [[float(index) for index in range(self._default_vector_dim)] for _ in texts]
        return EmbeddingResult(
            vectors=vectors,
            model=self._default_model,
            vector_dim=self._default_vector_dim,
        )


@dataclass(frozen=True)
class EmbeddingSettings:
    provider: str
    model: str
    batch_size: int
    vector_dim: int
    max_qps: float

    @classmethod
    def from_config(cls, config: Mapping[str, object]) -> "EmbeddingSettings":
        ingestion = config.get("ingestion", {})
        if isinstance(ingestion, Mapping):
            embedding = ingestion.get("embedding", {})
        else:
            embedding = {}
        if not isinstance(embedding, Mapping):
            raise ValueError("Missing ingestion.embedding configuration")
        try:
            provider = str(embedding["provider"])
            model = str(embedding["model"])
            batch_size = int(embedding["batch_size"])
            vector_dim = int(embedding["vector_dim"])
        except KeyError as exc:
            raise ValueError("Missing ingestion.embedding configuration") from exc
        max_qps = float(embedding.get("max_qps", 5.0))
        if batch_size <= 0:
            raise ValueError("embedding batch_size must be positive")
        if vector_dim <= 0:
            raise ValueError("embedding vector_dim must be positive")
        if max_qps <= 0:
            raise ValueError("embedding max_qps must be positive")
        return cls(
            provider=provider,
            model=model,
            batch_size=batch_size,
            vector_dim=vector_dim,
            max_qps=max_qps,
        )


@dataclass(frozen=True)
class EmbeddingCostControls:
    max_embeddings_per_day: int
    max_docs_per_day: int
    hard_stop_on_cap: bool

    @classmethod
    def from_config(cls, config: Mapping[str, object]) -> "EmbeddingCostControls":
        cost_controls = config.get("cost_controls", {})
        if isinstance(cost_controls, Mapping):
            embeddings = cost_controls.get("embeddings", {})
        else:
            embeddings = {}
        if not isinstance(embeddings, Mapping):
            raise ValueError("Missing cost_controls.embeddings configuration")
        try:
            max_embeddings = int(embeddings["max_embeddings_per_day"])
            max_docs = int(embeddings["max_docs_per_day"])
        except KeyError as exc:
            raise ValueError("Missing cost_controls.embeddings configuration") from exc
        hard_stop = bool(embeddings.get("hard_stop_on_cap", True))
        return cls(
            max_embeddings_per_day=max(0, max_embeddings),
            max_docs_per_day=max(0, max_docs),
            hard_stop_on_cap=hard_stop,
        )


@dataclass(frozen=True)
class OrgMemoryEmbeddingRecord:
    tenant_id: str
    chunk_id: str
    embedding_model: str
    vector: tuple[float, ...] | None
    vector_dim: int
    doc_id: str
    doc_version: int
    source_type: str
    source_id: str | None
    site_id: str | None
    status: str
    error_message: str | None
    created_at: datetime


class OrgMemoryEmbeddingStore:
    def add(self, record: OrgMemoryEmbeddingRecord) -> OrgMemoryEmbeddingRecord:
        raise NotImplementedError

    def has_embedding(self, tenant_id: str, chunk_id: str, model: str) -> bool:
        raise NotImplementedError

    def list_by_tenant(
        self, tenant_id: str, model: str | None = None
    ) -> list[OrgMemoryEmbeddingRecord]:
        raise NotImplementedError

    def list_for_doc(
        self, tenant_id: str, doc_id: str, doc_version: int, model: str
    ) -> list[OrgMemoryEmbeddingRecord]:
        raise NotImplementedError


class InMemoryOrgMemoryEmbeddingStore(OrgMemoryEmbeddingStore):
    def __init__(self) -> None:
        self._records: dict[tuple[str, str, str], OrgMemoryEmbeddingRecord] = {}

    def add(self, record: OrgMemoryEmbeddingRecord) -> OrgMemoryEmbeddingRecord:
        key = (record.tenant_id, record.chunk_id, record.embedding_model)
        if key in self._records:
            raise ValueError("Embedding already exists")
        if record.status == "ready":
            if record.vector is None:
                raise ValueError("Embedding vector is required for ready status")
            if len(record.vector) != record.vector_dim:
                raise ValueError("Embedding vector_dim does not match vector length")
        self._records[key] = record
        return record

    def has_embedding(self, tenant_id: str, chunk_id: str, model: str) -> bool:
        return (tenant_id, chunk_id, model) in self._records

    def list_by_tenant(
        self, tenant_id: str, model: str | None = None
    ) -> list[OrgMemoryEmbeddingRecord]:
        return [
            record
            for record in self._records.values()
            if record.tenant_id == tenant_id and (model is None or record.embedding_model == model)
        ]

    def list_for_doc(
        self, tenant_id: str, doc_id: str, doc_version: int, model: str
    ) -> list[OrgMemoryEmbeddingRecord]:
        return [
            record
            for record in self._records.values()
            if record.tenant_id == tenant_id
            and record.doc_id == doc_id
            and record.doc_version == doc_version
            and record.embedding_model == model
        ]

    def list_all(self) -> list[OrgMemoryEmbeddingRecord]:
        return list(self._records.values())


@dataclass(frozen=True)
class OrgMemoryEmbeddingUsage:
    tenant_id: str
    day: date
    site_id: str | None
    embeddings_count: int
    embedded_doc_ids: tuple[str, ...]
    errors_count: int
    cap_stop_reason: str | None
    hard_stop_engaged: bool
    created_at: datetime
    updated_at: datetime


class OrgMemoryEmbeddingUsageStore:
    def get(self, tenant_id: str, day: date, site_id: str | None) -> OrgMemoryEmbeddingUsage | None:
        raise NotImplementedError

    def upsert(self, record: OrgMemoryEmbeddingUsage) -> OrgMemoryEmbeddingUsage:
        raise NotImplementedError


class InMemoryOrgMemoryEmbeddingUsageStore(OrgMemoryEmbeddingUsageStore):
    def __init__(self) -> None:
        self._records: dict[tuple[str, date, str | None], OrgMemoryEmbeddingUsage] = {}

    def get(self, tenant_id: str, day: date, site_id: str | None) -> OrgMemoryEmbeddingUsage | None:
        return self._records.get((tenant_id, day, site_id))

    def upsert(self, record: OrgMemoryEmbeddingUsage) -> OrgMemoryEmbeddingUsage:
        key = (record.tenant_id, record.day, record.site_id)
        self._records[key] = record
        return record


@dataclass(frozen=True)
class EmbeddingBatchStats:
    batch_index: int
    chunk_count: int
    success_count: int
    failure_count: int
    latency_ms: int
    error_message: str | None


@dataclass(frozen=True)
class OrgMemoryEmbeddingRunLog:
    tenant_id: str
    site_id: str | None
    run_id: str
    embedding_model: str
    vector_dim: int
    started_at: datetime
    ended_at: datetime
    total_chunks: int
    success_count: int
    failure_count: int
    skipped_count: int
    batch_count: int
    latency_ms: int
    cap_stop_reason: str | None
    hard_stop_engaged: bool
    failure_messages: tuple[str, ...]
    batch_stats: tuple[EmbeddingBatchStats, ...]


class OrgMemoryEmbeddingRunStore:
    def record(self, entry: OrgMemoryEmbeddingRunLog) -> None:
        raise NotImplementedError

    def list_all(self) -> list[OrgMemoryEmbeddingRunLog]:
        raise NotImplementedError


class InMemoryOrgMemoryEmbeddingRunStore(OrgMemoryEmbeddingRunStore):
    def __init__(self) -> None:
        self._entries: list[OrgMemoryEmbeddingRunLog] = []

    def record(self, entry: OrgMemoryEmbeddingRunLog) -> None:
        self._entries.append(entry)

    def list_all(self) -> list[OrgMemoryEmbeddingRunLog]:
        return list(self._entries)


@dataclass(frozen=True)
class EmbeddingJobResult:
    run_id: str
    total_chunks: int
    success_count: int
    failure_count: int
    skipped_count: int
    batch_count: int
    cap_stop_reason: str | None
    hard_stop_engaged: bool
    latency_ms: int


class EmbeddingClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def monotonic(self) -> float:
        return time.monotonic()

    def perf_counter(self) -> float:
        return time.perf_counter()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


class RateLimiter:
    def __init__(self, max_qps: float, clock: EmbeddingClock) -> None:
        self._min_interval = 1.0 / max_qps
        self._clock = clock
        self._last_call_at: float | None = None

    def wait(self) -> None:
        if self._last_call_at is None:
            self._last_call_at = self._clock.monotonic()
            return
        now = self._clock.monotonic()
        elapsed = now - self._last_call_at
        remaining = self._min_interval - elapsed
        if remaining > 0:
            self._clock.sleep(remaining)
            now = self._clock.monotonic()
        self._last_call_at = now


class OrgMemoryEmbeddingJobRunner:
    def __init__(
        self,
        *,
        embedding_client: EmbeddingClient,
        embedding_store: OrgMemoryEmbeddingStore,
        usage_store: OrgMemoryEmbeddingUsageStore,
        run_store: OrgMemoryEmbeddingRunStore | None = None,
        clock: EmbeddingClock | None = None,
    ) -> None:
        self._embedding_client = embedding_client
        self._embedding_store = embedding_store
        self._usage_store = usage_store
        self._run_store = run_store or InMemoryOrgMemoryEmbeddingRunStore()
        self._clock = clock or EmbeddingClock()

    def run(
        self,
        *,
        chunks: Sequence[OrgMemoryChunkRecord],
        tenant_id: str,
        site_id: str | None,
        config: Mapping[str, object],
        now: datetime | None = None,
    ) -> EmbeddingJobResult:
        settings = EmbeddingSettings.from_config(config)
        cost_controls = EmbeddingCostControls.from_config(config)
        run_id = uuid4().hex
        started_at = now or self._clock.now()
        start_perf = self._clock.perf_counter()
        day = started_at.date()
        usage = self._usage_store.get(tenant_id, day, site_id)
        if usage is None:
            usage = OrgMemoryEmbeddingUsage(
                tenant_id=tenant_id,
                day=day,
                site_id=site_id,
                embeddings_count=0,
                embedded_doc_ids=(),
                errors_count=0,
                cap_stop_reason=None,
                hard_stop_engaged=False,
                created_at=started_at,
                updated_at=started_at,
            )
        embedded_doc_ids = set(usage.embedded_doc_ids)
        success_count = 0
        failure_count = 0
        skipped_count = 0
        cap_stop_reason: str | None = None
        hard_stop_engaged = False
        failure_messages: set[str] = set()
        batch_stats: list[EmbeddingBatchStats] = []
        batch_index = 0
        rate_limiter = RateLimiter(settings.max_qps, self._clock)

        pending_chunks = [
            chunk
            for chunk in chunks
            if not self._embedding_store.has_embedding(tenant_id, chunk.chunk_id, settings.model)
        ]
        current_batch: list[OrgMemoryChunkRecord] = []
        stop_after_batch = False

        def flush_batch() -> None:
            nonlocal batch_index, success_count, failure_count, failure_messages
            if not current_batch:
                return
            rate_limiter.wait()
            batch_index += 1
            batch_start = self._clock.perf_counter()
            error_message: str | None = None
            success_in_batch = 0
            failure_in_batch = 0
            try:
                response = self._embedding_client.embed(
                    [chunk.text_excerpt for chunk in current_batch]
                )
            except EmbeddingClientError as exc:
                error_message = str(exc)
                for chunk in current_batch:
                    self._embedding_store.add(
                        OrgMemoryEmbeddingRecord(
                            tenant_id=tenant_id,
                            chunk_id=chunk.chunk_id,
                            embedding_model=settings.model,
                            vector=None,
                            vector_dim=settings.vector_dim,
                            doc_id=chunk.doc_id,
                            doc_version=chunk.doc_version,
                            source_type=chunk.source_type,
                            source_id=chunk.source_id,
                            site_id=chunk.site_id,
                            status="failed",
                            error_message=error_message,
                            created_at=started_at,
                        )
                    )
                failure_in_batch = len(current_batch)
            else:
                error_message = _validate_embedding_response(
                    response,
                    settings,
                    expected_count=len(current_batch),
                )
                if error_message is not None:
                    for chunk in current_batch:
                        self._embedding_store.add(
                            OrgMemoryEmbeddingRecord(
                                tenant_id=tenant_id,
                                chunk_id=chunk.chunk_id,
                                embedding_model=settings.model,
                                vector=None,
                                vector_dim=settings.vector_dim,
                                doc_id=chunk.doc_id,
                                doc_version=chunk.doc_version,
                                source_type=chunk.source_type,
                                source_id=chunk.source_id,
                                site_id=chunk.site_id,
                                status="failed",
                                error_message=error_message,
                                created_at=started_at,
                            )
                        )
                    failure_in_batch = len(current_batch)
                else:
                    for chunk, vector in zip(current_batch, response.vectors):
                        if len(vector) != settings.vector_dim:
                            failure_in_batch += 1
                            error_message = "Embedding vector_dim mismatch"
                            self._embedding_store.add(
                                OrgMemoryEmbeddingRecord(
                                    tenant_id=tenant_id,
                                    chunk_id=chunk.chunk_id,
                                    embedding_model=settings.model,
                                    vector=None,
                                    vector_dim=settings.vector_dim,
                                    doc_id=chunk.doc_id,
                                    doc_version=chunk.doc_version,
                                    source_type=chunk.source_type,
                                    source_id=chunk.source_id,
                                    site_id=chunk.site_id,
                                    status="failed",
                                    error_message=error_message,
                                    created_at=started_at,
                                )
                            )
                        else:
                            success_in_batch += 1
                            self._embedding_store.add(
                                OrgMemoryEmbeddingRecord(
                                    tenant_id=tenant_id,
                                    chunk_id=chunk.chunk_id,
                                    embedding_model=settings.model,
                                    vector=tuple(vector),
                                    vector_dim=settings.vector_dim,
                                    doc_id=chunk.doc_id,
                                    doc_version=chunk.doc_version,
                                    source_type=chunk.source_type,
                                    source_id=chunk.source_id,
                                    site_id=chunk.site_id,
                                    status="ready",
                                    error_message=None,
                                    created_at=started_at,
                                )
                            )
                    failure_in_batch += len(current_batch) - success_in_batch
            batch_end = self._clock.perf_counter()
            if error_message:
                failure_messages.add(error_message)
            success_count += success_in_batch
            failure_count += failure_in_batch
            batch_stats.append(
                EmbeddingBatchStats(
                    batch_index=batch_index,
                    chunk_count=len(current_batch),
                    success_count=success_in_batch,
                    failure_count=failure_in_batch,
                    latency_ms=int((batch_end - batch_start) * 1000),
                    error_message=error_message,
                )
            )
            current_batch.clear()

        for chunk in pending_chunks:
            if stop_after_batch:
                skipped_count += 1
                continue
            embeddings_so_far = usage.embeddings_count + success_count + failure_count
            projected_embeddings = embeddings_so_far + len(current_batch)
            if projected_embeddings >= cost_controls.max_embeddings_per_day:
                if cap_stop_reason is None:
                    cap_stop_reason = "embeddings_per_day_cap"
                if cost_controls.hard_stop_on_cap:
                    hard_stop_engaged = True
                    stop_after_batch = True
                    skipped_count += 1
                    continue
                skipped_count += 1
                continue
            if chunk.doc_id not in embedded_doc_ids:
                if len(embedded_doc_ids) >= cost_controls.max_docs_per_day:
                    if cap_stop_reason is None:
                        cap_stop_reason = "docs_per_day_cap"
                    if cost_controls.hard_stop_on_cap:
                        hard_stop_engaged = True
                        stop_after_batch = True
                        skipped_count += 1
                        continue
                    skipped_count += 1
                    continue
                embedded_doc_ids.add(chunk.doc_id)
            current_batch.append(chunk)
            if len(current_batch) >= settings.batch_size:
                flush_batch()
                if stop_after_batch:
                    break

        if current_batch:
            flush_batch()

        if stop_after_batch:
            remaining = len(pending_chunks) - (success_count + failure_count + skipped_count)
            if remaining > 0:
                skipped_count += remaining

        ended_at = self._clock.now()
        latency_ms = int((self._clock.perf_counter() - start_perf) * 1000)
        updated_usage = OrgMemoryEmbeddingUsage(
            tenant_id=tenant_id,
            day=day,
            site_id=site_id,
            embeddings_count=usage.embeddings_count + success_count + failure_count,
            embedded_doc_ids=tuple(sorted(embedded_doc_ids)),
            errors_count=usage.errors_count + failure_count,
            cap_stop_reason=cap_stop_reason,
            hard_stop_engaged=hard_stop_engaged,
            created_at=usage.created_at,
            updated_at=ended_at,
        )
        self._usage_store.upsert(updated_usage)

        log_entry = OrgMemoryEmbeddingRunLog(
            tenant_id=tenant_id,
            site_id=site_id,
            run_id=run_id,
            embedding_model=settings.model,
            vector_dim=settings.vector_dim,
            started_at=started_at,
            ended_at=ended_at,
            total_chunks=len(pending_chunks),
            success_count=success_count,
            failure_count=failure_count,
            skipped_count=skipped_count,
            batch_count=batch_index,
            latency_ms=latency_ms,
            cap_stop_reason=cap_stop_reason,
            hard_stop_engaged=hard_stop_engaged,
            failure_messages=tuple(sorted(failure_messages)),
            batch_stats=tuple(batch_stats),
        )
        self._run_store.record(log_entry)

        return EmbeddingJobResult(
            run_id=run_id,
            total_chunks=len(pending_chunks),
            success_count=success_count,
            failure_count=failure_count,
            skipped_count=skipped_count,
            batch_count=batch_index,
            cap_stop_reason=cap_stop_reason,
            hard_stop_engaged=hard_stop_engaged,
            latency_ms=latency_ms,
        )


def _validate_embedding_response(
    response: EmbeddingResult,
    settings: EmbeddingSettings,
    expected_count: int,
) -> str | None:
    if response.model != settings.model:
        return f"Embedding model mismatch: expected {settings.model}"
    if response.vector_dim != settings.vector_dim:
        return f"Embedding vector_dim mismatch: expected {settings.vector_dim}"
    if len(response.vectors) == 0:
        return "Embedding response missing vectors"
    if len(response.vectors) != expected_count:
        return "Embedding response vector count mismatch"
    return None
