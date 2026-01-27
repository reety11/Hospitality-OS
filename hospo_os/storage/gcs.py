from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict


@dataclass(frozen=True)
class GcsObject:
    gs_uri: str
    content_type: str
    size_bytes: int
    uploaded_at: datetime


class GcsClient:
    def upload_bytes(
        self,
        bucket: str,
        object_path: str,
        data: bytes,
        content_type: str,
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
    ) -> GcsObject:
        gs_uri = f"gs://{bucket}/{object_path}"
        obj = GcsObject(
            gs_uri=gs_uri,
            content_type=content_type,
            size_bytes=len(data),
            uploaded_at=datetime.now(timezone.utc),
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
