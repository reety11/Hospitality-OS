from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class ChatBinding:
    tenant_id: str
    provider: str
    chat_id: str
    site_id: str
    chat_purpose: str
    created_at: datetime
    created_by: str


class ChatBindingStore:
    def bind(
        self,
        *,
        tenant_id: str,
        provider: str,
        chat_id: str,
        site_id: str,
        chat_purpose: str,
        created_by: str,
    ) -> ChatBinding:
        raise NotImplementedError

    def lookup(self, tenant_id: str, provider: str, chat_id: str) -> ChatBinding | None:
        raise NotImplementedError

    def list_all(self) -> list[ChatBinding]:
        raise NotImplementedError


class InMemoryChatBindingStore(ChatBindingStore):
    def __init__(self) -> None:
        self._bindings: dict[tuple[str, str, str], ChatBinding] = {}

    def bind(
        self,
        *,
        tenant_id: str,
        provider: str,
        chat_id: str,
        site_id: str,
        chat_purpose: str,
        created_by: str,
    ) -> ChatBinding:
        binding = ChatBinding(
            tenant_id=tenant_id,
            provider=provider,
            chat_id=chat_id,
            site_id=site_id,
            chat_purpose=chat_purpose,
            created_at=datetime.now(timezone.utc),
            created_by=created_by,
        )
        self._bindings[(tenant_id, provider, chat_id)] = binding
        return binding

    def lookup(self, tenant_id: str, provider: str, chat_id: str) -> ChatBinding | None:
        return self._bindings.get((tenant_id, provider, chat_id))

    def list_all(self) -> list[ChatBinding]:
        return list(self._bindings.values())
