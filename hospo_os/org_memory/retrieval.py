from __future__ import annotations

import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Mapping, Sequence
from uuid import uuid4

from hospo_os.auth.rbac import UserContext, normalize_role
from hospo_os.org_memory.chunking import OrgMemoryChunkRecord, OrgMemoryChunkStore
from hospo_os.org_memory.embeddings import EmbeddingClient, EmbeddingResult, OrgMemoryEmbeddingStore

_SITE_PREFERENCE_BOOST = 0.05
_RECENCY_BOOST_WEIGHT = 0.1
_OPERATIONAL_SOURCE_TYPES = {
    "shift_report",
    "weekly_review",
    "task",
    "forecast",
}
_SOURCE_TYPE_MAP = {
    "uploaded_docs": "uploaded_doc",
    "shift_reports": "shift_report",
    "weekly_reviews": "weekly_review",
    "tasks": "task",
    "forecasts": "forecast",
    "finance_docs": "finance_doc",
}


@dataclass(frozen=True)
class OrgMemoryRetrievalFilters:
    site_id: str | None = None
    source_types: tuple[str, ...] | None = None
    start_at: datetime | None = None
    end_at: datetime | None = None

    def normalized_source_types(self) -> tuple[str, ...] | None:
        if not self.source_types:
            return None
        return tuple(source.strip().lower() for source in self.source_types if source.strip())


@dataclass(frozen=True)
class RetrievalSettings:
    top_k: int
    min_similarity: float
    max_sources: int
    recency_boost_days: int
    prefer_site_docs_over_tenant_docs: bool

    @classmethod
    def from_config(cls, config: Mapping[str, object]) -> "RetrievalSettings":
        retrieval = config.get("retrieval", {})
        if not isinstance(retrieval, Mapping):
            raise ValueError("Missing retrieval configuration")
        return cls(
            top_k=int(retrieval["top_k"]),
            min_similarity=float(retrieval["min_similarity"]),
            max_sources=int(retrieval["max_sources"]),
            recency_boost_days=int(retrieval["recency_boost_days"]),
            prefer_site_docs_over_tenant_docs=bool(
                retrieval.get("prefer_site_docs_over_tenant_docs", True)
            ),
        )


@dataclass(frozen=True)
class OrgMemoryRetrievedChunk:
    chunk: OrgMemoryChunkRecord
    similarity: float
    score: float
    embedding_model: str


@dataclass(frozen=True)
class OrgMemoryRetrievalLogEntry:
    tenant_id: str
    retrieval_id: str
    user_id: str
    query_text: str
    chunk_id: str
    similarity: float
    score: float
    rank: int
    created_at: datetime


class OrgMemoryRetrievalLogStore:
    def record(self, entry: OrgMemoryRetrievalLogEntry) -> None:
        raise NotImplementedError

    def list_all(self) -> list[OrgMemoryRetrievalLogEntry]:
        raise NotImplementedError


class InMemoryOrgMemoryRetrievalLogStore(OrgMemoryRetrievalLogStore):
    def __init__(self) -> None:
        self._entries: list[OrgMemoryRetrievalLogEntry] = []

    def record(self, entry: OrgMemoryRetrievalLogEntry) -> None:
        self._entries.append(entry)

    def list_all(self) -> list[OrgMemoryRetrievalLogEntry]:
        return list(self._entries)


class RetrievalClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def perf_counter(self) -> float:
        return time.perf_counter()


@dataclass(frozen=True)
class OrgMemoryRetrievalResult:
    retrieval_id: str
    results: tuple[OrgMemoryRetrievedChunk, ...]
    latency_ms: int


