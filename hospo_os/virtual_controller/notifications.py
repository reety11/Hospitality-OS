from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timezone
from typing import Any, Callable, Mapping, Sequence
from uuid import uuid4
from zoneinfo import ZoneInfo

from hospo_os.action_hub.config import get_effective_config
from hospo_os.notifications.gate import NotificationPolicy, NotifierGate, QueuePolicy, QuietHours
from hospo_os.notifications.whatsapp import WhatsAppClient, WhatsAppOutboundMessage
from hospo_os.storage import BigQueryAdapter
from hospo_os.virtual_controller.audit_log import write_audit_log_entry

DAY_INDEX = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
DEFAULT_P1_ALLOWED_DURING_SERVICE = (
    "grn.under_delivery",
    "invoice.missing_from_statement",
)


class NotificationError(RuntimeError):
    pass


@dataclass(frozen=True)
class NotificationRequest:
    tenant_id: str
    site_id: str | None
    recipient: str
    severity: str
    category: str
    message: str
    object_type: str = "notification"
    object_id: str | None = None
    actor_user_id: str | None = None
    actor_roles: Sequence[str] | None = None
    evidence_refs: list[dict[str, Any]] | None = None


@dataclass(frozen=True)
class NotificationDecision:
    status: str
    reason: str
    queue_strategy: str | None = None
    message_id: str | None = None


@dataclass(frozen=True)
class ServiceWindow:
    days: tuple[int, ...]
    start: time
    end: time

    def contains(self, now_local: datetime) -> bool:
        if self.days and now_local.weekday() not in self.days:
            return False
        return _time_in_window(now_local.time(), self.start, self.end)


class NotificationService:
    def __init__(
        self,
        *,
        bq: BigQueryAdapter,
        whatsapp: WhatsAppClient,
        effective_config_provider: Callable[[str, str | None], Mapping[str, Any]] | None = None,
    ) -> None:
        self._bq = bq
        self._whatsapp = whatsapp
        self._effective_config_provider = effective_config_provider or get_effective_config

    def send_whatsapp(
        self,
        request: NotificationRequest,
        *,
        now_utc: datetime | None = None,
    ) -> NotificationDecision:
        tenant_id = request.tenant_id.strip()
        if not tenant_id:
            raise NotificationError("Missing tenant_id")
        severity = request.severity.strip().upper()
        if not severity:
            raise NotificationError("Missing severity")
        category = request.category.strip()
        if not category:
            raise NotificationError("Missing category")
        recipient = request.recipient.strip()
        if not recipient:
            raise NotificationError("Missing recipient")

        now = now_utc or datetime.now(timezone.utc)
        config = _resolve_effective_config(
            tenant_id,
            request.site_id,
            self._effective_config_provider,
        )
        notification_policy = notification_policy_from_config(config)
        service_windows = service_windows_from_config(config)
        tz = _resolve_timezone(config)
        now_local = now.astimezone(tz)

        allowed_categories = _allowed_p1_categories(config)
        decision = _decide_delivery(
            severity=severity,
            category=category,
            now_local=now_local,
            notification_policy=notification_policy,
            service_windows=service_windows,
            allowed_p1_categories=allowed_categories,
        )

        message: WhatsAppOutboundMessage | None = None
        if decision.status == "sent":
            message = self._whatsapp.send_message(to=recipient, body=request.message)
            decision = NotificationDecision(
                status=decision.status,
                reason=decision.reason,
                queue_strategy=decision.queue_strategy,
                message_id=message.message_id,
            )

        self._log_audit(
            request=request,
            decision=decision,
            now=now,
            message_id=message.message_id if message else None,
        )

        return decision

    def _log_audit(
        self,
        *,
        request: NotificationRequest,
        decision: NotificationDecision,
        now: datetime,
        message_id: str | None,
    ) -> None:
        object_id = request.object_id or message_id or f"notification_{uuid4().hex}"
        evidence_refs = request.evidence_refs or []
        action_type = _action_type_for(decision.status)
        actor_roles = request.actor_roles
        if actor_roles is None and request.actor_user_id is None:
            actor_roles = ["system"]
        metadata = {
            "recipient": request.recipient,
            "channel": "whatsapp",
            "severity": request.severity,
            "category": request.category,
            "decision": decision.status,
            "reason": decision.reason,
            "queue_strategy": decision.queue_strategy,
            "message_id": message_id,
        }
        write_audit_log_entry(
            bq=self._bq,
            tenant_id=request.tenant_id,
            actor_user_id=request.actor_user_id,
            actor_roles=actor_roles,
            action_type=action_type,
            object_type=request.object_type,
            object_id=object_id,
            occurred_at=now,
            status=_status_for(decision.status),
            evidence_refs=evidence_refs,
            metadata=metadata,
        )


def _action_type_for(status: str) -> str:
    if status == "sent":
        return "notification.delivered"
    if status == "queued":
        return "notification.queued"
    return "notification.suppressed"


def _status_for(status: str) -> str:
    if status == "sent":
        return "success"
    if status == "queued":
        return "queued"
    return "suppressed"


def _resolve_effective_config(
    tenant_id: str,
    site_id: str | None,
    provider: Callable[[str, str | None], Mapping[str, Any]] | None,
) -> Mapping[str, Any]:
    if provider and site_id is not None:
        try:
            return provider(tenant_id, site_id) or {}
        except Exception:
            return {}
    return {}


