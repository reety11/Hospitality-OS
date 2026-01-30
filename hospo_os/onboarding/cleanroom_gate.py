from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import urlencode, urlsplit, urlunsplit

from hospo_os.action_hub.candidates import InMemoryCandidateStore
from hospo_os.action_hub.shift_reports import ShiftReportFollowupsService
from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.cadence_engine.shift_report_flow import (
    REPORT_STATUS_SUBMITTED,
    SECTION_STATUS_SUBMITTED,
    InMemoryShiftReportSectionStore,
    InMemoryShiftReportSessionStore,
    InMemoryShiftReportStore,
    ShiftReportFlowService,
    ShiftReportInstance,
    ShiftReportSection,
)
from hospo_os.config.loader import ConfigValidationError
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.onboarding.config import get_effective_onboarding_config
from hospo_os.onboarding.connectors import CONNECTOR_STATUS_HEALTHY, ConnectorStatusStore
from hospo_os.onboarding.telegram_onboarding import validate_group_permissions
from hospo_os.telegram.client import InMemoryTelegramClient, TelegramClient

DEFAULT_REQUIRED_CHECKS = (
    "connector_health",
    "telegram_permissions",
    "config_validation",
    "shift_report_to_action_hub_smoke",
)
DEFAULT_GATE_REPORT_PATH = "onboarding/gate/report"
DEFAULT_GATE_REPORT_BASE_URL = os.environ.get("HOSPO_GATE_REPORT_BASE_URL")
DEFAULT_DASHBOARD_URL = os.environ.get("HOSPO_DASHBOARD_URL", "https://hospo-os.local/dashboard")


@dataclass(frozen=True)
class GateCheckResult:
    name: str
    status: str
    passed: bool
    details: Mapping[str, Any]
    errors: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "passed": self.passed,
            "details": dict(self.details),
            "errors": list(self.errors),
        }


@dataclass(frozen=True)
class CleanroomGateOutcome:
    status: str
    passed: bool
    report: Mapping[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "passed": self.passed,
            "report": dict(self.report),
        }


