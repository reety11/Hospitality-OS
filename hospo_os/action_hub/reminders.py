from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Iterable, Mapping
from zoneinfo import ZoneInfo

from hospo_os.action_hub.alerts import ALERT_STATUS_ASSIGNED, ALERT_STATUS_NEW, Alert, AlertStore
from hospo_os.action_hub.config import get_effective_config
from hospo_os.action_hub.monitoring import log_sla_scan_run
from hospo_os.action_hub.tasks import Task, TaskMeta, TaskMetaStore, TaskStore
from hospo_os.action_hub.telegram_alerts import alerts_inbox_settings_from_policy
from hospo_os.action_hub.telegram_inbox_constants import (
    INBOX_FILTER_ALL,
    INBOX_TAB_ALERTS,
    build_inbox_open_callback,
)
from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.auth.identity import IdentityStore
from hospo_os.auth.rbac import normalize_role
from hospo_os.notifications.gate import NotificationPolicy, NotifierGate, QueuePolicy, QuietHours
from hospo_os.telegram.client import TelegramClient, TelegramInlineButton
from hospo_os.telegram.message_builder import shared_builder

OPEN_STATUSES = {"open", "in_progress", "blocked"}
SEVERITY_PRIORITY = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
DAY_INDEX = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


@dataclass(frozen=True)
class ServiceWindow:
    days: tuple[int, ...]
    start: time
    end: time

    def contains(self, now_local: datetime) -> bool:
        if self.days and now_local.weekday() not in self.days:
            return False
        return _time_in_window(now_local.time(), self.start, self.end)


@dataclass(frozen=True)
class NotificationTarget:
    tenant_id: str
    site_id: str | None
    chat_id: str
    role: str | None
    kind: str


@dataclass(frozen=True)
class EscalationItem:
    task: Task
    next_role: str


@dataclass
class NotificationBundle:
    target: NotificationTarget
    nudges: list[Task]
    escalations: list[EscalationItem]


@dataclass(frozen=True)
class DigestDelivery:
    tenant_id: str
    site_id: str | None
    role: str | None
    chat_id: str
    message_id: str
    task_count: int


@dataclass(frozen=True)
class SlaDelivery:
    tenant_id: str
    site_id: str | None
    role: str | None
    chat_id: str
    message_id: str
    escalation_count: int
    nudge_count: int


@dataclass(frozen=True)
class AlertReminderDelivery:
    tenant_id: str
    site_id: str | None
    alert_id: str
    chat_id: str
    message_id: str
    kind: str
    target_role: str | None


def run_weekly_digest(
    *,
    tenant_id: str,
    task_store: TaskStore,
    telegram_client: TelegramClient,
    identity_store: IdentityStore,
    audit_log: AuditLogStore,
    policy_provider: Callable[[str, str | None], Mapping[str, Any]] | None = None,
    effective_config_provider: Callable[[str, str | None], Mapping[str, Any]] | None = None,
    now_utc: datetime | None = None,
) -> list[DigestDelivery]:
    now = now_utc or datetime.now(timezone.utc)
    tasks = [task for task in task_store.list_all() if task.tenant_id == tenant_id]
    tasks = [task for task in tasks if task.status in OPEN_STATUSES]
    if not tasks:
        return []

    deliveries: list[DigestDelivery] = []

    tasks_by_site: dict[str | None, list[Task]] = {}
    for task in tasks:
        tasks_by_site.setdefault(task.site_id, []).append(task)

    for site_id, site_tasks in tasks_by_site.items():
        policy = _resolve_action_hub_policy(tenant_id, site_id, policy_provider)
        reminders = _policy_section(policy, "reminders")
        weekly_digest = _policy_section(reminders, "weekly_digest")
        if not _bool(weekly_digest.get("enabled"), True):
            continue
        if not _digest_schedule_matches(
            now,
            weekly_digest,
            _resolve_timezone(tenant_id, site_id, effective_config_provider),
        ):
            continue

        effective = _resolve_effective_config(tenant_id, site_id, effective_config_provider)
        if not _notification_channel_enabled(effective):
            continue

        notification_policy = notification_policy_from_config(effective)
        service_windows = service_windows_from_config(effective)
        now_local = now.astimezone(_resolve_timezone(tenant_id, site_id, effective_config_provider))

        grouped: dict[tuple[str, str], list[Task]] = {}
        for task in site_tasks:
            target = _resolve_recipient(tenant_id, task, identity_store)
            if not target:
                continue
            grouped.setdefault((target.chat_id, target.role or target.kind), []).append(task)

        for (chat_id, role_key), group_tasks in grouped.items():
            max_tasks = _int(weekly_digest.get("max_tasks_in_message"), 20)
            include_days = _int(weekly_digest.get("include_due_within_days"), 7)
            message_role = _role_label(role_key)
            text = _build_weekly_digest_message(
                site_id=site_id,
                role=message_role,
                tasks=group_tasks,
                now_local=now_local,
                include_due_within_days=include_days,
                max_tasks=max_tasks,
            )
            severity = _highest_severity(group_tasks)
            if not _should_send_now(
                severity=severity,
                now_local=now_local,
                notification_policy=notification_policy,
                service_windows=service_windows,
            ):
                continue
            message = telegram_client.send_message(
                chat_id=chat_id,
                text=text,
            )
            deliveries.append(
                DigestDelivery(
                    tenant_id=tenant_id,
                    site_id=site_id,
                    role=message_role,
                    chat_id=chat_id,
                    message_id=message.message_id,
                    task_count=len(group_tasks),
                )
            )
            _log_audit(
                audit_log,
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=None,
                action="weekly_digest_sent",
                status="success",
                message=None,
                payload={
                    "chat_id": chat_id,
                    "role": message_role,
                    "task_count": len(group_tasks),
                    "message_id": message.message_id,
                },
            )

    return deliveries


