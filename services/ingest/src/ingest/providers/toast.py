from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from ingest.connectors.base import BaseConnector, FetchResult, WatermarkState, next_watermark_state


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def parse_toast_check(payload: dict[str, Any]) -> dict[str, Any]:
    check_id = payload.get("check_id")
    opened_at = payload.get("opened_at")
    closed_at = payload.get("closed_at")

    if not isinstance(check_id, str) or not check_id:
        raise ValueError("check payload must include string check_id")
    if not isinstance(opened_at, str) or not opened_at:
        raise ValueError("check payload must include string opened_at")
    if not isinstance(closed_at, str) or not closed_at:
        raise ValueError("check payload must include string closed_at")

    gross_sales_raw = payload.get("gross_sales")
    net_sales_raw = payload.get("net_sales")
    tax_raw = payload.get("tax")
    tip_raw = payload.get("tip")
    service_charge_raw = payload.get("service_charge")

    for name, raw_value in (
        ("gross_sales", gross_sales_raw),
        ("net_sales", net_sales_raw),
        ("tax", tax_raw),
        ("tip", tip_raw),
        ("service_charge", service_charge_raw),
    ):
        if not isinstance(raw_value, (int, float)):
            raise ValueError(f"check payload must include numeric {name}")

    assert isinstance(gross_sales_raw, (int, float))
    assert isinstance(net_sales_raw, (int, float))
    assert isinstance(tax_raw, (int, float))
    assert isinstance(tip_raw, (int, float))
    assert isinstance(service_charge_raw, (int, float))

    gross_sales = float(gross_sales_raw)
    net_sales = float(net_sales_raw)
    tax = float(tax_raw)
    tip = float(tip_raw)
    service_charge = float(service_charge_raw)

    raw_items = payload.get("line_items")
    if raw_items is None:
        raw_items = []
    if not isinstance(raw_items, list):
        raise ValueError("check payload line_items must be a list")

    items: list[dict[str, Any]] = []
    for raw_item in raw_items:
        if not isinstance(raw_item, dict):
            raise ValueError("line_items entries must be objects")
        menu_item_name = raw_item.get("menu_item_name")
        qty = raw_item.get("qty")
        price = raw_item.get("price")

        if not isinstance(menu_item_name, str) or not menu_item_name:
            raise ValueError("line item must include string menu_item_name")
        if not isinstance(qty, (int, float)):
            raise ValueError("line item must include numeric qty")
        if not isinstance(price, (int, float)):
            raise ValueError("line item must include numeric price")

        items.append({"menu_item_name": menu_item_name, "qty": float(qty), "price": float(price)})

    return {
        "check_id": check_id,
        "opened_at": _parse_datetime(opened_at).isoformat(),
        "closed_at": _parse_datetime(closed_at).isoformat(),
        "gross_sales": gross_sales,
        "net_sales": net_sales,
        "tax": tax,
        "tip": tip,
        "service_charge": service_charge,
        "line_items": items,
    }


@dataclass(frozen=True)
class ToastFixtureConnector(BaseConnector):
    provider: str = "toast"
    fixtures_dir: Path = Path(__file__).resolve().parents[3] / "fixtures" / "toast"

    def fetch_sales(
        self, *, site_id: str, start_date: date, end_date: date, state: WatermarkState | None
    ) -> FetchResult:
        records: list[dict[str, Any]] = []
        for fixture_path in sorted(self.fixtures_dir.glob("*.json")):
            payload = json.loads(fixture_path.read_text())
            if not isinstance(payload, dict):
                raise ValueError("toast fixture must be a JSON object")
            record = parse_toast_check(payload)
            records.append(record)

        return FetchResult(records=records, state=next_watermark_state(start_date=start_date, end_date=end_date))

    def fetch_reservations(
        self, *, site_id: str, start_date: date, end_date: date, state: WatermarkState | None
    ) -> FetchResult:
        raise NotImplementedError

    def fetch_finance(
        self, *, site_id: str, start_date: date, end_date: date, state: WatermarkState | None
    ) -> FetchResult:
        raise NotImplementedError
