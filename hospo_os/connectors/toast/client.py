from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Mapping, Sequence

import httpx

from hospo_os.connectors.toast.errors import ToastApiError
from hospo_os.connectors.toast.retry import call_with_retry

DEFAULT_PAGE_SIZE = 100
DEFAULT_TIMEOUT_SECONDS = 30


@dataclass(frozen=True)
class ToastApiSettings:
    base_url: str
    access_token: str
    token_type: str
    restaurant_external_id: str | None = None

    def auth_header(self) -> str:
        return f"{self.token_type} {self.access_token}".strip()


class ToastApiClient:
    def __init__(self, *, settings: ToastApiSettings, timeout: float | None = None) -> None:
        self._settings = settings
        self._timeout = timeout or DEFAULT_TIMEOUT_SECONDS
        self._client = httpx.Client(base_url=self._settings.base_url, timeout=self._timeout)

    def close(self) -> None:
        self._client.close()

    def fetch_restaurant(self, *, restaurant_guid: str) -> Mapping[str, Any]:
        return self._get_json(f"/restaurants/v1/restaurants/{restaurant_guid}")

    def iter_orders_bulk(
        self,
        *,
        business_date: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> Iterable[Mapping[str, Any]]:
        page = 1
        while True:
            payload = self.fetch_orders_bulk(
                business_date=business_date,
                start_date=start_date,
                end_date=end_date,
                page=page,
                page_size=page_size,
            )
            orders = _extract_orders(payload)
            if not orders:
                break
            for order in orders:
                if isinstance(order, Mapping):
                    yield order
            if len(orders) < page_size:
                break
            page += 1

    def fetch_orders_bulk(
        self,
        *,
        business_date: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        page: int = 1,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> Mapping[str, Any] | Sequence[Mapping[str, Any]]:
        if not business_date and not (start_date and end_date):
            raise ValueError("Toast ordersBulk requires business_date or start_date/end_date")
        params: dict[str, Any] = {"page": page, "pageSize": page_size}
        if business_date:
            params["businessDate"] = business_date
        else:
            params["startDate"] = start_date
            params["endDate"] = end_date
        headers = {}
        if self._settings.restaurant_external_id:
            headers["Toast-Restaurant-External-ID"] = self._settings.restaurant_external_id
        return self._get_json("/orders/v2/ordersBulk", params=params, headers=headers)

    def fetch_time_entries(
        self,
        *,
        start_date: date,
        end_date: date,
    ) -> Mapping[str, Any] | Sequence[Mapping[str, Any]]:
        params = {
            "startDate": start_date.isoformat(),
            "endDate": end_date.isoformat(),
        }
        return self._get_json("/labor/v1/timeEntries", params=params)

    def _get_json(
        self,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> Mapping[str, Any] | Sequence[Mapping[str, Any]]:
        merged_headers = {"Authorization": self._settings.auth_header()}
        if headers:
            merged_headers.update(headers)

        def _request() -> Mapping[str, Any] | Sequence[Mapping[str, Any]]:
            response = self._client.get(path, params=params, headers=merged_headers)
            try:
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                raise ToastApiError(
                    f"Toast API request failed ({exc.response.status_code})",
                    status=exc.response.status_code,
                    headers=dict(exc.response.headers),
                ) from exc
            return response.json()

        return call_with_retry(_request)


def _extract_orders(payload: Mapping[str, Any] | Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, Mapping)]
    if not isinstance(payload, Mapping):
        return []
    for key in ("orders", "data", "items", "content"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, Mapping)]
    return []


__all__ = [
    "DEFAULT_PAGE_SIZE",
    "ToastApiClient",
    "ToastApiSettings",
]
