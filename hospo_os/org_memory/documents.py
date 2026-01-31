from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable

from hospo_os.auth.rbac import normalize_role
from hospo_os.storage.gcs import GcsClient, GcsObject

DEFAULT_ORG_MEMORY_DOCS_BUCKET_ENV = "HOSPO_GCS_RAW_BUCKET"
DEFAULT_ORG_MEMORY_DOCS_ACL = "private"
_PUBLIC_ACLS = {"public", "public-read", "publicread", "allusers", "all-users"}


@dataclass(frozen=True)
class OrgMemoryDocumentRecord:
    tenant_id: str
    doc_id: str
    version: int
    sha256: str
    title: str | None
    doc_type: str | None
    mime_type: str
    file_name: str
    raw_gcs_uri: str
    site_scope: tuple[str, ...] | None
    allowed_roles: tuple[str, ...] | None
    uploaded_by_user_id: str | None
    status: str
    ingestion_error: str | None
    chunk_count: int | None
    token_estimate: int | None
    embedding_job_ids: tuple[str, ...] | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


@dataclass(frozen=True)
class StoredOrgMemoryDocument:
    record: OrgMemoryDocumentRecord
    gcs_object: GcsObject
    dedupe_source: OrgMemoryDocumentRecord | None
    reuse_embeddings: bool


class OrgMemoryDocumentStore:
    def add(self, record: OrgMemoryDocumentRecord) -> OrgMemoryDocumentRecord:
        raise NotImplementedError

    def update(self, record: OrgMemoryDocumentRecord) -> OrgMemoryDocumentRecord:
        raise NotImplementedError

    def list_for_tenant(self, tenant_id: str) -> list[OrgMemoryDocumentRecord]:
        raise NotImplementedError

    def list_versions(self, tenant_id: str, doc_id: str) -> list[OrgMemoryDocumentRecord]:
        raise NotImplementedError

    def find_active_by_sha256(self, tenant_id: str, sha256: str) -> OrgMemoryDocumentRecord | None:
        raise NotImplementedError


class InMemoryOrgMemoryDocumentStore(OrgMemoryDocumentStore):
    def __init__(self) -> None:
        self._records: dict[tuple[str, str, int], OrgMemoryDocumentRecord] = {}

    def add(self, record: OrgMemoryDocumentRecord) -> OrgMemoryDocumentRecord:
        key = (record.tenant_id, record.doc_id, record.version)
        if key in self._records:
            raise ValueError("Document version already exists")
        self._records[key] = record
        return record

    def update(self, record: OrgMemoryDocumentRecord) -> OrgMemoryDocumentRecord:
        key = (record.tenant_id, record.doc_id, record.version)
        if key not in self._records:
            raise KeyError("Document version does not exist")
        self._records[key] = record
        return record

    def list_for_tenant(self, tenant_id: str) -> list[OrgMemoryDocumentRecord]:
        return [record for record in self._records.values() if record.tenant_id == tenant_id]

    def list_versions(self, tenant_id: str, doc_id: str) -> list[OrgMemoryDocumentRecord]:
        return [
            record
            for record in self._records.values()
            if record.tenant_id == tenant_id and record.doc_id == doc_id
        ]

    def find_active_by_sha256(self, tenant_id: str, sha256: str) -> OrgMemoryDocumentRecord | None:
        for record in self._records.values():
            if (
                record.tenant_id == tenant_id
                and record.sha256 == sha256
                and record.deleted_at is None
            ):
                return record
        return None


def resolve_org_memory_docs_bucket(default_bucket: str | None = None) -> str:
    bucket = os.environ.get(DEFAULT_ORG_MEMORY_DOCS_BUCKET_ENV)
    if bucket:
        return bucket
    if default_bucket:
        return default_bucket
    return "hospo-raw"


