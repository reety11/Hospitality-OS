from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Iterable, List, Tuple

MAX_TELEGRAM_MESSAGE_LEN = 4096
TRUNCATION_NOTICE = "... (truncated)"
DEFAULT_VIEW_MORE_URL = os.environ.get("HOSPO_DASHBOARD_URL", "https://hospo-os.local/dashboard")


def escape_markdown(text: str) -> str:
    """Escape MarkdownV2 special characters for Telegram."""
    special = r"_*[]()~`>#+-=|{}.!"
    escaped = ""
    for ch in text:
        if ch == "\\":
            escaped += "\\\\"
        elif ch in special:
            escaped += f"\\{ch}"
        else:
            escaped += ch
    return escaped


@dataclass(frozen=True)
class PaginatedMessage:
    text: str
    page: int
    total_pages: int
    truncated: bool = False


class TelegramMessageBuilder:
    def __init__(
        self,
        max_len: int = MAX_TELEGRAM_MESSAGE_LEN,
        view_more_url: str | None = DEFAULT_VIEW_MORE_URL,
    ) -> None:
        self.max_len = max_len
        self.view_more_url = view_more_url

    def chunk_text(self, text: str) -> List[str]:
        if len(text) <= self.max_len:
            return [text]
        chunks: List[str] = []
        current = ""
        for line in text.split("\n"):
            addition = line if not current else f"{current}\n{line}"
            if len(addition) <= self.max_len:
                current = addition
                continue
            if current:
                chunks.append(current)
                current = ""
            while len(line) > self.max_len:
                chunks.append(line[: self.max_len])
                line = line[self.max_len :]
            current = line
        if current:
            chunks.append(current)
        return chunks

    def paginate(self, items: Iterable[str], page_size: int) -> List[List[str]]:
        items_list = list(items)
        if page_size <= 0:
            raise ValueError("page_size must be positive")
        return [items_list[i : i + page_size] for i in range(0, len(items_list), page_size)]

    def build_list(
        self,
        title: str,
        items: Iterable[str],
        page: int,
        page_size: int,
        *,
        max_pages: int | None = None,
        overflow_message: str | None = None,
        view_more_url: str | None = None,
    ) -> PaginatedMessage:
        items_list = list(items)
        pages = self.paginate(items_list, page_size)
        total_pages = max(1, len(pages))
        if max_pages is not None:
            total_pages = max(1, min(total_pages, max_pages))
        page_index = max(0, min(page - 1, total_pages - 1))
        page_items = pages[page_index] if pages else []
        body = "\n".join(f"{idx + 1}. {item}" for idx, item in enumerate(page_items))
        header = title
        footer = f"Page {page_index + 1}/{total_pages}"
        lines = [header]
        if body:
            lines.append(body)
        lines.append(footer)

        overflow = len(items_list) > page_size * total_pages
        if overflow_message and overflow:
            lines.append(overflow_message)
        elif overflow:
            view_more_line = self.view_more_line(view_more_url=view_more_url)
            if view_more_line:
                lines.append(view_more_line)

        text, truncated = self._prepare_with_metadata("\n".join(lines), view_more_url=view_more_url)
        return PaginatedMessage(
            text=text,
            page=page_index + 1,
            total_pages=total_pages,
            truncated=truncated,
        )

    def view_more_line(
        self, label: str = "View more", *, view_more_url: str | None = None
    ) -> str | None:
        resolved = self._resolve_view_more_url(view_more_url)
        if not resolved:
            return None
        return f"{label}: {resolved}"

    def prepare(self, text: str, *, view_more_url: str | None = None) -> str:
        prepared, _truncated = self._prepare_with_metadata(text, view_more_url=view_more_url)
        return prepared

    def _resolve_view_more_url(self, view_more_url: str | None) -> str | None:
        if view_more_url is not None:
            return view_more_url
        return self.view_more_url

    def _prepare_with_metadata(
        self, text: str, *, view_more_url: str | None = None
    ) -> Tuple[str, bool]:
        if len(text) <= self.max_len:
            return text, False

        resolved_link = self._resolve_view_more_url(view_more_url)
        suffix_lines = [TRUNCATION_NOTICE]
        if resolved_link and "View more:" not in text:
            suffix_lines.append(f"View more: {resolved_link}")
        suffix = "\n".join(suffix_lines)
        reserved = len(suffix) + 1
        if reserved >= self.max_len:
            return suffix[: self.max_len], True
        available = self.max_len - reserved
        prefix = text[:available]
        if "\n" in prefix:
            trimmed = prefix.rsplit("\n", 1)[0]
            if trimmed:
                prefix = trimmed
        prefix = prefix.rstrip()
        if not prefix:
            return suffix[: self.max_len], True
        result = f"{prefix}\n{suffix}"
        if len(result) > self.max_len:
            result = result[: self.max_len]
        return result, True


_SHARED_BUILDER: TelegramMessageBuilder | None = None


def shared_builder() -> TelegramMessageBuilder:
    global _SHARED_BUILDER
    if _SHARED_BUILDER is None:
        _SHARED_BUILDER = TelegramMessageBuilder()
    return _SHARED_BUILDER
