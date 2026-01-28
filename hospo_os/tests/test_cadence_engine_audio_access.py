from __future__ import annotations

from hospo_os.cadence_engine.audio_access import signed_audio_url
from hospo_os.storage.gcs import GcsClient, GcsObject


class DummyGcs(GcsClient):
    def __init__(self) -> None:
        self.last_ttl: int | None = None

    def upload_bytes(self, *args, **kwargs) -> GcsObject:  # pragma: no cover - not used
        raise NotImplementedError

    def signed_url(self, gs_uri: str, ttl_seconds: int) -> str:
        self.last_ttl = ttl_seconds
        return f"signed://{gs_uri}"


def test_signed_audio_url_uses_tenant_storage_ttl() -> None:
    gcs = DummyGcs()
    tenant_config = {"storage_security": {"signed_url_ttl_seconds": 123}}
    url = signed_audio_url(
        gcs=gcs,
        tenant_config=tenant_config,
        gs_uri="gs://bucket/audio",
    )
    assert url == "signed://gs://bucket/audio"
    assert gcs.last_ttl == 123
