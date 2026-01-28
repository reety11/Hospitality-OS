from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Dict


class TelegramFileClientError(RuntimeError):
    pass


class TelegramFileClient:
    def fetch_file(self, file_id: str) -> bytes:
        raise NotImplementedError


class InMemoryTelegramFileClient(TelegramFileClient):
    def __init__(self, files: Dict[str, bytes] | None = None) -> None:
        self._files = files or {}

    def add_file(self, file_id: str, data: bytes) -> None:
        self._files[file_id] = data

    def fetch_file(self, file_id: str) -> bytes:
        try:
            return self._files[file_id]
        except KeyError as exc:
            raise TelegramFileClientError(f"Missing file data for {file_id}") from exc


class TelegramApiFileClient(TelegramFileClient):
    def __init__(self, bot_token: str, api_base: str = "https://api.telegram.org") -> None:
        self._bot_token = bot_token
        self._api_base = api_base.rstrip("/")

    def fetch_file(self, file_id: str) -> bytes:
        file_path = self._fetch_file_path(file_id)
        file_url = f"{self._api_base}/file/bot{self._bot_token}/{file_path}"
        try:
            with urllib.request.urlopen(file_url) as response:
                return response.read()
        except Exception as exc:
            raise TelegramFileClientError(f"Failed to download file {file_id}") from exc

    def _fetch_file_path(self, file_id: str) -> str:
        encoded = urllib.parse.quote(file_id)
        url = f"{self._api_base}/bot{self._bot_token}/getFile?file_id={encoded}"
        try:
            with urllib.request.urlopen(url) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            raise TelegramFileClientError(f"Failed to fetch file path for {file_id}") from exc
        if not payload.get("ok"):
            raise TelegramFileClientError(f"Telegram getFile failed for {file_id}")
        result = payload.get("result") or {}
        file_path = result.get("file_path")
        if not isinstance(file_path, str) or not file_path:
            raise TelegramFileClientError(f"Missing file_path for {file_id}")
        return file_path
