from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class SourceMessage:
    tenant_id: str
    site_id: str | None
    provider: str
    provider_message_id: str
    message_kind: str
    chat_id: str | None
    from_id: str | None
    thread_id: str | None
    reply_to_provider_message_id: str | None
    received_at: datetime
    message_text: str | None
    media_count: int | None
    raw_gcs_uri: str
    attachment_gcs_uris: list[str]


class SourceMessageStore:
    def record(self, message: SourceMessage) -> bool:
        raise NotImplementedError

    def list_all(self) -> list[SourceMessage]:
        raise NotImplementedError


class InMemorySourceMessageStore(SourceMessageStore):
    def __init__(self) -> None:
        self._messages: dict[tuple[str, str, str], SourceMessage] = {}

    def record(self, message: SourceMessage) -> bool:
        key = (message.tenant_id, message.provider, message.provider_message_id)
        if key in self._messages:
            return False
        self._messages[key] = message
        return True

    def list_all(self) -> list[SourceMessage]:
        return list(self._messages.values())
