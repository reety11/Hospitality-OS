from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterable, Mapping
from uuid import uuid4
from zoneinfo import ZoneInfo

from hospo_os.connectors.toast.bq import (
    LABOUR_HOURS_DAILY_TABLE,
    RAW_TOAST_CHECKS_INDEX_TABLE,
    RAW_TOAST_RUNS_TABLE,
    SALES_BY_DAYPART_TABLE,
)
from hospo_os.connectors.toast.client import ToastApiClient
from hospo_os.connectors.toast.errors import ToastApiError
from hospo_os.onboarding.config import get_effective_onboarding_config, load_tenant_site_config
from hospo_os.storage import BigQueryAdapter
from hospo_os.storage.gcs import GcsClient
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES

DEFAULT_TOAST_SOURCE_SYSTEM = "toast"
DEFAULT_RAW_BUCKET_ENV = "HOSPO_GCS_RAW_BUCKET"
DEFAULT_RAW_BUCKET = "hospo-raw"
DEFAULT_INCREMENTAL_OVERLAP_DAYS = 2


@dataclass(frozen=True)
class ToastBackfillWindow:
    start_date: date
    end_date: date

    def as_dict(self) -> dict[str, str]:
        return {
            "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat(),
        }


@dataclass(frozen=True)
class ToastBackfillRunResult:
    tenant_id: str
    run_id: str
    window: ToastBackfillWindow
    raw_gcs_uris: Mapping[str, str]
    counts: Mapping[str, int]
    status: str
    started_at: datetime
    finished_at: datetime


@dataclass(frozen=True)
class ToastSiteConfig:
    tenant_id: str
    site_id: str
    restaurant_guid: str
    restaurant_external_id: str
    time_zone: str
    closeout_hour: int | None
    service_windows: tuple["ServiceWindow", ...]


@dataclass(frozen=True)
class ServiceWindow:
    label: str
    days: tuple[str, ...]
    start: time
    end: time


def resolve_toast_backfill_window(days: int, now_utc: datetime | None = None) -> ToastBackfillWindow:
    if days <= 0:
        raise ValueError("toast backfill days must be positive")
    now = now_utc or datetime.now(timezone.utc)
    end_date = now.date()
    start_date = end_date - timedelta(days=days - 1)
    return ToastBackfillWindow(start_date=start_date, end_date=end_date)


def build_toast_raw_prefix(*, bucket: str, tenant_id: str) -> str:
    cleaned = tenant_id.strip()
    return f"gs://{bucket}/tenants/{cleaned}/raw/toast"


def build_toast_raw_object_path(*, tenant_id: str, entity: str, day: date, run_id: str) -> str:
    cleaned = tenant_id.strip()
    return f"tenants/{cleaned}/raw/toast/{entity}/{day.isoformat()}/{run_id}.json"


