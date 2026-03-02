from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Protocol


class HttpClient(Protocol):
    def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any: ...


@dataclass(frozen=True)
class XeroConfig:
    access_token: str
    tenant_id: str
    base_url: str = "https://api.xero.com"


class XeroClient:
    def __init__(self, *, http: HttpClient, config: XeroConfig) -> None:
        self._http = http
        self._config = config

    @classmethod
    def from_env(cls, *, http: HttpClient) -> "XeroClient":
        access_token = os.environ["XERO_ACCESS_TOKEN"]
        tenant_id = os.environ["XERO_TENANT_ID"]
        base_url = os.environ.get("XERO_BASE_URL", "https://api.xero.com")
        return cls(
            http=http,
            config=XeroConfig(
                access_token=access_token,
                tenant_id=tenant_id,
                base_url=base_url,
            ),
        )

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._config.access_token}",
            "Xero-tenant-id": self._config.tenant_id,
            "Accept": "application/json",
        }

    def get_invoices(
        self,
        *,
        page: int | None = None,
        timeout_s: float | None = 30.0,
    ) -> Any:
        url = f"{self._config.base_url}/api.xro/2.0/Invoices"
        params: dict[str, str] | None = None
        if page is not None:
            params = {"page": str(page)}
        return self._http.get(url, headers=self._headers(), params=params, timeout=timeout_s)

