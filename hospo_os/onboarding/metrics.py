from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from statistics import median
from typing import Any, Mapping, Sequence

from hospo_os.audit_log import AuditLogStore
from hospo_os.event_log import EventLogStore
from hospo_os.onboarding.connectors import ConnectorStatusStore
from hospo_os.onboarding.state_machine import (
    RUN_STATUS_COMPLETED,
    OnboardingGateRunStore,
    OnboardingRunStore,
)
from hospo_os.onboarding.xero_mapping import (
    CLARIFICATION_STATUS_RESOLVED,
    ClarificationStore,
)


@dataclass(frozen=True)
class OnboardingMetricsSources:
    run_store: OnboardingRunStore | None
    gate_store: OnboardingGateRunStore | None
    connector_status_store: ConnectorStatusStore | None
    audit_log: AuditLogStore | None
    event_store: EventLogStore | None
    clarification_store: ClarificationStore | None


@dataclass(frozen=True)
class OnboardingMetricsService:
    sources: OnboardingMetricsSources

    def collect(self, *, tenant_id: str, site_id: str | None = None) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        runs = self._list_runs(tenant_id)
        completed_runs = [
            run
            for run in runs
            if run.status == RUN_STATUS_COMPLETED and run.completed_at is not None
        ]
        time_to_live_hours = [
            max(0.0, (run.completed_at - run.started_at).total_seconds() / 3600)
            for run in completed_runs
        ]
        gate_runs = (
            self.sources.gate_store.list_for_tenant(tenant_id) if self.sources.gate_store else []
        )
        gate_pass_rate = _safe_rate(
            sum(1 for run in gate_runs if str(run.status).lower() == "passed"),
            len(gate_runs),
        )
        gate_fail_reasons = _summarize_gate_failures(gate_runs)

        connector_auth_rate = _connector_auth_rate(self.sources.event_store, tenant_id)
        connector_health_failures = _count_audit(
            audit_log=self.sources.audit_log,
            tenant_id=tenant_id,
            action="onboarding_connector_health_check",
            status="failed",
        )
        backfill_bytes = _sum_audit_payload(
            audit_log=self.sources.audit_log,
            tenant_id=tenant_id,
            action="onboarding_backfill_run",
            status="success",
            payload_key="raw_payload_bytes",
        )
        clarification_open = (
            len(self.sources.clarification_store.list_open(tenant_id))
            if self.sources.clarification_store
            else 0
        )
        clarification_durations = _clarification_resolution_hours(
            clarification_store=self.sources.clarification_store,
            tenant_id=tenant_id,
        )
        llm_usage = _sum_llm_usage(self.sources.audit_log, tenant_id)

        return {
            "generated_at": now.isoformat(),
            "tenant_id": tenant_id,
            "site_id": site_id,
            "onboarding_runs_started": len(runs),
            "onboarding_runs_completed": len(completed_runs),
            "onboarding_time_to_live_hours": _percentiles(time_to_live_hours),
            "connector_auth_success_rate": connector_auth_rate,
            "connector_health_failures_count": connector_health_failures,
            "backfill_bytes_processed": backfill_bytes,
            "clarifications_open_count": clarification_open,
            "clarifications_time_to_resolve_hours": _percentiles(clarification_durations),
            "gate_pass_rate": gate_pass_rate,
            "gate_fail_reasons_top": gate_fail_reasons,
            "llm_tokens_used": llm_usage,
        }

    def _list_runs(self, tenant_id: str) -> list[Any]:
        if not self.sources.run_store:
            return []
        return [run for run in self.sources.run_store.list_all() if run.tenant_id == tenant_id]


def build_onboarding_metrics_service(
    *, sources: OnboardingMetricsSources
) -> OnboardingMetricsService:
    return OnboardingMetricsService(sources=sources)


