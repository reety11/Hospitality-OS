from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from io import BytesIO
from typing import Iterable, Mapping

from hospo_os.event_log import EventLogEntry, EventLogStore
from hospo_os.org_memory.documents import OrgMemoryDocumentRecord, OrgMemoryDocumentStore


class ExtractionError(RuntimeError):
    """Raised when document text extraction fails."""


@dataclass(frozen=True)
class OrgMemoryChunkRecord:
    tenant_id: str
    chunk_id: str
    doc_id: str
    doc_version: int
    source_type: str
    source_id: str | None
    site_id: str | None
    occurred_at: datetime | None
    chunk_index: int
    char_start: int
    char_end: int
    text_excerpt: str
    text_hash: str
    language: str | None
    tags: tuple[str, ...] | None
    site_scope: tuple[str, ...] | None
    allowed_roles: tuple[str, ...] | None
    created_at: datetime


class OrgMemoryChunkStore:
    def add(self, record: OrgMemoryChunkRecord) -> OrgMemoryChunkRecord:
        raise NotImplementedError

    def get(self, tenant_id: str, chunk_id: str) -> OrgMemoryChunkRecord | None:
        raise NotImplementedError

    def list_all(self) -> list[OrgMemoryChunkRecord]:
        raise NotImplementedError

    def list_for_doc(
        self, tenant_id: str, doc_id: str, doc_version: int
    ) -> list[OrgMemoryChunkRecord]:
        raise NotImplementedError


class InMemoryOrgMemoryChunkStore(OrgMemoryChunkStore):
    def __init__(self) -> None:
        self._records: dict[tuple[str, str], OrgMemoryChunkRecord] = {}

    def add(self, record: OrgMemoryChunkRecord) -> OrgMemoryChunkRecord:
        key = (record.tenant_id, record.chunk_id)
        if key in self._records:
            raise ValueError("Chunk already exists")
        self._records[key] = record
        return record

    def get(self, tenant_id: str, chunk_id: str) -> OrgMemoryChunkRecord | None:
        return self._records.get((tenant_id, chunk_id))

    def list_all(self) -> list[OrgMemoryChunkRecord]:
        return list(self._records.values())

    def list_for_doc(
        self, tenant_id: str, doc_id: str, doc_version: int
    ) -> list[OrgMemoryChunkRecord]:
        return [
            record
            for record in self._records.values()
            if record.tenant_id == tenant_id
            and record.doc_id == doc_id
            and record.doc_version == doc_version
        ]


@dataclass(frozen=True)
class ChunkingPolicy:
    chunk_size_chars: int
    chunk_overlap_chars: int
    max_chunks_per_doc: int

    @classmethod
    def from_config(cls, config: Mapping[str, object]) -> "ChunkingPolicy":
        chunking = config.get("ingestion", {})
        if isinstance(chunking, Mapping):
            chunking = chunking.get("chunking", {})
        if not isinstance(chunking, Mapping):
            raise ValueError("Missing ingestion.chunking configuration")
        return cls(
            chunk_size_chars=int(chunking["chunk_size_chars"]),
            chunk_overlap_chars=int(chunking["chunk_overlap_chars"]),
            max_chunks_per_doc=int(chunking["max_chunks_per_doc"]),
        )


def extract_text_from_bytes(
    data: bytes,
    *,
    content_type: str | None = None,
    file_name: str | None = None,
) -> str:
    resolved_type = (content_type or "").lower().strip()
    ext = (file_name or "").lower()

    if resolved_type in {"text/plain", "text/markdown", "text/x-markdown"}:
        return _decode_text(data)
    if resolved_type == "application/pdf" or ext.endswith(".pdf"):
        return _extract_pdf_text(data)
    if resolved_type == (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ) or ext.endswith(".docx"):
        return _extract_docx_text(data)

    raise ExtractionError(f"Unsupported content type: {content_type}")


def _decode_text(data: bytes) -> str:
    try:
        decoded = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ExtractionError("Failed to decode text as UTF-8") from exc
    return _normalize_text(decoded)


def _extract_pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - exercised when dependency missing
        raise ExtractionError("PDF extraction requires pypdf") from exc

    try:
        reader = PdfReader(BytesIO(data))
        pages = [page.extract_text() or "" for page in reader.pages]
    except Exception as exc:  # pragma: no cover - covered by failure path tests
        raise ExtractionError("Failed to extract PDF text") from exc
    return _normalize_text("\n".join(pages))


def _extract_docx_text(data: bytes) -> str:
    try:
        import docx
    except ImportError as exc:  # pragma: no cover - exercised when dependency missing
        raise ExtractionError("DOCX extraction requires python-docx") from exc

    try:
        document = docx.Document(BytesIO(data))
        paragraphs = [paragraph.text for paragraph in document.paragraphs]
    except Exception as exc:  # pragma: no cover - covered by failure path tests
        raise ExtractionError("Failed to extract DOCX text") from exc
    return _normalize_text("\n".join(paragraphs))


def _normalize_text(text: str) -> str:
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    return cleaned.strip()


