from __future__ import annotations

from typing import Any, Mapping

from hospo_os.storage.gcs import GcsClient

DEFAULT_SIGNED_URL_TTL_SECONDS = 3600


def signed_audio_url(
    *,
    gcs: GcsClient,
    tenant_config: Mapping[str, Any],
    gs_uri: str,
) -> str:
    storage = tenant_config.get("storage_security") if isinstance(tenant_config, Mapping) else None
    ttl_raw = storage.get("signed_url_ttl_seconds") if isinstance(storage, Mapping) else None
    ttl_seconds = _safe_int(ttl_raw, DEFAULT_SIGNED_URL_TTL_SECONDS)
    return gcs.signed_url(gs_uri, ttl_seconds)


def _safe_int(value: Any, default: int) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value)
    return default
