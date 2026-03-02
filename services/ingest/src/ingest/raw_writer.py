from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Protocol


class _GcsBucket(Protocol):
    def blob(self, name: str) -> Any: ...


class _GcsClient(Protocol):
    def bucket(self, bucket_name: str) -> _GcsBucket: ...


@dataclass(frozen=True)
class RawWriteTarget:
    """Resolved write location.

    Exactly one of `gcs_uri` or `local_path` is set.
    """

    gcs_uri: str | None
    local_path: Path | None


def raw_extract_object_name(
    *,
    provider: str,
    site_id: str,
    business_date: date,
    timestamp: datetime,
) -> str:
    if timestamp.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    ts = timestamp.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return (
        f"raw/{provider}/{site_id}/{business_date.isoformat()}/{ts}.json"
    )


def resolve_raw_write_target(
    *,
    raw_bucket: str | None,
    provider: str,
    site_id: str,
    business_date: date,
    timestamp: datetime,
    base_dir: Path | None = None,
) -> RawWriteTarget:
    object_name = raw_extract_object_name(
        provider=provider,
        site_id=site_id,
        business_date=business_date,
        timestamp=timestamp,
    )

    if raw_bucket:
        return RawWriteTarget(gcs_uri=f"gs://{raw_bucket}/{object_name}", local_path=None)

    base = Path("./data") if base_dir is None else base_dir
    local_path = base / object_name
    return RawWriteTarget(gcs_uri=None, local_path=local_path)


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode(
        "utf-8"
    )


class RawExtractWriter:
    def __init__(
        self,
        *,
        raw_bucket: str | None = None,
        gcs_client: _GcsClient | None = None,
        base_dir: Path | None = None,
    ) -> None:
        self._raw_bucket = raw_bucket or os.environ.get("RAW_BUCKET")
        self._gcs_client = gcs_client
        self._base_dir = base_dir

    def write_json(
        self,
        *,
        provider: str,
        site_id: str,
        business_date: date,
        payload: Any,
        timestamp: datetime | None = None,
    ) -> RawWriteTarget:
        ts = timestamp or datetime.now(timezone.utc)
        target = resolve_raw_write_target(
            raw_bucket=self._raw_bucket,
            provider=provider,
            site_id=site_id,
            business_date=business_date,
            timestamp=ts,
            base_dir=self._base_dir,
        )

        content = _json_bytes(payload)
        if target.gcs_uri:
            if self._gcs_client is None:
                raise ValueError("gcs_client is required when RAW_BUCKET is set")
            object_name = target.gcs_uri.split(f"gs://{self._raw_bucket}/", 1)[1]
            bucket = self._gcs_client.bucket(str(self._raw_bucket))
            blob = bucket.blob(object_name)
            blob.upload_from_string(content, content_type="application/json")
            return target

        if target.local_path is None:
            raise AssertionError("expected local_path when gcs_uri is not set")
        target.local_path.parent.mkdir(parents=True, exist_ok=True)
        target.local_path.write_bytes(content)
        return target

