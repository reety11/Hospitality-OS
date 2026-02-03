from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from statistics import mean
from typing import Any, Callable, Iterable, Mapping
from uuid import uuid4
from zoneinfo import ZoneInfo

from hospo_os.action_hub.config import get_effective_config
from hospo_os.auth.identity import IdentityStore, UnboundUserError, UserBinding
from hospo_os.auth.rbac import normalize_role
from hospo_os.cadence_engine.booking_pace import (
    BookingPaceProjection,
    BookingSnapshotStore,
    get_booking_pace_projection,
)
from hospo_os.cadence_engine.config import get_effective_cadence_config
from hospo_os.telegram.client import TelegramClient, TelegramInlineButton

FORECAST_STATUS_DRAFT = "draft"
FORECAST_STATUS_SUBMITTED = "submitted"
FORECAST_STATUS_APPROVED = "approved"
FORECAST_STATUS_REJECTED = "rejected"

FORECAST_APPROVAL_ACTION = "forecast_approval"

DEFAULT_LOOKBACK_WEEKS = 8
DEFAULT_MIN_CONTEXT_ITEMS = 4
DEFAULT_MAX_CONTEXT_ITEMS = 8
DEFAULT_DRIVER_MODE = "covers_x_sph"

DAY_LABELS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass(frozen=True)
class ForecastActual:
    tenant_id: str
    site_id: str
    service_date: date
    service_name: str
    covers: int | None
    sales_gbp: float | None
    sph: float | None
    closed: bool = False
    source: str | None = None


class ForecastActualsStore:
    def upsert(self, actual: ForecastActual) -> ForecastActual:
        raise NotImplementedError

    def list_for_site(self, tenant_id: str, site_id: str) -> list[ForecastActual]:
        raise NotImplementedError


class InMemoryForecastActualsStore(ForecastActualsStore):
    def __init__(self) -> None:
        self._records: dict[tuple[str, str, date, str], ForecastActual] = {}

    def upsert(self, actual: ForecastActual) -> ForecastActual:
        key = (actual.tenant_id, actual.site_id, actual.service_date, actual.service_name)
        self._records[key] = actual
        return actual

    def list_for_site(self, tenant_id: str, site_id: str) -> list[ForecastActual]:
        return [
            record
            for record in self._records.values()
            if record.tenant_id == tenant_id and record.site_id == site_id
        ]


@dataclass(frozen=True)
class ForecastLineItem:
    service_date: date
    service_name: str
    covers: int
    sph: float
    sales_gbp: float
    labour_target_gbp: float | None
    cogs_target_gbp: float | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "service_date": self.service_date.isoformat(),
            "service_name": self.service_name,
            "covers": self.covers,
            "sph": self.sph,
            "sales_gbp": self.sales_gbp,
            "labour_target_gbp": self.labour_target_gbp,
            "cogs_target_gbp": self.cogs_target_gbp,
        }


@dataclass(frozen=True)
class ForecastSuggestion:
    covers: int | None
    sph: float | None
    sales_gbp: float | None
    confidence: float
    reason_codes: tuple[str, ...]
    history_count: int
    pace_used: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "covers": self.covers,
            "sph": self.sph,
            "sales_gbp": self.sales_gbp,
            "confidence": self.confidence,
            "reason_codes": list(self.reason_codes),
            "history_count": self.history_count,
            "pace_used": self.pace_used,
        }


@dataclass(frozen=True)
class ForecastContextActual:
    service_date: date
    covers: int | None
    sales_gbp: float | None
    sph: float | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "service_date": self.service_date.isoformat(),
            "covers": self.covers,
            "sales_gbp": self.sales_gbp,
            "sph": self.sph,
        }


@dataclass(frozen=True)
class ForecastVariance:
    forecast_covers: int | None
    actual_covers: int | None
    covers_delta: int | None
    covers_delta_pct: float | None
    forecast_sales_gbp: float | None
    actual_sales_gbp: float | None
    sales_delta: float | None
    sales_delta_pct: float | None
    forecast_version_id: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "forecast_covers": self.forecast_covers,
            "actual_covers": self.actual_covers,
            "covers_delta": self.covers_delta,
            "covers_delta_pct": self.covers_delta_pct,
            "forecast_sales_gbp": self.forecast_sales_gbp,
            "actual_sales_gbp": self.actual_sales_gbp,
            "sales_delta": self.sales_delta,
            "sales_delta_pct": self.sales_delta_pct,
            "forecast_version_id": self.forecast_version_id,
        }


