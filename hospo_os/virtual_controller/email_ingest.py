from __future__ import annotations

import base64
import hashlib
import json
import re
from collections.abc import Iterable as IterableABC
from collections.abc import Mapping as MappingABC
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
from hospo_os.virtual_controller.document_classification import (
    DocumentTypeClassifier,
    build_document_text,
)
from hospo_os.virtual_controller.documents import (
    InMemoryVirtualControllerDocumentStore,
    VirtualControllerDocumentStore,
    compute_sha256,
    resolve_virtual_controller_docs_bucket,
    store_virtual_controller_document,
)
from hospo_os.virtual_controller.schemas import EventEnvelope

DEFAULT_EMAIL_SOURCE_SYSTEM = "email_ingest"
DEFAULT_EMAIL_CONTENT_TYPE = "application/octet-stream"
DEFAULT_EMAIL_PAYLOAD_TYPE = "application/json"


class InboundEmailPayloadError(ValueError):
    pass


@dataclass(frozen=True)
class InboundEmailAttachment:
    attachment_id: str
    file_name: str | None
    content_type: str
    data: bytes


@dataclass(frozen=True)
class InboundEmailWebhookPayload:
    provider: str
    message_id: str
    from_email: str | None
    to_emails: tuple[str, ...]
    subject: str | None
    text_body: str | None
    html_body: str | None
    occurred_at: datetime | None
    correlation_id: str | None
    headers: Mapping[str, Any] | None
    attachments: tuple[InboundEmailAttachment, ...]
    raw_payload: bytes
    raw_content_type: str


@dataclass(frozen=True)
class InboundEmailIngestedAttachment:
    attachment_id: str
    document_id: str
    ingest_event_id: str
    idempotency_key: str
    gcs_uri: str
    sha256: str
    event_id: str


@dataclass(frozen=True)
class InboundEmailIngestResult:
    message_id: str
    raw_payload_gcs_uri: str
    attachments: tuple[InboundEmailIngestedAttachment, ...]
    events: tuple[EventEnvelope, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "message_id": self.message_id,
            "raw_payload_gcs_uri": self.raw_payload_gcs_uri,
            "attachments": [
                {
                    "attachment_id": attachment.attachment_id,
                    "document_id": attachment.document_id,
                    "ingest_event_id": attachment.ingest_event_id,
                    "idempotency_key": attachment.idempotency_key,
                    "gcs_uri": attachment.gcs_uri,
                    "sha256": attachment.sha256,
                    "event_id": attachment.event_id,
                }
                for attachment in self.attachments
            ],
            "events": [event.model_dump(mode="json") for event in self.events],
        }


