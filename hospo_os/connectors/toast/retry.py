from __future__ import annotations

import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable, Iterable, Mapping, TypeVar

import httpx

DEFAULT_TOAST_MAX_RETRIES = 3
DEFAULT_TOAST_BACKOFF_SECONDS = 1.0
DEFAULT_TOAST_MAX_BACKOFF_SECONDS = 30.0

T = TypeVar("T")


def call_with_retry(
    func: Callable[[], T],
    *,
    max_retries: int = DEFAULT_TOAST_MAX_RETRIES,
    backoff_seconds: float = DEFAULT_TOAST_BACKOFF_SECONDS,
    max_backoff_seconds: float = DEFAULT_TOAST_MAX_BACKOFF_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    attempt = 0
    while True:
        try:
            return func()
        except Exception as exc:  # pragma: no cover - defensive
            if not _is_retryable(exc):
                raise
            if attempt >= max_retries:
                raise
            wait_seconds = _retry_after_seconds(exc)
            if wait_seconds is None:
                wait_seconds = _compute_backoff(backoff_seconds, max_backoff_seconds, attempt)
            sleep(max(0.0, wait_seconds))
            attempt += 1


def _is_retryable(exc: Exception) -> bool:
    status = _status_from_exc(exc)
    if status is None:
        return False
    return status == 429 or status >= 500


def _status_from_exc(exc: Exception) -> int | None:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code
    status = getattr(exc, "status", None)
    if isinstance(status, int):
        return status
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int):
        return status_code
    return None


def _retry_after_seconds(exc: Exception) -> float | None:
    headers = _headers_from_exc(exc)
    if not headers:
        return None
    value = _get_header(headers, "retry-after")
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        if not value:
            return None
        value = value[0]
    value_str = str(value).strip()
    if not value_str:
        return None
    try:
        return float(value_str)
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(value_str)
    except (TypeError, ValueError, IndexError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return (parsed - datetime.now(timezone.utc)).total_seconds()


def _headers_from_exc(exc: Exception) -> Mapping[str, str] | Iterable[tuple[str, str]] | None:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.headers
    return getattr(exc, "headers", None)


def _get_header(headers: Mapping[str, str] | Iterable[tuple[str, str]], name: str) -> str | None:
    lowered = name.lower()
    if hasattr(headers, "get"):
        value = headers.get(name) or headers.get(name.title()) or headers.get(lowered)
        if value is not None:
            return value
    for key, value in headers:
        if str(key).lower() == lowered:
            return value
    return None


def _compute_backoff(base: float, cap: float, attempt: int) -> float:
    if base <= 0:
        base = DEFAULT_TOAST_BACKOFF_SECONDS
    if cap <= 0:
        cap = DEFAULT_TOAST_MAX_BACKOFF_SECONDS
    return min(cap, base * (2**attempt))


__all__ = [
    "DEFAULT_TOAST_BACKOFF_SECONDS",
    "DEFAULT_TOAST_MAX_BACKOFF_SECONDS",
    "DEFAULT_TOAST_MAX_RETRIES",
    "call_with_retry",
]