class CleanroomGateRunner:
    def __init__(
        self,
        *,
        connector_status_store: ConnectorStatusStore,
        telegram_client: TelegramClient | None,
        config_provider: Callable[[str, str], Mapping[str, Any]] | None = None,
        report_base_url: str | None = None,
    ) -> None:
        self._connector_status_store = connector_status_store
        self._telegram_client = telegram_client
        self._config_provider = config_provider or get_effective_onboarding_config
        self._report_base_url = report_base_url

    def run(
        self,
        *,
        tenant_id: str,
        site_id: str,
        gate_run_id: str,
        now: datetime | None = None,
    ) -> CleanroomGateOutcome:
        resolved_now = now or datetime.now(timezone.utc)
        checks: dict[str, GateCheckResult] = {}
        config: Mapping[str, Any] | None = None
        config_error: str | None = None
        required_checks: tuple[str, ...] = DEFAULT_REQUIRED_CHECKS
        gate_settings: Mapping[str, Any] = {}

        try:
            config = self._config_provider(tenant_id, site_id)
            gate_settings = (
                config.get("cleanroom_gate")
                if isinstance(config.get("cleanroom_gate"), Mapping)
                else {}
            )
            required_checks = _normalize_required_checks(
                gate_settings.get("required_checks"), DEFAULT_REQUIRED_CHECKS
            )
            checks["config_validation"] = GateCheckResult(
                name="config_validation",
                status="passed",
                passed=True,
                details={
                    "config_version": config.get("config_version"),
                    "required_connectors": list(config.get("required_connectors", [])),
                },
                errors=(),
            )
        except ConfigValidationError as exc:
            config_error = str(exc)
            checks["config_validation"] = GateCheckResult(
                name="config_validation",
                status="failed",
                passed=False,
                details={"error": config_error},
                errors=(config_error,),
            )

        enabled = True
        if config is not None:
            enabled = bool(gate_settings.get("enabled", True))

        if not enabled:
            checks = _mark_skipped(
                checks,
                required_checks,
                reason="gate_disabled",
            )
            report = _build_report(
                tenant_id=tenant_id,
                site_id=site_id,
                gate_run_id=gate_run_id,
                required_checks=required_checks,
                checks=checks,
                started_at=resolved_now,
                completed_at=resolved_now,
                enabled=False,
                gate_settings=gate_settings,
                report_base_url=self._report_base_url,
            )
            return CleanroomGateOutcome(status="passed", passed=True, report=report)

        if config_error:
            checks = _mark_skipped(
                checks,
                required_checks,
                reason="config_invalid",
            )
            report = _build_report(
                tenant_id=tenant_id,
                site_id=site_id,
                gate_run_id=gate_run_id,
                required_checks=required_checks,
                checks=checks,
                started_at=resolved_now,
                completed_at=resolved_now,
                enabled=True,
                gate_settings=gate_settings,
                report_base_url=self._report_base_url,
            )
            return CleanroomGateOutcome(status="failed", passed=False, report=report)

        if "connector_health" in required_checks:
            checks["connector_health"] = _check_connector_health(
                tenant_id=tenant_id,
                required_connectors=_safe_list(config.get("required_connectors")),
                status_store=self._connector_status_store,
            )
        else:
            checks["connector_health"] = _skipped_check("connector_health")

        if "telegram_permissions" in required_checks:
            checks["telegram_permissions"] = _check_telegram_permissions(
                tenant_id=tenant_id,
                site_id=site_id,
                telegram_client=self._telegram_client,
                config=config,
            )
        else:
            checks["telegram_permissions"] = _skipped_check("telegram_permissions")

        if "shift_report_to_action_hub_smoke" in required_checks:
            checks["shift_report_to_action_hub_smoke"] = _check_shift_report_smoke(
                tenant_id=tenant_id,
                site_id=site_id,
                now=resolved_now,
            )
        else:
            checks["shift_report_to_action_hub_smoke"] = _skipped_check(
                "shift_report_to_action_hub_smoke"
            )

        passed = _all_required_passed(checks, required_checks)
        status = "passed" if passed else "failed"
        report = _build_report(
            tenant_id=tenant_id,
            site_id=site_id,
            gate_run_id=gate_run_id,
            required_checks=required_checks,
            checks=checks,
            started_at=resolved_now,
            completed_at=resolved_now,
            enabled=enabled,
            gate_settings=gate_settings,
            report_base_url=self._report_base_url,
        )
        return CleanroomGateOutcome(status=status, passed=passed, report=report)


def build_gate_report_link(
    *,
    tenant_id: str,
    gate_run_id: str,
    base_url: str | None = None,
) -> str:
    base = base_url or DEFAULT_GATE_REPORT_BASE_URL or DEFAULT_DASHBOARD_URL
    split = urlsplit(base)
    base_path = split.path.rstrip("/")
    report_path = (
        f"{base_path}/{DEFAULT_GATE_REPORT_PATH}" if base_path else DEFAULT_GATE_REPORT_PATH
    )
    if not report_path.startswith("/"):
        report_path = f"/{report_path}"
    query = urlencode({"tenant_id": tenant_id, "gate_run_id": gate_run_id})
    if split.query:
        query = f"{split.query}&{query}" if query else split.query
    return urlunsplit((split.scheme, split.netloc, report_path, query, split.fragment))


def render_gate_report_html(report: Mapping[str, Any]) -> str:
    payload = json.dumps(report, indent=2, sort_keys=True)
    escaped = payload.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return (
        """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>Onboarding Gate Report</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, \"Segoe UI\", sans-serif; margin: 24px; }
    h1 { font-size: 20px; }
    pre { background: #f5f5f5; padding: 16px; border-radius: 8px; overflow: auto; }
  </style>
</head>
<body>
  <h1>Onboarding Gate Report</h1>
  <pre>%s</pre>
</body>
</html>"""
        % escaped
    )


