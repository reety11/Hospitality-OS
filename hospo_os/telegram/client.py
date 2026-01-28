from __future__ import annotations

from dataclasses import dataclass
from typing import List


@dataclass(frozen=True)
class TelegramInlineButton:
    text: str
    callback_data: str


@dataclass(frozen=True)
class TelegramOutboundMessage:
    message_id: str
    chat_id: str
    text: str
    reply_markup: list[list[TelegramInlineButton]] | None


class TelegramClient:
    def send_message(
        self,
        *,
        chat_id: str,
        text: str,
        reply_markup: list[list[TelegramInlineButton]] | None = None,
    ) -> TelegramOutboundMessage:
        raise NotImplementedError

    def edit_message(
        self,
        *,
        chat_id: str,
        message_id: str,
        text: str,
        reply_markup: list[list[TelegramInlineButton]] | None = None,
    ) -> TelegramOutboundMessage:
        raise NotImplementedError

    def list_sent(self) -> list[TelegramOutboundMessage]:
        raise NotImplementedError

    def list_edits(self) -> list[TelegramOutboundMessage]:
        raise NotImplementedError


class InMemoryTelegramClient(TelegramClient):
    def __init__(self) -> None:
        self._sent: List[TelegramOutboundMessage] = []
        self._edits: List[TelegramOutboundMessage] = []
        self._counter = 0

    def send_message(
        self,
        *,
        chat_id: str,
        text: str,
        reply_markup: list[list[TelegramInlineButton]] | None = None,
    ) -> TelegramOutboundMessage:
        self._counter += 1
        message = TelegramOutboundMessage(
            message_id=str(self._counter),
            chat_id=chat_id,
            text=text,
            reply_markup=reply_markup,
        )
        self._sent.append(message)
        return message

    def edit_message(
        self,
        *,
        chat_id: str,
        message_id: str,
        text: str,
        reply_markup: list[list[TelegramInlineButton]] | None = None,
    ) -> TelegramOutboundMessage:
        message = TelegramOutboundMessage(
            message_id=message_id,
            chat_id=chat_id,
            text=text,
            reply_markup=reply_markup,
        )
        self._edits.append(message)
        return message

    def list_sent(self) -> list[TelegramOutboundMessage]:
        return list(self._sent)

    def list_edits(self) -> list[TelegramOutboundMessage]:
        return list(self._edits)
