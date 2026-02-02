from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List


@dataclass(frozen=True)
class WhatsAppOutboundMessage:
    message_id: str
    to: str
    body: str
    sent_at: datetime


class WhatsAppClient:
    def send_message(self, *, to: str, body: str) -> WhatsAppOutboundMessage:
        raise NotImplementedError

    def list_sent(self) -> list[WhatsAppOutboundMessage]:
        raise NotImplementedError


class InMemoryWhatsAppClient(WhatsAppClient):
    def __init__(self) -> None:
        self._sent: List[WhatsAppOutboundMessage] = []
        self._counter = 0

    def send_message(self, *, to: str, body: str) -> WhatsAppOutboundMessage:
        self._counter += 1
        message = WhatsAppOutboundMessage(
            message_id=str(self._counter),
            to=to,
            body=body,
            sent_at=datetime.now(timezone.utc),
        )
        self._sent.append(message)
        return message

    def list_sent(self) -> list[WhatsAppOutboundMessage]:
        return list(self._sent)


class TwilioWhatsAppAdapter(WhatsAppClient):
    """Stubbed Twilio WhatsApp adapter (no network calls)."""

    def __init__(self, *, account_sid: str, auth_token: str, from_number: str) -> None:
        self._account_sid = account_sid
        self._auth_token = auth_token
        self._from_number = from_number
        self._counter = 0
        self._sent: List[WhatsAppOutboundMessage] = []

    @property
    def from_number(self) -> str:
        return self._from_number

    def send_message(self, *, to: str, body: str) -> WhatsAppOutboundMessage:
        self._counter += 1
        message = WhatsAppOutboundMessage(
            message_id=f"twilio_stub_{self._counter}",
            to=to,
            body=body,
            sent_at=datetime.now(timezone.utc),
        )
        self._sent.append(message)
        return message

    def list_sent(self) -> list[WhatsAppOutboundMessage]:
        return list(self._sent)


__all__ = [
    "InMemoryWhatsAppClient",
    "TwilioWhatsAppAdapter",
    "WhatsAppClient",
    "WhatsAppOutboundMessage",
]
