from __future__ import annotations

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
