from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlencode, urlsplit, urlunsplit

from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES
from hospo_os.virtual_controller.invoice_coverage_monitor import (
    DEFAULT_FORTNIGHTLY_CADENCE_DAYS,
    DEFAULT_FORTNIGHTLY_GAP_MAX_DAYS,
    DEFAULT_FORTNIGHTLY_GAP_MIN_DAYS,
    DEFAULT_GRACE_DAYS,
    DEFAULT_LOOKBACK_DAYS,
    DEFAULT_MIN_GAP_COUNT,
    DEFAULT_MONTHLY_CADENCE_DAYS,
    DEFAULT_MONTHLY_GAP_MAX_DAYS,
    DEFAULT_MONTHLY_GAP_MIN_DAYS,
    DEFAULT_WEEKLY_CADENCE_DAYS,
    DEFAULT_WEEKLY_GAP_MAX_DAYS,
    DEFAULT_WEEKLY_GAP_MIN_DAYS,
    _build_invoice_coverage_summary_query,
)

PACK_TYPE_DAILY_FLASH = "daily_flash"
PACK_TYPE_WEEKLY = "weekly_pack"
PACK_TYPE_MONTH_END = "month_end_pack"
PACK_TYPES = (PACK_TYPE_DAILY_FLASH, PACK_TYPE_WEEKLY, PACK_TYPE_MONTH_END)

DEFAULT_DASHBOARD_URL = os.environ.get("HOSPO_DASHBOARD_URL", "https://hospo-os.local/dashboard")
DEFAULT_PACK_STORE_DIR = os.environ.get("HOSPO_CONTROLLER_PACK_DIR", ".data/controller_packs")


class ControllerPackError(RuntimeError):
    pass


@dataclass(frozen=True)
class ControllerPackPayload:
    pack_id: str
    pack_type: str
    pack_date: date
    tenant_id: str
    site_id: str | None
    generated_at: datetime
    summary_text: str
    dashboard_url: str
    sections: Mapping[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "pack_id": self.pack_id,
            "pack_type": self.pack_type,
            "pack_date": self.pack_date.isoformat(),
            "tenant_id": self.tenant_id,
            "site_id": self.site_id,
            "generated_at": self.generated_at.isoformat(),
            "summary_text": self.summary_text,
            "dashboard_url": self.dashboard_url,
            "sections": dict(self.sections),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> ControllerPackPayload:
        pack_date = _coerce_date(payload.get("pack_date"))
        generated_at = _coerce_datetime(payload.get("generated_at"))
        if pack_date is None or generated_at is None:
            raise ControllerPackError("Invalid pack payload date fields")
        return cls(
            pack_id=str(payload.get("pack_id") or ""),
            pack_type=str(payload.get("pack_type") or ""),
            pack_date=pack_date,
            tenant_id=str(payload.get("tenant_id") or ""),
            site_id=_coerce_optional_str(payload.get("site_id")),
            generated_at=generated_at,
            summary_text=str(payload.get("summary_text") or ""),
            dashboard_url=str(payload.get("dashboard_url") or ""),
            sections=payload.get("sections") or {},
        )


@dataclass(frozen=True)
class ControllerPackSaveResult:
    pack: ControllerPackPayload
    storage_ref: str
    created: bool


class ControllerPackStore:
    def save(self, pack: ControllerPackPayload) -> ControllerPackSaveResult:
        raise NotImplementedError

    def get_pack(
        self, *, tenant_id: str, site_id: str | None, pack_type: str, pack_date: date
    ) -> ControllerPackPayload | None:
        raise NotImplementedError

    def list_packs(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        pack_type: str | None = None,
        limit: int = 6,
    ) -> list[ControllerPackPayload]:
        raise NotImplementedError


class InMemoryControllerPackStore(ControllerPackStore):
    def __init__(self) -> None:
        self._packs: dict[tuple[str, str | None, str, date], ControllerPackPayload] = {}

    def save(self, pack: ControllerPackPayload) -> ControllerPackSaveResult:
        key = (pack.tenant_id, pack.site_id, pack.pack_type, pack.pack_date)
        if key in self._packs:
            return ControllerPackSaveResult(
                pack=self._packs[key],
                storage_ref=f"memory://{pack.pack_id}",
                created=False,
            )
        self._packs[key] = pack
        return ControllerPackSaveResult(
            pack=pack, storage_ref=f"memory://{pack.pack_id}", created=True
        )

    def get_pack(
        self, *, tenant_id: str, site_id: str | None, pack_type: str, pack_date: date
    ) -> ControllerPackPayload | None:
        return self._packs.get((tenant_id, site_id, pack_type, pack_date))

    def list_packs(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        pack_type: str | None = None,
        limit: int = 6,
    ) -> list[ControllerPackPayload]:
        filtered = [
            pack
            for (pack_tenant, pack_site, pack_kind, _), pack in self._packs.items()
            if pack_tenant == tenant_id
            and pack_site == site_id
            and (pack_type is None or pack_kind == pack_type)
        ]
        filtered.sort(key=lambda item: item.generated_at, reverse=True)
        return filtered[: max(1, limit)]


class FileControllerPackStore(ControllerPackStore):
    def __init__(self, root: str | Path | None = None) -> None:
        self._root = Path(root or DEFAULT_PACK_STORE_DIR)
        self._root.mkdir(parents=True, exist_ok=True)

    def save(self, pack: ControllerPackPayload) -> ControllerPackSaveResult:
        path = self._pack_path(pack.tenant_id, pack.site_id, pack.pack_type, pack.pack_date)
        if path.exists():
            existing = ControllerPackPayload.from_dict(json.loads(path.read_text()))
            return ControllerPackSaveResult(
                pack=existing,
                storage_ref=str(path),
                created=False,
            )
        payload = pack.as_dict()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True))
        return ControllerPackSaveResult(pack=pack, storage_ref=str(path), created=True)

    def get_pack(
        self, *, tenant_id: str, site_id: str | None, pack_type: str, pack_date: date
    ) -> ControllerPackPayload | None:
        path = self._pack_path(tenant_id, site_id, pack_type, pack_date)
        if not path.exists():
            return None
        return ControllerPackPayload.from_dict(json.loads(path.read_text()))

    def list_packs(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        pack_type: str | None = None,
        limit: int = 6,
    ) -> list[ControllerPackPayload]:
        base = self._root / _safe_segment(tenant_id) / _safe_segment(site_id or "all")
        if pack_type:
            base = base / pack_type
        if not base.exists():
            return []
        candidates = list(base.rglob("*.json"))
        packs: list[ControllerPackPayload] = []
        for path in candidates:
            try:
                packs.append(ControllerPackPayload.from_dict(json.loads(path.read_text())))
            except (json.JSONDecodeError, ControllerPackError):
                continue
        packs.sort(key=lambda item: item.generated_at, reverse=True)
        return packs[: max(1, limit)]

    def _pack_path(
        self,
        tenant_id: str,
        site_id: str | None,
        pack_type: str,
        pack_date: date,
    ) -> Path:
        return (
            self._root
            / _safe_segment(tenant_id)
            / _safe_segment(site_id or "all")
            / pack_type
            / f"{pack_date.isoformat()}.json"
        )


