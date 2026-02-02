from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from hospo_os.event_log import EventLogEntry, EventLogStore, InMemoryEventLogStore
from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.storage.gcs import GcsClient, GcsObject, InMemoryGcsClient
from hospo_os.virtual_controller.audit_log import (
    deterministic_audit_id,
    write_audit_log_entry,
)
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES
from hospo_os.virtual_controller.document_classification import DocumentTypeClassifier
from hospo_os.virtual_controller.documents import (
    InMemoryVirtualControllerDocumentStore,
    VirtualControllerDocumentStore,
    compute_sha256,
    resolve_virtual_controller_docs_bucket,
    store_virtual_controller_document,
)
from hospo_os.virtual_controller.schemas import EventEnvelope

DEFAULT_MANUAL_UPLOAD_SOURCE_SYSTEM = "manual_upload"
DEFAULT_MANUAL_UPLOAD_CONTENT_TYPE = "application/pdf"
DEFAULT_MANUAL_UPLOAD_MANIFEST_TYPE = "application/json"


class ManualUploadError(ValueError):
    pass


@dataclass(frozen=True)
class ManualUploadFile:
    file_name: str | None
    content_type: str
    data: bytes


@dataclass(frozen=True)
class ManualUploadDocumentResult:
    document_id: str
    gcs_uri: str
    sha256: str
    event_id: str
    file_name: str | None


@dataclass(frozen=True)
class ManualUploadResult:
    upload_id: str
    ingest_event_id: str
    manifest_gcs_uri: str
    documents: tuple[ManualUploadDocumentResult, ...]
    events: tuple[EventEnvelope, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "upload_id": self.upload_id,
            "ingest_event_id": self.ingest_event_id,
            "manifest_gcs_uri": self.manifest_gcs_uri,
            "documents": [
                {
                    "document_id": doc.document_id,
                    "gcs_uri": doc.gcs_uri,
                    "sha256": doc.sha256,
                    "event_id": doc.event_id,
                    "file_name": doc.file_name,
                }
                for doc in self.documents
            ],
            "events": [event.model_dump(mode="json") for event in self.events],
        }


@dataclass(frozen=True)
class _PreparedUploadFile:
    file_name: str | None
    content_type: str
    data: bytes
    sha256: str
    document_id: str
    idempotency_key: str
    event_id: str


