from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ingest.providers.xero import XeroClient, XeroConfig


@dataclass
class _GetCall:
    url: str
    headers: dict[str, str] | None
    params: dict[str, str] | None
    timeout: float | None


class _FakeHttp:
    def __init__(self) -> None:
        self.calls: list[_GetCall] = []

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any:
        self.calls.append(_GetCall(url=url, headers=headers, params=params, timeout=timeout))
        return {"ok": True}


def test_get_invoices_sets_url_and_headers() -> None:
    http = _FakeHttp()
    client = XeroClient(
        http=http,
        config=XeroConfig(access_token="token-123", tenant_id="tenant-abc"),
    )

    client.get_invoices(page=2, timeout_s=12.5)

    assert len(http.calls) == 1
    call = http.calls[0]
    assert call.url == "https://api.xero.com/api.xro/2.0/Invoices"
    assert call.params == {"page": "2"}
    assert call.timeout == 12.5
    assert call.headers is not None
    assert call.headers["Authorization"] == "Bearer token-123"
    assert call.headers["Xero-tenant-id"] == "tenant-abc"
    assert call.headers["Accept"] == "application/json"