@dataclass(frozen=True)
class ControllerPackOutcome:
    status: str
    pack_id: str
    pack_type: str
    pack_date: date
    storage_ref: str
    summary_text: str


class ControllerPackService:
    def __init__(
        self,
        *,
        bq: BigQueryAdapter,
        store: ControllerPackStore,
        dashboard_base_url: str | None = None,
    ) -> None:
        self._job = ControllerPackJob(
            bq=bq,
            store=store,
            dashboard_base_url=dashboard_base_url,
        )
        self._store = store

    def generate_daily_flash(
        self, *, tenant_id: str, site_id: str | None, now: datetime | None = None
    ) -> ControllerPackOutcome:
        return self._job.run_daily(tenant_id=tenant_id, site_id=site_id, now=now)

    def generate_weekly_pack(
        self, *, tenant_id: str, site_id: str | None, now: datetime | None = None
    ) -> ControllerPackOutcome:
        return self._job.run_weekly(tenant_id=tenant_id, site_id=site_id, now=now)

    def generate_month_end_pack(
        self, *, tenant_id: str, site_id: str | None, now: datetime | None = None
    ) -> ControllerPackOutcome:
        return self._job.run_month_end(tenant_id=tenant_id, site_id=site_id, now=now)

    def list_latest_packs(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        limit: int = 6,
    ) -> list[ControllerPackPayload]:
        return self._store.list_packs(
            tenant_id=tenant_id, site_id=site_id, pack_type=None, limit=limit
        )

    def get_pack(
        self, *, tenant_id: str, site_id: str | None, pack_type: str, pack_date: date
    ) -> ControllerPackPayload | None:
        return self._store.get_pack(
            tenant_id=tenant_id, site_id=site_id, pack_type=pack_type, pack_date=pack_date
        )