def _resolve_timezone(config: Mapping[str, Any]) -> ZoneInfo:
    tz_name = config.get("timezone") if isinstance(config, Mapping) else None
    if not tz_name:
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(str(tz_name))
    except Exception:
        return ZoneInfo("UTC")


def notification_policy_from_config(config: Mapping[str, Any]) -> NotificationPolicy:
    policy = config.get("notification_policy") if isinstance(config, Mapping) else None
    policy = policy if isinstance(policy, Mapping) else {}

    quiet = policy.get("quiet_hours") if isinstance(policy, Mapping) else None
    quiet = quiet if isinstance(quiet, Mapping) else {}
    queue = policy.get("queue_outside_quiet_hours") if isinstance(policy, Mapping) else None
    queue = queue if isinstance(queue, Mapping) else {}

    quiet_hours = QuietHours(
        enabled=_bool(quiet.get("enabled"), True),
        start_local=_parse_time(quiet.get("start_local"), time(23, 0)),
        end_local=_parse_time(quiet.get("end_local"), time(7, 0)),
        bypass_severities=tuple(str(s) for s in quiet.get("bypass_severities", ("P0",))),
    )
    queue_policy = QueuePolicy(
        enabled=_bool(queue.get("enabled"), True),
        strategy=str(queue.get("strategy") or "send_at_digest_time"),
        digest_time_local=_parse_time(queue.get("digest_time_local"), time(7, 15)),
    )
    return NotificationPolicy(quiet_hours=quiet_hours, queue_outside_quiet_hours=queue_policy)


def service_windows_from_config(config: Mapping[str, Any]) -> tuple[ServiceWindow, ...]:
    windows: list[ServiceWindow] = []
    raw = config.get("service_windows") if isinstance(config, Mapping) else None
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, Mapping):
                continue
            days = item.get("days")
            if not isinstance(days, list):
                continue
            day_values = [DAY_INDEX.get(str(day).lower()) for day in days]
            day_values = [day for day in day_values if day is not None]
            start = _parse_time(item.get("start"), time(0, 0))
            end = _parse_time(item.get("end"), time(23, 59))
            windows.append(ServiceWindow(days=tuple(day_values), start=start, end=end))
    return tuple(windows)


def _allowed_p1_categories(config: Mapping[str, Any]) -> tuple[str, ...]:
    raw = (
        config.get("during_service_p1_allowed_categories") if isinstance(config, Mapping) else None
    )
    if isinstance(raw, list) and raw:
        return tuple(str(item).strip().lower() for item in raw if str(item).strip())
    return tuple(DEFAULT_P1_ALLOWED_DURING_SERVICE)


def _decide_delivery(
    *,
    severity: str,
    category: str,
    now_local: datetime,
    notification_policy: NotificationPolicy,
    service_windows: tuple[ServiceWindow, ...],
    allowed_p1_categories: tuple[str, ...],
) -> NotificationDecision:
    normalized_category = category.strip().lower()

    if severity == "P0":
        return NotificationDecision(status="sent", reason="p0_always_send")

    if severity in {"P2", "P3"}:
        return _queue_decision(notification_policy, "p2_digest")

    if service_windows and _within_service_windows(now_local, service_windows):
        if severity == "P1":
            if normalized_category in allowed_p1_categories:
                return NotificationDecision(status="sent", reason="p1_allowed_during_service")
            return _queue_decision(notification_policy, "p1_blocked_during_service")
        return _queue_decision(notification_policy, "blocked_during_service")

    gate = NotifierGate(notification_policy)
    if gate.should_send(severity, now_local.time()):
        return NotificationDecision(status="sent", reason="within_policy")
    return _queue_or_suppress(notification_policy, "quiet_hours")


def _queue_decision(notification_policy: NotificationPolicy, reason: str) -> NotificationDecision:
    strategy = None
    if notification_policy.queue_outside_quiet_hours:
        strategy = notification_policy.queue_outside_quiet_hours.strategy
    return NotificationDecision(status="queued", reason=reason, queue_strategy=strategy)


def _queue_or_suppress(
    notification_policy: NotificationPolicy, reason: str
) -> NotificationDecision:
    queue = notification_policy.queue_outside_quiet_hours
    strategy = queue.strategy if queue else None
    if queue and queue.enabled and strategy != "drop":
        return NotificationDecision(status="queued", reason=reason, queue_strategy=strategy)
    return NotificationDecision(status="suppressed", reason=reason, queue_strategy=strategy)


def _within_service_windows(now_local: datetime, windows: tuple[ServiceWindow, ...]) -> bool:
    return any(window.contains(now_local) for window in windows)


def _time_in_window(now_local: time, start: time, end: time) -> bool:
    if start == end:
        return True
    if start < end:
        return start <= now_local < end
    return now_local >= start or now_local < end


def _parse_time(value: Any, default: time) -> time:
    if isinstance(value, time):
        return value
    if isinstance(value, str):
        try:
            return time.fromisoformat(value)
        except ValueError:
            return default
    return default


def _bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    return default


__all__ = [
    "NotificationDecision",
    "NotificationRequest",
    "NotificationService",
    "ServiceWindow",
    "notification_policy_from_config",
    "service_windows_from_config",
]