def _build_report(
    *,
    tenant_id: str,
    site_id: str,
    gate_run_id: str,
    required_checks: Iterable[str],
    checks: Mapping[str, GateCheckResult],
    started_at: datetime,
    completed_at: datetime,
    enabled: bool,
    gate_settings: Mapping[str, Any],
    report_base_url: str | None,
) -> dict[str, Any]:
    report_path = f"/{DEFAULT_GATE_REPORT_PATH}?tenant_id={tenant_id}&gate_run_id={gate_run_id}"
    report_url = build_gate_report_link(
        tenant_id=tenant_id,
        gate_run_id=gate_run_id,
        base_url=report_base_url,
    )
    return {
        "gate": "cleanroom",
        "tenant_id": tenant_id,
        "site_id": site_id,
        "gate_run_id": gate_run_id,
        "started_at": started_at.isoformat(),
        "completed_at": completed_at.isoformat(),
        "enabled": enabled,
        "require_passing_gate_for_activation": bool(
            gate_settings.get("require_passing_gate_for_activation", True)
        ),
        "required_checks": list(required_checks),
        "checks": {name: result.as_dict() for name, result in checks.items()},
        "report_path": report_path,
        "report_url": report_url,
    }


def _mark_skipped(
    checks: dict[str, GateCheckResult],
    required_checks: Iterable[str],
    *,
    reason: str,
) -> dict[str, GateCheckResult]:
    updated = dict(checks)
    for name in required_checks:
        if name in updated:
            continue
        updated[name] = _skipped_check(name, reason=reason)
    for name in DEFAULT_REQUIRED_CHECKS:
        if name not in updated:
            updated[name] = _skipped_check(name, reason=reason)
    return updated


def _normalize_required_checks(
    value: Any,
    defaults: Iterable[str],
) -> tuple[str, ...]:
    if not isinstance(value, list):
        return tuple(defaults)
    normalized: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        trimmed = item.strip()
        if not trimmed or trimmed in normalized:
            continue
        normalized.append(trimmed)
    return tuple(normalized) if normalized else tuple(defaults)


def _skipped_check(name: str, reason: str = "not_required") -> GateCheckResult:
    return GateCheckResult(
        name=name,
        status="skipped",
        passed=False,
        details={"reason": reason},
        errors=(),
    )


def _check_connector_health(
    *,
    tenant_id: str,
    required_connectors: list[str],
    status_store: ConnectorStatusStore,
) -> GateCheckResult:
    statuses = status_store.list_for_tenant(tenant_id)
    by_connector: dict[str, list[dict[str, Any]]] = {name: [] for name in required_connectors}
    for status in statuses:
        if status.connector_name not in by_connector:
            continue
        record = status.as_dict()
        record.pop("secret_ref", None)
        by_connector[status.connector_name].append(record)
    missing: list[str] = []
    unhealthy: list[str] = []
    for connector_name in required_connectors:
        records = by_connector.get(connector_name, [])
        if not records:
            missing.append(connector_name)
            continue
        if not any(record.get("status") == CONNECTOR_STATUS_HEALTHY for record in records):
            unhealthy.append(connector_name)
    errors: list[str] = []
    if missing:
        errors.append(f"missing_status:{','.join(missing)}")
    if unhealthy:
        errors.append(f"unhealthy:{','.join(unhealthy)}")
    passed = not errors
    return GateCheckResult(
        name="connector_health",
        status="passed" if passed else "failed",
        passed=passed,
        details={
            "required_connectors": required_connectors,
            "statuses": by_connector,
        },
        errors=tuple(errors),
    )


def _check_telegram_permissions(
    *,
    tenant_id: str,
    site_id: str,
    telegram_client: TelegramClient | None,
    config: Mapping[str, Any],
) -> GateCheckResult:
    if not telegram_client:
        return GateCheckResult(
            name="telegram_permissions",
            status="failed",
            passed=False,
            details={"reason": "missing_telegram_client"},
            errors=("missing_telegram_client",),
        )
    telegram_cfg = config.get("telegram") if isinstance(config.get("telegram"), Mapping) else {}
    required_pin = bool(telegram_cfg.get("require_pin_permission", True))
    group_ids = {
        "site_managers": telegram_cfg.get("site_managers_group_id"),
        "boh_managers": telegram_cfg.get("boh_managers_group_id"),
        "ops_leadership": telegram_cfg.get("ops_leadership_group_id"),
    }
    missing_required = []
    if not group_ids.get("site_managers"):
        missing_required.append("site_managers_group_id")
    if missing_required:
        return GateCheckResult(
            name="telegram_permissions",
            status="failed",
            passed=False,
            details={"missing": missing_required},
            errors=("missing_group_ids",),
        )
    permission_results: dict[str, Any] = {}
    errors: list[str] = []
    for label, chat_id in group_ids.items():
        if not chat_id:
            permission_results[label] = {"status": "skipped"}
            continue
        checks, check_errors = validate_group_permissions(
            telegram_client,
            str(chat_id),
        )
        required_checks = dict(checks)
        if not required_pin:
            required_checks["pin"] = True
            required_checks["unpin"] = True
        group_passed = all(required_checks.values())
        if not group_passed:
            errors.append(label)
        permission_results[label] = {
            "checks": checks,
            "errors": check_errors,
            "passed": group_passed,
        }
    passed = not errors
    return GateCheckResult(
        name="telegram_permissions",
        status="passed" if passed else "failed",
        passed=passed,
        details={
            "tenant_id": tenant_id,
            "site_id": site_id,
            "required_pin_permission": required_pin,
            "groups": permission_results,
        },
        errors=tuple(errors),
    )