class OrgMemoryRetrievalService:
    def __init__(
        self,
        *,
        embedding_client: EmbeddingClient,
        embedding_store: OrgMemoryEmbeddingStore,
        chunk_store: OrgMemoryChunkStore,
        retrieval_log_store: OrgMemoryRetrievalLogStore | None = None,
        clock: RetrievalClock | None = None,
    ) -> None:
        self._embedding_client = embedding_client
        self._embedding_store = embedding_store
        self._chunk_store = chunk_store
        self._log_store = retrieval_log_store or InMemoryOrgMemoryRetrievalLogStore()
        self._clock = clock or RetrievalClock()

    def retrieve(
        self,
        *,
        tenant_id: str,
        user: UserContext,
        query_text: str,
        filters: OrgMemoryRetrievalFilters | None,
        config: Mapping[str, object],
        now: datetime | None = None,
    ) -> OrgMemoryRetrievalResult:
        if user.tenant_id != tenant_id:
            raise ValueError("User tenant_id mismatch")
        if not user.active:
            raise PermissionError("User is inactive")
        settings = RetrievalSettings.from_config(config)
        effective_filters = filters or OrgMemoryRetrievalFilters()
        query_embedding = _embed_query(
            self._embedding_client,
            query_text,
            settings=settings,
        )
        started_at = now or self._clock.now()
        start_perf = self._clock.perf_counter()

        allowed_sources = _allowed_source_types(config)
        source_filter = effective_filters.normalized_source_types()
        if source_filter is not None:
            source_filter = tuple(source for source in source_filter if source)

        candidate_embeddings = self._embedding_store.list_by_tenant(
            tenant_id,
            model=query_embedding.model,
        )
        chunks_by_id = {
            chunk.chunk_id: chunk
            for chunk in self._chunk_store.list_all()
            if chunk.tenant_id == tenant_id
        }

        scored: list[OrgMemoryRetrievedChunk] = []
        for embedding in candidate_embeddings:
            if embedding.status != "ready" or embedding.vector is None:
                continue
            chunk = chunks_by_id.get(embedding.chunk_id)
            if chunk is None:
                continue
            if not _is_source_allowed(chunk, allowed_sources, source_filter):
                continue
            if not _is_chunk_in_time_range(chunk, effective_filters):
                continue
            if not _is_site_allowed(chunk, user, effective_filters.site_id):
                continue
            if not _is_role_allowed(chunk, user.roles):
                continue
            similarity = _cosine_similarity(query_embedding.vectors[0], embedding.vector)
            if similarity < settings.min_similarity:
                continue
            score = similarity
            score += _site_preference_boost(chunk, settings, effective_filters, user)
            score += _recency_boost(chunk, settings, started_at)
            scored.append(
                OrgMemoryRetrievedChunk(
                    chunk=chunk,
                    similarity=similarity,
                    score=score,
                    embedding_model=embedding.embedding_model,
                )
            )

        scored.sort(key=lambda item: (item.score, item.similarity), reverse=True)
        top_results = scored[: settings.top_k]

        retrieval_id = uuid4().hex
        for rank, result in enumerate(top_results, start=1):
            self._log_store.record(
                OrgMemoryRetrievalLogEntry(
                    tenant_id=tenant_id,
                    retrieval_id=retrieval_id,
                    user_id=user.user_id,
                    query_text=query_text,
                    chunk_id=result.chunk.chunk_id,
                    similarity=result.similarity,
                    score=result.score,
                    rank=rank,
                    created_at=started_at,
                )
            )

        end_perf = self._clock.perf_counter()
        latency_ms = int((end_perf - start_perf) * 1000)
        return OrgMemoryRetrievalResult(
            retrieval_id=retrieval_id,
            results=tuple(top_results),
            latency_ms=latency_ms,
        )


def _embed_query(
    client: EmbeddingClient,
    query_text: str,
    *,
    settings: RetrievalSettings,
) -> EmbeddingResult:
    if not query_text.strip():
        raise ValueError("query_text must be non-empty")
    response = client.embed([query_text])
    if len(response.vectors) != 1:
        raise ValueError("Query embedding must return exactly one vector")
    if response.vector_dim <= 0:
        raise ValueError("Query embedding vector_dim must be positive")
    return response