class InboundEmailIngestService:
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
        payload: InboundEmailWebhookPayload,
        now: datetime | None = None,
    ) -> InboundEmailIngestResult:
        cleaned_tenant = tenant_id.strip()
        if not cleaned_tenant:
            raise InboundEmailPayloadError("Missing tenant_id")
        if not payload.attachments:
            raise InboundEmailPayloadError("No attachments provided")
        timestamp = now or datetime.now(timezone.utc)
        occurred_at = payload.occurred_at or timestamp
        raw_payload_obj = store_inbound_email_payload(
            gcs=self._gcs,
            bucket=self._bucket,
            tenant_id=cleaned_tenant,
            site_id=site_id,
            provider=payload.provider,
            message_id=payload.message_id,
            received_at=occurred_at,
            raw_payload=payload.raw_payload,
            content_type=payload.raw_content_type,
        )
        payload_summary = _build_payload_summary(payload, raw_payload_obj)
        document_text = build_document_text(
            subject=payload.subject,
            text_body=payload.text_body,
            html_body=payload.html_body,
        )
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)

        attachments: list[InboundEmailIngestedAttachment] = []
        events: list[EventEnvelope] = []
        for attachment in payload.attachments:
            classification = self._classifier.classify(
                file_name=attachment.file_name,
                text=document_text,
            )
            stored, idempotency_key = self._store_attachment(
                tenant_id=cleaned_tenant,
                site_id=site_id,
                attachment=attachment,
                payload=payload,
                occurred_at=occurred_at,
            )
            ingest_event_id = _build_ingest_event_id(idempotency_key)
            document_id = stored.record.document_id
            event_id = _build_event_id(idempotency_key)
            self._write_ingest_event(
                dataset=dataset,
                tenant_id=cleaned_tenant,
                ingest_event_id=ingest_event_id,
                source_record_id=payload.message_id,
                received_at=timestamp,
                idempotency_key=idempotency_key,
                raw_message_gcs_uri=raw_payload_obj.gs_uri,
                payload_summary=payload_summary,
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
                message_id=payload.message_id,
                attachment_id=attachment.attachment_id,
                ingest_event_id=ingest_event_id,
                idempotency_key=idempotency_key,
                document_id=document_id,
                document_type=classification.document_type,
                classification_confidence=classification.confidence,
                gcs_uri=stored.record.gcs_uri,
                sha256=stored.record.sha256,
                file_name=attachment.file_name,
                raw_payload_gcs_uri=raw_payload_obj.gs_uri,
                occurred_at=timestamp,
            )
            envelope = _build_invoice_received_event(
                event_id=event_id,
                tenant_id=cleaned_tenant,
                site_id=site_id,
                source_system=DEFAULT_EMAIL_SOURCE_SYSTEM,
                source_record_id=payload.message_id,
                occurred_at=occurred_at,
                received_at=timestamp,
                idempotency_key=idempotency_key,
                correlation_id=payload.correlation_id,
                document_id=document_id,
                document_type=classification.document_type,
                classification_confidence=classification.confidence,
                gcs_uri=stored.record.gcs_uri,
                sha256=stored.record.sha256,
                file_name=attachment.file_name,
            )
            self._record_event(envelope)
            attachments.append(
                InboundEmailIngestedAttachment(
                    attachment_id=attachment.attachment_id,
                    document_id=document_id,
                    ingest_event_id=ingest_event_id,
                    idempotency_key=idempotency_key,
                    gcs_uri=stored.record.gcs_uri,
                    sha256=stored.record.sha256,
                    event_id=event_id,
                )
            )
            events.append(envelope)

        return InboundEmailIngestResult(
            message_id=payload.message_id,
            raw_payload_gcs_uri=raw_payload_obj.gs_uri,
            attachments=tuple(attachments),
            events=tuple(events),
        )

    def _store_attachment(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        attachment: InboundEmailAttachment,
        payload: InboundEmailWebhookPayload,
        occurred_at: datetime,
    ) -> tuple[Any, str]:
        sha256 = compute_sha256(attachment.data)
        idempotency_key = build_ingest_idempotency_key(tenant_id, payload.message_id, sha256)
        document_id = _build_document_id(tenant_id, payload.message_id, sha256)
        stored = store_virtual_controller_document(
            gcs=self._gcs,
            store=self._document_store,
            bucket=self._bucket,
            tenant_id=tenant_id,
            site_id=site_id,
            document_id=document_id,
            file_name=attachment.file_name,
            data=attachment.data,
            content_type=attachment.content_type,
            received_at=occurred_at,
        )
        return stored, idempotency_key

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
            "source_system": DEFAULT_EMAIL_SOURCE_SYSTEM,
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
        message_id: str,
        attachment_id: str,
        ingest_event_id: str,
        idempotency_key: str,
        document_id: str,
        document_type: str,
        classification_confidence: float,
        gcs_uri: str,
        sha256: str,
        file_name: str | None,
        raw_payload_gcs_uri: str,
        occurred_at: datetime,
    ) -> None:
        evidence_refs = [
            {"type": "gcs_uri", "uri": gcs_uri},
            {"type": "gcs_uri", "uri": raw_payload_gcs_uri},
            {"type": "source_message_id", "uri": message_id},
        ]
        metadata = {
            "site_id": site_id,
            "message_id": message_id,
            "attachment_id": attachment_id,
            "ingest_event_id": ingest_event_id,
            "idempotency_key": idempotency_key,
            "document_id": document_id,
            "document_type": document_type,
            "classification_confidence": classification_confidence,
            "gcs_uri": gcs_uri,
            "sha256": sha256,
            "file_name": file_name,
            "raw_payload_gcs_uri": raw_payload_gcs_uri,
        }
        write_audit_log_entry(
            bq=self._bq,
            dataset=dataset,
            tenant_id=tenant_id,
            actor_user_id="system",
            actor_roles=["system"],
            action_type="document.ingested",
            object_type="invoice_document",
            object_id=document_id,
            occurred_at=occurred_at,
            status="success",
            evidence_refs=evidence_refs,
            metadata=metadata,
            audit_id=deterministic_audit_id(tenant_id, document_id, "document.ingested"),
        )


