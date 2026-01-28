from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import List

from hospo_os.telegram.message_builder import TelegramMessageBuilder, shared_builder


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
        view_more_url: str | None = None,
        reply_markup: list[list[TelegramInlineButton]] | None = None,
    ) -> TelegramOutboundMessage:
        raise NotImplementedError

    def edit_message(
        self,
        *,
        chat_id: str,
        message_id: str,
        text: str,
        view_more_url: str | None = None,
        reply_markup: list[list[TelegramInlineButton]] | None = None,
    ) -> TelegramOutboundMessage:
        raise NotImplementedError

    def list_sent(self) -> list[TelegramOutboundMessage]:
        raise NotImplementedError

    def list_edits(self) -> list[TelegramOutboundMessage]:
        raise NotImplementedError

    def pin_message(self, *, chat_id: str, message_id: str) -> bool:
        raise NotImplementedError

    def unpin_message(self, *, chat_id: str, message_id: str) -> bool:
        raise NotImplementedError

    def delete_message(self, *, chat_id: str, message_id: str) -> bool:
        raise NotImplementedError

    def create_chat_invite_link(
        self,
        *,
        chat_id: str,
        expire_at: datetime | None = None,
        member_limit: int | None = None,
    ) -> str:
        raise NotImplementedError


class InMemoryTelegramClient(TelegramClient):
    def __init__(self, builder: TelegramMessageBuilder | None = None) -> None:
        self._sent: List[TelegramOutboundMessage] = []
        self._edits: List[TelegramOutboundMessage] = []
        self._pinned: list[tuple[str, str]] = []
        self._unpinned: list[tuple[str, str]] = []
        self._deleted: list[tuple[str, str]] = []
        self._invite_links: list[tuple[str, str, datetime | None, int | None]] = []
        self._invite_counter = 0
        self._counter = 0
        self._builder = builder or shared_builder()

    def send_message(
        self,
        *,
        chat_id: str,
        text: str,
        view_more_url: str | None = None,
        reply_markup: list[list[TelegramInlineButton]] | None = None,
    ) -> TelegramOutboundMessage:
        self._counter += 1
        prepared = self._builder.prepare(text, view_more_url=view_more_url)
        message = TelegramOutboundMessage(
            message_id=str(self._counter),
            chat_id=chat_id,
            text=prepared,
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
        view_more_url: str | None = None,
        reply_markup: list[list[TelegramInlineButton]] | None = None,
    ) -> TelegramOutboundMessage:
        prepared = self._builder.prepare(text, view_more_url=view_more_url)
        message = TelegramOutboundMessage(
            message_id=message_id,
            chat_id=chat_id,
            text=prepared,
            reply_markup=reply_markup,
        )
        self._edits.append(message)
        return message

    def list_sent(self) -> list[TelegramOutboundMessage]:
        return list(self._sent)

    def list_edits(self) -> list[TelegramOutboundMessage]:
        return list(self._edits)

    def pin_message(self, *, chat_id: str, message_id: str) -> bool:
        self._pinned.append((chat_id, message_id))
        return True

    def unpin_message(self, *, chat_id: str, message_id: str) -> bool:
        self._unpinned.append((chat_id, message_id))
        return True

    def delete_message(self, *, chat_id: str, message_id: str) -> bool:
        self._deleted.append((chat_id, message_id))
        return True

    def list_pins(self) -> list[tuple[str, str]]:
        return list(self._pinned)

    def list_unpins(self) -> list[tuple[str, str]]:
        return list(self._unpinned)

    def list_deletes(self) -> list[tuple[str, str]]:
        return list(self._deleted)

    def create_chat_invite_link(
        self,
        *,
        chat_id: str,
        expire_at: datetime | None = None,
        member_limit: int | None = None,
    ) -> str:
        self._invite_counter += 1
        link = f"https://t.me/joinchat/{chat_id}-{self._invite_counter}"
        self._invite_links.append((chat_id, link, expire_at, member_limit))
        return link

    def list_invite_links(self) -> list[tuple[str, str, datetime | None, int | None]]:
        return list(self._invite_links)