class ControllerPackJob:
    def __init__(
        self,
        *,
        bq: BigQueryAdapter,
        store: ControllerPackStore,
        dashboard_base_url: str | None = None,
    ) -> None:
        self._bq = bq
        self._store = store
        self._dashboard_base_url = dashboard_base_url or DEFAULT_DASHBOARD_URL

    def run_daily(
        self, *, tenant_id: str, site_id: str | None, now: datetime | None = None
    ) -> ControllerPackOutcome:
        return self._run_pack(
            tenant_id=tenant_id,
            site_id=site_id,
            pack_type=PACK_TYPE_DAILY_FLASH,
            now=now,
        )

    def run_weekly(
        self, *, tenant_id: str, site_id: str | None, now: datetime | None = None
    ) -> ControllerPackOutcome:
        return self._run_pack(
            tenant_id=tenant_id,
            site_id=site_id,
            pack_type=PACK_TYPE_WEEKLY,
            now=now,
        )

    def run_month_end(
        self, *, tenant_id: str, site_id: str | None, now: datetime | None = None
    ) -> ControllerPackOutcome:
        return self._run_pack(
            tenant_id=tenant_id,
            site_id=site_id,
            pack_type=PACK_TYPE_MONTH_END,
            now=now,
        )

    def _run_pack(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        pack_type: str,
        now: datetime | None,
    ) -> ControllerPackOutcome:
        cleaned_tenant = tenant_id.strip()
        if not cleaned_tenant:
            raise ControllerPackError("Missing tenant_id")
        if pack_type not in PACK_TYPES:
            raise ControllerPackError(f"Unsupported pack_type '{pack_type}'")

        timestamp = now or datetime.now(timezone.utc)
        pack_date = _resolve_pack_date(pack_type, timestamp.date())
        existing = self._store.get_pack(
            tenant_id=cleaned_tenant,
            site_id=site_id,
            pack_type=pack_type,
            pack_date=pack_date,
        )
        if existing:
            return ControllerPackOutcome(
                status="duplicate",
                pack_id=existing.pack_id,
                pack_type=pack_type,
                pack_date=pack_date,
                storage_ref="existing",
                summary_text=existing.summary_text,
            )

        sections = self._build_sections(
            tenant_id=cleaned_tenant,
            site_id=site_id,
            pack_type=pack_type,
            now=timestamp,
            pack_date=pack_date,
        )
        dashboard_url = build_controller_pack_dashboard_url(
            tenant_id=cleaned_tenant,
            site_id=site_id,
            pack_type=pack_type,
            pack_date=pack_date,
            base_url=self._dashboard_base_url,
        )
        pack_id = build_controller_pack_id(pack_type, pack_date, site_id)
        summary_text = _build_summary_text(
            pack_type=pack_type,
            pack_date=pack_date,
            sections=sections,
            dashboard_url=dashboard_url,
        )
        payload = ControllerPackPayload(
            pack_id=pack_id,
            pack_type=pack_type,
            pack_date=pack_date,
            tenant_id=cleaned_tenant,
            site_id=site_id,
            generated_at=timestamp,
            summary_text=summary_text,
            dashboard_url=dashboard_url,
            sections=sections,
        )
        save_result = self._store.save(payload)
        self._log_run(
            tenant_id=cleaned_tenant,
            site_id=site_id,
            pack_type=pack_type,
            pack_date=pack_date,
            storage_ref=save_result.storage_ref,
            status="stored" if save_result.created else "duplicate",
            started_at=timestamp,
        )
        return ControllerPackOutcome(
            status="stored" if save_result.created else "duplicate",
            pack_id=payload.pack_id,
            pack_type=pack_type,
            pack_date=pack_date,
            storage_ref=save_result.storage_ref,
            summary_text=payload.summary_text,
        )

    def _build_sections(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        pack_type: str,
        now: datetime,
        pack_date: date,
    ) -> dict[str, Any]:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        if pack_type == PACK_TYPE_DAILY_FLASH:
            return self._build_daily_sections(
                tenant_id=tenant_id, site_id=site_id, dataset=dataset, now=now
            )
        if pack_type == PACK_TYPE_WEEKLY:
            return self._build_weekly_sections(
                tenant_id=tenant_id, site_id=site_id, dataset=dataset, now=now
            )
        if pack_type == PACK_TYPE_MONTH_END:
            return self._build_month_end_sections(
                tenant_id=tenant_id,
                site_id=site_id,
                dataset=dataset,
                now=now,
                pack_date=pack_date,
            )
        raise ControllerPackError(f"Unsupported pack_type '{pack_type}'")

    def _build_daily_sections(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        dataset: str,
        now: datetime,
    ) -> dict[str, Any]:
        headers = VIRTUAL_CONTROLLER_TABLES["invoice_headers"].name
        tasks = VIRTUAL_CONTROLLER_TABLES["tasks"].name
        alerts = VIRTUAL_CONTROLLER_TABLES["alerts"].name
        vat_periods = VIRTUAL_CONTROLLER_TABLES["vat_periods"].name
        vat_snapshots = VIRTUAL_CONTROLLER_TABLES["vat_snapshots"].name
        bank_balances = VIRTUAL_CONTROLLER_TABLES["bank_balance_snapshots"].name

        params = {"tenant_id": tenant_id, "site_id": site_id, "now": now}

        invoice_sql = _build_daily_invoice_query(
            dataset=dataset, invoice_headers_table=headers, bq=self._bq
        )
        invoice_rows = self._bq.query_rows(invoice_sql, params)
        invoice_summary = invoice_rows[0] if invoice_rows else {}

        task_sql = _build_open_tasks_query(dataset=dataset, tasks_table=tasks, bq=self._bq)
        task_rows = self._bq.query_rows(task_sql, params)
        task_summary = task_rows[0] if task_rows else {}

        alert_sql = _build_key_alerts_query(dataset=dataset, alerts_table=alerts, bq=self._bq)
        alert_rows = self._bq.query_rows(alert_sql, params)
        alert_summary = alert_rows[0] if alert_rows else {}

        vat_sql = _build_vat_summary_query(
            dataset=dataset,
            vat_periods_table=vat_periods,
            vat_snapshots_table=vat_snapshots,
            bq=self._bq,
        )
        vat_rows = self._bq.query_rows(vat_sql, params)
        vat_summary = vat_rows[0] if vat_rows else {}
        vat_due = _coerce_date(vat_summary.get("due_date"))
        days_to_due = (vat_due - now.date()).days if vat_due is not None else None
        freshness_sql = _build_data_freshness_query(
            dataset=dataset,
            bank_balance_snapshots_table=bank_balances,
            vat_snapshots_table=vat_snapshots,
            bq=self._bq,
        )
        freshness_rows = self._bq.query_rows(freshness_sql, params)
        freshness = freshness_rows[0] if freshness_rows else {}
        data_updated_at = _latest_datetime(
            _coerce_datetime(freshness.get("bank_balance_as_of")),
            _coerce_datetime(freshness.get("vat_snapshot_as_of")),
        )
        data_updated_as_of = _normalize_value(data_updated_at) if data_updated_at else None

        return {
            "new_invoices": {
                "count": _coerce_int(invoice_summary.get("invoice_count")),
                "gross_total_gbp": _coerce_float(invoice_summary.get("gross_total_gbp")),
                "invoices": _coerce_list(invoice_summary.get("invoices")),
            },
            "open_tasks": {
                "count": _coerce_int(task_summary.get("open_count")),
                "by_severity": {
                    "P0": _coerce_int(task_summary.get("p0_count")),
                    "P1": _coerce_int(task_summary.get("p1_count")),
                    "P2": _coerce_int(task_summary.get("p2_count")),
                    "P3": _coerce_int(task_summary.get("p3_count")),
                },
                "tasks": _coerce_list(task_summary.get("tasks")),
            },
            "key_alerts": {
                "count": _coerce_int(alert_summary.get("alert_count")),
                "alerts": _coerce_list(alert_summary.get("alerts")),
            },
            "vat": {
                "vat_period_id": vat_summary.get("vat_period_id"),
                "period_start": _normalize_value(vat_summary.get("period_start")),
                "period_end": _normalize_value(vat_summary.get("period_end")),
                "due_date": vat_due.isoformat() if vat_due else None,
                "days_to_due": days_to_due,
                "scheme": vat_summary.get("scheme"),
                "status": vat_summary.get("status"),
                "net_vat_position_gbp": _coerce_float(vat_summary.get("net_vat_position_gbp")),
                "as_of": _normalize_value(vat_summary.get("as_of")),
            },
            "data_updated_as_of": data_updated_as_of,
        }

    def _build_weekly_sections(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        dataset: str,
        now: datetime,
    ) -> dict[str, Any]:
        alerts_table = VIRTUAL_CONTROLLER_TABLES["alerts"].name
        tasks_table = VIRTUAL_CONTROLLER_TABLES["tasks"].name
        headers_table = VIRTUAL_CONTROLLER_TABLES["invoice_headers"].name

        params = {
            "tenant_id": tenant_id,
            "site_id": site_id,
            "now": now,
            "lookback_days": DEFAULT_LOOKBACK_DAYS,
            "min_gap_count": DEFAULT_MIN_GAP_COUNT,
            "grace_days": DEFAULT_GRACE_DAYS,
            "weekly_gap_min_days": DEFAULT_WEEKLY_GAP_MIN_DAYS,
            "weekly_gap_max_days": DEFAULT_WEEKLY_GAP_MAX_DAYS,
            "fortnightly_gap_min_days": DEFAULT_FORTNIGHTLY_GAP_MIN_DAYS,
            "fortnightly_gap_max_days": DEFAULT_FORTNIGHTLY_GAP_MAX_DAYS,
            "monthly_gap_min_days": DEFAULT_MONTHLY_GAP_MIN_DAYS,
            "monthly_gap_max_days": DEFAULT_MONTHLY_GAP_MAX_DAYS,
            "weekly_cadence_days": DEFAULT_WEEKLY_CADENCE_DAYS,
            "fortnightly_cadence_days": DEFAULT_FORTNIGHTLY_CADENCE_DAYS,
            "monthly_cadence_days": DEFAULT_MONTHLY_CADENCE_DAYS,
        }

        overhead_sql = _build_overhead_watchlist_query(
            dataset=dataset, alerts_table=alerts_table, bq=self._bq
        )
        overhead_rows = self._bq.query_rows(overhead_sql, params)
        overhead_summary = overhead_rows[0] if overhead_rows else {}

        recurring_tasks_sql = _build_recurring_tasks_query(
            dataset=dataset, tasks_table=tasks_table, bq=self._bq
        )
        recurring_task_rows = self._bq.query_rows(recurring_tasks_sql, params)
        recurring_tasks = recurring_task_rows[0] if recurring_task_rows else {}

        recurring_alerts_sql = _build_recurring_alerts_query(
            dataset=dataset, alerts_table=alerts_table, bq=self._bq
        )
        recurring_alert_rows = self._bq.query_rows(recurring_alerts_sql, params)
        recurring_alerts = recurring_alert_rows[0] if recurring_alert_rows else {}

        coverage_sql = _build_invoice_coverage_summary_query(
            dataset=dataset, invoice_headers_table=headers_table, bq=self._bq
        )
        coverage_rows = self._bq.query_rows(coverage_sql, params)
        coverage_summary = coverage_rows[0] if coverage_rows else {}

        return {
            "overhead_watchlist": {
                "count": _coerce_int(overhead_summary.get("alert_count")),
                "alerts": _coerce_list(overhead_summary.get("alerts")),
            },
            "recurring_charges": {
                "task_count": _coerce_int(recurring_tasks.get("task_count")),
                "alert_count": _coerce_int(recurring_alerts.get("alert_count")),
                "tasks": _coerce_list(recurring_tasks.get("tasks")),
                "alerts": _coerce_list(recurring_alerts.get("alerts")),
            },
            "invoice_coverage": {
                "expected_count": _coerce_int(coverage_summary.get("expected_count")),
                "missing_count": _coerce_int(coverage_summary.get("missing_count")),
                "coverage_ratio": _coerce_float(coverage_summary.get("coverage_ratio")),
                "missing_suppliers": _coerce_str_list(coverage_summary.get("missing_suppliers")),
            },
        }

    def _build_month_end_sections(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        dataset: str,
        now: datetime,
        pack_date: date,
    ) -> dict[str, Any]:
        headers_table = VIRTUAL_CONTROLLER_TABLES["invoice_headers"].name
        alerts_table = VIRTUAL_CONTROLLER_TABLES["alerts"].name

        month_end = pack_date
        month_start = date(month_end.year, month_end.month, 1)
        params = {
            "tenant_id": tenant_id,
            "site_id": site_id,
            "now": now,
            "month_start": month_start,
            "month_end": month_end,
        }

        rollup_sql = _build_month_end_rollup_query(
            dataset=dataset, invoice_headers_table=headers_table, bq=self._bq
        )
        rollup_rows = self._bq.query_rows(rollup_sql, params)
        rollups = rollup_rows[0] if rollup_rows else {}

        anomaly_sql = _build_month_end_anomalies_query(
            dataset=dataset, alerts_table=alerts_table, bq=self._bq
        )
        anomaly_rows = self._bq.query_rows(anomaly_sql, params)
        anomalies = anomaly_rows[0] if anomaly_rows else {}

        narrative = _build_month_end_narrative(rollups, anomalies, month_start, month_end)
        return {
            "rollups": {
                "invoice_count": _coerce_int(rollups.get("invoice_count")),
                "net_total_gbp": _coerce_float(rollups.get("net_total_gbp")),
                "vat_total_gbp": _coerce_float(rollups.get("vat_total_gbp")),
                "gross_total_gbp": _coerce_float(rollups.get("gross_total_gbp")),
                "credit_note_count": _coerce_int(rollups.get("credit_note_count")),
                "top_suppliers": _coerce_list(rollups.get("top_suppliers")),
            },
            "biggest_anomalies": {
                "count": _coerce_int(anomalies.get("alert_count")),
                "alerts": _coerce_list(anomalies.get("alerts")),
            },
            "narrative": {"text": narrative},
        }

    def _log_run(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        pack_type: str,
        pack_date: date,
        storage_ref: str,
        status: str,
        started_at: datetime,
    ) -> None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        table = VIRTUAL_CONTROLLER_TABLES["agent_runs"]
        scope_key = site_id or "all"
        run_id = f"pack_{pack_type}_{pack_date.isoformat()}_{scope_key}"
        row = {
            "tenant_id": tenant_id,
            "run_id": run_id,
            "agent_id": "virtual_controller",
            "run_type": pack_type,
            "started_at": started_at,
            "ended_at": started_at,
            "status": status,
            "input_ref": f"pack:{pack_type}:{pack_date.isoformat()}",
            "output_ref": storage_ref,
            "token_usage": {},
            "error_summary": None,
            "duration_ms": 0,
        }
        self._bq.upsert(table, dataset, row)


