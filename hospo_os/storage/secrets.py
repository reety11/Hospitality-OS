from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping
from uuid import uuid4


class SecretNotFoundError(KeyError):
    pass


@dataclass(frozen=True)
class SecretRecord:
    secret_ref: str
    tenant_id: str
    connector_name: str
    external_account_id: str
    payload: Mapping[str, Any]
    created_at: datetime

    def as_dict(self) -> dict[str, Any]:
        return {
            "secret_ref": self.secret_ref,
            "tenant_id": self.tenant_id,
            "connector_name": self.connector_name,
            "external_account_id": self.external_account_id,
            "payload": dict(self.payload),
            "created_at": self.created_at.isoformat(),
        }


class SecretManager:
    def store(
        self,
        *,
        tenant_id: str,
        connector_name: str,
        external_account_id: str,
        payload: Mapping[str, Any],
        created_at: datetime | None = None,
    ) -> SecretRecord:
        raise NotImplementedError

    def fetch(self, secret_ref: str) -> SecretRecord:
        raise NotImplementedError


class InMemorySecretManager(SecretManager):
    def __init__(self) -> None:
        self._secrets: dict[str, SecretRecord] = {}

    def store(
        self,
        *,
        tenant_id: str,
        connector_name: str,
        external_account_id: str,
        payload: Mapping[str, Any],
        created_at: datetime | None = None,
    ) -> SecretRecord:
        issued_at = created_at or datetime.now(timezone.utc)
        secret_ref = f"secret://{tenant_id}/{connector_name}/{external_account_id}/{uuid4().hex}"
        record = SecretRecord(
            secret_ref=secret_ref,
            tenant_id=tenant_id,
            connector_name=connector_name,
            external_account_id=external_account_id,
            payload=dict(payload),
            created_at=issued_at,
        )
        self._secrets[secret_ref] = record
        return record

    def fetch(self, secret_ref: str) -> SecretRecord:
        record = self._secrets.get(secret_ref)
        if not record:
            raise SecretNotFoundError(f"Secret ref not found: {secret_ref}")
        return record

    def list_refs(self) -> list[str]:
        return list(self._secrets.keys())


class GcpSecretManager(SecretManager):
    def __init__(self, project_id: str | None = None) -> None:
        try:
            from google.cloud import secretmanager  # type: ignore[import-not-found]
            from google.api_core import exceptions as gcp_exceptions  # type: ignore[import-not-found]
        except Exception as exc:  # pragma: no cover - import guard
            raise RuntimeError(
                "google-cloud-secret-manager is required for GcpSecretManager"
            ) from exc
        resolved_project = project_id or os.environ.get("HOSPO_GCP_PROJECT")
        if not resolved_project:
            raise RuntimeError("HOSPO_GCP_PROJECT is required for GcpSecretManager")
        self._project_id = resolved_project
        self._client = secretmanager.SecretManagerServiceClient()
        self._gcp_exceptions = gcp_exceptions

    def store(
        self,
        *,
        tenant_id: str,
        connector_name: str,
        external_account_id: str,
        payload: Mapping[str, Any],
        created_at: datetime | None = None,
    ) -> SecretRecord:
        issued_at = created_at or datetime.now(timezone.utc)
        secret_id = _build_secret_id(tenant_id, connector_name, external_account_id)
        parent = f"projects/{self._project_id}"
        try:
            secret = self._client.create_secret(
                parent=parent,
                secret_id=secret_id,
                secret={
                    "replication": {"automatic": {}},
                    "labels": {
                        "tenant": _safe_label(tenant_id),
                        "connector": _safe_label(connector_name),
                    },
                },
            )
        except self._gcp_exceptions.AlreadyExists:
            secret = self._client.get_secret(name=f"{parent}/secrets/{secret_id}")
        payload_bytes = json.dumps(payload).encode("utf-8")
        version = self._client.add_secret_version(
            parent=secret.name,
            payload={"data": payload_bytes},
        )
        version_id = version.name.split("/")[-1]
        secret_ref = _build_gcp_secret_ref(
            tenant_id=tenant_id,
            connector_name=connector_name,
            external_account_id=external_account_id,
            secret_id=secret_id,
            version=version_id,
        )
        return SecretRecord(
            secret_ref=secret_ref,
            tenant_id=tenant_id,
            connector_name=connector_name,
            external_account_id=external_account_id,
            payload=dict(payload),
            created_at=issued_at,
        )

    def fetch(self, secret_ref: str) -> SecretRecord:
        parsed = _parse_gcp_secret_ref(secret_ref)
        secret_name = (
            f"projects/{self._project_id}/secrets/{parsed['secret_id']}"
            f"/versions/{parsed['version']}"
        )
        response = self._client.access_secret_version(name=secret_name)
        payload = json.loads(response.payload.data.decode("utf-8"))
        return SecretRecord(
            secret_ref=secret_ref,
            tenant_id=parsed["tenant_id"],
            connector_name=parsed["connector_name"],
            external_account_id=parsed["external_account_id"],
            payload=payload,
            created_at=datetime.now(timezone.utc),
        )


def _safe_label(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "-", value).strip("-").lower()
    return cleaned[:60] if cleaned else "unknown"


def _build_secret_id(tenant_id: str, connector_name: str, external_account_id: str) -> str:
    base = f"hospo-{tenant_id}-{connector_name}-{external_account_id}-{uuid4().hex[:8]}"
    return _safe_label(base)


def _build_gcp_secret_ref(
    *,
    tenant_id: str,
    connector_name: str,
    external_account_id: str,
    secret_id: str,
    version: str,
) -> str:
    return (
        "gcp-secret://" f"{tenant_id}/{connector_name}/{external_account_id}/{secret_id}/{version}"
    )


def _parse_gcp_secret_ref(secret_ref: str) -> dict[str, str]:
    if not secret_ref.startswith("gcp-secret://"):
        raise SecretNotFoundError(f"Unsupported secret ref: {secret_ref}")
    parts = secret_ref.split("/", 6)
    if len(parts) != 7:
        raise SecretNotFoundError(f"Malformed secret ref: {secret_ref}")
    return {
        "tenant_id": parts[2],
        "connector_name": parts[3],
        "external_account_id": parts[4],
        "secret_id": parts[5],
        "version": parts[6],
    }
