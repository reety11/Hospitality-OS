from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from typing import List

import httpx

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
        reply_keyboard: list[list[str]] | None = None,
        resize_keyboard: bool = True,
        one_time_keyboard: bool = False,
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


class TelegramApiError(RuntimeError):
    pass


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
        reply_keyboard: list[list[str]] | None = None,
        resize_keyboard: bool = True,
        one_time_keyboard: bool = False,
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


class TelegramApiClient(TelegramClient):
    def __init__(
        self,
        bot_token: str,
        api_base: str = "https://api.telegram.org",
        builder: TelegramMessageBuilder | None = None,
        timeout: float = 10.0,
    ) -> None:
        self._bot_token = bot_token
        self._api_base = api_base.rstrip("/")
        self._builder = builder or shared_builder()
        self._client = httpx.Client(timeout=timeout)
        self._sent: List[TelegramOutboundMessage] = []
        self._edits: List[TelegramOutboundMessage] = []

    def _request(self, method: str, payload: dict) -> dict:
        url = f"{self._api_base}/bot{self._bot_token}/{method}"
        max_retries = 3
        for attempt in range(max_retries):
            try:
                resp = self._client.post(url, json=payload)
                if resp.status_code in {429, 500, 502, 503, 504}:
                    wait = _retry_after_seconds(resp)
                    if wait is None:
                        wait = 0.5 * (2**attempt)
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
                data = resp.json()
            except Exception as exc:
                if attempt < max_retries - 1:
                    time.sleep(0.5 * (2**attempt))
                    continue
                raise TelegramApiError(f"Telegram API call failed: {method}") from exc
            if not data.get("ok"):
                if attempt < max_retries - 1:
                    time.sleep(0.5 * (2**attempt))
                    continue
                raise TelegramApiError(f"Telegram API error: {method}")
            return data.get("result") or {}
        raise TelegramApiError(f"Telegram API call failed after retries: {method}")

    def _build_reply_markup(
        self, reply_markup: list[list[TelegramInlineButton]] | None
    ) -> dict | None:
        if not reply_markup:
            return None
        keyboard: list[list[dict]] = []
        for row in reply_markup:
            keyboard.append(
                [{"text": button.text, "callback_data": button.callback_data} for button in row]
            )
        return {"inline_keyboard": keyboard}

    def _build_reply_keyboard(
        self,
        reply_keyboard: list[list[str]] | None,
        *,
        resize_keyboard: bool,
        one_time_keyboard: bool,
    ) -> dict | None:
        if not reply_keyboard:
            return None
        keyboard: list[list[dict]] = []
        for row in reply_keyboard:
            keyboard.append([{"text": label} for label in row])
        return {
            "keyboard": keyboard,
            "resize_keyboard": resize_keyboard,
            "one_time_keyboard": one_time_keyboard,
        }

    def send_message(
        self,
        *,
        chat_id: str,
        text: str,
        view_more_url: str | None = None,
        reply_markup: list[list[TelegramInlineButton]] | None = None,
        reply_keyboard: list[list[str]] | None = None,
        resize_keyboard: bool = True,
        one_time_keyboard: bool = False,
    ) -> TelegramOutboundMessage:
        prepared = self._builder.prepare(text, view_more_url=view_more_url)
        payload = {
            "chat_id": chat_id,
            "text": prepared,
        }
        markup = self._build_reply_markup(reply_markup)
        keyboard = self._build_reply_keyboard(
            reply_keyboard,
            resize_keyboard=resize_keyboard,
            one_time_keyboard=one_time_keyboard,
        )
        if keyboard is not None:
            payload["reply_markup"] = keyboard
        elif markup is not None:
            payload["reply_markup"] = markup
        result = self._request("sendMessage", payload)
        message_id = str(result.get("message_id", ""))
        message = TelegramOutboundMessage(
            message_id=message_id,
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
        payload = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": prepared,
        }
        markup = self._build_reply_markup(reply_markup)
        if markup is not None:
            payload["reply_markup"] = markup
        self._request("editMessageText", payload)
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
        payload = {"chat_id": chat_id, "message_id": message_id, "disable_notification": True}
        result = self._request("pinChatMessage", payload)
        return bool(result) if isinstance(result, bool) else True

    def unpin_message(self, *, chat_id: str, message_id: str) -> bool:
        payload = {"chat_id": chat_id, "message_id": message_id}
        result = self._request("unpinChatMessage", payload)
        return bool(result) if isinstance(result, bool) else True

    def delete_message(self, *, chat_id: str, message_id: str) -> bool:
        payload = {"chat_id": chat_id, "message_id": message_id}
        result = self._request("deleteMessage", payload)
        return bool(result) if isinstance(result, bool) else True

    def create_chat_invite_link(
        self,
        *,
        chat_id: str,
        expire_at: datetime | None = None,
        member_limit: int | None = None,
    ) -> str:
        payload: dict[str, object] = {"chat_id": chat_id}
        if expire_at:
            payload["expire_date"] = int(expire_at.timestamp())
        if member_limit:
            payload["member_limit"] = member_limit
        result = self._request("createChatInviteLink", payload)
        link = result.get("invite_link")
        if not isinstance(link, str):
            raise TelegramApiError("Missing invite_link in Telegram response")
        return link


def _retry_after_seconds(resp: httpx.Response) -> float | None:
    retry_after = resp.headers.get("retry-after")
    if not retry_after:
        return None
    try:
        return float(retry_after)
    except ValueError:
        return None
