from __future__ import annotations

import calendar
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Sequence

from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.event_log import EventLogEntry, EventLogStore
from hospo_os.onboarding.config import get_effective_onboarding_config
from hospo_os.storage.bq import BqField, BqTable, create_table_ddl, merge_statement
from hospo_os.storage.gcs import GcsClient, GcsObject

CONNECTOR_OPENTABLE = "opentable"
CONNECTOR_TOAST = "toast"
CONNECTOR_XERO = "xero"

DEFAULT_RAW_BUCKET_ENV = "HOSPO_GCS_RAW_BUCKET"
DEFAULT_RAW_BUCKET = "hospo-raw"

CONNECTOR_CANONICAL_TABLE = {
    CONNECTOR_OPENTABLE: "reservations",
    CONNECTOR_TOAST: "pos_sales",
    CONNECTOR_XERO: "ledger_snapshots",
}


@dataclass(frozen=True)
class BackfillWindow:
    start_date: date
    end_date: date

    def as_dict(self) -> dict[str, str]:
        return {
            "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat(),
        }


@dataclass(frozen=True)
class ConnectorBackfillPayload:
    records: Sequence[Mapping[str, Any]]
    raw_payload: Mapping[str, Any] | None = None

    @property
    def record_count(self) -> int:
        return len(self.records)

    def raw_payload_or_default(self) -> Mapping[str, Any]:
        if self.raw_payload is None:
            return {"records": list(self.records)}
        return self.raw_payload


class ConnectorBackfillClient:
    def fetch_window(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        connector_name: str,
        window_start: date,
        window_end: date,
    ) -> ConnectorBackfillPayload:
        raise NotImplementedError


class InMemoryConnectorBackfillClient(ConnectorBackfillClient):
    def __init__(self) -> None:
        self._responses: dict[tuple[str, str, str], ConnectorBackfillPayload] = {}
        self._calls: list[tuple[str, str | None, str, date, date]] = []

    def seed(
        self,
        *,
        connector_name: str,
        window_start: date,
        window_end: date,
        payload: ConnectorBackfillPayload,
    ) -> None:
        key = (connector_name, window_start.isoformat(), window_end.isoformat())
        self._responses[key] = payload

    def fetch_window(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        connector_name: str,
        window_start: date,
        window_end: date,
    ) -> ConnectorBackfillPayload:
        self._calls.append((tenant_id, site_id, connector_name, window_start, window_end))
        key = (connector_name, window_start.isoformat(), window_end.isoformat())
        return self._responses.get(key, ConnectorBackfillPayload(records=()))

    def list_calls(self) -> list[tuple[str, str | None, str, date, date]]:
        return list(self._calls)


@dataclass(frozen=True)
class CanonicalTableSpec:
    name: str
    primary_key: tuple[str, ...]


CANONICAL_TABLE_SPECS: dict[str, CanonicalTableSpec] = {
    "reservations": CanonicalTableSpec(
        name="reservations",
        primary_key=("tenant_id", "site_id", "record_id"),
    ),
    "pos_sales": CanonicalTableSpec(
        name="pos_sales",
        primary_key=("tenant_id", "site_id", "record_id"),
    ),
    "ledger_snapshots": CanonicalTableSpec(
        name="ledger_snapshots",
        primary_key=("tenant_id", "record_id"),
    ),
}


CANONICAL_BQ_TABLES: dict[str, BqTable] = {
    "reservations": BqTable(
        name="reservations",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("site_id", "STRING"),
            BqField("record_id", "STRING"),
            BqField("record_date", "DATE"),
            BqField("connector_name", "STRING"),
            BqField("raw_gcs_uri", "STRING"),
            BqField("payload_json", "JSON"),
            BqField("captured_at", "TIMESTAMP"),
        ),
        primary_key=("tenant_id", "site_id", "record_id"),
        partition="record_date",
        cluster=("site_id", "connector_name"),
    ),
    "pos_sales": BqTable(
        name="pos_sales",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("site_id", "STRING"),
            BqField("record_id", "STRING"),
            BqField("record_date", "DATE"),
            BqField("connector_name", "STRING"),
            BqField("raw_gcs_uri", "STRING"),
            BqField("payload_json", "JSON"),
            BqField("captured_at", "TIMESTAMP"),
        ),
        primary_key=("tenant_id", "site_id", "record_id"),
        partition="record_date",
        cluster=("site_id", "connector_name"),
    ),
    "ledger_snapshots": BqTable(
        name="ledger_snapshots",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("site_id", "STRING"),
            BqField("record_id", "STRING"),
            BqField("record_date", "DATE"),
            BqField("connector_name", "STRING"),
            BqField("raw_gcs_uri", "STRING"),
            BqField("payload_json", "JSON"),
            BqField("captured_at", "TIMESTAMP"),
        ),
        primary_key=("tenant_id", "record_id"),
        partition="record_date",
        cluster=("connector_name",),
    ),
}