def run_daily_sla_scan(
    *,
    tenant_id: str,
    task_store: TaskStore,
    task_meta_store: TaskMetaStore,
    telegram_client: TelegramClient,
    identity_store: IdentityStore,
    audit_log: AuditLogStore,
    policy_provider: Callable[[str, str | None], Mapping[str, Any]] | None = None,
    effective_config_provider: Callable[[str, str | None], Mapping[str, Any]] | None = None,
    now_utc: datetime | None = None,
) -> list[SlaDelivery]:
    now = now_utc or datetime.now(timezone.utc)
    try:
        tasks = [task for task in task_store.list_all() if task.tenant_id == tenant_id]
        tasks = [task for task in tasks if task.status in OPEN_STATUSES]
        if not tasks:
            log_sla_scan_run(
                audit_log=audit_log,
                tenant_id=tenant_id,
                site_id=None,
                status="success",
                message="No open tasks",
                payload={"task_count": 0},
                now=now,
            )
            return []

        bundles: dict[tuple[str, str, str], NotificationBundle] = {}
        deliveries: list[SlaDelivery] = []

        tasks_by_site: dict[str | None, list[Task]] = {}
        for task in tasks:
            tasks_by_site.setdefault(task.site_id, []).append(task)

        for site_id, site_tasks in tasks_by_site.items():
            policy = _resolve_action_hub_policy(tenant_id, site_id, policy_provider)
            reminders = _policy_section(policy, "reminders")
            due_soon = _policy_section(reminders, "due_soon_nudges")
            escalation_cfg = _policy_section(policy, "escalation")
            ack_cfg = _policy_section(policy, "acknowledgement")

            if not _bool(escalation_cfg.get("enabled"), True) and not _bool(
                due_soon.get("enabled"), True
            ):
                continue

            effective = _resolve_effective_config(tenant_id, site_id, effective_config_provider)
            if not _notification_channel_enabled(effective):
                continue

            tz = _resolve_timezone(tenant_id, site_id, effective_config_provider)
            now_local = now.astimezone(tz)
            notification_policy = notification_policy_from_config(effective)
            service_windows = service_windows_from_config(effective)

            for task in site_tasks:
                meta = task_meta_store.get(tenant_id, task.task_id)
                if not meta:
                    meta = _default_task_meta(task, now)

                meta = _update_ack_state(task, meta, ack_cfg, now, tz)
                task_meta_store.upsert(meta)

                nudge_target = None
                if _bool(due_soon.get("enabled"), True):
                    if _task_due_within_hours(
                        task,
                        now,
                        tz,
                        _int(due_soon.get("send_when_due_within_hours"), 72),
                    ):
                        if meta.ack_status == "pending":
                            if _nudge_gap_ok(
                                task,
                                now,
                                _int(due_soon.get("min_gap_hours_between_nudges_per_task"), 72),
                            ):
                                nudge_target = _resolve_recipient(tenant_id, task, identity_store)

                escalation_item = None
                if _bool(escalation_cfg.get("enabled"), True):
                    escalation_item = _build_escalation_item(
                        task=task,
                        meta=meta,
                        now=now,
                        tz=tz,
                        escalation_cfg=escalation_cfg,
                    )

                if nudge_target:
                    bundle = _bundle_for_target(bundles, nudge_target)
                    bundle.nudges.append(task)

                if escalation_item:
                    next_role = escalation_item.next_role
                    escalation_target = _resolve_escalation_target(
                        tenant_id,
                        site_id,
                        next_role,
                        identity_store,
                    )
                    if escalation_target:
                        bundle = _bundle_for_target(bundles, escalation_target)
                        bundle.escalations.append(escalation_item)

            for bundle in bundles.values():
                if bundle.target.site_id != site_id:
                    continue
                severity = _highest_severity(
                    [item.task for item in bundle.escalations] + list(bundle.nudges)
                )
                if not _should_send_now(
                    severity=severity,
                    now_local=now_local,
                    notification_policy=notification_policy,
                    service_windows=service_windows,
                ):
                    continue

                text = _build_sla_message(bundle, now_local)
                message = telegram_client.send_message(
                    chat_id=bundle.target.chat_id,
                    text=text,
                )

                escalation_count = 0
                for item in bundle.escalations:
                    meta = task_meta_store.get(tenant_id, item.task.task_id)
                    if not meta:
                        meta = _default_task_meta(item.task, now)
                    updated = replace(
                        meta,
                        escalation_level=meta.escalation_level + 1,
                        last_escalated_at=now,
                        updated_at=now,
                    )
                    task_meta_store.upsert(updated)
                    escalation_count += 1

                nudge_count = 0
                for task in bundle.nudges:
                    updated_task = _mark_task_nudged(task, now)
                    task_store.update(updated_task)
                    nudge_count += 1

                deliveries.append(
                    SlaDelivery(
                        tenant_id=tenant_id,
                        site_id=bundle.target.site_id,
                        role=bundle.target.role,
                        chat_id=bundle.target.chat_id,
                        message_id=message.message_id,
                        escalation_count=escalation_count,
                        nudge_count=nudge_count,
                    )
                )
                _log_audit(
                    audit_log,
                    tenant_id=tenant_id,
                    site_id=bundle.target.site_id,
                    actor_id=None,
                    action="sla_scan_sent",
                    status="success",
                    message=None,
                    payload={
                        "chat_id": bundle.target.chat_id,
                        "role": bundle.target.role,
                        "escalation_count": escalation_count,
                        "nudge_count": nudge_count,
                        "message_id": message.message_id,
                    },
                )

        log_sla_scan_run(
            audit_log=audit_log,
            tenant_id=tenant_id,
            site_id=None,
            status="success",
            message=None,
            payload={
                "task_count": len(tasks),
                "delivery_count": len(deliveries),
            },
            now=now,
        )
        return deliveries
    except Exception as exc:
        log_sla_scan_run(
            audit_log=audit_log,
            tenant_id=tenant_id,
            site_id=None,
            status="failed",
            message=str(exc),
            payload={},
            now=now,
        )
        raise