def _cosine_similarity(query: Sequence[float], vector: Sequence[float]) -> float:
    if not query or not vector or len(query) != len(vector):
        return 0.0
    dot = sum(q * v for q, v in zip(query, vector))
    q_norm = math.sqrt(sum(q * q for q in query))
    v_norm = math.sqrt(sum(v * v for v in vector))
    if q_norm == 0.0 or v_norm == 0.0:
        return 0.0
    return dot / (q_norm * v_norm)


def _allowed_source_types(config: Mapping[str, object]) -> set[str]:
    sources = config.get("sources", {})
    if not isinstance(sources, Mapping):
        return set()
    allowed: set[str] = set()
    for key, enabled in sources.items():
        if not enabled:
            continue
        mapped = _SOURCE_TYPE_MAP.get(str(key))
        if mapped:
            allowed.add(mapped)
    return allowed


def _is_source_allowed(
    chunk: OrgMemoryChunkRecord,
    allowed_sources: set[str],
    source_filter: tuple[str, ...] | None,
) -> bool:
    if allowed_sources and chunk.source_type not in allowed_sources:
        return False
    if source_filter and chunk.source_type not in source_filter:
        return False
    return True


def _is_chunk_in_time_range(
    chunk: OrgMemoryChunkRecord,
    filters: OrgMemoryRetrievalFilters,
) -> bool:
    if filters.start_at is None and filters.end_at is None:
        return True
    if chunk.occurred_at is None:
        return False
    if filters.start_at is not None and chunk.occurred_at < filters.start_at:
        return False
    if filters.end_at is not None and chunk.occurred_at > filters.end_at:
        return False
    return True


def _is_site_allowed(
    chunk: OrgMemoryChunkRecord,
    user: UserContext,
    site_filter: str | None,
) -> bool:
    if site_filter:
        if chunk.site_id is not None and chunk.site_id != site_filter:
            return False
        if chunk.site_scope is not None and site_filter not in chunk.site_scope:
            return False
    if chunk.site_scope:
        if user.site_ids and not any(site in user.site_ids for site in chunk.site_scope):
            return False
    if chunk.site_id is not None and user.site_ids and chunk.site_id not in user.site_ids:
        return False
    return True


def _is_role_allowed(chunk: OrgMemoryChunkRecord, roles: Iterable[str]) -> bool:
    if chunk.allowed_roles is None:
        return True
    if not chunk.allowed_roles:
        return False
    role_set = {normalize_role(role) for role in roles}
    allowed_set = {normalize_role(role) for role in chunk.allowed_roles}
    return bool(role_set & allowed_set)


def _site_preference_boost(
    chunk: OrgMemoryChunkRecord,
    settings: RetrievalSettings,
    filters: OrgMemoryRetrievalFilters,
    user: UserContext,
) -> float:
    if not settings.prefer_site_docs_over_tenant_docs:
        return 0.0
    preferred_site = filters.site_id
    if preferred_site is None and len(user.site_ids) == 1:
        preferred_site = user.site_ids[0]
    if not preferred_site:
        return 0.0
    if chunk.site_id == preferred_site:
        return _SITE_PREFERENCE_BOOST
    if chunk.site_scope and preferred_site in chunk.site_scope:
        return _SITE_PREFERENCE_BOOST
    return 0.0


def _recency_boost(
    chunk: OrgMemoryChunkRecord,
    settings: RetrievalSettings,
    now: datetime,
) -> float:
    if settings.recency_boost_days <= 0:
        return 0.0
    if chunk.source_type not in _OPERATIONAL_SOURCE_TYPES:
        return 0.0
    if chunk.occurred_at is None:
        return 0.0
    age_days = (now - chunk.occurred_at).total_seconds() / 86400
    if age_days < 0:
        age_days = 0
    if age_days > settings.recency_boost_days:
        return 0.0
    weight = (settings.recency_boost_days - age_days) / settings.recency_boost_days
    return _RECENCY_BOOST_WEIGHT * weight