def canonical_table_ddls(dataset: str) -> dict[str, str]:
    return {name: create_table_ddl(table, dataset) for name, table in CANONICAL_BQ_TABLES.items()}


def canonical_merge_statements(dataset: str) -> dict[str, str]:
    return {name: merge_statement(table, dataset) for name, table in CANONICAL_BQ_TABLES.items()}


class CanonicalStore:
    def merge(self, table_name: str, records: Sequence[Mapping[str, Any]]) -> int:
        raise NotImplementedError

    def list_records(self, table_name: str) -> list[Mapping[str, Any]]:
        raise NotImplementedError


class InMemoryCanonicalStore(CanonicalStore):
    def __init__(self) -> None:
        self._tables: dict[str, dict[tuple[Any, ...], Mapping[str, Any]]] = {}

    def merge(self, table_name: str, records: Sequence[Mapping[str, Any]]) -> int:
        spec = CANONICAL_TABLE_SPECS.get(table_name)
        if spec is None:
            raise ValueError(f"Unknown canonical table '{table_name}'")
        table = self._tables.setdefault(table_name, {})
        for record in records:
            key = tuple(record.get(field) for field in spec.primary_key)
            table[key] = dict(record)
        return len(records)

    def list_records(self, table_name: str) -> list[Mapping[str, Any]]:
        return list(self._tables.get(table_name, {}).values())


class BackfillWatermarkStore:
    def upsert(self, watermark: "BackfillWatermark") -> None:
        raise NotImplementedError

    def get(
        self, *, tenant_id: str, site_id: str | None, connector_name: str, window: BackfillWindow
    ) -> "BackfillWatermark" | None:
        raise NotImplementedError


class InMemoryBackfillWatermarkStore(BackfillWatermarkStore):
    def __init__(self) -> None:
        self._watermarks: dict[tuple[str, str | None, str, str, str], BackfillWatermark] = {}

    def upsert(self, watermark: "BackfillWatermark") -> None:
        key = (
            watermark.tenant_id,
            watermark.site_id,
            watermark.connector_name,
            watermark.window_start.isoformat(),
            watermark.window_end.isoformat(),
        )
        self._watermarks[key] = watermark

    def get(
        self, *, tenant_id: str, site_id: str | None, connector_name: str, window: BackfillWindow
    ) -> "BackfillWatermark" | None:
        key = (
            tenant_id,
            site_id,
            connector_name,
            window.start_date.isoformat(),
            window.end_date.isoformat(),
        )
        return self._watermarks.get(key)


class BackfillNormalizer:
    def normalize(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        connector_name: str,
        window: BackfillWindow,
        raw_gcs_uri: str,
        payload: ConnectorBackfillPayload,
        captured_at: datetime,
    ) -> dict[str, list[Mapping[str, Any]]]:
        raise NotImplementedError


class DefaultBackfillNormalizer(BackfillNormalizer):
    def normalize(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        connector_name: str,
        window: BackfillWindow,
        raw_gcs_uri: str,
        payload: ConnectorBackfillPayload,
        captured_at: datetime,
    ) -> dict[str, list[Mapping[str, Any]]]:
        table_name = CONNECTOR_CANONICAL_TABLE.get(connector_name)
        if not table_name:
            raise ValueError(f"Unsupported connector '{connector_name}'")
        normalized: list[Mapping[str, Any]] = []
        for record in payload.records:
            record_id = _extract_record_id(record)
            record_date = _extract_record_date(record) or window.end_date
            normalized.append(
                {
                    "tenant_id": tenant_id,
                    "site_id": site_id,
                    "record_id": record_id,
                    "record_date": record_date,
                    "connector_name": connector_name,
                    "raw_gcs_uri": raw_gcs_uri,
                    "payload_json": dict(record),
                    "captured_at": captured_at,
                }
            )
        return {table_name: normalized}