def build_default_controller_pack_service() -> ControllerPackService:
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    store = FileControllerPackStore()
    return ControllerPackService(bq=bq, store=store, dashboard_base_url=DEFAULT_DASHBOARD_URL)


def build_controller_pack_id(pack_type: str, pack_date: date, site_id: str | None) -> str:
    scope_key = _safe_segment(site_id or "all")
    return f"{pack_type}-{pack_date.isoformat()}-{scope_key}"


def build_controller_pack_dashboard_url(
    *,
    tenant_id: str,
    site_id: str | None,
    pack_type: str,
    pack_date: date,
    base_url: str | None = None,
) -> str:
    base = base_url or DEFAULT_DASHBOARD_URL
    split = urlsplit(base)
    base_path = split.path.rstrip("/")
    packs_path = (
        f"{base_path}/virtual-controller/packs" if base_path else "/virtual-controller/packs"
    )
    if not packs_path.startswith("/"):
        packs_path = f"/{packs_path}"
    params = {
        "tenant_id": tenant_id,
        "site_id": site_id,
        "pack_type": pack_type,
        "pack_date": pack_date.isoformat(),
    }
    query = urlencode({key: value for key, value in params.items() if value})
    if split.query:
        query = f"{split.query}&{query}" if query else split.query
    return urlunsplit((split.scheme, split.netloc, packs_path, query, split.fragment))