class ManualUploadIngestService:
    def __init__(
        self,
        *,
        gcs: GcsClient,
        bq: BigQueryAdapter,
        event_store: EventLogStore | None = None,
        document_store: VirtualControllerDocumentStore | None = None,
        classifier: DocumentTypeClassifier | None = None,
        bucket: str | None = None,
    ) -> None:
        self._gcs = gcs
        self._bq = bq
        self._event_store = event_store
        self._document_store = document_store or InMemoryVirtualControllerDocumentStore()
        self._classifier = classifier or DocumentTypeClassifier()
        self._bucket = bucket or resolve_virtual_controller_docs_bucket()

    def ingest(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        actor_id: str,
        actor_roles: Sequence[str] | None = None,
        files: list[ManualUploadFile],
        upload_id: str | None = None,
        correlation_id: str | None = None,
        now: datetime | None = None,
    ) -> ManualUploadResult:
        cleaned_tenant = tenant_id.strip()
        if not cleaned_tenant:
            raise ManualUploadError("Missing tenant_id")
        if not actor_id or not actor_id.strip():
            raise ManualUploadError("Missing actor_id")
        cleaned_actor = actor_id.strip()
        if not files:
            raise ManualUploadError("No files provided")
        timestamp = now or datetime.now(timezone.utc)
        resolved_upload_id = (upload_id or "").strip() or f"upload_{uuid.uuid4().hex}"
        prepared_files = self._prepare_files(cleaned_tenant, resolved_upload_id, files)

        manifest_obj, manifest_summary = store_manual_upload_manifest(
            gcs=self._gcs,
            bucket=self._bucket,
            tenant_id=cleaned_tenant,
            site_id=site_id,
            upload_id=resolved_upload_id,
            actor_id=actor_id,
            correlation_id=correlation_id,
            received_at=timestamp,
            prepared_files=prepared_files,
        )
        ingest_event_id = build_manual_upload_ingest_event_id(cleaned_tenant, resolved_upload_id)
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)
        self._write_ingest_event(
            dataset=dataset,
            tenant_id=cleaned_tenant,
            ingest_event_id=ingest_event_id,
            source_record_id=resolved_upload_id,
            received_at=timestamp,
            idempotency_key=build_manual_upload_batch_idempotency_key(
                cleaned_tenant, resolved_upload_id
            ),
            raw_message_gcs_uri=manifest_obj.gs_uri,
            payload_summary=manifest_summary,
        )

        documents: list[ManualUploadDocumentResult] = []
        events: list[EventEnvelope] = []
        for prepared in prepared_files:
            classification = self._classifier.classify(
                file_name=prepared.file_name,
                text=None,
            )
            stored = store_virtual_controller_document(
                gcs=self._gcs,
                store=self._document_store,
                bucket=self._bucket,
                tenant_id=cleaned_tenant,
                site_id=site_id,
                document_id=prepared.document_id,
                file_name=prepared.file_name,
                data=prepared.data,
                content_type=prepared.content_type,
                received_at=timestamp,
            )
            self._write_document_row(
                dataset=dataset,
                tenant_id=cleaned_tenant,
                ingest_event_id=ingest_event_id,
                stored=stored,
                received_at=timestamp,
                document_type=classification.document_type,
                classification_confidence=classification.confidence,
            )
            self._write_audit_log(
                dataset=dataset,
                tenant_id=cleaned_tenant,
                site_id=site_id,
                upload_id=resolved_upload_id,
                ingest_event_id=ingest_event_id,
                actor_id=cleaned_actor,
                actor_roles=actor_roles,
                correlation_id=correlation_id,
                document_id=prepared.document_id,
                document_type=classification.document_type,
                classification_confidence=classification.confidence,
                gcs_uri=stored.record.gcs_uri,
                sha256=prepared.sha256,
                file_name=prepared.file_name,
                manifest_gcs_uri=manifest_obj.gs_uri,
                occurred_at=timestamp,
            )
            envelope = _build_invoice_received_event(
                event_id=prepared.event_id,
                tenant_id=cleaned_tenant,
                site_id=site_id,
                source_system=DEFAULT_MANUAL_UPLOAD_SOURCE_SYSTEM,
                source_record_id=resolved_upload_id,
                occurred_at=timestamp,
                received_at=timestamp,
                idempotency_key=prepared.idempotency_key,
                correlation_id=correlation_id,
                document_id=prepared.document_id,
                document_type=classification.document_type,
                classification_confidence=classification.confidence,
                gcs_uri=stored.record.gcs_uri,
                sha256=prepared.sha256,
                file_name=prepared.file_name,
            )
            self._record_event(envelope)
            documents.append(
                ManualUploadDocumentResult(
                    document_id=prepared.document_id,
                    gcs_uri=stored.record.gcs_uri,
                    sha256=prepared.sha256,
                    event_id=prepared.event_id,
                    file_name=prepared.file_name,
                )
            )
            events.append(envelope)

        return ManualUploadResult(
            upload_id=resolved_upload_id,
            ingest_event_id=ingest_event_id,
            manifest_gcs_uri=manifest_obj.gs_uri,
            documents=tuple(documents),
            events=tuple(events),
        )

    def _prepare_files(
        self,
        tenant_id: str,
        upload_id: str,
        files: list[ManualUploadFile],
    ) -> list[_PreparedUploadFile]:
        prepared: list[_PreparedUploadFile] = []
        for upload in files:
            if not upload.data:
                raise ManualUploadError("Empty file provided")
            sha256 = compute_sha256(upload.data)
            idempotency_key = build_manual_upload_idempotency_key(tenant_id, upload_id, sha256)
            document_id = build_manual_upload_document_id(tenant_id, upload_id, sha256)
            event_id = build_manual_upload_event_id(idempotency_key)
            prepared.append(
                _PreparedUploadFile(
                    file_name=upload.file_name,
                    content_type=upload.content_type or DEFAULT_MANUAL_UPLOAD_CONTENT_TYPE,
                    data=upload.data,
                    sha256=sha256,
                    document_id=document_id,
                    idempotency_key=idempotency_key,
                    event_id=event_id,
                )
            )
        return prepared

    def _write_ingest_event(
        self,
        *,
        dataset: str,
        tenant_id: str,
        ingest_event_id: str,
        source_record_id: str,
        received_at: datetime,
        idempotency_key: str,
        raw_message_gcs_uri: str,
        payload_summary: Mapping[str, Any],
    ) -> None:
        table = VIRTUAL_CONTROLLER_TABLES["invoice_ingest_events"]
        row = {
            "tenant_id": tenant_id,
            "ingest_event_id": ingest_event_id,
            "source_system": DEFAULT_MANUAL_UPLOAD_SOURCE_SYSTEM,
            "source_record_id": source_record_id,
            "received_at": received_at,
            "idempotency_key": idempotency_key,
            "raw_message_gcs_uri": raw_message_gcs_uri,
            "status": "received",
            "payload_json": payload_summary,
        }
        self._bq.upsert(table, dataset, row)

    def _write_document_row(
        self,
        *,
        dataset: str,
        tenant_id: str,
        ingest_event_id: str,
        stored: Any,
        received_at: datetime,
        document_type: str,
        classification_confidence: float,
    ) -> None:
        table = VIRTUAL_CONTROLLER_TABLES["invoice_documents"]
        row = {
            "tenant_id": tenant_id,
            "document_id": stored.record.document_id,
            "ingest_event_id": ingest_event_id,
            "gcs_uri": stored.record.gcs_uri,
            "sha256": stored.record.sha256,
            "file_type": stored.record.content_type,
            "received_at": received_at,
            "document_type": document_type,
            "processing_status": "new",
            "classification_confidence": classification_confidence,
        }
        self._bq.upsert(table, dataset, row)

    def _record_event(self, envelope: EventEnvelope) -> None:
        if not self._event_store:
            return
        entry = EventLogEntry(
            event_id=envelope.event_id,
            event_type=envelope.event_type,
            occurred_at=envelope.occurred_at,
            received_at=envelope.received_at,
            tenant_id=envelope.tenant_id,
            site_id=envelope.site_id,
            source_system=envelope.source_system,
            source_record_id=envelope.source_record_id,
            correlation_id=envelope.correlation_id,
            idempotency_key=envelope.idempotency_key,
            payload=envelope.payload,
        )
        self._event_store.record(entry)

    def _write_audit_log(
        self,
        *,
        dataset: str,
        tenant_id: str,
        site_id: str | None,
        upload_id: str,
        ingest_event_id: str,
        actor_id: str,
        actor_roles: Sequence[str] | None,
        correlation_id: str | None,
        document_id: str,
        document_type: str,
        classification_confidence: float,
        gcs_uri: str,
        sha256: str,
        file_name: str | None,
        manifest_gcs_uri: str,
        occurred_at: datetime,
    ) -> None:
        evidence_refs = [
            {"type": "gcs_uri", "uri": gcs_uri},
            {"type": "gcs_uri", "uri": manifest_gcs_uri},
        ]
        metadata = {
            "site_id": site_id,
            "upload_id": upload_id,
            "ingest_event_id": ingest_event_id,
            "actor_id": actor_id,
            "correlation_id": correlation_id,
            "document_id": document_id,
            "document_type": document_type,
            "classification_confidence": classification_confidence,
            "gcs_uri": gcs_uri,
            "sha256": sha256,
            "file_name": file_name,
            "manifest_gcs_uri": manifest_gcs_uri,
        }
        write_audit_log_entry(
            bq=self._bq,
            dataset=dataset,
            tenant_id=tenant_id,
            actor_user_id=actor_id,
            actor_roles=actor_roles,
            action_type="document.ingested",
            object_type="invoice_document",
            object_id=document_id,
            occurred_at=occurred_at,
            status="success",
            evidence_refs=evidence_refs,
            metadata=metadata,
            audit_id=deterministic_audit_id(tenant_id, document_id, "document.ingested"),
        )