@dataclass(frozen=True)
class ForecastBookingContext:
    booked_so_far: int
    expected_final: int | None
    confidence: float
    coverage: float
    fallback_used: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "booked_so_far": self.booked_so_far,
            "expected_final": self.expected_final,
            "confidence": self.confidence,
            "coverage": self.coverage,
            "fallback_used": self.fallback_used,
        }


@dataclass(frozen=True)
class ForecastContextRow:
    service_date: date
    service_name: str
    day_label: str
    suggestion: ForecastSuggestion
    recent_actuals: tuple[ForecastContextActual, ...]
    variance: ForecastVariance | None
    booking_context: ForecastBookingContext | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "service_date": self.service_date.isoformat(),
            "service_name": self.service_name,
            "day_label": self.day_label,
            "suggestion": self.suggestion.as_dict(),
            "recent_actuals": [actual.as_dict() for actual in self.recent_actuals],
            "last_variance": self.variance.as_dict() if self.variance else None,
            "booking_context": self.booking_context.as_dict() if self.booking_context else None,
        }


@dataclass(frozen=True)
class ForecastVersion:
    tenant_id: str
    forecast_version_id: str
    site_id: str
    week_start_date: date
    status: str
    created_at: datetime
    created_by_user_id: str
    submitted_at: datetime
    approved_at: datetime | None
    approved_by_user_id: str | None
    driver_mode: str
    payload_json: Mapping[str, Any]
    assumptions_text: str | None
    evidence_bundle_json: Mapping[str, Any]


class ForecastVersionStore:
    def create(self, version: ForecastVersion, idempotency_key: str | None) -> ForecastVersion:
        raise NotImplementedError

    def get(self, tenant_id: str, forecast_version_id: str) -> ForecastVersion | None:
        raise NotImplementedError

    def update(self, version: ForecastVersion) -> ForecastVersion:
        raise NotImplementedError

    def list_all(self) -> list[ForecastVersion]:
        raise NotImplementedError

    def find_by_idempotency_key(
        self, tenant_id: str, idempotency_key: str
    ) -> ForecastVersion | None:
        raise NotImplementedError


class InMemoryForecastVersionStore(ForecastVersionStore):
    def __init__(self) -> None:
        self._versions: dict[tuple[str, str], ForecastVersion] = {}
        self._idempotency: dict[tuple[str, str], str] = {}

    def create(self, version: ForecastVersion, idempotency_key: str | None) -> ForecastVersion:
        key = (version.tenant_id, version.forecast_version_id)
        self._versions[key] = version
        if idempotency_key:
            self._idempotency[(version.tenant_id, idempotency_key)] = version.forecast_version_id
        return version

    def get(self, tenant_id: str, forecast_version_id: str) -> ForecastVersion | None:
        return self._versions.get((tenant_id, forecast_version_id))

    def update(self, version: ForecastVersion) -> ForecastVersion:
        self._versions[(version.tenant_id, version.forecast_version_id)] = version
        return version

    def list_all(self) -> list[ForecastVersion]:
        return list(self._versions.values())

    def find_by_idempotency_key(
        self, tenant_id: str, idempotency_key: str
    ) -> ForecastVersion | None:
        forecast_version_id = self._idempotency.get((tenant_id, idempotency_key))
        if not forecast_version_id:
            return None
        return self._versions.get((tenant_id, forecast_version_id))


@dataclass(frozen=True)
class ForecastApprovalSession:
    tenant_id: str
    actor_id: str
    forecast_version_id: str
    created_at: datetime


class ForecastApprovalSessionStore:
    def start(self, session: ForecastApprovalSession) -> ForecastApprovalSession:
        raise NotImplementedError

    def peek(self, tenant_id: str, actor_id: str) -> ForecastApprovalSession | None:
        raise NotImplementedError

    def consume(self, tenant_id: str, actor_id: str) -> ForecastApprovalSession | None:
        raise NotImplementedError


class InMemoryForecastApprovalSessionStore(ForecastApprovalSessionStore):
    def __init__(self) -> None:
        self._sessions: dict[tuple[str, str], ForecastApprovalSession] = {}

    def start(self, session: ForecastApprovalSession) -> ForecastApprovalSession:
        self._sessions[(session.tenant_id, session.actor_id)] = session
        return session

    def peek(self, tenant_id: str, actor_id: str) -> ForecastApprovalSession | None:
        return self._sessions.get((tenant_id, actor_id))

    def consume(self, tenant_id: str, actor_id: str) -> ForecastApprovalSession | None:
        return self._sessions.pop((tenant_id, actor_id), None)


@dataclass(frozen=True)
class ForecastServiceWindow:
    service_name: str
    days: tuple[int, ...]
    enabled: bool