@dataclass(frozen=True)
class BackfillWatermark:
    tenant_id: str
    site_id: str | None
    connector_name: str
    window_start: date
    window_end: date
    record_count: int
    raw_gcs_uri: str
    completed_at: datetime

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "site_id": self.site_id,
            "connector_name": self.connector_name,
            "window_start": self.window_start.isoformat(),
            "window_end": self.window_end.isoformat(),
            "record_count": self.record_count,
            "raw_gcs_uri": self.raw_gcs_uri,
            "completed_at": self.completed_at.isoformat(),
        }


@dataclass(frozen=True)
class BackfillRunResult:
    connector_name: str
    window: BackfillWindow
    raw_gcs_uri: str
    canonical_counts: Mapping[str, int]
    watermark: BackfillWatermark


class BackfillRunner:
    def __init__(
        self,
        *,
        backfill_client: ConnectorBackfillClient,
        canonical_store: CanonicalStore,
        watermark_store: BackfillWatermarkStore,
        gcs: GcsClient,
        raw_bucket: str = DEFAULT_RAW_BUCKET,
        normalizer: BackfillNormalizer | None = None,
        audit_log: AuditLogStore | None = None,
        event_store: EventLogStore | None = None,
    ) -> None:
        self._backfill_client = backfill_client
        self._canonical_store = canonical_store
        self._watermark_store = watermark_store
        self._gcs = gcs
        self._raw_bucket = raw_bucket
        self._normalizer = normalizer or DefaultBackfillNormalizer()
        self._audit_log = audit_log
        self._event_store = event_store

    def run_connector_backfill(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        connector_name: str,
        window: BackfillWindow,
        now_utc: datetime | None = None,
    ) -> BackfillRunResult:
        now = now_utc or datetime.now(timezone.utc)
        raw_obj: GcsObject | None = None
        try:
            payload = self._backfill_client.fetch_window(
                tenant_id=tenant_id,
                site_id=site_id,
                connector_name=connector_name,
                window_start=window.start_date,
                window_end=window.end_date,
            )
            raw_obj = self._store_raw_payload(
                tenant_id=tenant_id,
                site_id=site_id,
                connector_name=connector_name,
                window=window,
                payload=payload,
                captured_at=now,
            )
            canonical_records = self._normalizer.normalize(
                tenant_id=tenant_id,
                site_id=site_id,
                connector_name=connector_name,
                window=window,
                raw_gcs_uri=raw_obj.gs_uri,
                payload=payload,
                captured_at=now,
            )
            canonical_counts: dict[str, int] = {}
            for table_name, records in canonical_records.items():
                canonical_counts[table_name] = self._canonical_store.merge(table_name, records)
            watermark = BackfillWatermark(
                tenant_id=tenant_id,
                site_id=site_id,
                connector_name=connector_name,
                window_start=window.start_date,
                window_end=window.end_date,
                record_count=sum(canonical_counts.values()),
                raw_gcs_uri=raw_obj.gs_uri,
                completed_at=now,
            )
            self._watermark_store.upsert(watermark)
            self._emit_backfill_event(
                tenant_id=tenant_id,
                site_id=site_id,
                connector_name=connector_name,
                window=window,
                raw_gcs_uri=raw_obj.gs_uri,
                canonical_counts=canonical_counts,
                record_count=payload.record_count,
                raw_bytes=raw_obj.size_bytes,
                now=now,
            )
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                status="success",
                message=None,
                now=now,
                payload={
                    "connector_name": connector_name,
                    "window_start": window.start_date.isoformat(),
                    "window_end": window.end_date.isoformat(),
                    "record_count": payload.record_count,
                    "canonical_counts": canonical_counts,
                    "raw_gcs_uri": raw_obj.gs_uri,
                    "raw_payload_bytes": raw_obj.size_bytes,
                },
            )
            return BackfillRunResult(
                connector_name=connector_name,
                window=window,
                raw_gcs_uri=raw_obj.gs_uri,
                canonical_counts=canonical_counts,
                watermark=watermark,
            )
        except Exception as exc:  # pragma: no cover - defensive logging
            self._log_audit(
                tenant_id=tenant_id,
                site_id=site_id,
                status="failed",
                message=str(exc),
                now=now,
                payload={
                    "connector_name": connector_name,
                    "window_start": window.start_date.isoformat(),
                    "window_end": window.end_date.isoformat(),
                    "raw_gcs_uri": raw_obj.gs_uri if raw_obj else None,
                },
            )
            raise

    def run_initial_backfills(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        config_provider: Callable[[str, str | None], Mapping[str, Any]] | None = None,
        now_utc: datetime | None = None,
    ) -> list[BackfillRunResult]:
        resolved_now = now_utc or datetime.now(timezone.utc)
        onboarding_config = _resolve_onboarding_config(
            tenant_id=tenant_id,
            site_id=site_id,
            config_provider=config_provider,
        )
        windows = resolve_backfill_windows(onboarding_config, now_utc=resolved_now)
        required = onboarding_config.get("required_connectors")
        if isinstance(required, list):
            connectors = [connector for connector in required if connector in windows]
        else:
            connectors = list(windows.keys())
        results: list[BackfillRunResult] = []
        for connector_name in connectors:
            window = windows[connector_name]
            results.append(
                self.run_connector_backfill(
                    tenant_id=tenant_id,
                    site_id=site_id,
                    connector_name=connector_name,
                    window=window,
                    now_utc=resolved_now,
                )
            )
        return results

    def _store_raw_payload(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        connector_name: str,
        window: BackfillWindow,
        payload: ConnectorBackfillPayload,
        captured_at: datetime,
    ) -> GcsObject:
        raw_payload = {
            "tenant_id": tenant_id,
            "site_id": site_id,
            "connector_name": connector_name,
            "window_start": window.start_date.isoformat(),
            "window_end": window.end_date.isoformat(),
            "captured_at": captured_at.isoformat(),
            "payload": payload.raw_payload_or_default(),
        }
        object_path = build_backfill_object_path(
            tenant_id=tenant_id,
            site_id=site_id,
            connector_name=connector_name,
            window=window,
        )
        payload_bytes = json.dumps(raw_payload, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
        return self._gcs.upload_bytes(
            bucket=self._raw_bucket,
            object_path=object_path,
            data=payload_bytes,
            content_type="application/json",
        )

    def _emit_backfill_event(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        connector_name: str,
        window: BackfillWindow,
        raw_gcs_uri: str,
        canonical_counts: Mapping[str, int],
        record_count: int,
        raw_bytes: int,
        now: datetime,
    ) -> None:
        if not self._event_store:
            return
        idempotency_key = build_backfill_idempotency_key(
            tenant_id=tenant_id,
            connector_name=connector_name,
            window=window,
        )
        payload = {
            "connector_name": connector_name,
            "window_start": window.start_date.isoformat(),
            "window_end": window.end_date.isoformat(),
            "record_count": record_count,
            "canonical_counts": dict(canonical_counts),
            "raw_gcs_uri": raw_gcs_uri,
            "raw_payload_bytes": raw_bytes,
        }
        event = EventLogEntry(
            event_id=_new_uuid(),
            event_type="connector.backfill.completed",
            occurred_at=now,
            received_at=now,
            tenant_id=tenant_id,
            site_id=site_id,
            source_system="onboarding",
            source_record_id=connector_name,
            correlation_id=None,
            idempotency_key=idempotency_key,
            payload=payload,
        )
        self._event_store.record(event)

    def _log_audit(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        status: str,
        message: str | None,
        now: datetime,
        payload: Mapping[str, Any] | None,
    ) -> None:
        if self._audit_log is None:
            return
        entry = AuditLogEntry(
            tenant_id=tenant_id,
            site_id=site_id,
            actor_id=None,
            action="onboarding_backfill_run",
            status=status,
            message=message,
            created_at=now,
            payload=dict(payload or {}),
        )
        self._audit_log.log(entry)


@dataclass(frozen=True)
class BackfillSettings:
    opentable_days: int
    toast_days: int
    xero_months: int


def resolve_backfill_windows(
    onboarding_config: Mapping[str, Any], *, now_utc: datetime | None = None
) -> dict[str, BackfillWindow]:
    now = now_utc or datetime.now(timezone.utc)
    backfill = onboarding_config.get("backfill") if isinstance(onboarding_config, Mapping) else None
    settings = _resolve_backfill_settings(backfill)
    end_date = now.date()

    windows: dict[str, BackfillWindow] = {}
    if settings.opentable_days > 0:
        windows[CONNECTOR_OPENTABLE] = BackfillWindow(
            start_date=end_date - timedelta(days=settings.opentable_days - 1),
            end_date=end_date,
        )
    if settings.toast_days > 0:
        windows[CONNECTOR_TOAST] = BackfillWindow(
            start_date=end_date - timedelta(days=settings.toast_days - 1),
            end_date=end_date,
        )
    if settings.xero_months > 0:
        windows[CONNECTOR_XERO] = BackfillWindow(
            start_date=_subtract_months(end_date, settings.xero_months),
            end_date=end_date,
        )
    return windows


def build_backfill_object_path(
    *,
    tenant_id: str,
    site_id: str | None,
    connector_name: str,
    window: BackfillWindow,
) -> str:
    cleaned = tenant_id.strip()
    if not cleaned:
        raise ValueError("tenant_id must be non-empty")
    connector = connector_name.strip()
    if not connector:
        raise ValueError("connector_name must be non-empty")
    site_segment = f"sites/{site_id.strip()}/" if site_id else ""
    window_part = f"{window.start_date.isoformat()}_{window.end_date.isoformat()}"
    return f"tenants/{cleaned}/{site_segment}raw/connectors/{connector}/backfill/{window_part}.json"


def build_backfill_idempotency_key(
    *,
    tenant_id: str,
    connector_name: str,
    window: BackfillWindow,
) -> str:
    return (
        f"{tenant_id}:{connector_name}:"
        f"{window.start_date.isoformat()}:{window.end_date.isoformat()}:WF-ONB-BACKFILL"
    )


def _resolve_onboarding_config(
    *,
    tenant_id: str,
    site_id: str | None,
    config_provider: Callable[[str, str | None], Mapping[str, Any]] | None,
) -> Mapping[str, Any]:
    if config_provider is not None:
        return config_provider(tenant_id, site_id)
    if site_id is None:
        raise ValueError("site_id is required when using default config provider")
    return get_effective_onboarding_config(tenant_id, site_id)


def _resolve_backfill_settings(backfill: Any) -> BackfillSettings:
    data = backfill if isinstance(backfill, Mapping) else {}
    return BackfillSettings(
        opentable_days=_int(data.get("opentable_days"), 180),
        toast_days=_int(data.get("toast_days"), 180),
        xero_months=_int(data.get("xero_months"), 12),
    )


def _int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value)
    return default


def _subtract_months(target: date, months: int) -> date:
    if months <= 0:
        raise ValueError("months must be positive")
    year = target.year
    month = target.month - months
    while month <= 0:
        month += 12
        year -= 1
    last_day = calendar.monthrange(year, month)[1]
    day = min(target.day, last_day)
    return date(year, month, day)


def _extract_record_id(record: Mapping[str, Any]) -> str:
    candidates = (
        "record_id",
        "reservation_id",
        "sale_id",
        "snapshot_id",
        "id",
        "external_id",
    )
    for key in candidates:
        value = record.get(key)
        if value is None:
            continue
        value_str = str(value).strip()
        if value_str:
            return value_str
    raise ValueError("Record missing identifier")


def _extract_record_date(record: Mapping[str, Any]) -> date | None:
    candidates = (
        "record_date",
        "service_date",
        "business_date",
        "snapshot_date",
        "date",
    )
    for key in candidates:
        value = record.get(key)
        parsed = _parse_date(value)
        if parsed:
            return parsed
    return None


def _parse_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _new_uuid() -> str:
    from uuid import uuid4

    return str(uuid4())
