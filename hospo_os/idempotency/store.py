from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict


class IdempotencyError(RuntimeError):
    pass


@dataclass(frozen=True)
class IdempotencyRecord:
    key: str
    created_at: datetime


class IdempotencyStore:
    """In-memory idempotency store for tests and local runs."""

    def __init__(self) -> None:
        self._records: Dict[str, IdempotencyRecord] = {}

    def check_and_record(self, key: str) -> bool:
        """Return True if this key is new and record it; False if already exists."""
        if key in self._records:
            return False
        self._records[key] = IdempotencyRecord(key=key, created_at=datetime.now(timezone.utc))
        return True

    def require_new(self, key: str) -> None:
        if not self.check_and_record(key):
            raise IdempotencyError(f"Duplicate idempotency key: {key}")


def build_telegram_update_key(tenant_id: str, update_id: str) -> str:
    return f"{tenant_id}:telegram:update_id:{update_id}"


def build_telegram_callback_key(tenant_id: str, callback_query_id: str) -> str:
    return f"{tenant_id}:telegram:callback_query_id:{callback_query_id}"


def build_email_provider_key(tenant_id: str, provider: str, message_id: str) -> str:
    return f"{tenant_id}:{provider}:message_id:{message_id}"


def build_provider_message_key(tenant_id: str, provider: str, message_id: str) -> str:
    return build_email_provider_key(tenant_id, provider, message_id)
