from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from statistics import mean, median
from typing import Any, Mapping

from hospo_os.action_hub.monitoring import MonitoringAlertRule, scan_monitoring_alerts
from hospo_os.audit_log import AuditLogStore
from hospo_os.cadence_engine.forecasting import (
    ForecastActual,
    ForecastActualsStore,
    ForecastVersion,
    ForecastVersionStore,
)
from hospo_os.cadence_engine.shift_report_flow import (
    ShiftReportSection,
    ShiftReportSectionStore,
    ShiftReportStore,
)
from hospo_os.cadence_engine.shift_report_prompter import (
    PROMPT_TYPE as SHIFT_PROMPT_TYPE,
)
from hospo_os.cadence_engine.shift_report_prompter import (
    CadencePromptLogStore,
)
from hospo_os.cadence_engine.weekly_review_flow import (
    PROMPT_TYPE as WEEKLY_REVIEW_PROMPT_TYPE,
)
from hospo_os.cadence_engine.weekly_review_flow import (
    REVIEW_STATUS_SUBMITTED,
    WeeklyReviewVersionStore,
)

DEFAULT_STT_COST_PER_MINUTE_USD = 0.006

CADENCE_ALERT_RULES: tuple[MonitoringAlertRule, ...] = (
    MonitoringAlertRule(
        alert_type="cadence_stt_failure_spike",
        action="cadence_stt_transcription",
        status="failed",
        threshold=3,
        window_minutes=60,
    ),
    MonitoringAlertRule(
        alert_type="cadence_booking_snapshot_failure",
        action="cadence_booking_snapshot_run",
        status="failed",
        threshold=1,
        window_minutes=60,
    ),
)


@dataclass(frozen=True)
class CadenceMetricsRecord:
    tenant_id: str
    site_id: str
    week_start_date: date
    generated_at: datetime
    shift_report_completion_rate: float
    shift_report_expected: int
    shift_report_submitted: int
    shift_report_median_time_to_submit_hours: float | None
    forecast_accuracy: float | None
    forecast_accuracy_covers: float | None
    forecast_accuracy_sales: float | None
    weekly_review_completion_rate: float
    weekly_review_expected: int
    weekly_review_submitted: int
    stt_median_latency_seconds: float | None
    stt_spend_usd: float
    stt_audio_seconds: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "site_id": self.site_id,
            "week_start_date": self.week_start_date.isoformat(),
            "generated_at": self.generated_at.isoformat(),
            "shift_report_completion_rate": self.shift_report_completion_rate,
            "shift_report_expected": self.shift_report_expected,
            "shift_report_submitted": self.shift_report_submitted,
            "shift_report_median_time_to_submit_hours": (
                self.shift_report_median_time_to_submit_hours
            ),
            "forecast_accuracy": self.forecast_accuracy,
            "forecast_accuracy_covers": self.forecast_accuracy_covers,
            "forecast_accuracy_sales": self.forecast_accuracy_sales,
            "weekly_review_completion_rate": self.weekly_review_completion_rate,
            "weekly_review_expected": self.weekly_review_expected,
            "weekly_review_submitted": self.weekly_review_submitted,
            "stt_median_latency_seconds": self.stt_median_latency_seconds,
            "stt_spend_usd": self.stt_spend_usd,
            "stt_audio_seconds": self.stt_audio_seconds,
        }


class CadenceMetricsStore:
    def upsert(self, record: CadenceMetricsRecord) -> CadenceMetricsRecord:
        raise NotImplementedError

    def list_all(self) -> list[CadenceMetricsRecord]:
        raise NotImplementedError


class InMemoryCadenceMetricsStore(CadenceMetricsStore):
    def __init__(self) -> None:
        self._records: dict[tuple[str, str, date], CadenceMetricsRecord] = {}

    def upsert(self, record: CadenceMetricsRecord) -> CadenceMetricsRecord:
        key = (record.tenant_id, record.site_id, record.week_start_date)
        self._records[key] = record
        return record

    def list_all(self) -> list[CadenceMetricsRecord]:
        return list(self._records.values())