def run_alert_unread_scan(
    *,
    tenant_id: str,
    alert_store: AlertStore,
    telegram_client: TelegramClient,
    identity_store: IdentityStore,
    audit_log: AuditLogStore,
    policy_provider: Callable[[str, str | None], Mapping[str, Any]] | None = None,
    effective_config_provider: Callable[[str, str | None], Mapping[str, Any]] | None = None,
    now_utc: datetime | None = None,
) -> list[AlertReminderDelivery]:
    now = now_utc or datetime.now(timezone.utc)
    alerts = [alert for alert in alert_store.list_all() if alert.tenant_id == tenant_id]
    if not alerts:
        return []

    deliveries: list[AlertReminderDelivery] = []
    alerts_by_site: dict[str | None, list[Alert]] = {}
    for alert in alerts:
        alerts_by_site.setdefault(alert.site_id, []).append(alert)

    for site_id, site_alerts in alerts_by_site.items():
        policy = _resolve_action_hub_policy(tenant_id, site_id, policy_provider)
        inbox_settings = alerts_inbox_settings_from_policy(policy)
        if not inbox_settings.enabled:
            continue

        reminder_after = inbox_settings.p1_unread_reminder_after_hours
        reminder_repeat_max = inbox_settings.p1_unread_reminder_repeat_max
        escalate_after = inbox_settings.p1_unread_escalate_after_hours
        if reminder_after <= 0 and escalate_after <= 0:
            continue

        effective = _resolve_effective_config(tenant_id, site_id, effective_config_provider)
        if not _notification_channel_enabled(effective):
            continue

        tz = _resolve_timezone(tenant_id, site_id, effective_config_provider)
        now_local = now.astimezone(tz)
        notification_policy = notification_policy_from_config(effective)
        service_windows = service_windows_from_config(effective)

        for alert in site_alerts:
            if alert.status != ALERT_STATUS_NEW:
                continue

            severity = _map_alert_severity(alert.severity)
            if severity not in {"P0", "P1"}:
                continue

            if _alert_escalation_due(alert, now, escalate_after):
                if not _should_send_now(
                    severity=severity,
                    now_local=now_local,
                    notification_policy=notification_policy,
                    service_windows=service_windows,
                ):
                    continue
                delivery = _send_alert_escalation(
                    tenant_id=tenant_id,
                    site_id=site_id,
                    alert=alert,
                    target_role=inbox_settings.p1_unread_escalate_to_role,
                    identity_store=identity_store,
                    telegram_client=telegram_client,
                    alert_store=alert_store,
                    audit_log=audit_log,
                    now=now,
                )
                if delivery:
                    deliveries.append(delivery)
                    continue

            if not _alert_reminder_due(
                alert,
                now,
                reminder_after_hours=reminder_after,
                reminder_repeat_max=reminder_repeat_max,
            ):
                continue
            if not alert.assigned_to_user_id:
                _log_audit(
                    audit_log,
                    tenant_id=tenant_id,
                    site_id=site_id,
                    actor_id=None,
                    action="alert_unread_reminder",
                    status="failed",
                    message="Missing assignee",
                    payload={"alert_id": alert.alert_id},
                )
                continue
            if not _should_send_now(
                severity=severity,
                now_local=now_local,
                notification_policy=notification_policy,
                service_windows=service_windows,
            ):
                continue

            text = _build_alert_reminder_message(alert)
            buttons = _build_alert_reminder_buttons()
            message = telegram_client.send_message(
                chat_id=alert.assigned_to_user_id,
                text=text,
                reply_markup=buttons,
            )
            updated = _mark_alert_reminded(alert, now)
            alert_store.update(updated)
            deliveries.append(
                AlertReminderDelivery(
                    tenant_id=tenant_id,
                    site_id=site_id,
                    alert_id=alert.alert_id,
                    chat_id=alert.assigned_to_user_id,
                    message_id=message.message_id,
                    kind="reminder",
                    target_role=None,
                )
            )
            _log_audit(
                audit_log,
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=None,
                action="alert_unread_reminder",
                status="success",
                message=None,
                payload={
                    "alert_id": alert.alert_id,
                    "chat_id": alert.assigned_to_user_id,
                    "message_id": message.message_id,
                },
            )

    return deliveries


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