def _build_summary_text(
    *,
    pack_type: str,
    pack_date: date,
    sections: Mapping[str, Any],
    dashboard_url: str,
) -> str:
    data_line = _format_data_updated_as_of(_resolve_data_updated_as_of(sections))
    if pack_type == PACK_TYPE_DAILY_FLASH:
        invoices = sections.get("new_invoices", {})
        tasks = sections.get("open_tasks", {})
        alerts = sections.get("key_alerts", {})
        vat = sections.get("vat", {})
        invoice_total = _format_gbp(invoices.get("gross_total_gbp"))
        open_count = _coerce_int(tasks.get("count"))
        by_severity = tasks.get("by_severity") or {}
        vat_due = vat.get("due_date") or "n/a"
        vat_position = _format_gbp(vat.get("net_vat_position_gbp"))
        days_to_due = vat.get("days_to_due")
        due_text = f"{vat_due} ({days_to_due}d)" if days_to_due is not None else vat_due
        return "\n".join(
            [
                f"Daily Flash • {pack_date.isoformat()}",
                f"New invoices: {invoices.get('count', 0)} totaling {invoice_total}.",
                (
                    "Open tasks: "
                    f"{open_count} (P0 {by_severity.get('P0', 0)}, "
                    f"P1 {by_severity.get('P1', 0)}, P2 {by_severity.get('P2', 0)})."
                ),
                f"Key alerts: {alerts.get('count', 0)}.",
                f"VAT: due {due_text}, position {vat_position}.",
                data_line,
                f"View pack: {dashboard_url}",
            ]
        )
    if pack_type == PACK_TYPE_WEEKLY:
        overhead = sections.get("overhead_watchlist", {})
        recurring = sections.get("recurring_charges", {})
        coverage = sections.get("invoice_coverage", {})
        ratio = coverage.get("coverage_ratio")
        ratio_text = f"{ratio:.0%}" if isinstance(ratio, (int, float)) else "n/a"
        return "\n".join(
            [
                f"Weekly Pack • week of {pack_date.isoformat()}",
                f"Overhead watchlist: {overhead.get('count', 0)} alerts.",
                (
                    "Recurring charges: "
                    f"{recurring.get('task_count', 0)} tasks, "
                    f"{recurring.get('alert_count', 0)} owner alerts."
                ),
                (
                    "Invoice coverage: "
                    f"{ratio_text} ({coverage.get('missing_count', 0)} missing "
                    f"of {coverage.get('expected_count', 0)})."
                ),
                data_line,
                f"View pack: {dashboard_url}",
            ]
        )
    if pack_type == PACK_TYPE_MONTH_END:
        rollups = sections.get("rollups", {})
        anomalies = sections.get("biggest_anomalies", {})
        net_total = _format_gbp(rollups.get("net_total_gbp"))
        invoice_count = rollups.get("invoice_count", 0)
        top_alerts = _coerce_list(anomalies.get("alerts"))
        top_title = top_alerts[0].get("title") if top_alerts else "none"
        return "\n".join(
            [
                f"Month-end Pack • {pack_date.strftime('%b %Y')}",
                f"Rollup: {invoice_count} invoices, {net_total} net.",
                f"Biggest anomaly: {top_title}.",
                data_line,
                f"View pack: {dashboard_url}",
            ]
        )
    return f"Controller pack ready. View pack: {dashboard_url}"