@dataclass(frozen=True)
class CadenceMetricsSources:
    report_store: ShiftReportStore | None
    section_store: ShiftReportSectionStore | None
    prompt_log_store: CadencePromptLogStore | None
    weekly_review_store: WeeklyReviewVersionStore | None
    forecast_version_store: ForecastVersionStore | None
    forecast_actuals_store: ForecastActualsStore | None
    metrics_store: CadenceMetricsStore | None
    audit_log: AuditLogStore | None


@dataclass(frozen=True)
class CadenceMetricsService:
    sources: CadenceMetricsSources
    stt_cost_per_minute_usd: float = DEFAULT_STT_COST_PER_MINUTE_USD

    def collect(self, *, tenant_id: str, site_id: str | None = None) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        groups: dict[tuple[str, date], _CadenceMetricsAccumulator] = {}
        prompt_data_seen = False
        review_prompt_seen = False

        def ensure_group(key: tuple[str, date]) -> _CadenceMetricsAccumulator:
            if key not in groups:
                groups[key] = _CadenceMetricsAccumulator(site_id=key[0], week_start_date=key[1])
            return groups[key]

        prompt_store = self.sources.prompt_log_store
        if prompt_store is not None:
            for record in prompt_store.list_all():
                if record.tenant_id != tenant_id:
                    continue
                if site_id is not None and record.site_id != site_id:
                    continue
                if record.prompt_type == SHIFT_PROMPT_TYPE:
                    parsed = _parse_shift_prompt_related_record(record.related_record_id)
                    if not parsed:
                        continue
                    prompt_data_seen = True
                    prompt_site_id, service_date, _service_name, section_type = parsed
                    if site_id is not None and prompt_site_id != site_id:
                        continue
                    week_start = _week_start(service_date)
                    group = ensure_group((prompt_site_id, week_start))
                    group.shift_report_expected += 1
                elif record.prompt_type == WEEKLY_REVIEW_PROMPT_TYPE:
                    parsed = _parse_weekly_review_related_record(record.related_record_id)
                    if not parsed:
                        continue
                    review_prompt_seen = True
                    prompt_site_id, week_start = parsed
                    if site_id is not None and prompt_site_id != site_id:
                        continue
                    group = ensure_group((prompt_site_id, week_start))
                    group.weekly_review_expected += 1

        report_store = self.sources.report_store
        reports_by_id: dict[tuple[str, str], Any] = {}
        if report_store is not None:
            for report in report_store.list_all():
                if report.tenant_id != tenant_id:
                    continue
                if site_id is not None and report.site_id != site_id:
                    continue
                reports_by_id[(report.tenant_id, report.shift_report_id)] = report
                if report.submitted_at and report.created_at:
                    week_start = _week_start(report.service_date)
                    group = ensure_group((report.site_id, week_start))
                    duration_hours = (
                        report.submitted_at - report.created_at
                    ).total_seconds() / 3600
                    if duration_hours >= 0:
                        group.shift_report_submission_hours.append(duration_hours)

        section_store = self.sources.section_store
        if section_store is not None:
            for section in section_store.list_all():
                if section.tenant_id != tenant_id:
                    continue
                report = reports_by_id.get((section.tenant_id, section.shift_report_id))
                if not report:
                    continue
                if site_id is not None and report.site_id != site_id:
                    continue
                week_start = _week_start(report.service_date)
                group = ensure_group((report.site_id, week_start))
                if not prompt_data_seen:
                    group.shift_report_expected += 1
                if section.submitted_at:
                    group.shift_report_submitted += 1
                _accumulate_stt_metrics(group, section)

        review_store = self.sources.weekly_review_store
        if review_store is not None:
            for version in review_store.list_all():
                if version.tenant_id != tenant_id:
                    continue
                if site_id is not None and version.site_id != site_id:
                    continue
                group = ensure_group((version.site_id, version.week_start_date))
                if not review_prompt_seen:
                    group.weekly_review_expected += 1
                if version.status == REVIEW_STATUS_SUBMITTED:
                    group.weekly_review_submitted += 1

        forecast_versions = self.sources.forecast_version_store
        actuals_store = self.sources.forecast_actuals_store
        actuals_by_site: dict[str, dict[tuple[date, str], ForecastActual]] = {}

        if forecast_versions is not None:
            versions = [
                version
                for version in forecast_versions.list_all()
                if version.tenant_id == tenant_id
                and (site_id is None or version.site_id == site_id)
            ]
            latest_by_group: dict[tuple[str, date], ForecastVersion] = {}
            for version in versions:
                key = (version.site_id, version.week_start_date)
                current = latest_by_group.get(key)
                if current is None or _version_is_newer(version, current):
                    latest_by_group[key] = version

            if actuals_store is not None:
                site_ids = {key[0] for key in latest_by_group.keys()}
                for actual_site_id in site_ids:
                    for actual in actuals_store.list_for_site(tenant_id, actual_site_id):
                        actuals_by_site.setdefault(actual.site_id, {})[
                            (actual.service_date, actual.service_name)
                        ] = actual

            for key, version in latest_by_group.items():
                group = ensure_group(key)
                actuals_lookup = actuals_by_site.get(version.site_id, {})
                covers_accuracy, sales_accuracy = _compute_forecast_accuracy(
                    version, actuals_lookup
                )
                group.forecast_accuracy_covers = covers_accuracy
                group.forecast_accuracy_sales = sales_accuracy

        result_groups: list[CadenceMetricsRecord] = []
        for group in groups.values():
            shift_completion_rate = _safe_rate(
                group.shift_report_submitted, group.shift_report_expected
            )
            weekly_review_rate = _safe_rate(
                group.weekly_review_submitted, group.weekly_review_expected
            )
            median_hours = (
                median(group.shift_report_submission_hours)
                if group.shift_report_submission_hours
                else None
            )
            stt_latency = median(group.stt_latencies) if group.stt_latencies else None
            stt_spend = group.stt_audio_seconds / 60.0 * self.stt_cost_per_minute_usd
            forecast_accuracy = _combine_accuracy(
                group.forecast_accuracy_sales, group.forecast_accuracy_covers
            )
            record = CadenceMetricsRecord(
                tenant_id=tenant_id,
                site_id=group.site_id,
                week_start_date=group.week_start_date,
                generated_at=now,
                shift_report_completion_rate=shift_completion_rate,
                shift_report_expected=group.shift_report_expected,
                shift_report_submitted=group.shift_report_submitted,
                shift_report_median_time_to_submit_hours=median_hours,
                forecast_accuracy=forecast_accuracy,
                forecast_accuracy_covers=group.forecast_accuracy_covers,
                forecast_accuracy_sales=group.forecast_accuracy_sales,
                weekly_review_completion_rate=weekly_review_rate,
                weekly_review_expected=group.weekly_review_expected,
                weekly_review_submitted=group.weekly_review_submitted,
                stt_median_latency_seconds=stt_latency,
                stt_spend_usd=stt_spend,
                stt_audio_seconds=group.stt_audio_seconds,
            )
            result_groups.append(record)
            if self.sources.metrics_store is not None:
                self.sources.metrics_store.upsert(record)

        alerts = scan_monitoring_alerts(
            audit_log=self.sources.audit_log,
            tenant_id=tenant_id,
            site_id=site_id,
            now=now,
            rules=CADENCE_ALERT_RULES,
        )

        return {
            "generated_at": now.isoformat(),
            "groups": sorted(
                [record.as_dict() for record in result_groups],
                key=lambda item: (item["site_id"], item["week_start_date"]),
            ),
            "monitoring_alerts": [alert.as_dict() for alert in alerts],
        }