def _resolve_action_hub_policy(
    tenant_id: str,
    site_id: str | None,
    provider: Callable[[str, str | None], Mapping[str, Any]] | None,
) -> Mapping[str, Any]:
    if provider:
        try:
            return provider(tenant_id, site_id) or {}
        except Exception:
            return {}
    if site_id is None:
        return {}
    return get_effective_config(tenant_id, site_id).get("agents", {}).get("action_hub", {})


def _resolve_effective_config(
    tenant_id: str,
    site_id: str | None,
    provider: Callable[[str, str | None], Mapping[str, Any]] | None,
) -> Mapping[str, Any]:
    if provider:
        try:
            return provider(tenant_id, site_id) or {}
        except Exception:
            return {}
    if site_id is None:
        return {}
    return get_effective_config(tenant_id, site_id)


def _notification_channel_enabled(config: Mapping[str, Any]) -> bool:
    policy = config.get("notification_policy") if isinstance(config, Mapping) else None
    policy = policy if isinstance(policy, Mapping) else {}
    return str(policy.get("default_channel", "telegram_dm")) == "telegram_dm"


def _resolve_timezone(
    tenant_id: str,
    site_id: str | None,
    provider: Callable[[str, str | None], Mapping[str, Any]] | None,
) -> ZoneInfo:
    config = _resolve_effective_config(tenant_id, site_id, provider)
    tz_name = config.get("timezone") if isinstance(config, Mapping) else None
    if not tz_name:
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(str(tz_name))
    except Exception:
        return ZoneInfo("UTC")


