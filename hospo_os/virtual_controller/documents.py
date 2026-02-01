from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone

from hospo_os.storage.gcs import GcsClient, GcsObject

DEFAULT_VC_DOCS_BUCKET_ENV = "HOSPO_GCS_RAW_BUCKET"
DEFAULT_VC_DOCS_ACL = "private"
_PUBLIC_ACLS = {"public", "public-read", "publicread", "allusers", "all-users"}


@dataclass(frozen=True)
class VirtualControllerDocumentRecord:
    tenant_id: str
    site_id: str | None
    document_id: str
    file_name: str
    content_type: str
    sha256: str
    gcs_uri: str
    received_at: datetime
    created_at: datetime


@dataclass(frozen=True)
class StoredVirtualControllerDocument:
    record: VirtualControllerDocumentRecord
    gcs_object: GcsObject


class VirtualControllerDocumentStore:
    def add(self, record: VirtualControllerDocumentRecord) -> VirtualControllerDocumentRecord:
        raise NotImplementedError

    def get(self, tenant_id: str, document_id: str) -> VirtualControllerDocumentRecord:
        raise NotImplementedError


class InMemoryVirtualControllerDocumentStore(VirtualControllerDocumentStore):
    def __init__(self) -> None:
        self._records: dict[tuple[str, str], VirtualControllerDocumentRecord] = {}

    def add(self, record: VirtualControllerDocumentRecord) -> VirtualControllerDocumentRecord:
        key = (record.tenant_id, record.document_id)
        if key in self._records:
            raise ValueError("Document already exists")
        self._records[key] = record
        return record

    def get(self, tenant_id: str, document_id: str) -> VirtualControllerDocumentRecord:
        return self._records[(tenant_id, document_id)]


def resolve_virtual_controller_docs_bucket(default_bucket: str | None = None) -> str:
    bucket = os.environ.get(DEFAULT_VC_DOCS_BUCKET_ENV)
    if bucket:
        return bucket
    if default_bucket:
        return default_bucket
    return "hospo-raw"


def build_virtual_controller_document_object_path(
    *,
    tenant_id: str,
    site_id: str | None,
    document_id: str,
    received_at: datetime | date,
    file_name: str | None,
) -> str:
    cleaned_tenant = tenant_id.strip()
    if not cleaned_tenant:
        raise ValueError("tenant_id must be non-empty")
    cleaned_document = document_id.strip()
    if not cleaned_document:
        raise ValueError("document_id must be non-empty")
    site_segment = _safe_segment(site_id) or "unscoped"
    safe_name = _safe_filename(file_name)
    date_part = received_at.date() if isinstance(received_at, datetime) else received_at
    date_path = f"{date_part.year:04d}/{date_part.month:02d}/{date_part.day:02d}"
    return (
        f"tenants/{cleaned_tenant}/sites/{site_segment}/raw/invoices/"
        f"{date_path}/{cleaned_document}/{safe_name}"
    )


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def store_virtual_controller_document(
    *,
    gcs: GcsClient,
    store: VirtualControllerDocumentStore,
    bucket: str,
    tenant_id: str,
    site_id: str | None,
    document_id: str,
    file_name: str | None,
    data: bytes,
    content_type: str,
    received_at: datetime | None = None,
    now: datetime | None = None,
    acl: str | None = DEFAULT_VC_DOCS_ACL,
) -> StoredVirtualControllerDocument:
    timestamp = now or datetime.now(timezone.utc)
    received_timestamp = _coerce_datetime(received_at or timestamp)
    sha256 = compute_sha256(data)
    object_path = build_virtual_controller_document_object_path(
        tenant_id=tenant_id,
        site_id=site_id,
        document_id=document_id,
        received_at=received_timestamp,
        file_name=file_name,
    )
    effective_acl = _require_private_acl(acl)
    uploaded = gcs.upload_bytes(
        bucket=bucket,
        object_path=object_path,
        data=data,
        content_type=content_type,
        acl=effective_acl,
    )
    safe_name = _safe_filename(file_name)
    record = VirtualControllerDocumentRecord(
        tenant_id=tenant_id,
        site_id=site_id,
        document_id=document_id,
        file_name=file_name or safe_name,
        content_type=content_type,
        sha256=sha256,
        gcs_uri=uploaded.gs_uri,
        received_at=received_timestamp,
        created_at=timestamp,
    )
    store.add(record)
    return StoredVirtualControllerDocument(record=record, gcs_object=uploaded)


def generate_virtual_controller_signed_url(
    *,
    gcs: GcsClient,
    gs_uri: str,
    ttl_seconds: int,
) -> str:
    if ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be positive")
    return gcs.signed_url(gs_uri, ttl_seconds)


def _safe_filename(value: str | None) -> str:
    if not value:
        return "document"
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    cleaned = cleaned.strip("._")
    return cleaned or "document"


def _safe_segment(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    cleaned = cleaned.strip("._")
    return cleaned or None


def _require_private_acl(acl: str | None) -> str:
    resolved = (acl or DEFAULT_VC_DOCS_ACL).strip()
    if resolved.lower() in _PUBLIC_ACLS:
        raise ValueError("GCS ACL must not be public")
    return resolved


def _coerce_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value