@dataclass
class _CadenceMetricsAccumulator:
    site_id: str
    week_start_date: date
    shift_report_expected: int = 0
    shift_report_submitted: int = 0
    shift_report_submission_hours: list[float] = field(default_factory=list)
    weekly_review_expected: int = 0
    weekly_review_submitted: int = 0
    stt_latencies: list[float] = field(default_factory=list)
    stt_audio_seconds: int = 0
    forecast_accuracy_covers: float | None = None
    forecast_accuracy_sales: float | None = None


def build_cadence_metrics_service(*, sources: CadenceMetricsSources) -> CadenceMetricsService:
    return CadenceMetricsService(sources=sources)


def _safe_rate(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return numerator / denominator


def _week_start(value: date) -> date:
    return value - date.resolution * value.weekday()


def _parse_shift_prompt_related_record(
    value: str,
) -> tuple[str, date, str, str] | None:
    if not isinstance(value, str):
        return None
    if not value.startswith("shift_report:"):
        return None
    parts = value.split(":", 4)
    if len(parts) != 5:
        return None
    _prefix, site_id, service_date_raw, service_name, section_type = parts
    try:
        service_date = date.fromisoformat(service_date_raw)
    except ValueError:
        return None
    return site_id, service_date, service_name, section_type


def _parse_weekly_review_related_record(value: str) -> tuple[str, date] | None:
    if not isinstance(value, str):
        return None
    if not value.startswith("weekly_review:"):
        return None
    parts = value.split(":", 3)
    if len(parts) != 4:
        return None
    _prefix, site_id, week_start_raw, _reviewer_id = parts
    try:
        week_start = date.fromisoformat(week_start_raw)
    except ValueError:
        return None
    return site_id, week_start


def _version_is_newer(candidate: ForecastVersion, current: ForecastVersion) -> bool:
    def score(version: ForecastVersion) -> tuple[int, datetime]:
        status_score = 0
        if version.status == "approved":
            status_score = 2
        elif version.status == "submitted":
            status_score = 1
        timestamp = version.approved_at or version.submitted_at or version.created_at
        return status_score, timestamp

    return score(candidate) > score(current)


def _compute_forecast_accuracy(
    version: ForecastVersion,
    actuals_lookup: Mapping[tuple[date, str], ForecastActual],
) -> tuple[float | None, float | None]:
    payload = version.payload_json
    line_items = payload.get("line_items") if isinstance(payload, Mapping) else None
    if not isinstance(line_items, list) or not line_items:
        return None, None
    covers_errors: list[float] = []
    sales_errors: list[float] = []
    for item in line_items:
        if not isinstance(item, Mapping):
            continue
        service_date_raw = item.get("service_date")
        service_name = item.get("service_name")
        if not isinstance(service_date_raw, str) or not isinstance(service_name, str):
            continue
        try:
            service_date = date.fromisoformat(service_date_raw)
        except ValueError:
            continue
        actual = actuals_lookup.get((service_date, service_name))
        if not actual:
            continue
        forecast_covers = item.get("covers")
        actual_covers = actual.covers
        if isinstance(forecast_covers, int) and isinstance(actual_covers, int):
            denom = max(actual_covers, 1)
            covers_errors.append(abs(actual_covers - forecast_covers) / denom)
        forecast_sales = item.get("sales_gbp")
        actual_sales = actual.sales_gbp
        if isinstance(forecast_sales, (int, float)) and isinstance(actual_sales, (int, float)):
            denom = max(float(actual_sales), 1.0)
            sales_errors.append(abs(float(actual_sales) - float(forecast_sales)) / denom)
    covers_accuracy = _accuracy_from_errors(covers_errors)
    sales_accuracy = _accuracy_from_errors(sales_errors)
    return covers_accuracy, sales_accuracy


def _accuracy_from_errors(errors: list[float]) -> float | None:
    if not errors:
        return None
    avg_error = mean(errors)
    return max(0.0, 1.0 - avg_error)


def _combine_accuracy(sales_accuracy: float | None, covers_accuracy: float | None) -> float | None:
    if sales_accuracy is not None:
        return sales_accuracy
    return covers_accuracy


def _accumulate_stt_metrics(group: _CadenceMetricsAccumulator, section: ShiftReportSection) -> None:
    audio_refs = section.audio_refs_json or {}
    if not isinstance(audio_refs, Mapping):
        return
    for ref in audio_refs.values():
        if not isinstance(ref, Mapping):
            continue
        submitted_at = _parse_datetime(ref.get("transcription_submitted_at"))
        completed_at = _parse_datetime(ref.get("transcription_completed_at"))
        if submitted_at and completed_at:
            latency = (completed_at - submitted_at).total_seconds()
            if latency >= 0:
                group.stt_latencies.append(latency)
        duration = ref.get("duration_seconds")
        if isinstance(duration, (int, float)):
            group.stt_audio_seconds += int(duration)


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