def _digest_schedule_matches(now_utc: datetime, config: Mapping[str, Any], tz: ZoneInfo) -> bool:
    day = str(config.get("day_of_week", "mon")).lower()
    expected_day = DAY_INDEX.get(day)
    if expected_day is None:
        return False
    digest_time = _parse_time(config.get("time_local"), time(9, 0))
    now_local = now_utc.astimezone(tz)
    if now_local.weekday() != expected_day:
        return False
    return now_local.hour == digest_time.hour and now_local.minute == digest_time.minute


def _resolve_recipient(
    tenant_id: str, task: Task, identity_store: IdentityStore
) -> NotificationTarget | None:
    if task.assigned_to_provider_user_id:
        binding = identity_store.lookup_binding(tenant_id, task.assigned_to_provider_user_id)
        if not binding or not binding.active:
            return None
        return NotificationTarget(
            tenant_id=tenant_id,
            site_id=task.site_id,
            chat_id=task.assigned_to_provider_user_id,
            role=None,
            kind="user",
        )
    if task.assigned_role:
        binding = identity_store.find_first_by_role(
            tenant_id=tenant_id,
            role=task.assigned_role,
            site_id=task.site_id,
        )
        if not binding:
            return None
        return NotificationTarget(
            tenant_id=tenant_id,
            site_id=task.site_id,
            chat_id=binding.telegram_user_id,
            role=task.assigned_role,
            kind="role",
        )
    return None


def _resolve_escalation_target(
    tenant_id: str,
    site_id: str | None,
    role: str,
    identity_store: IdentityStore,
) -> NotificationTarget | None:
    binding = identity_store.find_first_by_role(tenant_id=tenant_id, role=role, site_id=site_id)
    if not binding:
        return None
    return NotificationTarget(
        tenant_id=tenant_id,
        site_id=site_id,
        chat_id=binding.telegram_user_id,
        role=role,
        kind="role",
    )


def _bundle_for_target(
    bundles: dict[tuple[str, str, str], NotificationBundle],
    target: NotificationTarget,
) -> NotificationBundle:
    key = (target.site_id or "<none>", target.chat_id, target.role or target.kind)
    if key not in bundles:
        bundles[key] = NotificationBundle(target=target, nudges=[], escalations=[])
    return bundles[key]


def _build_weekly_digest_message(
    *,
    site_id: str | None,
    role: str,
    tasks: list[Task],
    now_local: datetime,
    include_due_within_days: int,
    max_tasks: int,
) -> str:
    due_within = now_local + timedelta(days=include_due_within_days)
    due_soon = 0
    overdue = 0
    blocked = 0
    for task in tasks:
        if task.status == "blocked":
            blocked += 1
        due_at = _task_due_at_local(task, now_local.tzinfo)
        if not due_at:
            continue
        if due_at < now_local:
            overdue += 1
        elif due_at <= due_within:
            due_soon += 1

    header = f"Weekly digest — {site_id or 'All sites'}"
    role_line = f"Role: {role}"
    counts = f"Open: {len(tasks)} | Due soon: {due_soon} | Overdue: {overdue} | Blocked: {blocked}"

    sorted_tasks = sorted(tasks, key=lambda task: (_severity_rank(task.severity), task.title))
    listed = sorted_tasks[:max_tasks]
    lines = [header, role_line, counts, "Top tasks:"]
    lines.extend(_task_summary_line(task, now_local.tzinfo) for task in listed)
    remaining = len(sorted_tasks) - len(listed)
    if remaining > 0:
        lines.append(f"… and {remaining} more")
        view_more = shared_builder().view_more_line()
        if view_more:
            lines.append(view_more)
    return "\n".join(lines)


def _build_sla_message(bundle: NotificationBundle, now_local: datetime) -> str:
    header = f"Action Hub SLA scan — {bundle.target.site_id or 'All sites'}"
    role_line = f"Role: {bundle.target.role or 'Assignee'}"
    lines = [header, role_line]

    if bundle.escalations:
        lines.append("Escalations:")
        for item in bundle.escalations:
            line = _task_summary_line(item.task, now_local.tzinfo, prefix="⚠️")
            lines.append(line)
    if bundle.nudges:
        lines.append("Due soon:")
        for task in bundle.nudges:
            lines.append(_task_summary_line(task, now_local.tzinfo, prefix="•"))

    return "\n".join(lines)


def _task_summary_line(task: Task, tz: ZoneInfo | None, prefix: str = "-") -> str:
    severity = task.severity or "P2"
    due_at = _task_due_at_local(task, tz)
    due_str = "unscheduled"
    if due_at:
        due_str = due_at.strftime("%Y-%m-%d %H:%M")
    return f"{prefix} [{severity}] {task.title} (due {due_str})"