def build_default_manual_upload_service() -> ManualUploadIngestService:
    gcs = InMemoryGcsClient()
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    event_store = InMemoryEventLogStore()
    document_store = InMemoryVirtualControllerDocumentStore()
    return ManualUploadIngestService(
        gcs=gcs,
        bq=bq,
        event_store=event_store,
        document_store=document_store,
    )


def store_manual_upload_manifest(
    *,
    gcs: GcsClient,
    bucket: str,
    tenant_id: str,
    site_id: str | None,
    upload_id: str,
    actor_id: str,
    correlation_id: str | None,
    received_at: datetime,
    prepared_files: list[_PreparedUploadFile],
) -> tuple[GcsObject, dict[str, Any]]:
    payload = {
        "upload_id": upload_id,
        "tenant_id": tenant_id,
        "site_id": site_id,
        "actor_id": actor_id,
        "correlation_id": correlation_id,
        "received_at": received_at.isoformat(),
        "file_count": len(prepared_files),
        "files": [
            {
                "file_name": entry.file_name,
                "content_type": entry.content_type,
                "sha256": entry.sha256,
                "size_bytes": len(entry.data),
            }
            for entry in prepared_files
        ],
    }
    object_path = build_manual_upload_manifest_object_path(
        tenant_id=tenant_id,
        site_id=site_id,
        upload_id=upload_id,
        received_at=received_at,
    )
    raw_payload = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    obj = gcs.upload_bytes(
        bucket=bucket,
        object_path=object_path,
        data=raw_payload,
        content_type=DEFAULT_MANUAL_UPLOAD_MANIFEST_TYPE,
        acl="private",
    )
    return obj, payload


