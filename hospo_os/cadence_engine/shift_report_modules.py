from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Callable, Mapping

from hospo_os.config.loader import ConfigValidationError


@dataclass(frozen=True)
class ShiftReportModuleTemplate:
    module_id: str
    title: str
    question: str
    response_type: str
    allow_attachments: bool = True
    uses_metrics: bool = False


@dataclass(frozen=True)
class ShiftReportMetricEvidence:
    metric: str
    source: str
    query_ref: str | None
    as_of: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "metric": self.metric,
            "source": self.source,
            "query_ref": self.query_ref,
        }
        if self.as_of:
            payload["as_of"] = self.as_of.isoformat()
        return payload


@dataclass(frozen=True)
class ShiftReportMetricsSnapshot:
    covers: int | None
    sales_gbp: float | None
    bookings: int | None
    weather: str | None
    sources: tuple[ShiftReportMetricEvidence, ...] = ()
    as_of: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "covers": _metric_value_or_pending(self.covers),
            "sales_gbp": _metric_value_or_pending(self.sales_gbp),
            "bookings": _metric_value_or_pending(self.bookings),
            "weather": _metric_value_or_pending(self.weather),
        }
        if self.as_of:
            payload["as_of"] = self.as_of.isoformat()
        if self.sources:
            payload["sources"] = [source.as_dict() for source in self.sources]
        return payload


ShiftReportMetricsProvider = Callable[[str, str, date, str], ShiftReportMetricsSnapshot | None]


MODULE_LIBRARY: dict[str, ShiftReportModuleTemplate] = {
    "service_overview": ShiftReportModuleTemplate(
        module_id="service_overview",
        title="Service overview",
        question=(
            "Service overview: confirm the metrics below and add any key notes for the service."
        ),
        response_type="metrics",
        allow_attachments=False,
        uses_metrics=True,
    ),
    "guest_feedback": ShiftReportModuleTemplate(
        module_id="guest_feedback",
        title="Guest feedback",
        question="Guest feedback: any notable comments or reviews?",
        response_type="text",
    ),
    "vip_notes": ShiftReportModuleTemplate(
        module_id="vip_notes",
        title="VIP notes",
        question="VIP notes: any VIPs/regulars? (Avoid guest PII.)",
        response_type="text",
    ),
    "incidents": ShiftReportModuleTemplate(
        module_id="incidents",
        title="Incidents",
        question="Incidents: report any safety, injury, or major issues.",
        response_type="text",
    ),
    "ops_issues": ShiftReportModuleTemplate(
        module_id="ops_issues",
        title="Ops issues",
        question="Ops issues: anything operationally off today?",
        response_type="text",
    ),
    "boh_quality": ShiftReportModuleTemplate(
        module_id="boh_quality",
        title="BOH quality",
        question="BOH quality: any quality issues or kitchen notes?",
        response_type="text",
    ),
    "stock_86": ShiftReportModuleTemplate(
        module_id="stock_86",
        title="Stock / 86",
        question="Stock/86: what items are low or 86'd?",
        response_type="text",
    ),
    "labour_notes": ShiftReportModuleTemplate(
        module_id="labour_notes",
        title="Labour notes",
        question="Labour notes: staffing gaps, overtime, or callouts?",
        response_type="text",
    ),
    "maintenance": ShiftReportModuleTemplate(
        module_id="maintenance",
        title="Maintenance",
        question="Maintenance: equipment issues or repairs needed?",
        response_type="text",
    ),
    "cash_variances": ShiftReportModuleTemplate(
        module_id="cash_variances",
        title="Cash variances",
        question="Cash variances: any discrepancies to flag?",
        response_type="text",
    ),
    "followups_actions": ShiftReportModuleTemplate(
        module_id="followups_actions",
        title="Follow Ups / Actions",
        question=("Follow Ups / Actions (mandatory): list action items, one per line."),
        response_type="actions",
    ),
}


def resolve_shift_report_module_ids(config: Mapping[str, Any]) -> list[str]:
    if not isinstance(config, Mapping):
        raise ConfigValidationError("Cadence config missing shift_reports policy")
    shift_reports = config.get("shift_reports")
    if not isinstance(shift_reports, Mapping):
        raise ConfigValidationError("Cadence config missing shift_reports policy")

    max_modules = shift_reports.get("max_modules", 7)
    if not isinstance(max_modules, int):
        raise ConfigValidationError("shift_reports.max_modules must be an integer")

    modules_library = shift_reports.get("modules_library")
    if not isinstance(modules_library, list):
        modules_library = list(MODULE_LIBRARY.keys())

    default_selected = shift_reports.get("default_modules_selected")
    if default_selected is not None and not isinstance(default_selected, list):
        raise ConfigValidationError("shift_reports.default_modules_selected must be a list")

    selected_override = shift_reports.get("modules_selected")
    if selected_override is not None and not isinstance(selected_override, list):
        raise ConfigValidationError("shift_reports.modules_selected must be a list")

    selected = list(selected_override if selected_override is not None else default_selected or [])
    if not selected:
        raise ConfigValidationError("No shift report modules selected")

    if len(selected) > max_modules:
        raise ConfigValidationError(
            f"Selected {len(selected)} modules exceeds max_modules {max_modules}"
        )

    if len(set(selected)) != len(selected):
        raise ConfigValidationError("Duplicate module IDs in shift report selection")

    invalid = [module_id for module_id in selected if module_id not in modules_library]
    if invalid:
        raise ConfigValidationError(
            f"Shift report modules not in modules_library: {', '.join(invalid)}"
        )

    missing_templates = [module_id for module_id in selected if module_id not in MODULE_LIBRARY]
    if missing_templates:
        raise ConfigValidationError(
            f"Shift report modules missing templates: {', '.join(missing_templates)}"
        )

    require_followups = shift_reports.get("require_followups_module", True)
    if require_followups and "followups_actions" not in selected:
        raise ConfigValidationError(
            "Shift report modules must include followups_actions when "
            "require_followups_module is true"
        )

    return selected


def build_module_prompt(
    template: ShiftReportModuleTemplate,
    *,
    metrics: ShiftReportMetricsSnapshot | None,
) -> str:
    if template.uses_metrics:
        snapshot = metrics or ShiftReportMetricsSnapshot(
            covers=None,
            sales_gbp=None,
            bookings=None,
            weather=None,
        )
        lines = [
            template.question,
            f"Covers: {_metric_value_or_pending(snapshot.covers)}",
            f"Sales (GBP): {_metric_value_or_pending(snapshot.sales_gbp)}",
            f"Bookings: {_metric_value_or_pending(snapshot.bookings)}",
            f"Weather: {_metric_value_or_pending(snapshot.weather)}",
        ]
        if snapshot.as_of:
            lines.append(
                "Data updated as of: " f"{snapshot.as_of.astimezone(timezone.utc).isoformat()}"
            )
        return "\n".join(lines)
    return template.question


def _metric_value_or_pending(value: Any) -> str:
    if value is None:
        return "pending"
    return str(value)
