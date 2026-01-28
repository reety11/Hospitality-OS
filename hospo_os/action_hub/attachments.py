from __future__ import annotations

import os
import re
from dataclasses import dataclass

from hospo_os.storage.gcs import GcsClient, GcsObject

DEFAULT_ATTACHMENTS_BUCKET_ENV = "HOSPO_GCS_ATTACHMENTS_BUCKET"
DEFAULT_ATTACHMENTS_ACL = "private"


@dataclass(frozen=True)
class StoredAttachment:
    gs_uri: str
    content_type: str
    size_bytes: int
    file_name: str | None


class AttachmentStore:
    def __init__(
        self,
        *,
        gcs: GcsClient,
        bucket: str,
        acl: str | None = DEFAULT_ATTACHMENTS_ACL,
    ) -> None:
        self._gcs = gcs
        self._bucket = bucket
        self._acl = acl

    def store_email_attachment(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        message_id: str,
        attachment_id: str,
        file_name: str | None,
        data: bytes,
        content_type: str,
    ) -> StoredAttachment:
        return store_email_attachment(
            gcs=self._gcs,
            bucket=self._bucket,
            tenant_id=tenant_id,
            site_id=site_id,
            message_id=message_id,
            attachment_id=attachment_id,
            file_name=file_name,
            data=data,
            content_type=content_type,
            acl=self._acl,
        )


def resolve_attachments_bucket(default_bucket: str | None = None) -> str:
    bucket = os.environ.get(DEFAULT_ATTACHMENTS_BUCKET_ENV)
    if bucket:
        return bucket
    if default_bucket:
        return default_bucket
    return "hospo-attachments"


def _safe_filename(value: str | None) -> str:
    if not value:
        return "attachment"
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    cleaned = cleaned.strip("._")
    return cleaned or "attachment"


def store_email_attachment(
    *,
    gcs: GcsClient,
    bucket: str,
    tenant_id: str,
    site_id: str | None,
    message_id: str,
    attachment_id: str,
    file_name: str | None,
    data: bytes,
    content_type: str,
    acl: str | None = DEFAULT_ATTACHMENTS_ACL,
) -> StoredAttachment:
    site_segment = site_id or "unscoped"
    safe_name = _safe_filename(file_name)
    object_path = (
        f"tenants/{tenant_id}/sites/{site_segment}/email/{message_id}/"
        f"{attachment_id}-{safe_name}"
    )
    uploaded = gcs.upload_bytes(
        bucket=bucket,
        object_path=object_path,
        data=data,
        content_type=content_type,
        acl=acl,
    )
    return StoredAttachment(
        gs_uri=uploaded.gs_uri,
        content_type=uploaded.content_type,
        size_bytes=uploaded.size_bytes,
        file_name=file_name,
    )


def coerce_gcs_uri(obj: GcsObject | None) -> str | None:
    if obj is None:
        return None
    return obj.gs_uri