def build_manual_upload_batch_idempotency_key(tenant_id: str, upload_id: str) -> str:
    return f"{tenant_id}|{upload_id}"


def build_manual_upload_idempotency_key(tenant_id: str, upload_id: str, sha256: str) -> str:
    return f"{tenant_id}|{upload_id}|{sha256}"


def build_manual_upload_event_id(idempotency_key: str) -> str:
    return f"evt_{_hash_string(idempotency_key)}"


def build_manual_upload_document_id(tenant_id: str, upload_id: str, sha256: str) -> str:
    seed = f"{tenant_id}|{upload_id}|{sha256}"
    return f"doc_{_hash_string(seed)}"


def build_manual_upload_ingest_event_id(tenant_id: str, upload_id: str) -> str:
    seed = f"{tenant_id}|{upload_id}"
    return f"ingest_{_hash_string(seed)}"


def build_manual_upload_manifest_object_path(
    *,
    tenant_id: str,
    site_id: str | None,
    upload_id: str,
    received_at: datetime,
) -> str:
    cleaned_tenant = tenant_id.strip()
    if not cleaned_tenant:
        raise ValueError("tenant_id must be non-empty")
    cleaned_upload = _safe_segment(upload_id) or "upload"
    site_segment = _safe_segment(site_id) or "unscoped"
    date_path = received_at.date().strftime("%Y/%m/%d")
    return (
        f"tenants/{cleaned_tenant}/sites/{site_segment}/raw/manual_uploads/"
        f"{date_path}/{cleaned_upload}.json"
    )


def _build_invoice_received_event(
    *,
    event_id: str,
    tenant_id: str,
    site_id: str | None,
    source_system: str,
    source_record_id: str,
    occurred_at: datetime,
    received_at: datetime,
    idempotency_key: str,
    correlation_id: str | None,
    document_id: str,
    document_type: str,
    classification_confidence: float,
    gcs_uri: str,
    sha256: str,
    file_name: str | None,
) -> EventEnvelope:
    payload = {
        "document_id": document_id,
        "document_type": document_type,
        "classification_confidence": classification_confidence,
        "gcs_uri": gcs_uri,
        "sha256": sha256,
        "file_name": file_name,
    }
    return EventEnvelope(
        event_id=event_id,
        event_type="invoice.received",
        occurred_at=occurred_at,
        received_at=received_at,
        tenant_id=tenant_id,
        site_id=site_id,
        source_system=source_system,
        source_record_id=source_record_id,
        correlation_id=correlation_id,
        idempotency_key=idempotency_key,
        payload=payload,
    )


def _hash_string(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _safe_segment(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    cleaned = cleaned.strip("._")
    return cleaned or None