def _check_shift_report_smoke(
    *,
    tenant_id: str,
    site_id: str,
    now: datetime,
) -> GateCheckResult:
    audit_log = InMemoryAuditLogStore()
    event_store = InMemoryEventLogStore()
    telegram_client = InMemoryTelegramClient()
    flow = ShiftReportFlowService(
        report_store=InMemoryShiftReportStore(),
        section_store=InMemoryShiftReportSectionStore(),
        session_store=InMemoryShiftReportSessionStore(),
        telegram_client=telegram_client,
        identity_store=IdentityStore(),
        audit_log=audit_log,
        cadence_config_provider=lambda *_: {},
        event_store=event_store,
    )
    report_id = f"gate-smoke-{site_id}-{now.date().isoformat()}"
    report = ShiftReportInstance(
        tenant_id=tenant_id,
        shift_report_id=report_id,
        site_id=site_id,
        service_date=now.date(),
        service_name="dinner",
        template_mode="single",
        status=REPORT_STATUS_SUBMITTED,
        created_at=now,
        created_by_user_id=None,
        submitted_at=now,
        module_answers_json=None,
        followups_text=None,
        evidence_bundle_json=None,
    )
    section = ShiftReportSection(
        tenant_id=tenant_id,
        shift_report_id=report_id,
        section_id="single",
        section_type="single",
        status=SECTION_STATUS_SUBMITTED,
        claimed_by_user_id=None,
        claimed_at=None,
        started_at=None,
        submitted_at=now,
        module_answers_json={
            "followups_actions": {
                "bullets": ["Check the walk-in fridge seal"],
                "entered_at": now.isoformat(),
            }
        },
        followups_text=None,
        audio_refs_json=None,
        prompt_chat_id=None,
        claim_hold_mins=60,
        claim_hold_notified_at=None,
    )
    flow._handle_final_submission(
        report=report,
        sections=[section],
        now=now,
        missing_sections=[],
    )
    events = [
        entry for entry in event_store.list_all() if entry.event_type == "shift_report.submitted"
    ]
    if not events:
        return GateCheckResult(
            name="shift_report_to_action_hub_smoke",
            status="failed",
            passed=False,
            details={"reason": "shift_report_event_missing"},
            errors=("shift_report_event_missing",),
        )
    event_payload = events[0].as_dict()
    candidate_store = InMemoryCandidateStore()
    followup_service = ShiftReportFollowupsService(
        candidate_store=candidate_store,
        audit_log=audit_log,
    )
    result = followup_service.handle_event(event_payload)
    created = candidate_store.list_all()
    passed = bool(created)
    return GateCheckResult(
        name="shift_report_to_action_hub_smoke",
        status="passed" if passed else "failed",
        passed=passed,
        details={
            "event_id": events[0].event_id,
            "candidate_count": len(created),
            "result": result,
        },
        errors=() if passed else ("no_candidates_created",),
    )


def _all_required_passed(
    checks: Mapping[str, GateCheckResult],
    required_checks: Iterable[str],
) -> bool:
    for name in required_checks:
        result = checks.get(name)
        if not result or result.status != "passed":
            return False
    return True


def _safe_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        trimmed = item.strip()
        if trimmed:
            cleaned.append(trimmed)
    return cleaned