def chunk_text(
    text: str,
    *,
    chunk_size_chars: int,
    chunk_overlap_chars: int,
    max_chunks_per_doc: int,
) -> list[tuple[int, int, str]]:
    if chunk_size_chars <= 0:
        raise ValueError("chunk_size_chars must be positive")
    if chunk_overlap_chars < 0:
        raise ValueError("chunk_overlap_chars must be >= 0")
    if chunk_overlap_chars >= chunk_size_chars:
        raise ValueError("chunk_overlap_chars must be smaller than chunk_size_chars")

    if not text.strip():
        raise ExtractionError("Extracted text is empty")

    chunks: list[tuple[int, int, str]] = []
    start = 0
    index = 0
    length = len(text)

    while start < length:
        end = min(length, start + chunk_size_chars)
        excerpt = text[start:end]
        chunks.append((start, end, excerpt))
        index += 1
        if index > max_chunks_per_doc:
            raise ValueError("Extracted text exceeds max_chunks_per_doc")
        if end >= length:
            break
        start = end - chunk_overlap_chars

    return chunks


def build_chunk_id(
    *,
    tenant_id: str,
    doc_id: str,
    doc_version: int,
    chunk_index: int,
    char_start: int,
    char_end: int,
    text_hash: str,
) -> str:
    payload = (
        f"{tenant_id}:{doc_id}:{doc_version}:{chunk_index}:{char_start}:{char_end}:{text_hash}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def ingest_document_chunks(
    *,
    document: OrgMemoryDocumentRecord,
    data: bytes,
    config: Mapping[str, object],
    chunk_store: OrgMemoryChunkStore,
    document_store: OrgMemoryDocumentStore,
    event_store: EventLogStore | None = None,
    now: datetime | None = None,
) -> list[OrgMemoryChunkRecord]:
    timestamp = now or datetime.now(timezone.utc)
    try:
        policy = ChunkingPolicy.from_config(config)
        text = extract_text_from_bytes(
            data,
            content_type=document.mime_type,
            file_name=document.file_name,
        )
        chunk_parts = chunk_text(
            text,
            chunk_size_chars=policy.chunk_size_chars,
            chunk_overlap_chars=policy.chunk_overlap_chars,
            max_chunks_per_doc=policy.max_chunks_per_doc,
        )
    except Exception as exc:
        _mark_ingestion_failed(
            document=document,
            document_store=document_store,
            event_store=event_store,
            error=exc,
            now=timestamp,
        )
        return []

    records = _build_chunk_records(
        document=document,
        chunk_parts=chunk_parts,
        created_at=timestamp,
    )
    for record in records:
        chunk_store.add(record)

    updated = replace(
        document,
        status="ready",
        ingestion_error=None,
        chunk_count=len(records),
        token_estimate=_estimate_tokens(text),
        updated_at=timestamp,
    )
    document_store.update(updated)
    return records


def _build_chunk_records(
    *,
    document: OrgMemoryDocumentRecord,
    chunk_parts: Iterable[tuple[int, int, str]],
    created_at: datetime,
) -> list[OrgMemoryChunkRecord]:
    records: list[OrgMemoryChunkRecord] = []
    for index, (char_start, char_end, excerpt) in enumerate(chunk_parts):
        text_hash = _hash_text(excerpt)
        chunk_id = build_chunk_id(
            tenant_id=document.tenant_id,
            doc_id=document.doc_id,
            doc_version=document.version,
            chunk_index=index,
            char_start=char_start,
            char_end=char_end,
            text_hash=text_hash,
        )
        records.append(
            OrgMemoryChunkRecord(
                tenant_id=document.tenant_id,
                chunk_id=chunk_id,
                doc_id=document.doc_id,
                doc_version=document.version,
                source_type="uploaded_doc",
                source_id=document.doc_id,
                site_id=None,
                occurred_at=None,
                chunk_index=index,
                char_start=char_start,
                char_end=char_end,
                text_excerpt=excerpt,
                text_hash=text_hash,
                language=None,
                tags=None,
                site_scope=document.site_scope,
                allowed_roles=document.allowed_roles,
                created_at=created_at,
            )
        )
    return records


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _mark_ingestion_failed(
    *,
    document: OrgMemoryDocumentRecord,
    document_store: OrgMemoryDocumentStore,
    event_store: EventLogStore | None,
    error: Exception,
    now: datetime,
) -> None:
    updated = replace(
        document,
        status="ingestion_failed",
        ingestion_error=str(error),
        chunk_count=0,
        token_estimate=None,
        updated_at=now,
    )
    document_store.update(updated)
    if event_store is None:
        return
    entry = EventLogEntry(
        event_id=_event_id(document.tenant_id, document.doc_id, document.version, now),
        event_type="org_memory.document_ingestion_failed",
        occurred_at=now,
        received_at=now,
        tenant_id=document.tenant_id,
        site_id=None,
        source_system="org_memory",
        source_record_id=document.doc_id,
        correlation_id=document.doc_id,
        idempotency_key=f"{document.tenant_id}:{document.doc_id}:v{document.version}:ingestion_failed",
        payload={
            "tenant_id": document.tenant_id,
            "doc_id": document.doc_id,
            "version": document.version,
            "error": str(error),
        },
    )
    event_store.record(entry)


def _event_id(tenant_id: str, doc_id: str, version: int, now: datetime) -> str:
    payload = f"{tenant_id}:{doc_id}:{version}:{now.isoformat()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