def build_org_memory_doc_object_path(
    *,
    tenant_id: str,
    doc_id: str,
    version: int,
    file_name: str,
) -> str:
    cleaned_tenant = tenant_id.strip()
    if not cleaned_tenant:
        raise ValueError("tenant_id must be non-empty")
    cleaned_doc = doc_id.strip()
    if not cleaned_doc:
        raise ValueError("doc_id must be non-empty")
    if version < 1:
        raise ValueError("version must be >= 1")
    safe_name = _safe_filename(file_name)
    return f"tenants/{cleaned_tenant}/org_memory/docs/{cleaned_doc}/v{version}/{safe_name}"


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def resolve_next_doc_version(
    *,
    store: OrgMemoryDocumentStore,
    tenant_id: str,
    doc_id: str,
) -> int:
    versions = store.list_versions(tenant_id, doc_id)
    if not versions:
        return 1
    return max(record.version for record in versions) + 1


def store_org_memory_document(
    *,
    gcs: GcsClient,
    store: OrgMemoryDocumentStore,
    bucket: str,
    tenant_id: str,
    doc_id: str,
    file_name: str,
    data: bytes,
    content_type: str,
    title: str | None = None,
    doc_type: str | None = None,
    site_scope: Iterable[str] | None = None,
    allowed_roles: Iterable[str] | None = None,
    uploaded_by_user_id: str | None = None,
    now: datetime | None = None,
    acl: str | None = DEFAULT_ORG_MEMORY_DOCS_ACL,
    force_reembed: bool = False,
) -> StoredOrgMemoryDocument:
    sha256 = compute_sha256(data)
    dedupe_source = store.find_active_by_sha256(tenant_id, sha256)
    version = resolve_next_doc_version(store=store, tenant_id=tenant_id, doc_id=doc_id)
    object_path = build_org_memory_doc_object_path(
        tenant_id=tenant_id,
        doc_id=doc_id,
        version=version,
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
    timestamp = now or datetime.now(timezone.utc)
    record = OrgMemoryDocumentRecord(
        tenant_id=tenant_id,
        doc_id=doc_id,
        version=version,
        sha256=sha256,
        title=title,
        doc_type=doc_type,
        mime_type=content_type,
        file_name=file_name,
        raw_gcs_uri=uploaded.gs_uri,
        site_scope=tuple(site_scope) if site_scope is not None else None,
        allowed_roles=tuple(allowed_roles) if allowed_roles is not None else None,
        uploaded_by_user_id=uploaded_by_user_id,
        status="uploaded",
        ingestion_error=None,
        chunk_count=None,
        token_estimate=None,
        embedding_job_ids=None,
        created_at=timestamp,
        updated_at=timestamp,
        deleted_at=None,
    )
    store.add(record)
    reuse_embeddings = bool(dedupe_source) and not force_reembed
    return StoredOrgMemoryDocument(
        record=record,
        gcs_object=uploaded,
        dedupe_source=dedupe_source,
        reuse_embeddings=reuse_embeddings,
    )


def generate_org_memory_signed_url(
    *,
    gcs: GcsClient,
    gs_uri: str,
    ttl_seconds: int,
    requester_roles: Iterable[str] | None = None,
    allowed_roles: Iterable[str] | None = None,
    is_service_account: bool = False,
) -> str:
    if is_service_account:
        return gcs.signed_url(gs_uri, ttl_seconds)
    if not _roles_overlap(requester_roles, allowed_roles):
        raise PermissionError("Requester is not authorized to generate signed URL")
    return gcs.signed_url(gs_uri, ttl_seconds)


def _roles_overlap(
    requester_roles: Iterable[str] | None,
    allowed_roles: Iterable[str] | None,
) -> bool:
    if not requester_roles or not allowed_roles:
        return False
    requester_set = {normalize_role(role) for role in requester_roles}
    allowed_set = {normalize_role(role) for role in allowed_roles}
    return bool(requester_set & allowed_set)


def _safe_filename(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    cleaned = cleaned.strip("._")
    return cleaned or "document"


def _require_private_acl(acl: str | None) -> str:
    resolved = (acl or DEFAULT_ORG_MEMORY_DOCS_ACL).strip()
    if resolved.lower() in _PUBLIC_ACLS:
        raise ValueError("GCS ACL must not be public")
    return resolved