def _task_due_at_local(task: Task, tz: ZoneInfo | None) -> datetime | None:
    if not task.due_date:
        return None
    try:
        due_date = date.fromisoformat(task.due_date)
    except ValueError:
        return None
    due_time = _parse_time(task.due_time_local, time(23, 59))
    tzinfo = tz or timezone.utc
    return datetime.combine(due_date, due_time, tzinfo=tzinfo)


def _task_due_within_hours(
    task: Task,
    now_utc: datetime,
    tz: ZoneInfo,
    within_hours: int,
) -> bool:
    due_at_local = _task_due_at_local(task, tz)
    if not due_at_local:
        return False
    due_at = due_at_local.astimezone(timezone.utc)
    delta = (due_at - now_utc).total_seconds() / 3600
    return 0 <= delta <= within_hours


def _update_ack_state(
    task: Task,
    meta: TaskMeta,
    ack_cfg: Mapping[str, Any],
    now_utc: datetime,
    tz: ZoneInfo,
) -> TaskMeta:
    if not _bool(ack_cfg.get("enabled"), True):
        return replace(
            meta, ack_required=False, ack_status="not_required", ack_due_at=None, updated_at=now_utc
        )

    due_at_local = _task_due_at_local(task, tz)
    if not due_at_local:
        return replace(
            meta, ack_required=False, ack_status="not_required", ack_due_at=None, updated_at=now_utc
        )

    due_soon_days = _int(ack_cfg.get("due_soon_window_days"), 7)
    ack_window_hours = _int(ack_cfg.get("ack_window_hours"), 48)
    due_soon_start_local = due_at_local - timedelta(days=due_soon_days)
    now_local = now_utc.astimezone(tz)

    if now_local < due_soon_start_local:
        return replace(
            meta, ack_required=False, ack_status="not_required", ack_due_at=None, updated_at=now_utc
        )

    ack_required = True
    ack_due_at = due_soon_start_local.astimezone(timezone.utc) + timedelta(hours=ack_window_hours)
    ack_status = "pending"

    if _bool(ack_cfg.get("ack_is_implicit_on_any_update"), True):
        last_update = _latest_update_at(task)
        if last_update and last_update >= due_soon_start_local.astimezone(timezone.utc):
            ack_status = "acknowledged"
            ack_due_at = None

    return replace(
        meta,
        ack_required=ack_required,
        ack_status=ack_status,
        ack_due_at=ack_due_at,
        updated_at=now_utc,
    )


def _build_escalation_item(
    *,
    task: Task,
    meta: TaskMeta,
    now: datetime,
    tz: ZoneInfo,
    escalation_cfg: Mapping[str, Any],
) -> EscalationItem | None:
    chain = escalation_cfg.get("role_escalation_chain")
    if not isinstance(chain, Mapping):
        return None
    if not task.assigned_role:
        return None

    normalized_role = normalize_role(task.assigned_role)
    target_chain = None
    for role, roles_chain in chain.items():
        if normalize_role(role) == normalized_role:
            target_chain = roles_chain
            break
    if not isinstance(target_chain, list) or not target_chain:
        return None
    if meta.escalation_level >= len(target_chain):
        return None

    if not _escalation_condition_met(task, meta, now, tz, escalation_cfg):
        return None

    next_role = str(target_chain[meta.escalation_level])
    return EscalationItem(task=task, next_role=next_role)


def _escalation_condition_met(
    task: Task,
    meta: TaskMeta,
    now: datetime,
    tz: ZoneInfo,
    escalation_cfg: Mapping[str, Any],
) -> bool:
    due_at_local = _task_due_at_local(task, tz)
    if meta.ack_status == "pending" and meta.ack_due_at and now >= meta.ack_due_at:
        return True
    if due_at_local:
        grace_hours = _grace_hours(task.severity, escalation_cfg)
        if grace_hours is not None:
            overdue_at = due_at_local + timedelta(hours=grace_hours)
            if now.astimezone(tz) >= overdue_at:
                return True
    if task.status == "blocked":
        blocked_days = _int(escalation_cfg.get("blocked_stale_days"), 7)
        last_update = _latest_update_at(task) or task.created_at
        if last_update + timedelta(days=blocked_days) <= now:
            return True
    return False


