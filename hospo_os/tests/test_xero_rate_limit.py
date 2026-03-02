from __future__ import annotations

from typing import Mapping

import pytest
from xero_python.exceptions import RateLimitException

from hospo_os.connectors.xero.retry import call_with_retry


class _StubResponse:
    def __init__(self, headers: Mapping[str, str], status: int = 429) -> None:
        self.status = status
        self._headers = headers

    def getheaders(self) -> Mapping[str, str]:
        return dict(self._headers)


def test_call_with_retry_obeys_retry_after() -> None:
    waits: list[float] = []
    attempts = 0

    def sleep(seconds: float) -> None:
        waits.append(seconds)

    def operation() -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RateLimitException(http_resp=_StubResponse({"Retry-After": "2"}))
        return "ok"

    result = call_with_retry(operation, max_retries=2, sleep=sleep)

    assert result == "ok"
    assert waits == [2.0]


def test_call_with_retry_bounds_retries() -> None:
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)

    def operation() -> None:
        raise RateLimitException(http_resp=_StubResponse({"Retry-After": "1"}))

    with pytest.raises(RateLimitException):
        call_with_retry(operation, max_retries=2, sleep=sleep)

    assert len(waits) == 2