def build_default_email_ingest_service() -> InboundEmailIngestService:
    gcs = InMemoryGcsClient()
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    event_store = InMemoryEventLogStore()
    document_store = InMemoryVirtualControllerDocumentStore()
    return InboundEmailIngestService(
        gcs=gcs,
        bq=bq,
        event_store=event_store,
        document_store=document_store,
    )


def parse_inbound_email_payload(
    payload: Mapping[str, Any],
    *,
    raw_payload: bytes,
    raw_content_type: str,
    attachments: Sequence[InboundEmailAttachment] | None = None,
) -> InboundEmailWebhookPayload:
    provider = _optional_str(payload.get("provider")) or _optional_str(payload.get("provider_name"))
    provider = provider or DEFAULT_EMAIL_SOURCE_SYSTEM
    message_id = _extract_message_id(payload)
    from_email = _optional_str(payload.get("from")) or _optional_str(payload.get("sender"))
    to_emails = _coerce_emails(payload.get("to")) + _coerce_emails(payload.get("recipient"))
    subject = _optional_str(payload.get("subject"))
    text_body = _optional_str(payload.get("text")) or _optional_str(payload.get("body"))
    html_body = _optional_str(payload.get("html"))
    occurred_at = _parse_timestamp(payload.get("timestamp") or payload.get("received_at"))
    correlation_id = _optional_str(payload.get("correlation_id")) or _optional_str(
        payload.get("thread_id")
    )
    headers = payload.get("headers")
    if headers is not None and not isinstance(headers, MappingABC):
        headers = {"raw": str(headers)}
    parsed_attachments = (
        list(attachments) if attachments is not None else _parse_json_attachments(payload)
    )
    if not parsed_attachments:
        raise InboundEmailPayloadError("No attachments provided")
    return InboundEmailWebhookPayload(
        provider=provider,
        message_id=message_id,
        from_email=from_email,
        to_emails=tuple(dict.fromkeys(to_emails)),
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        occurred_at=occurred_at,
        correlation_id=correlation_id,
        headers=headers,
        attachments=tuple(parsed_attachments),
        raw_payload=raw_payload,
        raw_content_type=raw_content_type or DEFAULT_EMAIL_PAYLOAD_TYPE,
    )


def store_inbound_email_payload(
    *,
    gcs: GcsClient,
    bucket: str,
    tenant_id: str,
    site_id: str | None,
    provider: str,
    message_id: str,
    received_at: datetime,
    raw_payload: bytes,
    content_type: str,
) -> GcsObject:
    object_path = build_inbound_email_payload_object_path(
        tenant_id=tenant_id,
        site_id=site_id,
        provider=provider,
        message_id=message_id,
        received_at=received_at,
    )
    data = raw_payload or json.dumps({"message_id": message_id}).encode("utf-8")
    return gcs.upload_bytes(
        bucket=bucket,
        object_path=object_path,
        data=data,
        content_type=content_type or DEFAULT_EMAIL_PAYLOAD_TYPE,
        acl="private",
    )


def build_inbound_email_payload_object_path(
    *,
    tenant_id: str,
    site_id: str | None,
    provider: str,
    message_id: str,
    received_at: datetime,
) -> str:
    cleaned_tenant = tenant_id.strip()
    if not cleaned_tenant:
        raise ValueError("tenant_id must be non-empty")
    cleaned_message = _safe_segment(message_id) or "message"
    site_segment = _safe_segment(site_id) or "unscoped"
    provider_segment = _safe_segment(provider) or "unknown"
    date_path = received_at.date().strftime("%Y/%m/%d")
    return (
        f"tenants/{cleaned_tenant}/sites/{site_segment}/raw/email/"
        f"{date_path}/{provider_segment}/{cleaned_message}.json"
    )