def _build_daily_invoice_query(
    *,
    dataset: str,
    invoice_headers_table: str,
    bq: BigQueryAdapter,
) -> str:
    headers = bq.qualified_table(dataset, invoice_headers_table)
    return f"""
SELECT
  COUNT(*) AS invoice_count,
  SUM(gross_total_gbp) AS gross_total_gbp,
  ARRAY_AGG(
    STRUCT(
      invoice_id,
      supplier_key,
      invoice_number,
      invoice_date,
      gross_total_gbp,
      evidence_gcs_uri
    )
    ORDER BY invoice_date DESC
    LIMIT 5
  ) AS invoices
FROM {headers}
WHERE tenant_id = @tenant_id
  AND invoice_date >= DATE_SUB(DATE(@now), INTERVAL 1 DAY);
"""


def _build_open_tasks_query(
    *,
    dataset: str,
    tasks_table: str,
    bq: BigQueryAdapter,
) -> str:
    tasks = bq.qualified_table(dataset, tasks_table)
    return f"""
SELECT
  COUNT(*) AS open_count,
  COUNTIF(severity = 'P0') AS p0_count,
  COUNTIF(severity = 'P1') AS p1_count,
  COUNTIF(severity = 'P2') AS p2_count,
  COUNTIF(severity = 'P3') AS p3_count,
  ARRAY_AGG(
    STRUCT(task_id, title, summary, severity, status, created_at)
    ORDER BY created_at DESC
    LIMIT 5
  ) AS tasks
FROM {tasks}
WHERE tenant_id = @tenant_id
  AND status IN ('open', 'in_progress', 'blocked');
"""


def _build_key_alerts_query(
    *,
    dataset: str,
    alerts_table: str,
    bq: BigQueryAdapter,
) -> str:
    alerts = bq.qualified_table(dataset, alerts_table)
    return f"""
SELECT
  COUNT(*) AS alert_count,
  ARRAY_AGG(
    STRUCT(alert_id, title, summary, severity, created_at)
    ORDER BY created_at DESC
    LIMIT 5
  ) AS alerts
FROM {alerts}
WHERE tenant_id = @tenant_id
  AND severity IN ('P0', 'P1')
  AND created_at >= TIMESTAMP_SUB(@now, INTERVAL 1 DAY);
"""