@dataclass(frozen=True)
class ForecastSubmissionResult:
    version: ForecastVersion
    created: bool
    status: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "forecast_version_id": self.version.forecast_version_id,
            "status": self.version.status,
            "created": self.created,
        }


@dataclass(frozen=True)
class ForecastApprovalResult:
    status: str
    forecast_version_id: str | None
    message: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "forecast_version_id": self.forecast_version_id,
            "message": self.message,
        }


class ForecastService:
    def __init__(
        self,
        *,
        version_store: ForecastVersionStore,
        actuals_store: ForecastActualsStore,
        booking_snapshot_store: BookingSnapshotStore | None = None,
        approval_session_store: ForecastApprovalSessionStore | None = None,
        identity_store: IdentityStore,
        telegram_client: TelegramClient | None,
        cadence_config_provider: Callable[[str, str], Mapping[str, Any]] | None = None,
        effective_config_provider: Callable[[str, str], Mapping[str, Any]] | None = None,
    ) -> None:
        self._version_store = version_store
        self._actuals_store = actuals_store
        self._booking_snapshot_store = booking_snapshot_store
        self._approval_sessions = approval_session_store or InMemoryForecastApprovalSessionStore()
        self._identity_store = identity_store
        self._telegram = telegram_client
        self._cadence_config_provider = cadence_config_provider or get_effective_cadence_config
        self._effective_config_provider = effective_config_provider or get_effective_config

    def build_context(
        self,
        *,
        tenant_id: str,
        site_id: str,
        week_start_date: date | None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        resolved_now = now or datetime.now(timezone.utc)
        cadence_config = self._safe_cadence_config(tenant_id, site_id)
        effective_config = self._safe_effective_config(tenant_id, site_id)
        tz = _resolve_timezone(effective_config)
        local_date = resolved_now.astimezone(tz).date()
        week_start = week_start_date or _next_week_start(local_date)

        windows = _service_windows_from_config(effective_config)
        if not windows:
            windows = (
                ForecastServiceWindow(service_name="Service", days=tuple(range(7)), enabled=True),
            )

        services = _build_service_dates(week_start, windows)
        actuals = self._actuals_store.list_for_site(tenant_id, site_id)
        rows: list[ForecastContextRow] = []
        for service_date, service_name in services:
            recent_actuals = _recent_actuals(
                actuals=actuals,
                service_name=service_name,
                target_date=service_date,
                lookback_weeks=_lookback_weeks(cadence_config),
            )
            pace_projection = self._booking_projection(
                tenant_id=tenant_id,
                site_id=site_id,
                service_date=service_date,
                service_name=service_name,
                as_of_date=local_date,
            )
            suggestion = _build_suggestion(
                recent_actuals=recent_actuals,
                pace_projection=pace_projection,
                lookback_weeks=_lookback_weeks(cadence_config),
                use_booking_pace=_use_booking_pace(cadence_config),
            )
            variance = _last_forecast_variance(
                versions=self._version_store.list_all(),
                actuals=actuals,
                tenant_id=tenant_id,
                site_id=site_id,
                service_name=service_name,
                cutoff_date=service_date,
            )
            booking_context = _pace_context(pace_projection)
            rows.append(
                ForecastContextRow(
                    service_date=service_date,
                    service_name=service_name,
                    day_label=DAY_LABELS[service_date.weekday()],
                    suggestion=suggestion,
                    recent_actuals=tuple(
                        ForecastContextActual(
                            service_date=actual.service_date,
                            covers=actual.covers,
                            sales_gbp=actual.sales_gbp,
                            sph=actual.sph,
                        )
                        for actual in recent_actuals
                    ),
                    variance=variance,
                    booking_context=booking_context,
                )
            )

        overall_confidence, overall_reasons = _aggregate_confidence(rows)
        require_approval, approver_roles = _approval_requirements(cadence_config)
        return {
            "week_start_date": week_start.isoformat(),
            "timezone": tz.key,
            "driver_mode": _driver_mode(cadence_config),
            "require_approval": require_approval,
            "approver_roles": approver_roles,
            "confidence": overall_confidence,
            "confidence_reason_codes": overall_reasons,
            "generated_at": resolved_now.isoformat(),
            "rows": [row.as_dict() for row in rows],
        }

    def submit_forecast(
        self,
        *,
        tenant_id: str,
        site_id: str,
        actor_id: str,
        week_start_date: date,
        line_inputs: Iterable[Mapping[str, Any]],
        assumptions_text: str | None,
        idempotency_key: str | None,
        now: datetime | None = None,
    ) -> ForecastSubmissionResult:
        existing = (
            self._version_store.find_by_idempotency_key(tenant_id, idempotency_key)
            if idempotency_key
            else None
        )
        if existing:
            return ForecastSubmissionResult(version=existing, created=False, status=existing.status)

        binding = self._require_binding(tenant_id, actor_id)
        cadence_config = self._safe_cadence_config(tenant_id, site_id)
        driver_mode = _driver_mode(cadence_config)
        line_items = _build_line_items(cadence_config, week_start_date, line_inputs)
        now_utc = now or datetime.now(timezone.utc)
        require_approval, approver_roles = _approval_requirements(cadence_config)
        status = FORECAST_STATUS_SUBMITTED if require_approval else FORECAST_STATUS_APPROVED
        approved_at = now_utc if not require_approval else None
        approved_by = binding.hospo_user_id if not require_approval else None
        evidence_bundle = _build_evidence_bundle(
            line_items=line_items,
            approver_roles=approver_roles,
            approval_required=require_approval,
        )
        payload_json = {
            "week_start_date": week_start_date.isoformat(),
            "driver_mode": driver_mode,
            "line_items": [item.as_dict() for item in line_items],
            "submitted_by": {
                "hospo_user_id": binding.hospo_user_id,
                "telegram_user_id": binding.telegram_user_id,
            },
            "idempotency_key": idempotency_key,
        }
        version = ForecastVersion(
            tenant_id=tenant_id,
            forecast_version_id=str(uuid4()),
            site_id=site_id,
            week_start_date=week_start_date,
            status=status,
            created_at=now_utc,
            created_by_user_id=binding.hospo_user_id,
            submitted_at=now_utc,
            approved_at=approved_at,
            approved_by_user_id=approved_by,
            driver_mode=driver_mode,
            payload_json=payload_json,
            assumptions_text=assumptions_text,
            evidence_bundle_json=evidence_bundle,
        )
        self._version_store.create(version, idempotency_key)

        if require_approval:
            self._notify_approvers(
                tenant_id=tenant_id,
                site_id=site_id,
                version=version,
                approver_roles=approver_roles,
                submitted_by=binding,
            )
        return ForecastSubmissionResult(version=version, created=True, status=status)

    def handle_approval_callback(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        callback_data: str,
        now: datetime | None = None,
    ) -> ForecastApprovalResult | None:
        try:
            parsed = parse_forecast_approval_callback(callback_data)
            if not parsed:
                return None
            action, forecast_version_id = parsed
            binding = self._require_binding(tenant_id, actor_id)
            version = self._version_store.get(tenant_id, forecast_version_id)
            if not version:
                return ForecastApprovalResult(
                    status="missing_version", forecast_version_id=forecast_version_id
                )
            cadence_config = self._safe_cadence_config(tenant_id, version.site_id)
            require_approval, approver_roles = _approval_requirements(cadence_config)
            if not require_approval:
                return ForecastApprovalResult(
                    status="approval_not_required",
                    forecast_version_id=forecast_version_id,
                )
            if not _binding_has_role(binding, approver_roles):
                return ForecastApprovalResult(
                    status="forbidden",
                    forecast_version_id=forecast_version_id,
                    message="User lacks approver role",
                )
            if version.status != FORECAST_STATUS_SUBMITTED:
                return ForecastApprovalResult(
                    status="invalid_status",
                    forecast_version_id=forecast_version_id,
                    message=f"Version status is {version.status}",
                )
            now_utc = now or datetime.now(timezone.utc)
            if action == "approve":
                updated = replace(
                    version,
                    status=FORECAST_STATUS_APPROVED,
                    approved_at=now_utc,
                    approved_by_user_id=binding.hospo_user_id,
                )
                self._version_store.update(updated)
                return ForecastApprovalResult(
                    status="approved", forecast_version_id=forecast_version_id
                )
            if action == "reject":
                self._approval_sessions.start(
                    ForecastApprovalSession(
                        tenant_id=tenant_id,
                        actor_id=actor_id,
                        forecast_version_id=forecast_version_id,
                        created_at=now_utc,
                    )
                )
                self._send_dm(
                    actor_id,
                    (
                        "Please reply with a rejection reason for this forecast. "
                        "Your next message will be recorded as the comment."
                    ),
                )
                return ForecastApprovalResult(
                    status="comment_required", forecast_version_id=forecast_version_id
                )
            return ForecastApprovalResult(
                status="unknown_action", forecast_version_id=forecast_version_id
            )
        except Exception:
            self._send_dm(actor_id, "Approval failed. Please retry.")
            return ForecastApprovalResult(status="error", forecast_version_id=None)

    def handle_rejection_comment(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        comment: str | None,
        now: datetime | None = None,
    ) -> ForecastApprovalResult | None:
        try:
            session = self._approval_sessions.peek(tenant_id, actor_id)
            if not session:
                return None
            comment_text = (comment or "").strip()
            if not comment_text:
                return ForecastApprovalResult(
                    status="comment_required", forecast_version_id=session.forecast_version_id
                )
            version = self._version_store.get(tenant_id, session.forecast_version_id)
            if not version:
                self._approval_sessions.consume(tenant_id, actor_id)
                return ForecastApprovalResult(
                    status="missing_version", forecast_version_id=session.forecast_version_id
                )
            if version.status != FORECAST_STATUS_SUBMITTED:
                self._approval_sessions.consume(tenant_id, actor_id)
                return ForecastApprovalResult(
                    status="invalid_status", forecast_version_id=session.forecast_version_id
                )
            now_utc = now or datetime.now(timezone.utc)
            payload = dict(version.payload_json)
            payload["rejection_comment"] = comment_text
            payload["rejected_at"] = now_utc.isoformat()
            updated = replace(
                version,
                status=FORECAST_STATUS_REJECTED,
                approved_at=None,
                approved_by_user_id=None,
                payload_json=payload,
            )
            self._version_store.update(updated)
            self._approval_sessions.consume(tenant_id, actor_id)
            self._send_dm(
                actor_id,
                f"Forecast {version.forecast_version_id} rejected and recorded.",
            )
            return ForecastApprovalResult(
                status="rejected", forecast_version_id=session.forecast_version_id
            )
        except Exception:
            self._approval_sessions.consume(tenant_id, actor_id)
            self._send_dm(actor_id, "Rejection failed. Please retry.")
            return ForecastApprovalResult(status="error", forecast_version_id=None)

    def _booking_projection(
        self,
        *,
        tenant_id: str,
        site_id: str,
        service_date: date,
        service_name: str,
        as_of_date: date,
    ) -> BookingPaceProjection | None:
        if not self._booking_snapshot_store:
            return None
        try:
            return get_booking_pace_projection(
                tenant_id=tenant_id,
                site_id=site_id,
                service_date=service_date,
                service_name=service_name,
                snapshot_store=self._booking_snapshot_store,
                cadence_config_provider=self._cadence_config_provider,
                as_of_date=as_of_date,
            )
        except Exception:
            return None

    def _require_binding(self, tenant_id: str, actor_id: str) -> UserBinding:
        try:
            return self._identity_store.require_binding(tenant_id, actor_id)
        except UnboundUserError as exc:
            raise ValueError("User not onboarded") from exc

    def _notify_approvers(
        self,
        *,
        tenant_id: str,
        site_id: str,
        version: ForecastVersion,
        approver_roles: list[str],
        submitted_by: UserBinding,
    ) -> None:
        if not self._telegram:
            return
        if not approver_roles:
            return
        notified: set[str] = set()
        for role in approver_roles:
            for binding in self._identity_store.find_all_by_role(
                tenant_id=tenant_id, role=role, site_id=site_id
            ):
                if binding.telegram_user_id in notified:
                    continue
                notified.add(binding.telegram_user_id)
                buttons = build_forecast_approval_buttons(version.forecast_version_id)
                text = (
                    "Forecast submitted for approval.\n"
                    f"Site: {version.site_id}\n"
                    f"Week start: {version.week_start_date.isoformat()}\n"
                    f"Submitted by: {submitted_by.hospo_user_id}"
                )
                self._telegram.send_message(
                    chat_id=binding.telegram_user_id,
                    text=text,
                    reply_markup=buttons,
                )

    def _send_dm(self, chat_id: str, message: str) -> None:
        if not self._telegram:
            return
        self._telegram.send_message(chat_id=chat_id, text=message)

    def _safe_cadence_config(self, tenant_id: str, site_id: str) -> Mapping[str, Any]:
        try:
            return self._cadence_config_provider(tenant_id, site_id)
        except Exception:
            return {}

    def _safe_effective_config(self, tenant_id: str, site_id: str) -> Mapping[str, Any]:
        try:
            return self._effective_config_provider(tenant_id, site_id)
        except Exception:
            return {}


def build_forecast_approval_buttons(forecast_version_id: str) -> list[list[TelegramInlineButton]]:
    return [
        [
            TelegramInlineButton(
                text="Approve",
                callback_data=build_forecast_approval_callback("approve", forecast_version_id),
            ),
            TelegramInlineButton(
                text="Reject",
                callback_data=build_forecast_approval_callback("reject", forecast_version_id),
            ),
        ]
    ]


def build_forecast_approval_callback(action: str, forecast_version_id: str) -> str:
    return f"{FORECAST_APPROVAL_ACTION}:{action}:{forecast_version_id}"


def parse_forecast_approval_callback(callback_data: str) -> tuple[str, str] | None:
    if not isinstance(callback_data, str):
        return None
    parts = callback_data.split(":", 2)
    if len(parts) != 3:
        return None
    prefix, action, forecast_version_id = parts
    if prefix != FORECAST_APPROVAL_ACTION:
        return None
    if action not in {"approve", "reject"}:
        return None
    if not forecast_version_id:
        return None
    return action, forecast_version_id


def _build_line_items(
    cadence_config: Mapping[str, Any],
    week_start_date: date,
    line_inputs: Iterable[Mapping[str, Any]],
) -> list[ForecastLineItem]:
    targets = _targets_config(cadence_config)
    labour_pct = targets.get("labour_target_pct_of_sales")
    cogs_pct = targets.get("cogs_target_pct_of_sales")
    items: list[ForecastLineItem] = []
    for entry in line_inputs:
        service_date = _parse_date(entry.get("service_date")) or week_start_date
        service_name = str(entry.get("service_name") or "Service")
        covers = _int(entry.get("covers"), 0)
        sph = _float(entry.get("sph"), 0.0)
        sales_gbp = round(covers * sph, 2)
        labour_target = round(sales_gbp * labour_pct, 2) if labour_pct is not None else None
        cogs_target = round(sales_gbp * cogs_pct, 2) if cogs_pct is not None else None
        items.append(
            ForecastLineItem(
                service_date=service_date,
                service_name=service_name,
                covers=covers,
                sph=sph,
                sales_gbp=sales_gbp,
                labour_target_gbp=labour_target,
                cogs_target_gbp=cogs_target,
            )
        )
    return items


def _recent_actuals(
    *,
    actuals: Iterable[ForecastActual],
    service_name: str,
    target_date: date,
    lookback_weeks: int,
) -> list[ForecastActual]:
    cutoff = target_date - timedelta(weeks=lookback_weeks)
    filtered = [
        actual
        for actual in actuals
        if actual.service_name == service_name
        and actual.service_date < target_date
        and actual.service_date >= cutoff
        and actual.service_date.weekday() == target_date.weekday()
        and not actual.closed
    ]
    filtered.sort(key=lambda actual: actual.service_date, reverse=True)
    return filtered[:DEFAULT_MAX_CONTEXT_ITEMS]


def _build_suggestion(
    *,
    recent_actuals: list[ForecastActual],
    pace_projection: BookingPaceProjection | None,
    lookback_weeks: int,
    use_booking_pace: bool,
) -> ForecastSuggestion:
    history_count = len(recent_actuals)
    baseline_covers = _avg([actual.covers for actual in recent_actuals])
    baseline_sph = _avg([_actual_sph(actual) for actual in recent_actuals])

    reason_codes: list[str] = []
    if history_count:
        reason_codes.append("baseline_history")
    else:
        reason_codes.append("baseline_missing")

    covers_suggested = baseline_covers
    pace_used = False
    if use_booking_pace and pace_projection and not pace_projection.fallback_used:
        reason_codes.append("pace_available")
        if pace_projection.expected_final is not None:
            pace_used = True
            covers_suggested = max(baseline_covers or 0, pace_projection.expected_final)
            if baseline_covers is not None and covers_suggested > baseline_covers:
                reason_codes.append("pace_adjusted")
    else:
        reason_codes.append("pace_unavailable")

    sph_suggested = baseline_sph
    sales_suggested = None
    if covers_suggested is not None and sph_suggested is not None:
        sales_suggested = round(covers_suggested * sph_suggested, 2)

    history_coverage = _coverage(history_count, lookback_weeks)
    pace_coverage = (
        pace_projection.confidence if pace_projection and not pace_projection.fallback_used else 0.0
    )
    confidence = round(min(1.0, (history_coverage + pace_coverage) / 2), 2)
    if confidence < 0.5:
        reason_codes.append("low_confidence")

    return ForecastSuggestion(
        covers=covers_suggested,
        sph=sph_suggested,
        sales_gbp=sales_suggested,
        confidence=confidence,
        reason_codes=tuple(dict.fromkeys(reason_codes)),
        history_count=history_count,
        pace_used=pace_used,
    )


def _last_forecast_variance(
    *,
    versions: Iterable[ForecastVersion],
    actuals: Iterable[ForecastActual],
    tenant_id: str,
    site_id: str,
    service_name: str,
    cutoff_date: date,
) -> ForecastVariance | None:
    relevant_actuals = [
        actual
        for actual in actuals
        if actual.tenant_id == tenant_id
        and actual.site_id == site_id
        and actual.service_name == service_name
        and actual.service_date < cutoff_date
        and not actual.closed
    ]
    relevant_actuals.sort(key=lambda actual: actual.service_date, reverse=True)
    if not relevant_actuals:
        return None
    line_items_by_date: dict[date, tuple[ForecastVersion, Mapping[str, Any]]] = {}
    for version in versions:
        if version.tenant_id != tenant_id or version.site_id != site_id:
            continue
        payload = version.payload_json
        line_items = payload.get("line_items") if isinstance(payload, Mapping) else None
        if not isinstance(line_items, list):
            continue
        for item in line_items:
            if not isinstance(item, Mapping):
                continue
            item_date = _parse_date(item.get("service_date"))
            if not item_date:
                continue
            if item.get("service_name") != service_name:
                continue
            line_items_by_date[item_date] = (version, item)
    for actual in relevant_actuals:
        if actual.service_date not in line_items_by_date:
            continue
        version, item = line_items_by_date[actual.service_date]
        forecast_covers = _int(item.get("covers"), None)
        forecast_sales = _float(item.get("sales_gbp"), None)
        actual_covers = actual.covers
        actual_sales = actual.sales_gbp
        covers_delta = (
            actual_covers - forecast_covers
            if actual_covers is not None and forecast_covers is not None
            else None
        )
        covers_delta_pct = _delta_pct(covers_delta, forecast_covers)
        sales_delta = (
            actual_sales - forecast_sales
            if actual_sales is not None and forecast_sales is not None
            else None
        )
        sales_delta_pct = _delta_pct(sales_delta, forecast_sales)
        return ForecastVariance(
            forecast_covers=forecast_covers,
            actual_covers=actual_covers,
            covers_delta=covers_delta,
            covers_delta_pct=covers_delta_pct,
            forecast_sales_gbp=forecast_sales,
            actual_sales_gbp=actual_sales,
            sales_delta=sales_delta,
            sales_delta_pct=sales_delta_pct,
            forecast_version_id=version.forecast_version_id,
        )
    return None


def _pace_context(pace_projection: BookingPaceProjection | None) -> ForecastBookingContext | None:
    if not pace_projection:
        return None
    return ForecastBookingContext(
        booked_so_far=pace_projection.booked_so_far,
        expected_final=pace_projection.expected_final,
        confidence=pace_projection.confidence,
        coverage=pace_projection.coverage,
        fallback_used=pace_projection.fallback_used,
    )


def _aggregate_confidence(rows: Iterable[ForecastContextRow]) -> tuple[float, list[str]]:
    confidences = [row.suggestion.confidence for row in rows]
    if not confidences:
        return 0.0, ["missing_rows"]
    avg_conf = round(mean(confidences), 2)
    reasons: list[str] = []
    for row in rows:
        reasons.extend(row.suggestion.reason_codes)
    unique = list(dict.fromkeys(reasons))
    if avg_conf < 0.5 and "low_confidence" not in unique:
        unique.append("low_confidence")
    return avg_conf, unique


def _approval_requirements(cadence_config: Mapping[str, Any]) -> tuple[bool, list[str]]:
    approvals = (
        cadence_config.get("forecasting", {}).get("approvals")
        if isinstance(cadence_config, Mapping)
        else None
    )
    approvals = approvals if isinstance(approvals, Mapping) else {}
    require_approval = bool(approvals.get("require_approval", False))
    roles = approvals.get("approver_roles")
    if not isinstance(roles, list):
        roles = []
    approver_roles = [str(role) for role in roles if isinstance(role, str) and role.strip()]
    return require_approval, approver_roles


def _driver_mode(cadence_config: Mapping[str, Any]) -> str:
    forecasting = cadence_config.get("forecasting") if isinstance(cadence_config, Mapping) else {}
    if isinstance(forecasting, Mapping):
        mode = forecasting.get("driver_mode")
        if isinstance(mode, str) and mode.strip():
            return mode
    return DEFAULT_DRIVER_MODE


def _use_booking_pace(cadence_config: Mapping[str, Any]) -> bool:
    forecasting = cadence_config.get("forecasting") if isinstance(cadence_config, Mapping) else {}
    if isinstance(forecasting, Mapping):
        return bool(forecasting.get("suggestion_use_booking_pace", True))
    return True


def _targets_config(cadence_config: Mapping[str, Any]) -> Mapping[str, Any]:
    forecasting = cadence_config.get("forecasting") if isinstance(cadence_config, Mapping) else {}
    if isinstance(forecasting, Mapping):
        targets = forecasting.get("targets")
        if isinstance(targets, Mapping):
            return targets
    return {}


def _lookback_weeks(cadence_config: Mapping[str, Any]) -> int:
    forecasting = cadence_config.get("forecasting") if isinstance(cadence_config, Mapping) else {}
    if isinstance(forecasting, Mapping):
        raw = forecasting.get("lookback_weeks")
        if isinstance(raw, int):
            return max(1, raw)
    return DEFAULT_LOOKBACK_WEEKS


def _build_evidence_bundle(
    *,
    line_items: Iterable[ForecastLineItem],
    approver_roles: list[str],
    approval_required: bool,
) -> dict[str, Any]:
    sales_total = sum(item.sales_gbp for item in line_items)
    return {
        "evidence_links": [],
        "computed_impact_gbp": 0.0,
        "confidence": 0.8 if sales_total > 0 else 0.0,
        "confidence_reason_codes": ["forecast_submission"],
        "recommended_next_step": "Review forecast",
        "approval_required": approval_required,
        "approver_roles": approver_roles,
    }


def _binding_has_role(binding: UserBinding, approver_roles: Iterable[str]) -> bool:
    role_set = {normalize_role(role) for role in binding.roles}
    for role in approver_roles:
        if normalize_role(role) in role_set:
            return True
    return False


def _service_windows_from_config(config: Mapping[str, Any]) -> tuple[ForecastServiceWindow, ...]:
    windows: list[ForecastServiceWindow] = []
    raw = config.get("service_windows") if isinstance(config, Mapping) else None
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, Mapping):
                continue
            days_raw = item.get("days")
            if not isinstance(days_raw, list):
                continue
            day_values = [_day_index(day) for day in days_raw]
            day_values = [day for day in day_values if day is not None]
            service_name = _service_name(item)
            enabled = _bool(item.get("enabled"), True)
            if day_values:
                windows.append(
                    ForecastServiceWindow(
                        service_name=service_name,
                        days=tuple(day_values),
                        enabled=enabled,
                    )
                )
    return tuple(windows)