def build_ingest_idempotency_key(tenant_id: str, message_id: str, sha256: str) -> str:
    return f"{tenant_id}|{message_id}|{sha256}"


def _build_event_id(idempotency_key: str) -> str:
    return f"evt_{_hash_string(idempotency_key)}"


def _build_document_id(tenant_id: str, message_id: str, sha256: str) -> str:
    seed = f"{tenant_id}|{message_id}|{sha256}"
    return f"doc_{_hash_string(seed)}"


def _build_ingest_event_id(idempotency_key: str) -> str:
    return f"ingest_{_hash_string(idempotency_key)}"


def _build_payload_summary(
    payload: InboundEmailWebhookPayload, raw_payload: GcsObject
) -> dict[str, Any]:
    return {
        "provider": payload.provider,
        "message_id": payload.message_id,
        "from": payload.from_email,
        "to": list(payload.to_emails),
        "subject": payload.subject,
        "text_body": payload.text_body,
        "html_body": payload.html_body,
        "occurred_at": payload.occurred_at.isoformat() if payload.occurred_at else None,
        "correlation_id": payload.correlation_id,
        "headers": payload.headers,
        "raw_payload_gcs_uri": raw_payload.gs_uri,
        "attachments": [
            {
                "attachment_id": attachment.attachment_id,
                "file_name": attachment.file_name,
                "content_type": attachment.content_type,
                "sha256": compute_sha256(attachment.data),
            }
            for attachment in payload.attachments
        ],
    }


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


def _extract_message_id(payload: Mapping[str, Any]) -> str:
    for key in (
        "provider_message_id",
        "message_id",
        "messageId",
        "Message-Id",
        "message-id",
    ):
        value = _optional_str(payload.get(key))
        if value:
            return value
    headers = payload.get("headers")
    if isinstance(headers, str):
        match = re.search(r"Message-Id:\\s*(.+)", headers, re.IGNORECASE)
        if match:
            return match.group(1).strip()
    raise InboundEmailPayloadError("Missing provider message_id")


def _parse_json_attachments(payload: Mapping[str, Any]) -> list[InboundEmailAttachment]:
    raw_attachments = payload.get("attachments", [])
    if raw_attachments is None:
        return []
    if not isinstance(raw_attachments, list):
        raise InboundEmailPayloadError("Attachments must be a list")
    attachments: list[InboundEmailAttachment] = []
    for index, item in enumerate(raw_attachments, start=1):
        if not isinstance(item, MappingABC):
            raise InboundEmailPayloadError("Attachment must be an object")
        attachment_id = _optional_str(item.get("attachment_id")) or _optional_str(
            item.get("content_id")
        )
        attachment_id = attachment_id or f"att_{index}"
        file_name = _optional_str(item.get("filename")) or _optional_str(item.get("file_name"))
        content_type = _optional_str(item.get("content_type")) or _optional_str(item.get("type"))
        content_type = content_type or DEFAULT_EMAIL_CONTENT_TYPE
        data_base64 = (
            _optional_str(item.get("data_base64"))
            or _optional_str(item.get("data"))
            or _optional_str(item.get("content"))
            or _optional_str(item.get("base64"))
        )
        if not data_base64:
            raise InboundEmailPayloadError("Attachment missing base64 data")
        try:
            data = base64.b64decode(data_base64, validate=True)
        except Exception as exc:
            raise InboundEmailPayloadError("Attachment base64 decode failed") from exc
        attachments.append(
            InboundEmailAttachment(
                attachment_id=attachment_id,
                file_name=file_name,
                content_type=content_type,
                data=data,
            )
        )
    return attachments


def _parse_timestamp(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _coerce_datetime(value)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        if stripped.isdigit():
            return datetime.fromtimestamp(int(stripped), tz=timezone.utc)
        try:
            return datetime.fromisoformat(stripped.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _coerce_emails(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, IterableABC) and not isinstance(value, (str, bytes, MappingABC)):
        items = value
    else:
        items = re.split(r"[;,]", str(value))
    return [item.strip() for item in items if isinstance(item, str) and item.strip()]


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return str(value)


def _safe_segment(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    cleaned = cleaned.strip("._")
    return cleaned or None


def _coerce_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value