def _build_vat_summary_query(
    *,
    dataset: str,
    vat_periods_table: str,
    vat_snapshots_table: str,
    bq: BigQueryAdapter,
) -> str:
    periods = bq.qualified_table(dataset, vat_periods_table)
    snapshots = bq.qualified_table(dataset, vat_snapshots_table)
    return f"""
WITH next_period AS (
  SELECT
    vat_period_id,
    period_start,
    period_end,
    due_date,
    scheme,
    status
  FROM {periods}
  WHERE tenant_id = @tenant_id
    AND due_date >= DATE(@now)
  ORDER BY due_date ASC
  LIMIT 1
),
latest_snapshot AS (
  SELECT
    vat_period_id,
    net_vat_position_gbp,
    as_of
  FROM {snapshots}
  WHERE tenant_id = @tenant_id
    AND vat_period_id = (SELECT vat_period_id FROM next_period)
  ORDER BY as_of DESC
  LIMIT 1
)
SELECT
  next_period.vat_period_id,
  next_period.period_start,
  next_period.period_end,
  next_period.due_date,
  next_period.scheme,
  next_period.status,
  latest_snapshot.net_vat_position_gbp,
  latest_snapshot.as_of
FROM next_period
LEFT JOIN latest_snapshot
  ON latest_snapshot.vat_period_id = next_period.vat_period_id;
"""


def _build_data_freshness_query(
    *,
    dataset: str,
    bank_balance_snapshots_table: str,
    vat_snapshots_table: str,
    bq: BigQueryAdapter,
) -> str:
    bank_balances = bq.qualified_table(dataset, bank_balance_snapshots_table)
    vat_snapshots = bq.qualified_table(dataset, vat_snapshots_table)
    return f"""
WITH bank_balance AS (
  SELECT MAX(as_of) AS bank_balance_as_of
  FROM {bank_balances}
  WHERE tenant_id = @tenant_id
),
vat_snapshot AS (
  SELECT MAX(as_of) AS vat_snapshot_as_of
  FROM {vat_snapshots}
  WHERE tenant_id = @tenant_id
)
SELECT
  bank_balance.bank_balance_as_of,
  vat_snapshot.vat_snapshot_as_of
FROM bank_balance
CROSS JOIN vat_snapshot;
"""


def _build_overhead_watchlist_query(
    *,
    dataset: str,
    alerts_table: str,
    bq: BigQueryAdapter,
) -> str:
    alerts = bq.qualified_table(dataset, alerts_table)
    return f"""
SELECT
  COUNT(*) AS alert_count,
  ARRAY_AGG(
    STRUCT(alert_id, title, summary, severity, created_at, evidence_bundle_json)
    ORDER BY created_at DESC
    LIMIT 5
  ) AS alerts
FROM {alerts}
WHERE tenant_id = @tenant_id
  AND alert_type = 'overhead.anomaly'
  AND created_at >= TIMESTAMP_SUB(@now, INTERVAL 7 DAY);
"""


def _build_recurring_tasks_query(
    *,
    dataset: str,
    tasks_table: str,
    bq: BigQueryAdapter,
) -> str:
    tasks = bq.qualified_table(dataset, tasks_table)
    return f"""
SELECT
  COUNT(*) AS task_count,
  ARRAY_AGG(
    STRUCT(task_id, title, summary, severity, status, created_at, evidence_bundle_json)
    ORDER BY created_at DESC
    LIMIT 5
  ) AS tasks
FROM {tasks}
WHERE tenant_id = @tenant_id
  AND task_type = 'recurring_charge.new_or_changed'
  AND created_at >= TIMESTAMP_SUB(@now, INTERVAL 7 DAY);
"""


def _build_recurring_alerts_query(
    *,
    dataset: str,
    alerts_table: str,
    bq: BigQueryAdapter,
) -> str:
    alerts = bq.qualified_table(dataset, alerts_table)
    return f"""
SELECT
  COUNT(*) AS alert_count,
  ARRAY_AGG(
    STRUCT(alert_id, title, summary, severity, created_at, evidence_bundle_json)
    ORDER BY created_at DESC
    LIMIT 5
  ) AS alerts
FROM {alerts}
WHERE tenant_id = @tenant_id
  AND alert_type = 'recurring_charge.owner_notify'
  AND created_at >= TIMESTAMP_SUB(@now, INTERVAL 7 DAY);
"""


def _build_month_end_rollup_query(
    *,
    dataset: str,
    invoice_headers_table: str,
    bq: BigQueryAdapter,
) -> str:
    headers = bq.qualified_table(dataset, invoice_headers_table)
    return f"""
WITH month_invoices AS (
  SELECT *
  FROM {headers}
  WHERE tenant_id = @tenant_id
    AND invoice_date BETWEEN @month_start AND @month_end
),
supplier_totals AS (
  SELECT
    supplier_key,
    SUM(gross_total_gbp) AS gross_total_gbp
  FROM month_invoices
  GROUP BY supplier_key
),
rollups AS (
  SELECT
    COUNT(*) AS invoice_count,
    SUM(net_total_gbp) AS net_total_gbp,
    SUM(vat_total_gbp) AS vat_total_gbp,
    SUM(gross_total_gbp) AS gross_total_gbp,
    COUNTIF(is_credit_note) AS credit_note_count
  FROM month_invoices
)
SELECT
  rollups.invoice_count,
  rollups.net_total_gbp,
  rollups.vat_total_gbp,
  rollups.gross_total_gbp,
  rollups.credit_note_count,
  ARRAY_AGG(
    STRUCT(supplier_key, gross_total_gbp)
    ORDER BY gross_total_gbp DESC
    LIMIT 5
  ) AS top_suppliers
FROM rollups
LEFT JOIN supplier_totals
  ON TRUE
GROUP BY
  rollups.invoice_count,
  rollups.net_total_gbp,
  rollups.vat_total_gbp,
  rollups.gross_total_gbp,
  rollups.credit_note_count;
"""


