from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, List

MAX_TELEGRAM_MESSAGE_LEN = 4096


def escape_markdown(text: str) -> str:
    """Escape MarkdownV2 special characters for Telegram."""
    special = r"_[]()~`>#+-=|{}.!"
    escaped = ""
    for ch in text:
        if ch in special:
            escaped += f"\\{ch}"
        else:
            escaped += ch
    return escaped


@dataclass(frozen=True)
class PaginatedMessage:
    text: str
    page: int
    total_pages: int


class TelegramMessageBuilder:
    def __init__(self, max_len: int = MAX_TELEGRAM_MESSAGE_LEN) -> None:
        self.max_len = max_len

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
    ) -> PaginatedMessage:
        pages = self.paginate(items, page_size)
        total_pages = max(1, len(pages))
        page_index = max(0, min(page - 1, total_pages - 1))
        page_items = pages[page_index] if pages else []
        body = "\n".join(f"{idx + 1}. {item}" for idx, item in enumerate(page_items))
        header = title
        footer = f"Page {page_index + 1}/{total_pages}"
        text = "\n".join([header, body, footer]) if body else "\n".join([header, footer])
        if len(text) > self.max_len:
            chunks = self.chunk_text(text)
            text = chunks[0]
        return PaginatedMessage(text=text, page=page_index + 1, total_pages=total_pages)