def _grace_hours(severity: str, escalation_cfg: Mapping[str, Any]) -> int | None:
    grace = escalation_cfg.get("overdue_grace_hours_by_severity")
    if not isinstance(grace, Mapping):
        return None
    key = severity if severity in grace else severity.upper()
    return _int(grace.get(key), None)


def _mark_task_nudged(task: Task, now: datetime) -> Task:
    metadata = dict(task.metadata)
    metadata["last_nudge_at"] = now.isoformat()
    return replace(task, metadata=metadata)


def _nudge_gap_ok(task: Task, now: datetime, min_gap_hours: int) -> bool:
    last = task.metadata.get("last_nudge_at")
    if not last:
        return True
    try:
        parsed = datetime.fromisoformat(str(last))
    except ValueError:
        return True
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed + timedelta(hours=min_gap_hours) <= now


def _latest_update_at(task: Task) -> datetime | None:
    timestamps: list[datetime] = []
    updates = task.metadata.get("updates")
    if isinstance(updates, list):
        for item in updates:
            if not isinstance(item, Mapping):
                continue
            created = item.get("created_at")
            if not created:
                continue
            try:
                parsed = datetime.fromisoformat(str(created))
            except ValueError:
                continue
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            timestamps.append(parsed)
    status_updated_at = task.metadata.get("status_updated_at")
    if status_updated_at:
        try:
            parsed = datetime.fromisoformat(str(status_updated_at))
        except ValueError:
            parsed = None
        if parsed:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            timestamps.append(parsed)
    return max(timestamps) if timestamps else None


def _default_task_meta(task: Task, now: datetime) -> TaskMeta:
    return TaskMeta(
        tenant_id=task.tenant_id,
        task_id=task.task_id,
        bucket=None,
        source_type=task.source_type,
        routing_reason="sla_scan",
        ack_required=False,
        ack_due_at=None,
        ack_status="not_required",
        escalation_level=0,
        last_escalated_at=None,
        repeat_signature=None,
        updated_at=now,
    )


def _highest_severity(tasks: Iterable[Task]) -> str:
    severities = [task.severity for task in tasks if task.severity]
    if not severities:
        return "P2"
    return min(severities, key=_severity_rank)


def _severity_rank(severity: str) -> int:
    return SEVERITY_PRIORITY.get(severity, 99)


def _role_label(role_key: str) -> str:
    if role_key == "user":
        return "Assignee"
    if role_key.startswith("role:"):
        return role_key[5:]
    return role_key


