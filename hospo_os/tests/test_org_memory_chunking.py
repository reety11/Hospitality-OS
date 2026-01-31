from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO

import pytest

from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.org_memory.chunking import (
    InMemoryOrgMemoryChunkStore,
    extract_text_from_bytes,
    ingest_document_chunks,
)
from hospo_os.org_memory.documents import (
    InMemoryOrgMemoryDocumentStore,
    OrgMemoryDocumentRecord,
)


def _base_config(
    *,
    chunk_size_chars: int = 10,
    chunk_overlap_chars: int = 2,
    max_chunks_per_doc: int = 10,
) -> dict[str, object]:
    return {
        "ingestion": {
            "chunking": {
                "chunk_size_chars": chunk_size_chars,
                "chunk_overlap_chars": chunk_overlap_chars,
                "max_chunks_per_doc": max_chunks_per_doc,
            }
        }
    }


def _doc_record(*, mime_type: str, file_name: str) -> OrgMemoryDocumentRecord:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return OrgMemoryDocumentRecord(
        tenant_id="tenant-1",
        doc_id="doc-1",
        version=1,
        sha256="sha256",
        title=None,
        doc_type=None,
        mime_type=mime_type,
        file_name=file_name,
        raw_gcs_uri="gs://raw-bucket/tenants/tenant-1/org_memory/docs/doc-1/v1/file",
        site_scope=None,
        allowed_roles=None,
        uploaded_by_user_id=None,
        status="uploaded",
        ingestion_error=None,
        chunk_count=None,
        token_estimate=None,
        embedding_job_ids=None,
        created_at=now,
        updated_at=now,
        deleted_at=None,
    )


def _docx_bytes(text: str) -> bytes:
    import docx

    document = docx.Document()
    document.add_paragraph(text)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _simple_pdf_bytes(text: str) -> bytes:
    safe_text = text.replace("(", "[").replace(")", "]")
    content = f"BT /F1 24 Tf 72 720 Td ({safe_text}) Tj ET"
    content_bytes = content.encode("ascii")

    obj1 = b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
    obj2 = b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
    obj3 = (
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> "
        b"/MediaBox [0 0 612 792] /Contents 5 0 R >>\nendobj\n"
    )
    obj4 = b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
    obj5 = (
        b"5 0 obj\n<< /Length "
        + str(len(content_bytes)).encode("ascii")
        + b" >>\nstream\n"
        + content_bytes
        + b"\nendstream\nendobj\n"
    )

    parts = [b"%PDF-1.4\n"]
    offsets = [0]
    for obj in (obj1, obj2, obj3, obj4, obj5):
        offsets.append(sum(len(part) for part in parts))
        parts.append(obj)

    xref_start = sum(len(part) for part in parts)
    xref_lines = [b"xref\n0 6\n0000000000 65535 f \n"]
    for offset in offsets[1:]:
        xref_lines.append(f"{offset:010d} 00000 n \n".encode("ascii"))
    trailer = (
        b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n"
        + str(xref_start).encode("ascii")
        + b"\n%%EOF\n"
    )

    return b"".join(parts + xref_lines + [trailer])


def test_org_memory_chunking_uses_config_and_stable_ids() -> None:
    config = _base_config(chunk_size_chars=10, chunk_overlap_chars=2, max_chunks_per_doc=10)
    doc = _doc_record(mime_type="text/plain", file_name="notes.txt")
    store = InMemoryOrgMemoryDocumentStore()
    store.add(doc)
    chunk_store = InMemoryOrgMemoryChunkStore()

    chunks = ingest_document_chunks(
        document=doc,
        data=b"abcdefghijklmnopqrstuvwxyz",
        config=config,
        chunk_store=chunk_store,
        document_store=store,
        now=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )

    assert [chunk.text_excerpt for chunk in chunks] == [
        "abcdefghij",
        "ijklmnopqr",
        "qrstuvwxyz",
    ]
    assert [chunk.char_start for chunk in chunks] == [0, 8, 16]
    assert [chunk.char_end for chunk in chunks] == [10, 18, 26]

    store_two = InMemoryOrgMemoryDocumentStore()
    store_two.add(doc)
    chunk_store_two = InMemoryOrgMemoryChunkStore()
    chunks_two = ingest_document_chunks(
        document=doc,
        data=b"abcdefghijklmnopqrstuvwxyz",
        config=config,
        chunk_store=chunk_store_two,
        document_store=store_two,
        now=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )

    assert [chunk.chunk_id for chunk in chunks] == [chunk.chunk_id for chunk in chunks_two]


def test_org_memory_extraction_supports_pdf_docx_and_markdown() -> None:
    pdf_bytes = _simple_pdf_bytes("Hello PDF")
    pdf_text = extract_text_from_bytes(pdf_bytes, content_type="application/pdf")
    assert "Hello PDF" in pdf_text

    docx_bytes = _docx_bytes("Hello DOCX")
    docx_text = extract_text_from_bytes(
        docx_bytes,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert "Hello DOCX" in docx_text

    markdown_text = extract_text_from_bytes(
        b"# Title\n\nSome markdown content.",
        content_type="text/markdown",
    )
    assert "Some markdown content" in markdown_text


def test_org_memory_ingestion_failure_marks_document_and_emits_event() -> None:
    config = _base_config(chunk_size_chars=10, chunk_overlap_chars=2, max_chunks_per_doc=10)
    doc = _doc_record(mime_type="application/pdf", file_name="bad.pdf")
    store = InMemoryOrgMemoryDocumentStore()
    store.add(doc)
    chunk_store = InMemoryOrgMemoryChunkStore()
    event_store = InMemoryEventLogStore()

    chunks = ingest_document_chunks(
        document=doc,
        data=b"not-a-valid-pdf",
        config=config,
        chunk_store=chunk_store,
        document_store=store,
        event_store=event_store,
        now=datetime(2026, 1, 3, tzinfo=timezone.utc),
    )

    assert chunks == []
    assert chunk_store.list_for_doc("tenant-1", "doc-1", 1) == []

    updated = store.list_versions("tenant-1", "doc-1")[0]
    assert updated.status == "ingestion_failed"
    assert updated.ingestion_error

    events = event_store.list_all()
    assert len(events) == 1
    payload = events[0].as_dict()
    assert payload["event_type"] == "org_memory.document_ingestion_failed"
    assert payload["payload"]["doc_id"] == "doc-1"


@pytest.mark.parametrize("chunk_size,overlap", [(5, 5), (5, 6)])
def test_chunking_rejects_invalid_overlap(chunk_size: int, overlap: int) -> None:
    config = _base_config(chunk_size_chars=chunk_size, chunk_overlap_chars=overlap)
    doc = _doc_record(mime_type="text/plain", file_name="notes.txt")
    store = InMemoryOrgMemoryDocumentStore()
    store.add(doc)
    chunk_store = InMemoryOrgMemoryChunkStore()

    chunks = ingest_document_chunks(
        document=doc,
        data=b"hello world",
        config=config,
        chunk_store=chunk_store,
        document_store=store,
        now=datetime(2026, 1, 4, tzinfo=timezone.utc),
    )

    assert chunks == []
    updated = store.list_versions("tenant-1", "doc-1")[0]
    assert updated.status == "ingestion_failed"
