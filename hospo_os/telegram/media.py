from __future__ import annotations

from dataclasses import dataclass

from hospo_os.storage.gcs import GcsClient


@dataclass(frozen=True)
class StoredMedia:
    gs_uri: str
    signed_url: str
    content_type: str
    size_bytes: int


def store_telegram_media(
    *,
    gcs: GcsClient,
    bucket: str,
    tenant_id: str,
    site_id: str | None,
    update_id: str,
    file_id: str,
    data: bytes,
    content_type: str,
    signed_url_ttl_seconds: int,
    acl: str | None = None,
) -> StoredMedia:
    site_segment = site_id or "unscoped"
    object_path = f"tenants/{tenant_id}/sites/{site_segment}/telegram/{update_id}/{file_id}"
    uploaded = gcs.upload_bytes(
        bucket=bucket,
        object_path=object_path,
        data=data,
        content_type=content_type,
        acl=acl,
    )
    signed_url = gcs.signed_url(uploaded.gs_uri, signed_url_ttl_seconds)
    return StoredMedia(
        gs_uri=uploaded.gs_uri,
        signed_url=signed_url,
        content_type=uploaded.content_type,
        size_bytes=uploaded.size_bytes,
    )