def _policy_section(policy: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    section = policy.get(key) if isinstance(policy, Mapping) else None
    return section if isinstance(section, Mapping) else {}


def _should_send_now(
    *,
    severity: str,
    now_local: datetime,
    notification_policy: NotificationPolicy,
    service_windows: tuple[ServiceWindow, ...],
) -> bool:
    if service_windows and _within_service_windows(now_local, service_windows):
        if severity != "P0":
            return False
    gate = NotifierGate(notification_policy)
    return gate.should_send(severity, now_local.time())


def _within_service_windows(now_local: datetime, windows: Iterable[ServiceWindow]) -> bool:
    if not windows:
        return True
    return any(window.contains(now_local) for window in windows)


def _map_alert_severity(severity: str) -> str:
    mapping = {
        "info": "P3",
        "warning": "P2",
        "urgent": "P1",
        "safety": "P0",
    }
    cleaned = severity.strip() if isinstance(severity, str) else ""
    key = cleaned.lower()
    if key in mapping:
        return mapping[key]
    upper = cleaned.upper()
    if upper in {"P0", "P1", "P2", "P3"}:
        return upper
    return "P2"


def _alert_escalation_due(alert: Alert, now: datetime, escalate_after_hours: int) -> bool:
    if escalate_after_hours <= 0:
        return False
    if _parse_datetime(alert.metadata.get("p1_unread_escalated_at")):
        return False
    created_at = _alert_created_at(alert)
    return created_at + timedelta(hours=escalate_after_hours) <= now


def _alert_reminder_due(
    alert: Alert,
    now: datetime,
    *,
    reminder_after_hours: int,
    reminder_repeat_max: int,
) -> bool:
    if reminder_after_hours <= 0 or reminder_repeat_max <= 0:
        return False
    metadata = alert.metadata or {}
    count = _int(metadata.get("p1_unread_reminder_count"), 0)
    if count >= reminder_repeat_max:
        return False
    last_reminder_at = _parse_datetime(metadata.get("p1_unread_reminder_last_at"))
    created_at = _alert_created_at(alert)
    base = last_reminder_at if count > 0 and last_reminder_at else created_at
    return base + timedelta(hours=reminder_after_hours) <= now


def _mark_alert_reminded(alert: Alert, now: datetime) -> Alert:
    metadata = dict(alert.metadata or {})
    count = _int(metadata.get("p1_unread_reminder_count"), 0)
    metadata["p1_unread_reminder_count"] = count + 1
    metadata["p1_unread_reminder_last_at"] = now.isoformat()
    return replace(alert, metadata=metadata)


def _send_alert_escalation(
    *,
    tenant_id: str,
    site_id: str | None,
    alert: Alert,
    target_role: str,
    identity_store: IdentityStore,
    telegram_client: TelegramClient,
    alert_store: AlertStore,
    audit_log: AuditLogStore,
    now: datetime,
) -> AlertReminderDelivery | None:
    if not target_role:
        return None
    binding = identity_store.find_first_by_role(
        tenant_id=tenant_id,
        role=target_role,
        site_id=site_id,
    )
    if not binding:
        _log_audit(
            audit_log,
            tenant_id=tenant_id,
            site_id=site_id,
            actor_id=None,
            action="alert_unread_escalated",
            status="failed",
            message="Escalation role not bound",
            payload={"alert_id": alert.alert_id, "target_role": target_role},
        )
        return None
    if binding.telegram_user_id == alert.assigned_to_user_id:
        return None
    metadata = dict(alert.metadata or {})
    metadata["p1_unread_escalated_at"] = now.isoformat()
    metadata["p1_unread_escalated_to_role"] = target_role
    metadata["p1_unread_escalated_from_user_id"] = alert.assigned_to_user_id
    updated = replace(
        alert,
        status=ALERT_STATUS_ASSIGNED,
        assigned_to_user_id=binding.telegram_user_id,
        handled_at=now,
        last_viewed_at=None,
        metadata=metadata,
    )
    alert_store.update(updated)
    text = _build_alert_escalation_message(alert, target_role)
    buttons = _build_alert_reminder_buttons()
    message = telegram_client.send_message(
        chat_id=binding.telegram_user_id,
        text=text,
        reply_markup=buttons,
    )
    _log_audit(
        audit_log,
        tenant_id=tenant_id,
        site_id=site_id,
        actor_id=None,
        action="alert_unread_escalated",
        status="success",
        message=None,
        payload={
            "alert_id": alert.alert_id,
            "target_role": target_role,
            "assigned_to": binding.telegram_user_id,
            "message_id": message.message_id,
        },
    )
    return AlertReminderDelivery(
        tenant_id=tenant_id,
        site_id=site_id,
        alert_id=alert.alert_id,
        chat_id=binding.telegram_user_id,
        message_id=message.message_id,
        kind="escalation",
        target_role=target_role,
    )


def _build_alert_reminder_message(alert: Alert) -> str:
    lines = [
        "⚠️ Unread alert reminder",
        f"Alert: {alert.title}",
        f"Severity: {alert.severity}",
        "Open Inbox to review.",
    ]
    return "\n".join(lines)


def _build_alert_escalation_message(alert: Alert, target_role: str) -> str:
    lines = [
        "🚨 Unread alert escalated",
        f"Alert: {alert.title}",
        f"Severity: {alert.severity}",
        f"Escalated role: {target_role}",
        "Open Inbox to review.",
    ]
    return "\n".join(lines)


def _build_alert_reminder_buttons() -> list[list[TelegramInlineButton]]:
    return [
        [
            TelegramInlineButton(
                text="Open Inbox",
                callback_data=build_inbox_open_callback(INBOX_TAB_ALERTS, INBOX_FILTER_ALL),
            )
        ]
    ]


def _alert_created_at(alert: Alert) -> datetime:
    created_at = alert.created_at
    if created_at.tzinfo is None:
        return created_at.replace(tzinfo=timezone.utc)
    return created_at.astimezone(timezone.utc)


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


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


def _int(value: Any, default: int | None) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    if default is None:
        return 0
    return default


def _log_audit(
    audit_log: AuditLogStore,
    *,
    tenant_id: str,
    site_id: str | None,
    actor_id: str | None,
    action: str,
    status: str,
    message: str | None,
    payload: Mapping[str, Any],
) -> None:
    entry = AuditLogEntry(
        tenant_id=tenant_id,
        site_id=site_id,
        actor_id=actor_id,
        action=action,
        status=status,
        message=message,
        created_at=datetime.now(timezone.utc),
        payload=payload,
    )
    audit_log.log(entry)