def _build_service_dates(
    week_start: date, windows: Iterable[ForecastServiceWindow]
) -> list[tuple[date, str]]:
    entries: list[tuple[date, str]] = []
    for window in windows:
        if not window.enabled:
            continue
        for day in window.days:
            service_date = week_start + timedelta(days=day)
            entries.append((service_date, window.service_name))
    entries.sort(key=lambda pair: (pair[0], pair[1]))
    return entries


def _next_week_start(today: date) -> date:
    days_until = (7 - today.weekday()) % 7
    if days_until == 0:
        days_until = 7
    return today + timedelta(days=days_until)


def _resolve_timezone(config: Mapping[str, Any]) -> ZoneInfo:
    tz_name = config.get("timezone") if isinstance(config, Mapping) else None
    if not tz_name:
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(str(tz_name))
    except Exception:
        return ZoneInfo("UTC")


def _day_index(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    if normalized in {"mon", "monday"}:
        return 0
    if normalized in {"tue", "tues", "tuesday"}:
        return 1
    if normalized in {"wed", "weds", "wednesday"}:
        return 2
    if normalized in {"thu", "thurs", "thursday"}:
        return 3
    if normalized in {"fri", "friday"}:
        return 4
    if normalized in {"sat", "saturday"}:
        return 5
    if normalized in {"sun", "sunday"}:
        return 6
    return None


def _service_name(item: Mapping[str, Any]) -> str:
    for key in ("service_name", "name", "label"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "Service"


def _coverage(count: int, lookback_weeks: int) -> float:
    if lookback_weeks <= 0:
        return 0.0
    return min(1.0, count / lookback_weeks)


def _actual_sph(actual: ForecastActual) -> float | None:
    if actual.sph is not None:
        return actual.sph
    if actual.covers is None or actual.covers <= 0 or actual.sales_gbp is None:
        return None
    return actual.sales_gbp / actual.covers


def _avg(values: Iterable[int | float | None]) -> float | None:
    filtered = [value for value in values if value is not None]
    if not filtered:
        return None
    return round(mean(filtered), 2)


def _parse_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _int(value: Any, default: int | None) -> int | None:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return default
    return default


def _float(value: Any, default: float | None) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        if value.strip().lower() in {"true", "1", "yes"}:
            return True
        if value.strip().lower() in {"false", "0", "no"}:
            return False
    if isinstance(value, int):
        return bool(value)
    return default


def _delta_pct(delta: float | int | None, baseline: float | int | None) -> float | None:
    if delta is None or baseline is None or baseline == 0:
        return None
    return round(delta / baseline, 3)