def _build_month_end_anomalies_query(
    *,
    dataset: str,
    alerts_table: str,
    bq: BigQueryAdapter,
) -> str:
    alerts = bq.qualified_table(dataset, alerts_table)
    return f"""
WITH month_alerts AS (
  SELECT
    alert_id,
    alert_type,
    severity,
    title,
    summary,
    created_at,
    evidence_bundle_json,
    SAFE_CAST(JSON_VALUE(evidence_bundle_json, '$.computed_impact_gbp') AS FLOAT64)
      AS impact_gbp
  FROM {alerts}
  WHERE tenant_id = @tenant_id
    AND created_at >= TIMESTAMP(@month_start)
    AND created_at < TIMESTAMP(DATE_ADD(@month_end, INTERVAL 1 DAY))
)
SELECT
  COUNT(*) AS alert_count,
  ARRAY_AGG(
    STRUCT(
      alert_id,
      alert_type,
      severity,
      title,
      summary,
      created_at,
      evidence_bundle_json,
      impact_gbp
    )
    ORDER BY impact_gbp DESC, created_at DESC
    LIMIT 5
  ) AS alerts
FROM month_alerts;
"""


def _build_month_end_narrative(
    rollups: Mapping[str, Any],
    anomalies: Mapping[str, Any],
    month_start: date,
    month_end: date,
) -> str:
    invoice_count = _coerce_int(rollups.get("invoice_count"))
    net_total = _format_gbp(rollups.get("net_total_gbp"))
    vat_total = _format_gbp(rollups.get("vat_total_gbp"))
    gross_total = _format_gbp(rollups.get("gross_total_gbp"))
    alerts = _coerce_list(anomalies.get("alerts"))
    titles = [alert.get("title") for alert in alerts if alert.get("title")]
    title_text = ", ".join(titles[:3]) if titles else "no major anomalies detected"
    month_label = month_start.strftime("%B %Y")
    return (
        f"{month_label} closed with {invoice_count} invoices totaling {net_total} net "
        f"({vat_total} VAT, {gross_total} gross). Highlights: {title_text}. "
        "Evidence links are attached for each anomaly."
    )


def _resolve_pack_date(pack_type: str, reference_date: date) -> date:
    if pack_type == PACK_TYPE_WEEKLY:
        return reference_date - timedelta(days=reference_date.weekday())
    if pack_type == PACK_TYPE_MONTH_END:
        month_end = date(reference_date.year, reference_date.month, 1) - timedelta(days=1)
        return month_end
    return reference_date


def _coerce_int(value: object) -> int:
    if value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _coerce_float(value: object) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _coerce_list(value: object) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [
            _normalize_value(item)
            if isinstance(item, Mapping)
            else {"value": _normalize_value(item)}
            for item in value
        ]
    if isinstance(value, Mapping):
        return [dict(_normalize_value(value))]
    return [{"value": _normalize_value(value)}]


def _coerce_str_list(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if item is not None]
    return [str(value)]


def _coerce_date(value: object) -> date | None:
    if value is None:
        return None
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


def _coerce_datetime(value: object) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        raw = value.strip()
        if raw.endswith("Z"):
            raw = f"{raw[:-1]}+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed
    return None


def _coerce_optional_str(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return str(value)


def _format_gbp(value: object) -> str:
    number = _coerce_float(value)
    if number is None:
        return "n/a"
    return f"£{number:,.2f}"


def _latest_datetime(*values: datetime | None) -> datetime | None:
    candidates = [value for value in values if value is not None]
    return max(candidates) if candidates else None


def _resolve_data_updated_as_of(sections: Mapping[str, Any]) -> object | None:
    value = sections.get("data_updated_as_of")
    if value:
        return value
    vat = sections.get("vat")
    if isinstance(vat, Mapping):
        vat_as_of = vat.get("as_of")
        if vat_as_of:
            return vat_as_of
    return None


def _format_data_updated_as_of(value: object | None) -> str:
    if value is None:
        return "Data updated as of: unknown"
    if isinstance(value, datetime):
        timestamp = value.astimezone(timezone.utc).isoformat()
        return f"Data updated as of: {timestamp}"
    if isinstance(value, date):
        return f"Data updated as of: {value.isoformat()}"
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned:
            return f"Data updated as of: {cleaned}"
    return "Data updated as of: unknown"


def _normalize_value(value: object) -> object:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {key: _normalize_value(val) for key, val in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize_value(item) for item in value]
    return value


def _safe_segment(value: str) -> str:
    cleaned = "".join(ch for ch in value.strip() if ch.isalnum() or ch in ("_", "-", "."))
    return cleaned or "unknown"


__all__ = [
    "ControllerPackError",
    "ControllerPackOutcome",
    "ControllerPackPayload",
    "ControllerPackService",
    "ControllerPackStore",
    "InMemoryControllerPackStore",
    "FileControllerPackStore",
    "PACK_TYPE_DAILY_FLASH",
    "PACK_TYPE_WEEKLY",
    "PACK_TYPE_MONTH_END",
    "PACK_TYPES",
    "build_controller_pack_dashboard_url",
    "build_controller_pack_id",
    "build_default_controller_pack_service",
]