class BigQueryToastIndexStore:
    def __init__(self, *, bq: BigQueryAdapter) -> None:
        self._bq = bq

    def upsert_run(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        self._bq.upsert(RAW_TOAST_RUNS_TABLE, dataset, record)

    def upsert_check(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        self._bq.upsert(RAW_TOAST_CHECKS_INDEX_TABLE, dataset, record)

    def upsert_sales_daily(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        table = VIRTUAL_CONTROLLER_TABLES["sales_daily"]
        self._bq.upsert(table, dataset, record)

    def upsert_covers_daily(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        table = VIRTUAL_CONTROLLER_TABLES["covers_daily"]
        self._bq.upsert(table, dataset, record)

    def upsert_sales_by_daypart(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        self._bq.upsert(SALES_BY_DAYPART_TABLE, dataset, record)

    def upsert_labour_hours_daily(self, *, tenant_id: str, record: Mapping[str, Any]) -> None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        self._bq.upsert(LABOUR_HOURS_DAILY_TABLE, dataset, record)


class ToastBackfillService:
    def __init__(
        self,
        *,
        client: ToastApiClient,
        index_store: BigQueryToastIndexStore,
        gcs: GcsClient,
        raw_bucket: str | None = None,
    ) -> None:
        self._client = client
        self._index_store = index_store
        self._gcs = gcs
        self._raw_bucket = raw_bucket or os.environ.get(DEFAULT_RAW_BUCKET_ENV, DEFAULT_RAW_BUCKET)

    def run_backfill(
        self,
        *,
        tenant_id: str,
        site_config: ToastSiteConfig,
        window: ToastBackfillWindow,
        now_utc: datetime | None = None,
    ) -> ToastBackfillRunResult:
        started_at = now_utc or datetime.now(timezone.utc)
        run_id = uuid4().hex
        raw_gcs_uris: dict[str, str] = {}
        counts: dict[str, int] = {
            "orders": 0,
            "checks": 0,
            "sales_daily": 0,
            "covers_daily": 0,
            "sales_by_daypart": 0,
            "labour_hours_daily": 0,
        }
        raw_prefix = build_toast_raw_prefix(bucket=self._raw_bucket, tenant_id=tenant_id)
        self._index_store.upsert_run(
            tenant_id=tenant_id,
            record={
                "tenant_id": tenant_id,
                "run_id": run_id,
                "started_at": started_at,
                "finished_at": None,
                "status": "running",
                "error_summary": None,
                "raw_gcs_prefix": raw_prefix,
                "metrics": None,
            },
        )
        sales_daily: dict[date, dict[str, Any]] = {}
        covers_daily: dict[date, dict[str, Any]] = {}
        covers_available: dict[date, bool] = {}
        sales_by_daypart: dict[tuple[date, str], dict[str, Any]] = {}

        for day in _iter_date_range(window.start_date, window.end_date):
            orders_payload = list(
                self._client.iter_orders_bulk(business_date=day.strftime("%Y%m%d"))
            )
            counts["orders"] += len(orders_payload)
            raw_path = build_toast_raw_object_path(
                tenant_id=tenant_id,
                entity="orders",
                day=day,
                run_id=run_id,
            )
            raw_uri = self._upload_raw_payload(raw_path, orders_payload)
            raw_gcs_uris[day.isoformat()] = raw_uri

            for order in orders_payload:
                order_guests = _coerce_int(order.get("numberOfGuests"))
                order_modified = _parse_toast_datetime(order.get("modifiedDate"))
                checks = order.get("checks") if isinstance(order, Mapping) else None
                if not isinstance(checks, Iterable):
                    checks = []

                order_daypart = _resolve_order_daypart(checks, site_config)
                if order_guests is not None and order_daypart is not None:
                    daypart_key = (order_daypart[0], order_daypart[1])
                    daypart_bucket = sales_by_daypart.setdefault(
                        daypart_key,
                        _init_daypart_bucket(
                            tenant_id,
                            site_config.site_id,
                            order_daypart[0],
                            order_daypart[1],
                            raw_uri,
                        ),
                    )
                    daypart_bucket["covers"] = (daypart_bucket.get("covers") or 0) + order_guests

                for check in checks:
                    if not isinstance(check, Mapping):
                        continue
                    if check.get("deleted") is True or check.get("voided") is True:
                        continue
                    counts["checks"] += 1

                    closed_at = _parse_toast_datetime(check.get("closedDate"))
                    service_date = _resolve_service_date(order, closed_at, site_config)
                    updated_at = _parse_toast_datetime(check.get("modifiedDate")) or order_modified
                    if updated_at is None:
                        updated_at = started_at

                    net_sales = _coerce_decimal(check.get("amount"))
                    gross_sales = _coerce_decimal(check.get("totalAmount"))

                    check_id = str(check.get("guid") or "").strip()
                    idempotency_key = _build_idempotency_key(
                        tenant_id=tenant_id,
                        site_id=site_config.site_id,
                        check_id=check_id,
                        updated_at=updated_at,
                    )
                    self._index_store.upsert_check(
                        tenant_id=tenant_id,
                        record={
                            "tenant_id": tenant_id,
                            "site_id": site_config.site_id,
                            "toast_check_id": check_id,
                            "updated_at": updated_at,
                            "opened_at": _parse_toast_datetime(check.get("openedDate")),
                            "closed_at": closed_at,
                            "business_date": service_date,
                            "guest_count": order_guests,
                            "net_sales": net_sales,
                            "gross_sales": gross_sales,
                            "tips": None,
                            "refunds": None,
                            "raw_gcs_uri": raw_uri,
                            "idempotency_key": idempotency_key,
                        },
                    )

                    sales_bucket = sales_daily.setdefault(
                        service_date,
                        _init_sales_bucket(tenant_id, site_config.site_id, service_date, raw_uri),
                    )
                    sales_bucket["net_sales_gbp"] += net_sales
                    sales_bucket["gross_sales_gbp"] += gross_sales
                    sales_bucket["as_of"] = _max_dt(sales_bucket["as_of"], updated_at)

                    if order_guests is not None:
                        covers_available[service_date] = True
                        covers_bucket = covers_daily.setdefault(
                            service_date,
                            _init_covers_bucket(tenant_id, site_config.site_id, service_date),
                        )
                        covers_bucket["covers"] = (covers_bucket.get("covers") or 0) + order_guests
                        covers_bucket["covers_source_note"] = "order.numberOfGuests"
                        covers_bucket["as_of"] = _max_dt(covers_bucket["as_of"], updated_at)

                    if closed_at is None:
                        continue
                    daypart = _classify_daypart(closed_at, site_config)
                    daypart_key = (service_date, daypart)
                    daypart_bucket = sales_by_daypart.setdefault(
                        daypart_key,
                        _init_daypart_bucket(
                            tenant_id,
                            site_config.site_id,
                            service_date,
                            daypart,
                            raw_uri,
                        ),
                    )
                    daypart_bucket["net_sales_gbp"] += net_sales
                    daypart_bucket["as_of"] = _max_dt(daypart_bucket["as_of"], updated_at)

        for service_date, bucket in sales_daily.items():
            self._index_store.upsert_sales_daily(tenant_id=tenant_id, record=bucket)
            counts["sales_daily"] += 1
        for service_date in sales_daily.keys():
            if service_date not in covers_daily:
                covers_daily[service_date] = _init_covers_bucket(
                    tenant_id, site_config.site_id, service_date
                )
        for service_date, bucket in covers_daily.items():
            if not covers_available.get(service_date):
                bucket["covers"] = None
                bucket["covers_source_note"] = "unavailable"
            self._index_store.upsert_covers_daily(tenant_id=tenant_id, record=bucket)
            counts["covers_daily"] += 1
        for key, bucket in sales_by_daypart.items():
            self._index_store.upsert_sales_by_daypart(tenant_id=tenant_id, record=bucket)
            counts["sales_by_daypart"] += 1

        finished_at = datetime.now(timezone.utc)
        self._index_store.upsert_run(
            tenant_id=tenant_id,
            record={
                "tenant_id": tenant_id,
                "run_id": run_id,
                "started_at": started_at,
                "finished_at": finished_at,
                "status": "success",
                "error_summary": None,
                "raw_gcs_prefix": raw_prefix,
                "metrics": counts,
            },
        )
        return ToastBackfillRunResult(
            tenant_id=tenant_id,
            run_id=run_id,
            window=window,
            raw_gcs_uris=raw_gcs_uris,
            counts=counts,
            status="success",
            started_at=started_at,
            finished_at=finished_at,
        )

    def _upload_raw_payload(self, object_path: str, payload: Any) -> str:
        blob = self._gcs.upload_bytes(
            self._raw_bucket,
            object_path,
            data=json.dumps(payload).encode("utf-8"),
            content_type="application/json",
        )
        return blob.gs_uri


class ToastSiteConfigLoader:
    def load(self, tenant_id: str, site_id: str) -> ToastSiteConfig:
        loaded = load_tenant_site_config(tenant_id, site_id)
        site = loaded.site
        connectors = site.get("connectors") if isinstance(site, Mapping) else None
        toast_cfg = connectors.get("toast") if isinstance(connectors, Mapping) else None
        toast_cfg = toast_cfg if isinstance(toast_cfg, Mapping) else {}
        restaurant_guid = str(toast_cfg.get("restaurant_guid") or "").strip()
        restaurant_external_id = str(toast_cfg.get("restaurant_external_id") or "").strip()
        time_zone = str(toast_cfg.get("time_zone") or site.get("time_zone") or "UTC").strip()
        closeout_hour_raw = toast_cfg.get("closeout_hour")
        closeout_hour = _coerce_int(closeout_hour_raw)
        if not restaurant_guid or not restaurant_external_id:
            raise ValueError("Toast site config missing restaurant_guid or restaurant_external_id")
        service_windows = _parse_service_windows(site.get("service_windows"))
        return ToastSiteConfig(
            tenant_id=tenant_id,
            site_id=site_id,
            restaurant_guid=restaurant_guid,
            restaurant_external_id=restaurant_external_id,
            time_zone=time_zone,
            closeout_hour=closeout_hour,
            service_windows=service_windows,
        )


class ToastBackfillConfigLoader:
    def load_days(self, tenant_id: str, site_id: str) -> int:
        config = get_effective_onboarding_config(tenant_id, site_id)
        backfill = config.get("backfill") if isinstance(config, Mapping) else None
        if isinstance(backfill, Mapping):
            value = backfill.get("toast_days")
        else:
            value = None
        resolved = _coerce_int(value)
        return resolved if resolved and resolved > 0 else 180


class ToastLabourService:
    def __init__(self, *, client: ToastApiClient, index_store: BigQueryToastIndexStore) -> None:
        self._client = client
        self._index_store = index_store

    def try_backfill(
        self,
        *,
        tenant_id: str,
        site_config: ToastSiteConfig,
        window: ToastBackfillWindow,
        raw_uri: str | None = None,
    ) -> int:
        try:
            payload = self._client.fetch_time_entries(
                start_date=window.start_date, end_date=window.end_date
            )
        except ToastApiError as exc:
            if exc.status in {403, 404}:
                return 0
            raise
        entries = _extract_time_entries(payload)
        counts = 0
        grouped: dict[date, Decimal] = {}
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            in_time = _parse_toast_datetime(entry.get("inDate"))
            out_time = _parse_toast_datetime(entry.get("outDate"))
            if in_time is None or out_time is None:
                continue
            duration = (out_time - in_time).total_seconds() / 3600.0
            breaks = entry.get("breaks")
            if isinstance(breaks, Iterable):
                for br in breaks:
                    minutes = _coerce_decimal(
                        br.get("durationMinutes") if isinstance(br, Mapping) else None
                    )
                    if minutes:
                        duration -= float(minutes) / 60.0
            if duration <= 0:
                continue
            service_date = _resolve_service_date_from_datetime(in_time, site_config)
            grouped[service_date] = grouped.get(service_date, Decimal("0")) + Decimal(str(duration))
        now = datetime.now(timezone.utc)
        for service_date, hours in grouped.items():
            self._index_store.upsert_labour_hours_daily(
                tenant_id=tenant_id,
                record={
                    "tenant_id": tenant_id,
                    "site_id": site_config.site_id,
                    "service_date": service_date,
                    "total_hours": hours,
                    "as_of": now,
                    "source_system": DEFAULT_TOAST_SOURCE_SYSTEM,
                    "source_record_id": _source_record_id(site_config, service_date, "labour"),
                    "raw_gcs_uri": raw_uri,
                    "computed_at": now,
                },
            )
            counts += 1
        return counts


def _iter_date_range(start: date, end: date) -> Iterable[date]:
    current = start
    while current <= end:
        yield current
        current += timedelta(days=1)


def _parse_service_windows(raw: Any) -> tuple[ServiceWindow, ...]:
    if not isinstance(raw, list):
        return ()
    windows: list[ServiceWindow] = []
    labels = ["lunch", "dinner"]
    for idx, item in enumerate(raw):
        if not isinstance(item, Mapping):
            continue
        days = item.get("days")
        start = _parse_time(item.get("start"))
        end = _parse_time(item.get("end"))
        if not start or not end:
            continue
        label = labels[idx] if idx < len(labels) else "other"
        window_days = tuple(str(day) for day in days) if isinstance(days, list) else ()
        windows.append(ServiceWindow(label=label, days=window_days, start=start, end=end))
    return tuple(windows)


def _parse_time(value: Any) -> time | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError:
        return None


def _classify_daypart(closed_at: datetime, site_config: ToastSiteConfig) -> str:
    local = _to_local(closed_at, site_config.time_zone)
    if site_config.service_windows:
        for window in site_config.service_windows:
            if _within_window(local, window):
                return window.label
    return "other"


def _within_window(local_dt: datetime, window: ServiceWindow) -> bool:
    day = local_dt.strftime("%a").lower()[:3]
    if window.days and day not in window.days:
        return False
    start = window.start
    end = window.end
    local_time = local_dt.time()
    if start <= end:
        return start <= local_time <= end
    # overnight window
    return local_time >= start or local_time <= end


def _resolve_order_daypart(checks: Iterable[Any], site_config: ToastSiteConfig) -> tuple[date, str] | None:
    earliest: datetime | None = None
    for check in checks:
        if not isinstance(check, Mapping):
            continue
        closed_at = _parse_toast_datetime(check.get("closedDate"))
        if closed_at is None:
            continue
        if earliest is None or closed_at < earliest:
            earliest = closed_at
    if earliest is None:
        return None
    service_date = _resolve_service_date_from_datetime(earliest, site_config)
    return service_date, _classify_daypart(earliest, site_config)


def _resolve_service_date(order: Mapping[str, Any], closed_at: datetime | None, site_config: ToastSiteConfig) -> date:
    business_date = order.get("businessDate") if isinstance(order, Mapping) else None
    parsed = _parse_business_date(business_date)
    if parsed:
        return parsed
    if closed_at is None:
        return datetime.now(timezone.utc).date()
    return _resolve_service_date_from_datetime(closed_at, site_config)


def _resolve_service_date_from_datetime(dt: datetime, site_config: ToastSiteConfig) -> date:
    local = _to_local(dt, site_config.time_zone)
    closeout_hour = site_config.closeout_hour
    if closeout_hour is not None and local.hour < closeout_hour:
        return (local.date() - timedelta(days=1))
    return local.date()


def _parse_business_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, int):
        value = str(value)
    if isinstance(value, str):
        raw = value.strip()
        if len(raw) == 8 and raw.isdigit():
            return date(int(raw[0:4]), int(raw[4:6]), int(raw[6:8]))
        try:
            return date.fromisoformat(raw)
        except ValueError:
            return None
    return None


def _parse_toast_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        raw = value.replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(raw)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _to_local(dt: datetime, tz_name: str) -> datetime:
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz)


def _coerce_decimal(value: Any) -> Decimal:
    if value is None:
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal("0")


def _coerce_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _init_sales_bucket(tenant_id: str, site_id: str, service_date: date, raw_uri: str) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "tenant_id": tenant_id,
        "site_id": site_id,
        "service_date": service_date,
        "net_sales_gbp": Decimal("0"),
        "gross_sales_gbp": Decimal("0"),
        "refunds_gbp": None,
        "tips_gbp": None,
        "as_of": now,
        "source_system": DEFAULT_TOAST_SOURCE_SYSTEM,
        "source_record_id": _source_record_id_value(site_id, service_date, "sales"),
        "raw_gcs_uri": raw_uri,
        "captured_at": now,
        "computed_at": now,
    }


def _init_covers_bucket(tenant_id: str, site_id: str, service_date: date) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "tenant_id": tenant_id,
        "site_id": site_id,
        "service_date": service_date,
        "covers": 0,
        "covers_source_note": None,
        "as_of": now,
        "source_system": DEFAULT_TOAST_SOURCE_SYSTEM,
        "source_record_id": _source_record_id_value(site_id, service_date, "covers"),
        "captured_at": now,
        "computed_at": now,
    }


def _init_daypart_bucket(
    tenant_id: str,
    site_id: str,
    service_date: date,
    daypart: str,
    raw_uri: str,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "tenant_id": tenant_id,
        "site_id": site_id,
        "service_date": service_date,
        "daypart": daypart,
        "net_sales_gbp": Decimal("0"),
        "covers": 0,
        "as_of": now,
        "source_system": DEFAULT_TOAST_SOURCE_SYSTEM,
        "source_record_id": _source_record_id_value(site_id, service_date, f"daypart_{daypart}"),
        "raw_gcs_uri": raw_uri,
        "computed_at": now,
    }


def _build_idempotency_key(*, tenant_id: str, site_id: str, check_id: str, updated_at: datetime) -> str:
    return f"{tenant_id}|{site_id}|{check_id}|{updated_at.isoformat()}"


def _max_dt(left: datetime, right: datetime) -> datetime:
    return left if left >= right else right


def _source_record_id_value(site_id: str, service_date: date, suffix: str) -> str:
    return f"toast|{site_id}|{service_date.isoformat()}|{suffix}"


def _source_record_id(site_config: ToastSiteConfig, service_date: date, suffix: str) -> str:
    return _source_record_id_value(site_config.site_id, service_date, suffix)


def _extract_time_entries(payload: Any) -> list[Mapping[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, Mapping)]
    if isinstance(payload, Mapping):
        for key in ("timeEntries", "data", "items", "content"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, Mapping)]
    return []


__all__ = [
    "BigQueryToastIndexStore",
    "DEFAULT_INCREMENTAL_OVERLAP_DAYS",
    "DEFAULT_RAW_BUCKET",
    "DEFAULT_RAW_BUCKET_ENV",
    "ToastBackfillConfigLoader",
    "ToastBackfillRunResult",
    "ToastBackfillService",
    "ToastBackfillWindow",
    "ToastLabourService",
    "ToastSiteConfig",
    "ToastSiteConfigLoader",
    "build_toast_raw_prefix",
    "build_toast_raw_object_path",
    "resolve_toast_backfill_window",
]
