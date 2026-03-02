from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict

from google.cloud import storage


@dataclass(frozen=True)
class GcsObject:
    gs_uri: str
    content_type: str
    size_bytes: int
    uploaded_at: datetime
    acl: str | None = None


class GcsClient:
    def upload_bytes(
        self,
        bucket: str,
        object_path: str,
        data: bytes,
        content_type: str,
        acl: str | None = None,
    ) -> GcsObject:
        raise NotImplementedError

    def signed_url(self, gs_uri: str, ttl_seconds: int) -> str:
        raise NotImplementedError


class InMemoryGcsClient(GcsClient):
    def __init__(self) -> None:
        self._objects: Dict[str, GcsObject] = {}
        self._blobs: Dict[str, bytes] = {}

    def upload_bytes(
        self,
        bucket: str,
        object_path: str,
        data: bytes,
        content_type: str,
        acl: str | None = None,
    ) -> GcsObject:
        gs_uri = f"gs://{bucket}/{object_path}"
        obj = GcsObject(
            gs_uri=gs_uri,
            content_type=content_type,
            size_bytes=len(data),
            uploaded_at=datetime.now(timezone.utc),
            acl=acl,
        )
        self._objects[gs_uri] = obj
        self._blobs[gs_uri] = data
        return obj

    def signed_url(self, gs_uri: str, ttl_seconds: int) -> str:
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
        path = gs_uri.replace("gs://", "")
        return f"https://signed.example/{path}?expires={int(expires_at.timestamp())}"

    def get_bytes(self, gs_uri: str) -> bytes:
        return self._blobs[gs_uri]

    def get_object(self, gs_uri: str) -> GcsObject:
        return self._objects[gs_uri]


class GoogleCloudGcsClient(GcsClient):
    def __init__(self, client: storage.Client | None = None) -> None:
        self._client = client or storage.Client()

    def upload_bytes(
        self,
        bucket: str,
        object_path: str,
        data: bytes,
        content_type: str,
        acl: str | None = None,
    ) -> GcsObject:
        resolved_bucket = self._client.bucket(bucket)
        blob = resolved_bucket.blob(object_path)
        blob.upload_from_string(data, content_type=content_type)
        if acl and acl.lower() in {"public", "public-read", "publicread", "allusers", "all-users"}:
            blob.make_public()
        gs_uri = f"gs://{bucket}/{object_path}"
        return GcsObject(
            gs_uri=gs_uri,
            content_type=content_type,
            size_bytes=len(data),
            uploaded_at=datetime.now(timezone.utc),
            acl=acl,
        )

    def signed_url(self, gs_uri: str, ttl_seconds: int) -> str:
        blob = storage.Blob.from_string(gs_uri, client=self._client)
        return blob.generate_signed_url(
            version="v4",
            expiration=timedelta(seconds=ttl_seconds),
            method="GET",
        )