def _safe_rate(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return numerator / denominator


def _percentiles(values: Sequence[float]) -> dict[str, float | None]:
    if not values:
        return {"p50": None, "p90": None}
    ordered = sorted(values)
    return {"p50": median(ordered), "p90": _percentile(ordered, 90)}


def _percentile(values: Sequence[float], percentile: int) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    rank = (percentile / 100) * (len(values) - 1)
    lower = int(rank)
    upper = min(lower + 1, len(values) - 1)
    fraction = rank - lower
    return values[lower] + (values[upper] - values[lower]) * fraction


def _connector_auth_rate(event_store: EventLogStore | None, tenant_id: str) -> float:
    if event_store is None:
        return 0.0
    events = [
        entry
        for entry in event_store.list_all()
        if entry.tenant_id == tenant_id
        and entry.event_type in {"connector.auth.succeeded", "connector.auth.failed"}
    ]
    successes = sum(1 for event in events if event.event_type == "connector.auth.succeeded")
    return _safe_rate(successes, len(events))


def _count_audit(
    *,
    audit_log: AuditLogStore | None,
    tenant_id: str,
    action: str,
    status: str | None = None,
) -> int:
    if audit_log is None:
        return 0
    count = 0
    for entry in audit_log.list_all():
        if entry.tenant_id != tenant_id:
            continue
        if entry.action != action:
            continue
        if status and entry.status != status:
            continue
        count += 1
    return count


def _sum_audit_payload(
    *,
    audit_log: AuditLogStore | None,
    tenant_id: str,
    action: str,
    status: str | None,
    payload_key: str,
) -> int:
    if audit_log is None:
        return 0
    total = 0
    for entry in audit_log.list_all():
        if entry.tenant_id != tenant_id or entry.action != action:
            continue
        if status and entry.status != status:
            continue
        value = entry.payload.get(payload_key)
        if isinstance(value, (int, float)):
            total += int(value)
    return total


def _clarification_resolution_hours(
    *,
    clarification_store: ClarificationStore | None,
    tenant_id: str,
) -> list[float]:
    if clarification_store is None:
        return []
    durations: list[float] = []
    for request in clarification_store.list_all():
        if request.tenant_id != tenant_id:
            continue
        if request.status != CLARIFICATION_STATUS_RESOLVED:
            continue
        resolved_at = _parse_resolution_time(request.resolution)
        if not resolved_at:
            continue
        delta = (resolved_at - request.asked_at).total_seconds() / 3600
        if delta >= 0:
            durations.append(delta)
    return durations


def _parse_resolution_time(resolution: Mapping[str, Any] | None) -> datetime | None:
    if not isinstance(resolution, Mapping):
        return None
    for key in ("decided_at", "resolved_at", "escalated_at"):
        value = resolution.get(key)
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value)
            except ValueError:
                continue
    return None


def _sum_llm_usage(audit_log: AuditLogStore | None, tenant_id: str) -> dict[str, int]:
    if audit_log is None:
        return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    for entry in audit_log.list_all():
        if entry.tenant_id != tenant_id or entry.action != "onboarding_llm_usage":
            continue
        prompt_tokens += _coerce_int(entry.payload.get("prompt_tokens"))
        completion_tokens += _coerce_int(entry.payload.get("completion_tokens"))
        total_tokens += _coerce_int(entry.payload.get("total_tokens"))
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
    }


def _coerce_int(value: Any) -> int:
    if value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _summarize_gate_failures(gate_runs: Sequence[Any]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for gate_run in gate_runs:
        status = str(gate_run.status).lower()
        if status == "passed":
            continue
        report = gate_run.report if isinstance(gate_run.report, Mapping) else {}
        checks = report.get("checks") if isinstance(report, Mapping) else None
        if not isinstance(checks, Mapping):
            continue
        for check in checks.values():
            if not isinstance(check, Mapping):
                continue
            errors = check.get("errors")
            if not isinstance(errors, list):
                continue
            for error in errors:
                if not isinstance(error, str) or not error:
                    continue
                counts[error] = counts.get(error, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [{"reason": reason, "count": count} for reason, count in ranked[:5]]
